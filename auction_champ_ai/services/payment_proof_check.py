# -*- coding: utf-8 -*-
"""Validate a registration payment screenshot with Auction AI."""
import base64
import hashlib
import logging
import time

from odoo import _
from odoo.exceptions import UserError

from .payment_proof_image import prepare_payment_image

_logger = logging.getLogger(__name__)
_PROOF_OK_SESSION_KEY = 'ac_payment_proof_ok'
_PROOF_OK_TTL = 15 * 60
_PROOF_AI_TIMEOUT = 8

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


def payment_proof_digest(raw):
    if isinstance(raw, str):
        raw = raw.encode('ascii', errors='ignore')
    return hashlib.sha256(raw or b'').hexdigest()


def remember_payment_proof_ok(session, raw):
    """Keep a short-lived pass so registration does not call the model twice."""
    remember_payment_proof_result(session, raw, {
        'ok': True, 'error': False, 'skipped': False,
    })


def remember_payment_proof_result(session, raw, outcome):
    if session is None or not raw or not outcome or outcome.get('skipped'):
        return
    session[_PROOF_OK_SESSION_KEY] = {
        'digest': payment_proof_digest(raw),
        'ts': time.time(),
        'ok': bool(outcome.get('ok')),
        'error': outcome.get('error') or False,
        'skipped': False,
    }


def cached_payment_proof_result(session, raw):
    if session is None or not raw:
        return None
    try:
        rec = session.get(_PROOF_OK_SESSION_KEY)
    except Exception:
        return None
    if not isinstance(rec, dict):
        return None
    if rec.get('digest') != payment_proof_digest(raw):
        return None
    try:
        age = time.time() - float(rec.get('ts') or 0)
    except (TypeError, ValueError):
        return None
    if not (0 <= age <= _PROOF_OK_TTL):
        return None
    if 'ok' not in rec:
        return {'ok': True, 'error': False, 'skipped': False}
    return {
        'ok': bool(rec.get('ok')),
        'error': rec.get('error') or False,
        'skipped': bool(rec.get('skipped')),
    }


def payment_proof_already_ok(session, raw):
    cached = cached_payment_proof_result(session, raw)
    return bool(cached and cached.get('ok') and not cached.get('skipped'))


def validate_payment_proof_bytes(env, tournament, raw, mimetype=None, filename=None,
                                timeout=None):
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
            timeout=timeout or _PROOF_AI_TIMEOUT,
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


def decode_payment_proof_b64(payment_proof_b64):
    raw = payment_proof_b64
    if isinstance(raw, str):
        raw = raw.encode('ascii')
    try:
        return base64.b64decode(raw)
    except Exception:
        raise ValueError(str(GENERIC_FAIL))


def assert_payment_proof_or_raise(env, tournament, payment_proof_b64, session=None):
    """Raise ValueError when the uploaded proof is explicitly invalid."""
    if not payment_proof_b64:
        return
    decoded = decode_payment_proof_b64(payment_proof_b64)
    cached = cached_payment_proof_result(session, decoded)
    if cached:
        if cached.get('ok'):
            return
        raise ValueError(cached.get('error') or str(GENERIC_FAIL))
    outcome = validate_payment_proof_bytes(
        env, tournament, decoded, timeout=_PROOF_AI_TIMEOUT,
    )
    if not outcome.get('ok'):
        raise ValueError(outcome.get('error') or str(GENERIC_FAIL))
    remember_payment_proof_result(session, decoded, outcome)
