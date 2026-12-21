# -*- coding: utf-8 -*-
import logging

from odoo import http
from odoo.exceptions import AccessError, UserError
from odoo.http import request
from werkzeug.exceptions import NotFound

_logger = logging.getLogger(__name__)


class AuctionMeetingController(http.Controller):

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
        meetings = request.env['ac.meeting.room']
        try:
            return getattr(meetings, method)(tournament, **kwargs)
        except AccessError:
            raise NotFound()
        except UserError as err:
            return {'ok': False, 'error': str(err)}

    @http.route('/auction/connect/meetings', type='json', auth='user', csrf=False)
    def meetings(self, tournament_id=None, **kwargs):
        return self._call(tournament_id, 'meeting_state')

    @http.route('/auction/connect/meeting/create', type='json', auth='user', csrf=False)
    def meeting_create(self, tournament_id=None, **kwargs):
        values = {
            'name': kwargs.get('name'),
            'description': kwargs.get('description'),
            'meeting_type': kwargs.get('meeting_type'),
            'meeting_mode': kwargs.get('meeting_mode'),
            'access_mode': kwargs.get('access_mode'),
            'availability': kwargs.get('availability'),
            'maximum_participants': kwargs.get('maximum_participants'),
        }
        return self._call(tournament_id, 'create_meeting', values=values)

    @http.route('/auction/connect/meeting/start', type='json', auth='user', csrf=False)
    def meeting_start(self, tournament_id=None, meeting_id=None, **kwargs):
        return self._call(tournament_id, 'start_meeting', meeting_id=meeting_id)

    @http.route('/auction/connect/meeting/end', type='json', auth='user', csrf=False)
    def meeting_end(self, tournament_id=None, meeting_id=None, **kwargs):
        return self._call(tournament_id, 'end_meeting', meeting_id=meeting_id)

    @http.route('/auction/connect/meeting/delete', type='json', auth='user', csrf=False)
    def meeting_delete(self, tournament_id=None, meeting_id=None, **kwargs):
        return self._call(tournament_id, 'delete_meeting', meeting_id=meeting_id)

    @http.route('/auction/connect/meeting/mode', type='json', auth='user', csrf=False)
    def meeting_mode(self, tournament_id=None, meeting_id=None, meeting_mode=None, **kwargs):
        return self._call(
            tournament_id, 'set_mode', meeting_id=meeting_id, meeting_mode=meeting_mode,
        )

    @http.route('/auction/connect/meeting/participants', type='json', auth='user', csrf=False)
    def meeting_participants(self, tournament_id=None, meeting_id=None, **kwargs):
        return self._call(tournament_id, 'participants_payload', meeting_id=meeting_id)

    @http.route('/auction/connect/meeting/leave', type='json', auth='user', csrf=False)
    def meeting_leave(self, tournament_id=None, meeting_id=None, **kwargs):
        return self._call(tournament_id, 'leave_meeting', meeting_id=meeting_id)

    @http.route('/auction/connect/meeting/hand', type='json', auth='user', csrf=False)
    def meeting_hand(self, tournament_id=None, meeting_id=None, raised=False, **kwargs):
        return self._call(
            tournament_id, 'set_hand', meeting_id=meeting_id, raised=raised,
        )

    @http.route('/auction/connect/meeting/mute', type='json', auth='user', csrf=False)
    def meeting_mute(self, tournament_id=None, meeting_id=None, identity=None, muted=True, **kwargs):
        return self._call(
            tournament_id, 'mute_participant',
            meeting_id=meeting_id, identity=identity, muted=muted,
        )

    @http.route('/auction/connect/meeting/mute_all', type='json', auth='user', csrf=False)
    def meeting_mute_all(self, tournament_id=None, meeting_id=None, **kwargs):
        return self._call(tournament_id, 'mute_all', meeting_id=meeting_id)

    @http.route('/auction/connect/meeting/remove', type='json', auth='user', csrf=False)
    def meeting_remove(self, tournament_id=None, meeting_id=None, identity=None, **kwargs):
        return self._call(
            tournament_id, 'remove_participant_action',
            meeting_id=meeting_id, identity=identity,
        )

    @http.route('/auction/connect/meeting/speak', type='json', auth='user', csrf=False)
    def meeting_speak(self, tournament_id=None, meeting_id=None, identity=None, allowed=True, **kwargs):
        return self._call(
            tournament_id, 'set_speaking',
            meeting_id=meeting_id, identity=identity, allowed=allowed,
        )

    @http.route('/auction/connect/meeting/reject_hand', type='json', auth='user', csrf=False)
    def meeting_reject_hand(self, tournament_id=None, meeting_id=None, identity=None, **kwargs):
        return self._call(
            tournament_id, 'reject_hand', meeting_id=meeting_id, identity=identity,
        )

    @http.route('/ac_owner_connect/livekit/token', type='json', auth='user', csrf=False)
    def livekit_token(self, tournament_id=None, meeting_id=None, **kwargs):
        return self._call(tournament_id, 'livekit_token', meeting_id=meeting_id)

    @http.route('/ac_owner_connect/livekit/webhook', type='http', auth='none', csrf=False, methods=['POST'])
    def livekit_webhook(self, **kwargs):
        body = request.httprequest.get_data(as_text=True) or ''
        auth_header = request.httprequest.headers.get('Authorization') or ''
        try:
            event = request.env['ac.livekit.client'].sudo().verify_webhook(body, auth_header)
            request.env['ac.meeting.room'].sudo().apply_webhook(event)
        except Exception:
            _logger.info('Rejected LiveKit webhook')
            return request.make_response('invalid', status=401)
        return request.make_response('ok', status=200)
