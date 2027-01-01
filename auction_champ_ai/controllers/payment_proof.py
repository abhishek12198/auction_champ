# -*- coding: utf-8 -*-
import json
import logging

from odoo import http
from odoo.http import request

from odoo.addons.auction_module.controllers.main import Auction

from ..services.payment_proof_check import (
    ai_enabled,
    assert_payment_proof_or_raise,
    cached_payment_proof_result,
    remember_payment_proof_result,
    validate_payment_proof_bytes,
)

_logger = logging.getLogger(__name__)

_orig_registration_form_ctx = Auction._registration_form_ctx
_orig_registration_validate_payment_proof = Auction._registration_validate_payment_proof


def _registration_form_ctx(self, ctx, tournament):
    ctx = _orig_registration_form_ctx(self, ctx, tournament)
    enabled = False
    try:
        enabled = ai_enabled(request.env)
    except Exception:
        _logger.exception('payment proof AI flag failed')
    db_name = ctx.get('db_name') or ''
    slug = ctx.get('tournament_slug') or (tournament.slug if tournament else '')
    ctx['ai_payment_proof_check'] = bool(enabled)
    ctx['ai_payment_proof_url'] = (
        '/%s/%s/player/register/validate-payment-proof' % (db_name, slug)
        if enabled and db_name and slug else ''
    )
    return ctx


def _registration_validate_payment_proof(self, tournament, payment_proof_b64):
    _orig_registration_validate_payment_proof(self, tournament, payment_proof_b64)
    assert_payment_proof_or_raise(
        request.env, tournament, payment_proof_b64, session=request.session,
    )


# Odoo keeps route handlers on the original Auction class, so patch helpers there
# (same pattern as ac_payment_gateway / ac_whatsapp).
Auction._registration_form_ctx = _registration_form_ctx
Auction._registration_validate_payment_proof = _registration_validate_payment_proof


class AuctionPaymentProofAi(http.Controller):

    @http.route(
        '/<string:db_name>/<string:tournament_slug>/player/register/validate-payment-proof',
        type='http', auth='none', website=False, csrf=False, methods=['POST'],
    )
    def player_register_validate_payment_proof(self, db_name, tournament_slug, **kw):
        """AJAX check before Validate and Submit on the public registration form."""
        def _json(payload, status=200):
            response = request.make_response(
                json.dumps(payload),
                headers=[('Content-Type', 'application/json; charset=utf-8')],
            )
            response.status_code = status
            return response

        with Auction()._with_db(db_name) as ok:
            if not ok:
                return _json({'ok': False, 'error': 'Tournament not found.'}, status=404)
            tournament = request.env['auction.tournament'].sudo().search(
                [('slug', '=', tournament_slug)], limit=1,
            )
            if not tournament:
                return _json({'ok': False, 'error': 'Tournament not found.'}, status=404)

            upload = request.httprequest.files.get('payment_proof')
            if not upload or not upload.filename:
                return _json({'ok': True, 'skipped': True, 'error': False})

            raw = upload.read()
            if len(raw) > 5 * 1024 * 1024:
                return _json({
                    'ok': False,
                    'error': 'Payment screenshot must be 5 MB or smaller.',
                    'skipped': False,
                })

            cached = cached_payment_proof_result(request.session, raw)
            if cached:
                return _json({
                    'ok': bool(cached.get('ok')),
                    'error': cached.get('error') or False,
                    'skipped': bool(cached.get('skipped')),
                })
            outcome = validate_payment_proof_bytes(
                request.env,
                tournament,
                raw,
                mimetype=getattr(upload, 'content_type', '') or '',
                filename=upload.filename or '',
            )
            remember_payment_proof_result(request.session, raw, outcome)
            return _json({
                'ok': bool(outcome.get('ok')),
                'error': outcome.get('error') or False,
                'skipped': bool(outcome.get('skipped')),
            })
