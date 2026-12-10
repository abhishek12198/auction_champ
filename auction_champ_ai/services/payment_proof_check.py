# -*- coding: utf-8 -*-
"""Validate a registration payment screenshot with Auction AI."""
import base64
import logging

from odoo import _
from odoo.exceptions import UserError

from .payment_proof_image import prepare_payment_image

_logger = logging.getLogger(__name__)

INVALID_MESSAGE = _(
    'The screenshot is not valid. You need to upload a valid payment screenshot.'
)
PDF_MESSAGE = _(
    'Please upload a JPG or PNG screenshot of the payment proof (not a PDF).'
)
GENERIC_FAIL = _(
    'The screenshot is not valid. You need to upload a valid payment screenshot.'
)


def ai_enabled(env):
    service = env['auction.ai.service']
    return bool(service._settings().get('enabled'))


def validate_payment_proof_bytes(env, tournament, raw, mimetype=None, filename=None):
    """Return {'ok': True/False, 'error': str|False, 'skipped': bool}.

    When AI is off, skips with ok=True. Explicit invalid screenshots return ok=False.
    Provider failures fail open so registration is not blocked by outages.
    """
    if not raw:
        return {'ok': True, 'error': False, 'skipped': True}
    if not ai_enabled(env):
        return {'ok': True, 'error': False, 'skipped': True}

    mime = (mimetype or '').lower()
    name = (filename or '').lower()
    if 'pdf' in mime or name.endswith('.pdf'):
        return {'ok': False, 'error': str(PDF_MESSAGE), 'skipped': False}

    try:
        prepared = prepare_payment_image(raw)
    except Exception:
        _logger.info('payment proof image could not be prepared', exc_info=True)
        return {
            'ok': False,
            'error': str(_(
                'Please upload a clear JPG or PNG payment screenshot (max 5 MB).'
            )),
            'skipped': False,
        }

    image_b64 = base64.b64encode(prepared).decode('ascii')
    try:
        result = env['auction.ai.service'].sudo().run(
            'payment_proof',
            payload={'image_base64': image_b64},
            tournament=tournament,
            min_timeout=12,
            min_max_tokens=120,
        )
    except UserError as exc:
        _logger.warning('payment proof AI check unavailable: %s', exc)
        return {'ok': True, 'error': False, 'skipped': True}
    except Exception:
        _logger.exception('payment proof AI check failed')
        return {'ok': True, 'error': False, 'skipped': True}

    data = (result or {}).get('data') or {}
    if data.get('valid'):
        return {'ok': True, 'error': False, 'skipped': False}
    reason = (data.get('reason') or '').strip()
    message = str(INVALID_MESSAGE)
    if reason and reason.lower() not in message.lower():
        message = '%s %s' % (message, reason)
    return {'ok': False, 'error': message, 'skipped': False}


def assert_payment_proof_or_raise(env, tournament, payment_proof_b64):
    """Raise ValueError when the uploaded proof is explicitly invalid."""
    if not payment_proof_b64:
        return
    raw = payment_proof_b64
    if isinstance(raw, str):
        raw = raw.encode('ascii')
    try:
        decoded = base64.b64decode(raw)
    except Exception:
        raise ValueError(str(GENERIC_FAIL))
    outcome = validate_payment_proof_bytes(env, tournament, decoded)
    if not outcome.get('ok'):
        raise ValueError(outcome.get('error') or str(GENERIC_FAIL))
