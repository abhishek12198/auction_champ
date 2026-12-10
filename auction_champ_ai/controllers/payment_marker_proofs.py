# -*- coding: utf-8 -*-
import logging

from odoo import http
from odoo.http import request

from odoo.addons.auction_module.controllers.main import Auction

from ..services.payment_proof_attachment import read_payment_proof_bytes
from ..services.payment_proof_check import ai_enabled, validate_payment_proof_bytes

_logger = logging.getLogger(__name__)

_orig_payment_marker_payload = Auction._payment_marker_payload
_MAX_BATCH = 250


def _payment_marker_payload(self, tournament):
    payload = _orig_payment_marker_payload(self, tournament)
    enabled = False
    try:
        enabled = ai_enabled(request.env)
    except Exception:
        _logger.exception('payment marker AI flag failed')
    payload['ai_payment_proof_check'] = bool(enabled)
    if not enabled:
        return payload
    db_name = request.env.cr.dbname
    slug = tournament.slug or ''
    urls = dict(payload.get('urls') or {})
    urls['validate_proofs'] = '/{}/{}/auction/payment-marker/validate-proofs'.format(
        db_name, slug,
    )
    urls['mark_unpaid'] = '/{}/{}/auction/payment-marker/mark-unpaid'.format(
        db_name, slug,
    )
    payload['urls'] = urls
    return payload


Auction._payment_marker_payload = _payment_marker_payload


class AuctionPaymentMarkerProofAi(http.Controller):

    def _pm_tournament(self, db_name, tournament_slug):
        auction = Auction()
        has_access, _is_admin = auction._get_pm_access()
        if not has_access:
            return None, {'error': 'Access denied'}
        tournament = request.env['auction.tournament'].sudo().search(
            [('slug', '=', tournament_slug)], limit=1,
        )
        if not tournament:
            return None, {'error': 'Tournament not found'}
        if not auction._pm_user_can_access_tournament(tournament):
            return None, {'error': 'Access denied — wrong tournament'}
        return tournament, None

    @http.route(
        '/<string:db_name>/<string:tournament_slug>/auction/payment-marker/validate-proofs',
        type='json', auth='user', website=False, csrf=False,
    )
    def payment_marker_validate_proofs(self, db_name, tournament_slug, player_ids=None, **kw):
        """AI-check attached payment screenshots and return the invalid ones."""
        tournament, err = self._pm_tournament(db_name, tournament_slug)
        if err:
            return err
        if not ai_enabled(request.env):
            return {'error': 'Auction AI is turned off.'}

        env = request.env
        Player = env['auction.team.player'].sudo().with_context(
            auction_skip_tournament_security=True,
        )
        domain = [
            ('tournament_id', '=', tournament.id),
        ]
        wanted = []
        if player_ids:
            for raw in player_ids:
                try:
                    wanted.append(int(raw))
                except (TypeError, ValueError):
                    continue
            if wanted:
                domain.append(('id', 'in', wanted))

        players = Player.search(domain, order='sl_no asc, name asc', limit=_MAX_BATCH)
        if not players:
            return {
                'ok': True,
                'checked': 0,
                'valid': 0,
                'skipped': 0,
                'invalid': [],
            }

        env.cr.execute(
            """
            SELECT DISTINCT res_id
              FROM ir_attachment
             WHERE res_model = 'auction.team.player'
               AND res_field = 'payment_proof'
               AND res_id = ANY(%s)
            """,
            (players.ids,),
        )
        with_proof = {row[0] for row in env.cr.fetchall()}
        invalid = []
        checked = 0
        valid = 0
        skipped = 0

        for player in players:
            if player.id not in with_proof:
                continue
            raw, mime = read_payment_proof_bytes(env, player.id)
            if not raw:
                skipped += 1
                continue
            outcome = validate_payment_proof_bytes(
                env, tournament, raw, mimetype=mime or '', filename='',
            )
            if outcome.get('skipped'):
                skipped += 1
                continue
            checked += 1
            if outcome.get('ok'):
                valid += 1
                continue
            invalid.append({
                'id': player.id,
                'name': player.name or '',
                'reason': outcome.get('error') or 'Invalid payment screenshot.',
            })

        return {
            'ok': True,
            'checked': checked,
            'valid': valid,
            'skipped': skipped,
            'invalid': invalid,
        }

    @http.route(
        '/<string:db_name>/<string:tournament_slug>/auction/payment-marker/mark-unpaid',
        type='json', auth='user', website=False, csrf=False,
    )
    def payment_marker_mark_unpaid(self, db_name, tournament_slug, player_ids=None, **kw):
        """Mark selected players unpaid after fake-proof review."""
        tournament, err = self._pm_tournament(db_name, tournament_slug)
        if err:
            return err

        ids = []
        for raw in player_ids or []:
            try:
                ids.append(int(raw))
            except (TypeError, ValueError):
                continue
        ids = list(dict.fromkeys(ids))
        if not ids:
            return {'error': 'No players selected.'}
        if len(ids) > _MAX_BATCH:
            return {'error': 'Too many players selected.'}

        Player = request.env['auction.team.player'].sudo().with_context(
            auction_skip_tournament_security=True,
        )
        records = Player.search([
            ('id', 'in', ids),
            ('tournament_id', '=', tournament.id),
        ])
        if not records:
            return {'error': 'Players not found.'}
        records.write({'amount_paid': False})
        return {
            'ok': True,
            'success': True,
            'updated_ids': records.ids,
            'count': len(records),
        }
