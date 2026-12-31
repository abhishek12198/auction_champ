# -*- coding: utf-8 -*-
import json
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests.common import TransactionCase, tagged


class _FakeResponse:
    def __init__(self, status_code=200, payload=None, text=''):
        self.status_code = status_code
        self._payload = payload if payload is not None else {}
        self.text = text or json.dumps(self._payload)

    def json(self):
        return self._payload


@tagged('post_install', '-at_install', 'ac_whatsapp_aisensy')
class TestAisensyProvider(TransactionCase):

    def setUp(self):
        super().setUp()
        self.ICP = self.env['ir.config_parameter'].sudo()
        self.Api = self.env['ac.whatsapp.api']
        self.ICP.set_param('ac_whatsapp.provider', 'aisensy')
        self.ICP.set_param('ac_whatsapp.aisensy_api_key', 'test-aisensy-key')
        self.ICP.set_param('ac_whatsapp.aisensy_registration_campaign', 'player_registration_received')
        self.ICP.set_param('ac_whatsapp.aisensy_registration_params', '')
        self.ICP.set_param('ac_whatsapp.aisensy_invite_campaign', 'Tournament Play Invite')
        self.ICP.set_param(
            'ac_whatsapp.aisensy_invite_params',
            '["{{tournament}}","{{description}}","{{date}}","{{venue}}",'
            '"{{registration_url}}","{{profile_url}}","{{organizer_name}}"]',
        )
        self.ICP.set_param('ac_whatsapp.aisensy_invite_attach_poster', 'True')
        self.ICP.set_param('ac_whatsapp.default_country_code', '91')
        self.ICP.set_param('web.base.url', 'https://auction.example')

    def _tournament(self, **vals):
        data = {
            'name': 'AiSensy Cup',
            'description': 'aisensy tests',
            'tournament_type': 'cricket',
            'registration_open': True,
        }
        data.update(vals)
        return self.env['auction.tournament'].create(data)

    def _player(self, tournament, **vals):
        data = {
            'name': 'Asha Player',
            'contact': '9876543210',
            'tournament_id': tournament.id,
            'state': 'draft',
        }
        data.update(vals)
        return self.env['auction.team.player'].create(data)

    def test_aisensy_is_configured_with_key_and_campaign(self):
        self.assertEqual(self.Api.get_provider(), 'aisensy')
        self.assertTrue(self.Api.is_configured())

    def test_aisensy_not_configured_without_campaign(self):
        self.ICP.set_param('ac_whatsapp.aisensy_registration_campaign', '')
        self.ICP.set_param('ac_whatsapp.aisensy_invite_campaign', '')
        self.ICP.set_param('ac_whatsapp.aisensy_text_campaign', '')
        self.assertFalse(self.Api.is_configured())

    def test_twilio_still_routes_when_selected(self):
        self.ICP.set_param('ac_whatsapp.provider', 'twilio')
        self.assertEqual(self.Api.get_provider(), 'twilio')
        self.assertFalse(self.Api.is_configured())

    def test_registration_posts_campaign_payload(self):
        player = self._player(self._tournament())
        fake = _FakeResponse(payload={
            'success': 'true',
            'submitted_message_id': 'msg-reg-1',
        })
        with patch('odoo.addons.ac_whatsapp.models.whatsapp_api.requests.post', return_value=fake) as mocked:
            result = self.Api.send_registration_confirmation(
                player.contact, player, db_name='testdb',
            )
        self.assertTrue(result.get('ok'))
        self.assertEqual(result.get('provider'), 'aisensy')
        self.assertEqual(result.get('message_id'), 'msg-reg-1')
        mocked.assert_called_once()
        args, kwargs = mocked.call_args
        self.assertEqual(args[0], 'https://backend.aisensy.com/campaign/t1/api/v2')
        payload = json.loads(kwargs['data'])
        self.assertEqual(payload['apiKey'], 'test-aisensy-key')
        self.assertEqual(payload['campaignName'], 'player_registration_received')
        self.assertEqual(payload['destination'], '+919876543210')
        self.assertEqual(payload['userName'], 'Asha Player')
        self.assertTrue(player.sl_no)
        self.assertEqual(payload['templateParams'], [
            'Asha Player',
            'AiSensy Cup',
            str(player.sl_no),
            'testdb-%s' % player.cancel_access_token,
        ])
        self.assertNotIn('media', payload)
        self.assertNotIn('buttons', payload)

    def test_registration_params_are_single_line(self):
        player = self._player(self._tournament(name='AiSensy\nCup     2026'))
        fake = _FakeResponse(payload={'success': 'true', 'submitted_message_id': 'msg-ws'})
        with patch('odoo.addons.ac_whatsapp.models.whatsapp_api.requests.post', return_value=fake) as mocked:
            self.Api.send_registration_confirmation(player.contact, player, db_name='testdb')
        payload = json.loads(mocked.call_args[1]['data'])
        self.assertEqual(payload['templateParams'][1], 'AiSensy Cup 2026')

    def test_registration_includes_cancel_follows_params(self):
        self.assertTrue(self.Api.registration_includes_cancel())
        self.ICP.set_param(
            'ac_whatsapp.aisensy_registration_params',
            '["{{name}}","{{tournament}}"]',
        )
        self.assertFalse(self.Api.registration_includes_cancel())

    def test_empty_template_param_becomes_dash(self):
        player = self._player(self._tournament(), email=False)
        self.ICP.set_param(
            'ac_whatsapp.aisensy_registration_params',
            '["{{name}}","{{email}}"]',
        )
        fake = _FakeResponse(payload={'success': 'true', 'submitted_message_id': 'msg-empty'})
        with patch('odoo.addons.ac_whatsapp.models.whatsapp_api.requests.post', return_value=fake) as mocked:
            self.Api.send_registration_confirmation(player.contact, player, db_name='testdb')
        payload = json.loads(mocked.call_args[1]['data'])
        self.assertEqual(payload['templateParams'], ['Asha Player', '-'])

    def test_invitation_attaches_public_poster(self):
        tournament = self._tournament(
            poster_image=b'ZmFrZQ==',
            organizer_contact='9876543210',
            whatsapp_group_link='https://chat.whatsapp.com/example',
        )
        fake = _FakeResponse(payload={'success': 'true', 'submitted_message_id': 'msg-inv-1'})
        with patch('odoo.addons.ac_whatsapp.models.whatsapp_api.requests.post', return_value=fake) as mocked:
            result = self.Api.send_tournament_invitation(tournament, '9876543210')
        self.assertEqual(result.get('message_id'), 'msg-inv-1')
        payload = json.loads(mocked.call_args[1]['data'])
        self.assertEqual(payload['campaignName'], 'Tournament Play Invite')
        self.assertEqual(payload['templateParams'], [
            'AiSensy Cup',
            'aisensy tests',
            '-',
            '-',
            tournament.registration_url or '-',
            tournament._ac_wa_invite_values()['profile_url'],
            'AuctionChamp',
        ])
        self.assertTrue(payload['media']['url'].startswith(
            'https://auction.example/r/poster/%s/%s/' % (self.env.cr.dbname, tournament.id)
        ))
        self.assertTrue(payload['media']['url'].endswith('.jpg'))
        self.assertEqual(payload['media']['filename'], 'tournament_poster.jpg')

    def test_share_wizard_prefills_organizer_contact(self):
        tournament = self._tournament(organizer_contact='+91 98765 43210, 9123456780')
        action = tournament.action_share_whatsapp()
        self.assertEqual(action['res_model'], 'ac.whatsapp.tournament.invite.wizard')
        wizard = self.env['ac.whatsapp.tournament.invite.wizard'].with_context(
            action['context'],
        ).create({'tournament_id': tournament.id})
        defaults = wizard.default_get(['tournament_id', 'phone_numbers', 'caption'])
        self.assertEqual(defaults['phone_numbers'], '+91 98765 43210\n9123456780')
        self.assertTrue(defaults['api_configured'])
        self.assertIn('AiSensy Cup', defaults['caption'])
        self.assertIn("You're Invited to Play!", defaults['caption'])
        self.assertIn('Registrations are OPEN! Secure your spot today!', defaults['caption'])
        self.assertIn('www.auctionchamp.live', defaults['caption'])

    def test_invitation_upgrades_legacy_two_param_setting(self):
        tournament = self._tournament(
            poster_image=b'ZmFrZQ==',
            organizer_contact='9876543210',
            whatsapp_group_link='https://chat.whatsapp.com/example',
        )
        self.ICP.set_param(
            'ac_whatsapp.aisensy_invite_params',
            '["{{tournament}}","{{registration_url}}"]',
        )
        fake = _FakeResponse(payload={'success': 'true', 'submitted_message_id': 'msg-inv-legacy'})
        with patch('odoo.addons.ac_whatsapp.models.whatsapp_api.requests.post', return_value=fake) as mocked:
            self.Api.send_tournament_invitation(tournament, '9876543210')
        payload = json.loads(mocked.call_args[1]['data'])
        self.assertEqual(len(payload['templateParams']), 7)
        self.assertEqual(payload['templateParams'][0], 'AiSensy Cup')
        self.assertEqual(payload['templateParams'][6], 'AuctionChamp')

    def test_invitation_upgrades_previous_seven_param_setting(self):
        tournament = self._tournament(
            poster_image=b'ZmFrZQ==',
            organizer_name='Brothers Club',
            organizer_contact='9876543210',
            whatsapp_group_link='https://chat.whatsapp.com/example',
        )
        self.ICP.set_param(
            'ac_whatsapp.aisensy_invite_params',
            '["{{tournament}}","{{description}}","{{date}}","{{venue}}",'
            '"{{registration_url}}","{{organizer_contact}}","{{group_link}}"]',
        )
        fake = _FakeResponse(payload={'success': 'true', 'submitted_message_id': 'msg-inv-prev'})
        with patch('odoo.addons.ac_whatsapp.models.whatsapp_api.requests.post', return_value=fake) as mocked:
            self.Api.send_tournament_invitation(tournament, '9876543210')
        payload = json.loads(mocked.call_args[1]['data'])
        self.assertEqual(payload['templateParams'][5], tournament._ac_wa_invite_values()['profile_url'])
        self.assertEqual(payload['templateParams'][6], 'Brothers Club')
        self.assertNotIn('9876543210', payload['templateParams'])
        self.assertNotIn('https://chat.whatsapp.com/example', payload['templateParams'])

    def test_invitation_rejects_localhost_poster_url(self):
        tournament = self._tournament(poster_image=b'ZmFrZQ==')
        self.ICP.set_param('web.base.url', 'http://localhost:8069')
        with patch('odoo.addons.ac_whatsapp.models.whatsapp_api.requests.post') as mocked:
            with self.assertRaises(UserError) as err:
                self.Api.send_tournament_invitation(tournament, '9876543210')
        self.assertIn('cannot download the poster', str(err.exception))
        self.assertIn('localhost', str(err.exception))
        mocked.assert_not_called()

    def test_share_wizard_warns_when_poster_url_is_local(self):
        tournament = self._tournament(poster_image=b'ZmFrZQ==', organizer_contact='9876543210')
        self.ICP.set_param('web.base.url', 'http://localhost:8069')
        wizard = self.env['ac.whatsapp.tournament.invite.wizard']
        defaults = wizard.with_context(default_tournament_id=tournament.id).default_get(
            ['tournament_id', 'phone_numbers', 'caption', 'media_warning']
        )
        self.assertIn('localhost', defaults.get('media_warning') or '')
        record = wizard.create({
            'tournament_id': tournament.id,
            'phone_numbers': '9876543210',
            'caption': defaults['caption'],
        })
        with self.assertRaises(UserError) as err:
            record.action_send_via_api()
        self.assertIn('Media upload error', str(err.exception))

    def test_invitation_skips_poster_when_disabled(self):
        tournament = self._tournament(poster_image=b'ZmFrZQ==')
        self.ICP.set_param('ac_whatsapp.aisensy_invite_attach_poster', 'False')
        fake = _FakeResponse(payload={'success': 'true', 'submitted_message_id': 'msg-inv-2'})
        with patch('odoo.addons.ac_whatsapp.models.whatsapp_api.requests.post', return_value=fake) as mocked:
            self.Api.send_tournament_invitation(tournament, '9876543210')
        payload = json.loads(mocked.call_args[1]['data'])
        self.assertNotIn('media', payload)

    def test_aisensy_error_includes_trace_id(self):
        player = self._player(self._tournament())
        fake = _FakeResponse(
            status_code=406,
            payload={
                'message': 'Campaign is Not Live',
                'errorMessage': 'Campaign is Not Live',
                'aisTraceId': 'trace-123',
            },
        )
        with patch('odoo.addons.ac_whatsapp.models.whatsapp_api.requests.post', return_value=fake):
            with self.assertRaises(UserError) as err:
                self.Api.send_registration_confirmation(player.contact, player, db_name='testdb')
        self.assertIn('Campaign is Not Live', str(err.exception))
        self.assertIn('trace-123', str(err.exception))

    def test_param_mismatch_error_includes_sent_count(self):
        player = self._player(self._tournament())
        fake = _FakeResponse(
            status_code=400,
            payload={
                'message': 'Template params does not match the campaign',
                'errorMessage': 'Template params does not match the campaign',
                'aisTraceId': 'trace-params',
            },
        )
        with patch('odoo.addons.ac_whatsapp.models.whatsapp_api.requests.post', return_value=fake):
            with self.assertRaises(UserError) as err:
                self.Api.send_registration_confirmation(player.contact, player, db_name='testdb')
        self.assertIn('Sent 4 template value(s)', str(err.exception))
        self.assertIn('trace-params', str(err.exception))

    def test_cancel_otp_posts_authentication_campaign(self):
        player = self._player(self._tournament())
        self.ICP.set_param('ac_whatsapp.aisensy_otp_campaign', 'registration_cancel_code')
        self.ICP.set_param('ac_whatsapp.aisensy_otp_params', '')
        fake = _FakeResponse(payload={
            'success': 'true',
            'submitted_message_id': 'msg-otp-1',
        })
        with patch('odoo.addons.ac_whatsapp.models.whatsapp_api.requests.post', return_value=fake) as mocked:
            result = self.Api.send_cancel_otp(player.contact, player, '1234')
        self.assertTrue(result.get('ok'))
        payload = json.loads(mocked.call_args[1]['data'])
        self.assertEqual(payload['campaignName'], 'registration_cancel_code')
        self.assertEqual(payload['templateParams'], ['1234'])
        self.assertEqual(payload['buttons'][0]['parameters'][0]['text'], '1234')

    def test_send_text_requires_generic_campaign(self):
        with self.assertRaises(UserError) as err:
            self.Api.send_text('9876543210', 'hello')
        self.assertIn('approved API campaign templates', str(err.exception))

    def test_meta_provider_is_unchanged(self):
        self.ICP.set_param('ac_whatsapp.provider', 'meta')
        self.ICP.set_param('ac_whatsapp.access_token', '')
        self.ICP.set_param('ac_whatsapp.phone_number_id', '')
        self.assertEqual(self.Api.get_provider(), 'meta')
        self.assertFalse(self.Api.is_configured())
