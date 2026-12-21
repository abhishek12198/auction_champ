# -*- coding: utf-8 -*-
import asyncio
import logging
import os
from datetime import timedelta

from odoo import api, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

TOKEN_TTL = timedelta(minutes=15)


class LiveKitRoomMissing(UserError):
    """Raised when LiveKit has no room for a meeting that Odoo still marks live."""


def _import_livekit():
    try:
        from livekit import api as livekit_api
        return livekit_api
    except ImportError:
        return None


class LivekitClient(models.AbstractModel):
    _name = 'ac.livekit.client'
    _description = 'LiveKit server client'

    @api.model
    def _param(self, key, env_name):
        env_val = (os.environ.get(env_name) or '').strip()
        if env_val:
            return env_val
        return (self.env['ir.config_parameter'].sudo().get_param(key) or '').strip()

    @api.model
    def settings(self):
        public_url = self._param('ac_owner_connect.livekit_url', 'LIVEKIT_URL')
        api_url = self._param('ac_owner_connect.livekit_api_url', 'LIVEKIT_API_URL')
        api_key = self._param('ac_owner_connect.livekit_api_key', 'LIVEKIT_API_KEY')
        api_secret = self._param('ac_owner_connect.livekit_api_secret', 'LIVEKIT_API_SECRET')
        public_url = public_url.rstrip('/')
        api_url = (api_url or public_url).rstrip('/')
        return {
            'public_url': self._as_ws(public_url),
            'api_url': self._as_http(api_url),
            'api_key': api_key,
            'api_secret': api_secret,
        }

    @api.model
    def configured(self):
        cfg = self.settings()
        return bool(cfg['public_url'] and cfg['api_url'] and cfg['api_key'] and cfg['api_secret'])

    @api.model
    def sdk_available(self):
        return bool(_import_livekit())

    @api.model
    def _as_ws(self, url):
        if not url:
            return ''
        if url.startswith('https://'):
            return 'wss://' + url[len('https://'):]
        if url.startswith('http://'):
            return 'ws://' + url[len('http://'):]
        return url

    @api.model
    def _as_http(self, url):
        if not url:
            return ''
        if url.startswith('wss://'):
            return 'https://' + url[len('wss://'):]
        if url.startswith('ws://'):
            return 'http://' + url[len('ws://'):]
        return url

    @api.model
    def mint_token(self, identity, name, room, metadata, can_publish, room_admin=False):
        livekit_api = _import_livekit()
        if not livekit_api:
            raise UserError('The meeting service is not installed on this server.')
        cfg = self.settings()
        if not self.configured():
            raise UserError('The meeting service is not configured.')
        grants = livekit_api.VideoGrants(
            room_join=True,
            room=room,
            room_admin=bool(room_admin),
            can_publish=bool(can_publish),
            can_subscribe=True,
            can_publish_data=True,
            can_publish_sources=['microphone'] if can_publish else [],
            can_update_own_metadata=False,
        )
        token = (
            livekit_api.AccessToken(cfg['api_key'], cfg['api_secret'])
            .with_identity(identity)
            .with_name(name or identity)
            .with_metadata(metadata or '')
            .with_grants(grants)
            .with_ttl(TOKEN_TTL)
        )
        return token.to_jwt()

    @api.model
    def verify_webhook(self, body, auth_header):
        livekit_api = _import_livekit()
        if not livekit_api:
            raise UserError('The meeting service is not installed on this server.')
        cfg = self.settings()
        if not cfg['api_key'] or not cfg['api_secret']:
            raise UserError('The meeting service is not configured.')
        token = (auth_header or '').strip()
        if token.lower().startswith('bearer '):
            token = token[7:].strip()
        receiver = livekit_api.WebhookReceiver(
            livekit_api.TokenVerifier(cfg['api_key'], cfg['api_secret']),
        )
        return receiver.receive(body, token)

    def _run(self, coro):
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(coro)
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(coro)
        finally:
            loop.close()

    @api.model
    def _is_missing_room(self, err):
        status = getattr(err, 'status', 0) or 0
        code = str(getattr(err, 'code', '') or '').lower()
        message = str(getattr(err, 'message', None) or err or '').lower()
        if 'participant' in message:
            return False
        if 'room does not exist' in message or 'room not found' in message:
            return True
        return status == 404 and code in ('not_found', 'notfound') and 'room' in message

    @api.model
    def _with_api(self, callback):
        livekit_api = _import_livekit()
        if not livekit_api:
            raise UserError('The meeting service is not installed on this server.')
        cfg = self.settings()
        if not self.configured():
            raise UserError('The meeting service is not configured.')

        async def _inner():
            client = livekit_api.LiveKitAPI(
                cfg['api_url'], cfg['api_key'], cfg['api_secret'],
            )
            try:
                return await callback(livekit_api, client)
            finally:
                await client.aclose()

        try:
            return self._run(_inner())
        except UserError:
            raise
        except Exception as err:
            if self._is_missing_room(err):
                raise LiveKitRoomMissing('The meeting room is not open on the meeting service.')
            _logger.exception('LiveKit API request failed')
            raise UserError('The meeting service is unavailable. Try again shortly.')

    @api.model
    def create_room(self, room_uid, max_participants):
        def _cb(livekit_api, client):
            return client.room.create_room(livekit_api.CreateRoomRequest(
                name=room_uid,
                empty_timeout=60 * 30,
                departure_timeout=60,
                max_participants=int(max_participants or 0),
            ))
        return self._with_api(_cb)

    @api.model
    def ensure_room(self, room_uid, max_participants):
        try:
            return self.create_room(room_uid, max_participants)
        except LiveKitRoomMissing:
            raise
        except UserError:
            _logger.info('LiveKit room %s could not be reopened', room_uid)
            return False

    @api.model
    def delete_room(self, room_uid):
        def _cb(livekit_api, client):
            return client.room.delete_room(livekit_api.DeleteRoomRequest(room=room_uid))
        try:
            return self._with_api(_cb)
        except UserError:
            _logger.info('LiveKit room %s could not be deleted', room_uid)
            return False

    @api.model
    def list_participants_checked(self, room_uid, recreate=False, max_participants=0):
        def _cb(livekit_api, client):
            return client.room.list_participants(
                livekit_api.ListParticipantsRequest(room=room_uid),
            )
        try:
            result = self._with_api(_cb)
        except LiveKitRoomMissing:
            if not recreate:
                return True, []
            if self.ensure_room(room_uid, max_participants):
                _logger.info('Reopened missing LiveKit room %s', room_uid)
                return True, []
            return False, []
        except UserError:
            return False, []
        return True, list(getattr(result, 'participants', []) or [])

    @api.model
    def list_participants(self, room_uid):
        _ok, rows = self.list_participants_checked(room_uid)
        return rows

    @api.model
    def remove_participant(self, room_uid, identity):
        def _cb(livekit_api, client):
            return client.room.remove_participant(livekit_api.RoomParticipantIdentity(
                room=room_uid, identity=identity,
            ))
        return self._with_api(_cb)

    @api.model
    def update_participant(self, room_uid, identity, can_publish, metadata=None, name=None):
        livekit_api = _import_livekit()
        from livekit.protocol.models import TrackSource

        permission = livekit_api.ParticipantPermission(
            can_subscribe=True,
            can_publish=bool(can_publish),
            can_publish_data=True,
            can_publish_sources=[TrackSource.MICROPHONE] if can_publish else [],
        )

        def _cb(api_mod, client):
            payload = {
                'room': room_uid,
                'identity': identity,
                'permission': permission,
            }
            if metadata is not None:
                payload['metadata'] = metadata
            if name is not None:
                payload['name'] = name
            return client.room.update_participant(api_mod.UpdateParticipantRequest(**payload))
        return self._with_api(_cb)

    @api.model
    def mute_microphone(self, room_uid, identity, muted=True):
        participants = self.list_participants(room_uid)
        target = None
        for row in participants:
            if row.identity == identity:
                target = row
                break
        if not target:
            return False
        audio_tracks = [
            track for track in (target.tracks or [])
            if track.type == 0 or str(getattr(track, 'source', '')) in ('2', 'MICROPHONE')
        ]
        if not audio_tracks:
            audio_tracks = [
                track for track in (target.tracks or [])
                if getattr(track, 'source', None) == 2
            ]
        muted_any = False
        for track in audio_tracks or list(target.tracks or []):
            if getattr(track, 'type', 0) not in (0, None) and getattr(track, 'source', 2) != 2:
                continue

            def _cb(livekit_api, client, track_sid=track.sid):
                return client.room.mute_published_track(livekit_api.MuteRoomTrackRequest(
                    room=room_uid,
                    identity=identity,
                    track_sid=track_sid,
                    muted=bool(muted),
                ))
            try:
                self._with_api(_cb)
                muted_any = True
            except UserError:
                _logger.info('Could not mute track for %s in %s', identity, room_uid)
        return muted_any

    @api.model
    def send_data(self, room_uid, payload, identities=None, topic='ac_meeting'):
        import json
        raw = json.dumps(payload, separators=(',', ':')).encode('utf-8')

        def _cb(livekit_api, client):
            req = livekit_api.SendDataRequest(
                room=room_uid,
                data=raw,
                kind=livekit_api.DataPacket.Kind.RELIABLE,
                topic=topic,
            )
            if identities:
                req.destination_identities.extend(list(identities))
            return client.room.send_data(req)
        try:
            return self._with_api(_cb)
        except UserError:
            _logger.info('LiveKit data message skipped for room %s', room_uid)
            return False
