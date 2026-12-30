# -*- coding: utf-8 -*-
##############################################################################
#
#  AuctionChamp WhatsApp — public registration cancel page
#
##############################################################################
from odoo import http
from odoo.http import request

from odoo.addons.auction_module.controllers.main import Auction as AuctionController

from ..models.auction_team_player import CANCEL_KEY_RE


class AcWhatsappCancelController(http.Controller):

    def _auction(self):
        return AuctionController()

    def _page(self, html, status=200):
        response = request.make_response(
            html,
            [
                ('Content-Type', 'text/html; charset=utf-8'),
                ('Cache-Control', 'no-store'),
                ('Referrer-Policy', 'no-referrer'),
            ],
        )
        response.status_code = status
        return response

    def _page_values(self, **extra):
        values = {
            'mode': 'invalid',
            'player_name': '',
            'tournament_name': '',
            'serial_number': '',
            'amount_paid': False,
            'token': '',
            'error': '',
            'home_url': '/',
            'keep_url': '/',
            'masked_mobile': '',
            'cancel_disabled': False,
        }
        values.update(extra)
        return values

    def _keep_url(self, player):
        tournament = player.tournament_id
        if tournament and tournament.slug:
            return '/%s/%s/player/register' % (request.env.cr.dbname, tournament.slug)
        return '/'

    def _forbidden(self):
        html = request.render(
            'ac_whatsapp.player_cancel_page',
            self._page_values(mode='invalid'),
            lazy=False,
        )
        return self._page(html, status=403)

    def _gone(self):
        html = request.render(
            'ac_whatsapp.player_cancel_page',
            self._page_values(mode='gone'),
            lazy=False,
        )
        return self._page(html, status=404)

    def _render_cancel(self, player, token, mode, error=''):
        html = request.render('ac_whatsapp.player_cancel_page', self._page_values(
            mode=mode,
            player_name=player.name or 'Player',
            tournament_name=(
                player.tournament_id.name if player.tournament_id else 'the tournament'
            ),
            serial_number=player.sl_no or '',
            amount_paid=player._ac_wa_cancel_needs_refund_note(),
            token=token,
            error=error or '',
            keep_url=self._keep_url(player),
            masked_mobile=player._ac_wa_masked_cancel_mobile(),
            cancel_disabled=(
                mode == 'blocked'
                and player._ac_wa_cancel_block_reason() == 'cancel_blocked'
            ),
            db_name=request.env.cr.dbname,
            player_id=player.id,
        ), lazy=False)
        return self._page(html)

    @http.route(
        '/<string:db_name>/player/cancel/<int:player_id>',
        type='http',
        auth='none',
        website=False,
        sitemap=False,
        methods=['GET', 'POST'],
    )
    def player_cancel(self, db_name, player_id, **kw):
        """Show a confirm page on GET; move the draft player to Deleted on POST."""
        auction = self._auction()
        token = (kw.get('token') or '').strip()
        with auction._with_db(db_name) as ok:
            if not ok:
                return auction._not_found()

            player = request.env['auction.team.player'].sudo().browse(int(player_id))
            if not player.exists():
                return self._gone()
            if not player._ac_wa_cancel_token_matches(token):
                return self._forbidden()
            return self._handle_cancel(player, token, kw)

    @http.route(
        '/r/cancel/<string:key>',
        type='http',
        auth='none',
        website=False,
        sitemap=False,
        methods=['GET', 'POST'],
    )
    def player_cancel_key(self, key, **kw):
        """Short cancel link for the WhatsApp Cancel Registration button."""
        auction = self._auction()
        match = CANCEL_KEY_RE.match(key or '')
        if not match:
            return auction._not_found()
        db_name = match.group('db_name')
        token = match.group('token')
        with auction._with_db(db_name) as ok:
            if not ok:
                return auction._not_found()
            if 'ac.whatsapp.api' not in request.env:
                return auction._not_found()

            Player = request.env['auction.team.player'].sudo().with_context(active_test=False)
            player = Player.search([('cancel_access_token', '=', token)], limit=2)
            if not player:
                return self._gone()
            if len(player) > 1 or not player._ac_wa_cancel_token_matches(token):
                return self._forbidden()
            if request.httprequest.method == 'POST':
                posted = (kw.get('token') or '').strip()
                if not player._ac_wa_cancel_token_matches(posted):
                    return self._forbidden()
            return self._handle_cancel(player, token, kw)

    def _otp_error(self, reason):
        return {
            'mismatch': 'That code is not correct. Please try again.',
            'expired': 'That code has expired. Request a new code to continue.',
            'locked': 'Too many incorrect codes. Request a new code to continue.',
            'no_code': 'Request a new code to continue.',
            'cooldown': 'Please wait a minute before requesting another code.',
            'send_failed': 'The WhatsApp code could not be sent. Please try again.',
            'no_mobile': 'This registration has no WhatsApp number for the cancel code.',
        }.get(reason) or 'The registration could not be cancelled. Please try again.'

    def _handle_cancel(self, player, token, kw=None):
        kw = kw or {}
        if request.httprequest.method == 'GET':
            if player._ac_wa_cancel_block_reason():
                return self._render_cancel(player, token, 'blocked')
            if player._ac_wa_cancel_otp_pending():
                return self._render_cancel(player, token, 'verify')
            return self._render_cancel(player, token, 'confirm')

        step = (kw.get('step') or 'request_code').strip()
        if player._ac_wa_cancel_block_reason():
            return self._render_cancel(player, token, 'blocked')

        if step == 'verify':
            result = player.action_ac_wa_verify_cancel_otp(
                token, kw.get('otp'),
            )
            if result.get('ok'):
                html = request.render('ac_whatsapp.player_cancel_page', self._page_values(
                    mode='done',
                    player_name=result.get('name') or 'Player',
                    tournament_name=result.get('tournament') or 'the tournament',
                    serial_number=result.get('sl_no') or '',
                    amount_paid=bool(result.get('amount_paid')),
                ), lazy=False)
                return self._page(html)
            if result.get('reason') == 'invalid_token':
                return self._forbidden()
            player = request.env['auction.team.player'].sudo().browse(player.id)
            if not player.exists():
                return self._gone()
            if player._ac_wa_cancel_block_reason():
                return self._render_cancel(player, token, 'blocked')
            mode = 'verify' if player._ac_wa_cancel_otp_pending() else 'confirm'
            return self._render_cancel(
                player, token, mode, error=self._otp_error(result.get('reason')),
            )

        send = player.action_ac_wa_send_cancel_otp(
            token, force=(step == 'resend'),
        )
        if send.get('reason') == 'invalid_token':
            return self._forbidden()
        player = request.env['auction.team.player'].sudo().browse(player.id)
        if not player.exists():
            return self._gone()
        if not send.get('ok'):
            if player._ac_wa_cancel_block_reason():
                return self._render_cancel(player, token, 'blocked')
            mode = 'verify' if player._ac_wa_cancel_otp_pending() else 'confirm'
            return self._render_cancel(
                player, token, mode, error=self._otp_error(send.get('reason')),
            )
        return self._render_cancel(player, token, 'verify')
