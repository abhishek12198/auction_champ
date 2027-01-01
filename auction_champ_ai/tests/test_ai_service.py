# -*- coding: utf-8 -*-
import json
from unittest.mock import patch

from odoo.exceptions import AccessError, UserError
from odoo.tests.common import TransactionCase, tagged

from odoo.addons.auction_champ_ai.services.registry import register, unregister
from odoo.addons.auction_champ_ai.services.usecase import AuctionAiUseCase


class _Body(object):
    def __init__(self, payload, status=200):
        self._raw = json.dumps(payload).encode('utf-8')
        self.status = status

    def read(self):
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _pong():
    return _Body({'choices': [{'message': {'content': 'pong'}}]})


@tagged('post_install', '-at_install', 'auction_champ_ai')
class TestAuctionAiService(TransactionCase):

    def _configure(self, **overrides):
        vals = {
            'enabled': True,
            'base_url': 'https://api.example.test/v1',
            'api_key': 'sk-test-key',
            'model_name': 'gpt-test',
            'timeout': 20,
            'max_tokens': 100,
        }
        vals.update(overrides)
        return self.env['auction.ai.config'].create(vals)

    def test_settings_round_trip(self):
        self._configure()
        settings = self.env['auction.ai.service']._settings()
        self.assertTrue(settings['enabled'])
        self.assertEqual(settings['base_url'], 'https://api.example.test/v1')
        self.assertEqual(settings['api_key'], 'sk-test-key')
        self.assertEqual(settings['model'], 'gpt-test')
        self.assertEqual(settings['timeout'], 20)
        self.assertEqual(settings['max_tokens'], 100)

    def test_plain_http_host_is_rejected(self):
        icp = self.env['ir.config_parameter'].sudo()
        before = icp.get_param('auction_champ_ai.base_url')
        with self.assertRaises(UserError):
            self._configure(base_url='http://evil.example/v1')
        self.assertEqual(icp.get_param('auction_champ_ai.base_url'), before)

    def test_openai_defaults_switch_to_the_free_model(self):
        icp = self.env['ir.config_parameter'].sudo()
        icp.set_param('auction_champ_ai.base_url', 'https://api.openai.com/v1')
        icp.set_param('auction_champ_ai.model', 'gpt-4o-mini')
        icp.set_param('auction_champ_ai.api_key', 'sk-left-in-place')
        settings = self.env['auction.ai.service']._settings()
        self.assertEqual(
            settings['base_url'],
            'https://generativelanguage.googleapis.com/v1beta/openai',
        )
        self.assertEqual(settings['model'], 'gemini-3.5-flash-lite')
        self.assertEqual(settings['api_key'], 'sk-left-in-place')

    def test_gemini_request_does_not_send_temperature(self):
        self._configure(
            base_url='https://generativelanguage.googleapis.com/v1beta/openai',
            model_name='gemini-3.5-flash-lite',
        )
        seen = {}

        def fake_open(request, timeout=0):
            seen['body'] = json.loads(request.data.decode('utf-8'))
            return _pong()

        with patch('urllib.request.urlopen', fake_open):
            self.env['auction.ai.service'].probe()
        self.assertEqual(seen['body']['model'], 'gemini-3.5-flash-lite')
        self.assertEqual(seen['body']['reasoning_effort'], 'minimal')
        self.assertNotIn('temperature', seen['body'])

    def test_localhost_http_is_accepted(self):
        self._configure(base_url='http://127.0.0.1:11434/v1')
        settings = self.env['auction.ai.service']._settings()
        self.assertEqual(settings['base_url'], 'http://127.0.0.1:11434/v1')

    def test_disabled_use_case_is_refused(self):
        self._configure(enabled=False)
        with self.assertRaises(UserError):
            self.env['auction.ai.service'].run('ping')
        self.assertFalse(self.env['auction.ai.request'].search([('use_case', '=', 'ping')]))

    def test_missing_key_is_refused(self):
        self._configure(api_key=False)
        with self.assertRaises(UserError):
            self.env['auction.ai.service'].probe()

    def test_ping_stores_reply_and_hides_the_key(self):
        self._configure(enabled=False)
        seen = {}

        def fake_open(request, timeout=0):
            seen['auth'] = request.get_header('Authorization')
            seen['timeout'] = timeout
            seen['url'] = request.full_url
            return _pong()

        with patch('urllib.request.urlopen', fake_open):
            result = self.env['auction.ai.service'].probe()
        self.assertEqual(result['text'], 'pong')
        self.assertEqual(seen['auth'], 'Bearer sk-test-key')
        self.assertEqual(seen['timeout'], 20)
        self.assertTrue(seen['url'].endswith('/chat/completions'))
        log = self.env['auction.ai.request'].browse(result['request_id'])
        self.assertEqual(log.status, 'done')
        self.assertEqual(log.user_id, self.env.user)
        blob = ' '.join([
            log.response_text or '',
            log.request_preview or '',
            log.error_message or '',
            log.provider_model or '',
        ])
        self.assertNotIn('sk-test-key', blob)
        self.assertNotIn('sk-test-key', str(log.read()[0]))

    def test_provider_error_is_logged_and_redacted(self):
        self._configure()
        from urllib.error import HTTPError
        import io

        def fake_open(request, timeout=0):
            raise HTTPError(
                request.full_url,
                401,
                'denied',
                hdrs=None,
                fp=io.BytesIO(b'bad key sk-test-key'),
            )

        with patch('urllib.request.urlopen', fake_open):
            with self.assertRaises(UserError) as caught:
                self.env['auction.ai.service'].run('ping')
        self.assertNotIn('sk-test-key', str(caught.exception))
        log = self.env['auction.ai.request'].search([('use_case', '=', 'ping')], limit=1)
        self.assertEqual(log.status, 'error')
        self.assertIn('401', log.error_message)
        self.assertNotIn('sk-test-key', log.error_message)
        self.assertIn('***', log.error_message)

    def test_unknown_use_case(self):
        self._configure()
        with self.assertRaises(UserError):
            self.env['auction.ai.service'].run('not_a_feature')

    def test_custom_use_case_is_dispatched(self):
        self._configure()

        class Echo(AuctionAiUseCase):
            code = 'test_echo'

            def build_messages(self, env, payload, tournament):
                return [
                    {'role': 'system', 'content': 'Repeat the user text.'},
                    {'role': 'user', 'content': payload.get('text') or ''},
                ]

            def parse(self, text):
                return {'text': text, 'echo': True}

        register(Echo())
        self.addCleanup(lambda: unregister('test_echo'))
        tournament = self.env['auction.tournament'].create({
            'name': 'AI Cup',
            'description': 'AI Cup',
        })

        def fake_open(request, timeout=0):
            return _Body({'choices': [{'message': {'content': 'hello'}}]})

        with patch('urllib.request.urlopen', fake_open):
            result = self.env['auction.ai.service'].run(
                'test_echo',
                {'text': 'hello'},
                tournament,
            )
        self.assertTrue(result['data']['echo'])
        log = self.env['auction.ai.request'].browse(result['request_id'])
        self.assertEqual(log.tournament_id, tournament)
        self.assertEqual(log.request_preview, 'hello')

    def test_outsider_cannot_read_the_log(self):
        outsider = self.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'AI Outsider',
            'login': 'ai_outsider_test',
            'email': 'ai_outsider_test@example.com',
            'groups_id': [(6, 0, [self.env.ref('base.group_user').id])],
        })
        with self.assertRaises(AccessError):
            self.env['auction.ai.request'].with_user(outsider).search([])
