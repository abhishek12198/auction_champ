# -*- coding: utf-8 -*-
from odoo import http
from odoo.exceptions import AccessError, UserError
from odoo.http import request
from werkzeug.exceptions import NotFound


class AuctionConnectController(http.Controller):

    def _tournament(self, tournament_id):
        try:
            tid = int(tournament_id)
        except (TypeError, ValueError):
            raise NotFound()
        tournament = request.env['auction.tournament'].sudo().browse(tid).exists()
        if not tournament:
            raise NotFound()
        return tournament

    def _call(self, tournament_id, method, **kwargs):
        tournament = self._tournament(tournament_id)
        session = request.env['ac.connect.session']
        try:
            return getattr(session, method)(tournament, **kwargs)
        except AccessError:
            raise NotFound()
        except UserError as err:
            return {'ok': False, 'error': str(err)}

    @http.route('/auction/connect/state', type='json', auth='user', csrf=False)
    def connect_state(self, tournament_id=None, **kwargs):
        return self._call(tournament_id, 'connect_state')

    @http.route('/auction/connect/open', type='json', auth='user', csrf=False)
    def connect_open(self, tournament_id=None, **kwargs):
        tournament = self._tournament(tournament_id)
        session = request.env['ac.connect.session']
        try:
            session.open_floor(tournament)
        except AccessError:
            raise NotFound()
        except UserError as err:
            state = session.connect_state(tournament)
            state['error'] = str(err)
            return state
        return session.connect_state(tournament)

    @http.route('/auction/connect/close', type='json', auth='user', csrf=False)
    def connect_close(self, tournament_id=None, **kwargs):
        tournament = self._tournament(tournament_id)
        session = request.env['ac.connect.session']
        try:
            session.close_floor(tournament)
        except AccessError:
            raise NotFound()
        return session.connect_state(tournament)

    @http.route('/auction/connect/message', type='json', auth='user', csrf=False)
    def connect_message(self, tournament_id=None, body=None, **kwargs):
        return self._call(tournament_id, 'post_message', body=body or '')

    @http.route('/auction/connect/messages', type='json', auth='user', csrf=False)
    def connect_messages(self, tournament_id=None, after_id=0, **kwargs):
        return self._call(tournament_id, 'fetch_messages', after_id=after_id or 0)

    @http.route('/auction/connect/heartbeat', type='json', auth='user', csrf=False)
    def connect_heartbeat(self, tournament_id=None, **kwargs):
        return self._call(tournament_id, 'heartbeat')

    @http.route('/auction/connect/token', type='json', auth='user', csrf=False)
    def connect_token(self, tournament_id=None, **kwargs):
        return self._call(tournament_id, 'floor_token')
