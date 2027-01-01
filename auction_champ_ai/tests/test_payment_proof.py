# -*- coding: utf-8 -*-
import base64
import io
import json
from unittest.mock import patch

from PIL import Image

from odoo.tests.common import TransactionCase, tagged

from odoo.addons.auction_champ_ai.services.payment_proof_check import (
    assert_payment_proof_or_raise,
    cached_payment_proof_result,
    payment_proof_already_ok,
    remember_payment_proof_ok,
    remember_payment_proof_result,
    validate_payment_proof_bytes,
)
from odoo.addons.auction_champ_ai.usecases.payment_proof import PaymentProofUseCase


def _png():
    image = Image.new('RGB', (120, 220), (20, 80, 40))
    output = io.BytesIO()
    image.save(output, format='PNG')
    return output.getvalue()


@tagged('post_install', '-at_install', 'auction_champ_ai')
class TestPaymentProof(TransactionCase):

    def setUp(self):
        super().setUp()
        self.env['auction.ai.config'].create({
            'enabled': True,
            'base_url': 'https://api.example.test/v1',
            'api_key': 'sk-test-key',
            'model_name': 'gpt-test',
            'timeout': 20,
            'max_tokens': 100,
        })
        self.tournament = self.env['auction.tournament'].create({
            'name': 'Proof Cup',
            'description': 'Proof Cup',
        })

    def test_parse_valid_json(self):
        parsed = PaymentProofUseCase().parse(json.dumps({
            'valid': True,
            'reason': 'GPay success screen',
        }))
        self.assertTrue(parsed['valid'])
        self.assertIn('GPay', parsed['reason'])

    def test_parse_invalid_json(self):
        parsed = PaymentProofUseCase().parse(json.dumps({
            'valid': False,
            'reason': 'Player selfie',
        }))
        self.assertFalse(parsed['valid'])

    def test_pdf_is_rejected(self):
        outcome = validate_payment_proof_bytes(
            self.env,
            self.tournament,
            b'%PDF-1.4 fake',
            mimetype='application/pdf',
            filename='receipt.pdf',
        )
        self.assertFalse(outcome['ok'])
        self.assertIn('JPG or PNG', outcome['error'])

    def test_invalid_screenshot_blocks(self):
        class Body(object):
            def __init__(self):
                self._raw = json.dumps({
                    'choices': [{'message': {'content': json.dumps({
                        'valid': False,
                        'reason': 'Looks like a selfie',
                    })}}],
                }).encode('utf-8')
                self.status = 200

            def read(self):
                return self._raw

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        with patch('odoo.addons.auction_champ_ai.services.provider.urllib.request.urlopen',
                   return_value=Body()):
            outcome = validate_payment_proof_bytes(
                self.env, self.tournament, _png(), mimetype='image/png', filename='x.png',
            )
        self.assertFalse(outcome['ok'])
        self.assertIn('not valid', outcome['error'])

    def test_valid_screenshot_passes(self):
        class Body(object):
            def __init__(self):
                self._raw = json.dumps({
                    'choices': [{'message': {'content': json.dumps({
                        'valid': True,
                        'reason': 'UPI paid',
                    })}}],
                }).encode('utf-8')
                self.status = 200

            def read(self):
                return self._raw

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        with patch('odoo.addons.auction_champ_ai.services.provider.urllib.request.urlopen',
                   return_value=Body()):
            outcome = validate_payment_proof_bytes(
                self.env, self.tournament, _png(), mimetype='image/png', filename='pay.png',
            )
        self.assertTrue(outcome['ok'])
        self.assertFalse(outcome['skipped'])

    def test_registration_reuses_the_ajax_pass_for_the_same_screenshot(self):
        session = {}
        raw = _png()
        remember_payment_proof_ok(session, raw)
        self.assertTrue(payment_proof_already_ok(session, raw))
        self.assertFalse(payment_proof_already_ok(session, raw + b'x'))
        session['ac_payment_proof_ok']['ts'] = 0
        self.assertFalse(payment_proof_already_ok(session, raw))

    def test_assert_skips_a_second_provider_call_after_ajax_pass(self):
        session = {}
        raw = _png()
        remember_payment_proof_ok(session, raw)
        with patch('odoo.addons.auction_champ_ai.services.provider.urllib.request.urlopen') as urlopen:
            assert_payment_proof_or_raise(
                self.env,
                self.tournament,
                base64.b64encode(raw),
                session=session,
            )
        urlopen.assert_not_called()

    def test_cached_invalid_screenshot_is_reused(self):
        session = {}
        raw = _png()
        remember_payment_proof_result(session, raw, {
            'ok': False,
            'error': 'The screenshot is not valid.',
            'skipped': False,
        })
        cached = cached_payment_proof_result(session, raw)
        self.assertFalse(cached['ok'])
        with self.assertRaises(ValueError):
            assert_payment_proof_or_raise(
                self.env,
                self.tournament,
                base64.b64encode(raw),
                session=session,
            )
