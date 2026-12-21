# -*- coding: utf-8 -*-
import json
import logging
import re
import uuid

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

_logger = logging.getLogger(__name__)

MEETING_TYPES = [
    ('general', 'General Auction Discussion'),
    ('owners', 'Team Owners Meeting'),
    ('custom', 'Custom Meeting'),
]
MEETING_MODES = [
    ('open', 'Open Discussion'),
    ('controlled', 'Controlled Discussion'),
]
ACCESS_MODES = [
    ('tournament_owners', 'Tournament owners'),
    ('organizer_only', 'Organizer only'),
]


class MeetingRoom(models.Model):
    _name = 'ac.meeting.room'
    _description = 'Auction meeting room'
    _order = 'id desc'

    name = fields.Char(required=True)
    room_uid = fields.Char(required=True, copy=False, index=True)
    tournament_id = fields.Many2one(
        'auction.tournament', required=True, ondelete='cascade', index=True,
    )
    description = fields.Text()
    meeting_type = fields.Selection(MEETING_TYPES, required=True, default='owners')
    meeting_mode = fields.Selection(MEETING_MODES, required=True, default='open')
    access_mode = fields.Selection(ACCESS_MODES, required=True, default='tournament_owners')
    availability = fields.Selection(
        [('anytime', 'Anytime'), ('during_auction', 'During auction')],
        required=True, default='during_auction',
    )
    state = fields.Selection(
        [('draft', 'Scheduled'), ('live', 'Live'), ('ended', 'Ended')],
        default='draft', required=True, index=True,
    )
    maximum_participants = fields.Integer(default=25, required=True)
    created_by = fields.Many2one('res.users', ondelete='set null')
    start_datetime = fields.Datetime()
    end_datetime = fields.Datetime()
    active = fields.Boolean(default=True)
    participant_ids = fields.One2many('ac.meeting.participant', 'meeting_id')
    activity_ids = fields.One2many('ac.meeting.activity', 'meeting_id')

    _sql_constraints = [
        ('room_uid_uniq', 'unique(room_uid)', 'Each meeting room needs a unique LiveKit identifier.'),
    ]

    @api.model
    def _role(self, tournament):
        return self.env['ac.connect.session']._role(tournament)

    @api.model
    def _require_role(self, tournament):
        role = self._role(tournament)
        if not role:
            raise AccessError(_('You cannot join this meeting.'))
        return role

    @api.model
    def _require_organizer(self, tournament):
        role = self._require_role(tournament)
        if role != 'auctioneer':
            raise AccessError(_('Only the auction organizer can manage meeting rooms.'))
        return role

    def _display_name_for(self, user):
        self.ensure_one()
        session = self.env['ac.connect.session']
        fake = session.new({'tournament_id': self.tournament_id.id})
        return fake._display_name_for(user)

    def _team_for(self, user):
        self.ensure_one()
        user = user.sudo()
        team = user.auction_team_id
        if (
            team
            and team.owner_user_id.id == user.id
            and team.tournament_id.id == self.tournament_id.id
        ):
            return team
        return self.env['auction.team']

    def _photo_url(self, user):
        team = self._team_for(user)
        if team:
            return '/auction/public/image/auction.team/%d/logo' % team.id
        return '/web/image/res.users/%d/avatar_128' % user.id

    def _identity_for(self, user):
        return 'user-%s' % user.id

    def _participant_role(self, role):
        if role == 'auctioneer':
            return 'organizer'
        if role == 'owner':
            return 'owner'
        return 'observer'

    def _can_publish(self, participant):
        if participant.participant_role == 'organizer':
            return True
        if participant.participant_role == 'observer':
            return False
        if self.meeting_mode == 'open':
            return True
        return bool(participant.speaking_permission)

    def _metadata_for(self, participant):
        user = participant.user_id
        team = participant.team_id
        payload = {
            'user_id': user.id,
            'role': participant.participant_role,
            'name': self._display_name_for(user),
            'team': team.name if team else '',
            'photo': self._photo_url(user),
            'hand_raised': bool(participant.hand_raised),
            'speaking_permission': bool(participant.speaking_permission),
        }
        return json.dumps(payload, separators=(',', ':'))

    def _log(self, activity_type, description, participant=None):
        self.ensure_one()
        self.env['ac.meeting.activity'].sudo().create({
            'meeting_id': self.id,
            'participant_id': participant.id if participant else False,
            'activity_type': activity_type,
            'description': description,
            'activity_datetime': fields.Datetime.now(),
        })

    def _connected_count(self):
        self.ensure_one()
        available, mapping = self._live_snapshot()
        if available:
            return len(mapping)
        return self.env['ac.meeting.participant'].sudo().search_count([
            ('meeting_id', '=', self.id),
            ('connection_status', '=', 'connected'),
        ])

    def _meeting_payload(self, role, live_count=None):
        self.ensure_one()
        organizer = self.created_by
        count = live_count if live_count is not None else self._connected_count()
        return {
            'id': self.id,
            'name': self.name,
            'tournament_id': self.tournament_id.id,
            'tournament_name': self.tournament_id.name or '',
            'description': self.description or '',
            'meeting_type': self.meeting_type,
            'meeting_mode': self.meeting_mode,
            'access_mode': self.access_mode,
            'availability': self.availability,
            'state': self.state,
            'status': {'draft': 'Scheduled', 'live': 'Live', 'ended': 'Ended'}.get(self.state, self.state),
            'maximum_participants': self.maximum_participants,
            'created_by': organizer.name if organizer else '',
            'organizer_name': organizer.name if organizer else '',
            'created_on': fields.Datetime.to_string(self.create_date) if self.create_date else '',
            'start_datetime': fields.Datetime.to_string(self.start_datetime) if self.start_datetime else '',
            'connected_participants': count,
            'can_join': self.state == 'live' and role in ('auctioneer', 'owner'),
            'role': role,
        }

    def _participant_payload(self, participant, live=None):
        user = participant.user_id
        live = live or {}
        return {
            'id': participant.id,
            'user_id': user.id,
            'identity': participant.participant_identity,
            'name': self._display_name_for(user),
            'team': participant.team_id.name if participant.team_id else '',
            'photo': self._photo_url(user),
            'role': participant.participant_role,
            'connection_status': live.get('connection_status') or participant.connection_status,
            'is_muted': live.get('is_muted', participant.is_muted),
            'speaking_permission': bool(participant.speaking_permission),
            'hand_raised': bool(participant.hand_raised),
            'speaking': bool(live.get('speaking')),
        }

    def _ensure_joinable(self, role):
        self.ensure_one()
        if self.state == 'ended' or not self.active:
            raise UserError(_('This meeting has already ended.'))
        if self.state != 'live':
            raise UserError(_('This meeting room is not available yet.'))
        if self.availability == 'during_auction' and self.tournament_id.auction_declared_complete:
            raise UserError(_('This meeting is only available during the auction.'))
        if self.access_mode == 'organizer_only' and role != 'auctioneer':
            raise AccessError(_('You cannot join this meeting.'))
        if role == 'owner' and self.access_mode != 'tournament_owners':
            raise AccessError(_('You cannot join this meeting.'))

    def _get_or_create_participant(self, user, role):
        self.ensure_one()
        Participant = self.env['ac.meeting.participant'].sudo()
        row = Participant.search([
            ('meeting_id', '=', self.id),
            ('user_id', '=', user.id),
        ], limit=1)
        team = self._team_for(user)
        vals = {
            'team_id': team.id if team else False,
            'participant_identity': self._identity_for(user),
            'participant_role': self._participant_role(role),
        }
        if row:
            if row.connection_status == 'removed' and role != 'auctioneer':
                raise UserError(_('You were removed from this meeting.'))
            row.write(vals)
            return row
        vals.update({
            'meeting_id': self.id,
            'user_id': user.id,
            'speaking_permission': role == 'auctioneer' or self.meeting_mode == 'open',
            'is_muted': True,
        })
        return Participant.create(vals)

    def _live_snapshot(self):
        """Return (available, identities). available is False when LiveKit cannot be read."""
        self.ensure_one()
        cache = getattr(self.env.cr, '_ac_live_snapshots', None)
        if cache is None:
            cache = {}
            self.env.cr._ac_live_snapshots = cache
        if self.id in cache:
            return cache[self.id]
        result = (False, {})
        if self.state == 'live' and self.env['ac.livekit.client'].configured():
            ok, rows = self.env['ac.livekit.client'].list_participants_checked(
                self.room_uid,
                recreate=True,
                max_participants=self.maximum_participants,
            )
            if ok:
                mapping = {}
                for info in rows:
                    muted = True
                    speaking = False
                    for track in info.tracks or []:
                        if getattr(track, 'type', 0) == 0 or getattr(track, 'source', 0) == 2:
                            muted = bool(track.muted)
                    mapping[info.identity] = {
                        'connection_status': 'connected',
                        'is_muted': muted,
                        'speaking': speaking,
                        'name': info.name,
                    }
                result = (True, mapping)
        cache[self.id] = result
        return result

    def _live_map(self):
        available, mapping = self._live_snapshot()
        return mapping if available else {}

    def _sync_live_permissions(self):
        self.ensure_one()
        if self.state != 'live' or not self.env['ac.livekit.client'].configured():
            return
        LiveKit = self.env['ac.livekit.client']
        live_ids = {row.identity for row in LiveKit.list_participants(self.room_uid)}
        for participant in self.participant_ids:
            if participant.participant_identity not in live_ids:
                continue
            can_publish = self._can_publish(participant)
            try:
                LiveKit.update_participant(
                    self.room_uid,
                    participant.participant_identity,
                    can_publish,
                    metadata=self._metadata_for(participant),
                    name=self._display_name_for(participant.user_id),
                )
            except UserError:
                _logger.info(
                    'Could not update LiveKit permissions for %s',
                    participant.participant_identity,
                )
            if not can_publish:
                LiveKit.mute_microphone(self.room_uid, participant.participant_identity, True)

    def _notify(self, payload, identities=None):
        self.ensure_one()
        if self.state != 'live':
            return
        self.env['ac.livekit.client'].send_data(self.room_uid, payload, identities=identities)

    @api.model
    def _room_uid(self, tournament):
        db = re.sub(r'[^A-Za-z0-9]+', '', self.env.cr.dbname or '') or 'db'
        return 'acmtg-%s-%s-%s' % (db[:20], tournament.id, uuid.uuid4().hex)

    @api.model
    def _attendance_meeting(self, tournament, meetings=None):
        if meetings is None:
            meetings = self.sudo().search([
                ('tournament_id', '=', tournament.id),
                ('active', '=', True),
                ('state', '=', 'live'),
            ], limit=1)
        else:
            meetings = meetings.filtered(lambda row: row.state == 'live')[:1]
        return meetings

    @api.model
    def _owner_attendance(self, tournament, meeting=None):
        """Every tournament team, Online only when that owner is in the live meeting."""
        teams = self.env['auction.team'].sudo().search([
            ('tournament_id', '=', tournament.id),
        ], order='name, id')
        live = {}
        live_known = False
        connected_ids = set()
        if meeting and meeting.state == 'live':
            live_known, live = meeting._live_snapshot()
            if not live_known:
                connected_ids = set(meeting.participant_ids.filtered(
                    lambda row: row.connection_status == 'connected' and row.user_id
                ).mapped('user_id').ids)
        rows = []
        for team in teams:
            user = team.owner_user_id.sudo() if team.owner_user_id else self.env['res.users']
            identity = self._identity_for(user) if user else ''
            online = False
            if user and meeting and meeting.state == 'live':
                online = (identity in live) if live_known else (user.id in connected_ids)
            owner_name = ''
            if user:
                owner_name = user.name or user.login or ''
            elif team.manager:
                owner_name = team.manager
            rows.append({
                'team_id': team.id,
                'team': team.name or '',
                'user_id': user.id if user else False,
                'identity': identity,
                'name': owner_name or team.name or 'Owner',
                'photo': '/auction/public/image/auction.team/%d/logo' % team.id,
                'has_login': bool(user),
                'online': online,
                'status': 'Online' if online else 'Offline',
            })
        rows.sort(key=lambda row: (not row['online'], (row['team'] or '').lower(), row['team_id']))
        return rows

    @api.model
    def meeting_state(self, tournament):
        role = self._require_role(tournament)
        LiveKit = self.env['ac.livekit.client']
        meetings = self.sudo().search([
            ('tournament_id', '=', tournament.id),
            ('active', '=', True),
        ])
        if role == 'owner':
            meetings = meetings.filtered(lambda row: row.access_mode == 'tournament_owners')
        payload = []
        for meeting in meetings:
            payload.append(meeting._meeting_payload(role))
        result = {
            'ok': True,
            'role': role,
            'tournament_id': tournament.id,
            'tournament_name': tournament.name or '',
            'configured': LiveKit.configured() and LiveKit.sdk_available(),
            'meetings': payload,
            'display_name': self.env['ac.connect.session'].new({
                'tournament_id': tournament.id,
            })._display_name_for(self.env.user),
        }
        if role == 'auctioneer':
            live_meeting = self._attendance_meeting(tournament, meetings)
            result['owners_meeting_id'] = live_meeting.id if live_meeting else False
            result['owners'] = self._owner_attendance(tournament, live_meeting or None)
        return result

    @api.model
    def create_meeting(self, tournament, values):
        self._require_organizer(tournament)
        name = (values.get('name') or '').strip()
        if not name:
            raise UserError(_('Enter a meeting name.'))
        meeting_type = values.get('meeting_type') or 'owners'
        if meeting_type not in dict(MEETING_TYPES):
            raise UserError(_('Choose a valid meeting type.'))
        meeting_mode = values.get('meeting_mode') or 'open'
        if meeting_mode not in dict(MEETING_MODES):
            raise UserError(_('Choose a valid meeting mode.'))
        access_mode = values.get('access_mode') or 'tournament_owners'
        if access_mode not in dict(ACCESS_MODES):
            raise UserError(_('Choose a valid access mode.'))
        availability = values.get('availability') or 'during_auction'
        if availability not in ('anytime', 'during_auction'):
            raise UserError(_('Choose a valid meeting availability.'))
        try:
            maximum = int(values.get('maximum_participants') or 25)
        except (TypeError, ValueError):
            maximum = 25
        maximum = max(2, min(maximum, 100))
        meeting = self.sudo().create({
            'name': name[:128],
            'room_uid': self._room_uid(tournament),
            'tournament_id': tournament.id,
            'description': (values.get('description') or '')[:2000],
            'meeting_type': meeting_type,
            'meeting_mode': meeting_mode,
            'access_mode': access_mode,
            'availability': availability,
            'maximum_participants': maximum,
            'created_by': self.env.user.id,
            'state': 'draft',
        })
        meeting._log('created', _('Meeting created.'))
        return meeting.meeting_state(tournament)

    def _browse_meeting(self, meeting_id, tournament):
        try:
            mid = int(meeting_id)
        except (TypeError, ValueError):
            raise UserError(_('Meeting room unavailable.'))
        meeting = self.sudo().browse(mid).exists()
        if not meeting or meeting.tournament_id.id != tournament.id or not meeting.active:
            raise UserError(_('Meeting room unavailable.'))
        return meeting

    @api.model
    def start_meeting(self, tournament, meeting_id):
        self._require_organizer(tournament)
        meeting = self._browse_meeting(meeting_id, tournament)
        if meeting.state == 'ended':
            raise UserError(_('This meeting has already ended.'))
        LiveKit = self.env['ac.livekit.client']
        if not LiveKit.configured() or not LiveKit.sdk_available():
            raise UserError(_('The meeting service is not configured.'))
        LiveKit.create_room(meeting.room_uid, meeting.maximum_participants)
        meeting.write({
            'state': 'live',
            'start_datetime': meeting.start_datetime or fields.Datetime.now(),
            'end_datetime': False,
        })
        meeting._log('started', _('Meeting started.'))
        return meeting.meeting_state(tournament)

    @api.model
    def end_meeting(self, tournament, meeting_id):
        self._require_organizer(tournament)
        meeting = self._browse_meeting(meeting_id, tournament)
        meeting.action_end()
        return meeting.meeting_state(tournament)

    def action_end(self):
        now = fields.Datetime.now()
        LiveKit = self.env['ac.livekit.client']
        for meeting in self:
            if meeting.state == 'ended':
                continue
            if meeting.state == 'live':
                meeting._notify({'type': 'meeting_ended', 'meeting_id': meeting.id})
                LiveKit.delete_room(meeting.room_uid)
            meeting.sudo().write({
                'state': 'ended',
                'end_datetime': now,
            })
            meeting.participant_ids.sudo().write({
                'connection_status': 'disconnected',
                'leave_datetime': now,
                'hand_raised': False,
            })
            meeting._log('ended', _('Meeting ended.'))
        return True

    @api.model
    def delete_meeting(self, tournament, meeting_id):
        self._require_organizer(tournament)
        meeting = self._browse_meeting(meeting_id, tournament)
        if meeting.state == 'live':
            raise UserError(_('End the meeting before deleting it.'))
        meeting._log('deleted', _('Meeting deleted.'))
        meeting.sudo().write({'active': False})
        return meeting.meeting_state(tournament)

    @api.model
    def set_mode(self, tournament, meeting_id, meeting_mode):
        self._require_organizer(tournament)
        meeting = self._browse_meeting(meeting_id, tournament)
        if meeting.state != 'live':
            raise UserError(_('Start the meeting before changing the discussion mode.'))
        if meeting_mode not in dict(MEETING_MODES):
            raise UserError(_('Choose a valid meeting mode.'))
        meeting.sudo().write({'meeting_mode': meeting_mode})
        if meeting_mode == 'open':
            meeting.participant_ids.filtered(
                lambda row: row.participant_role == 'owner'
            ).sudo().write({'speaking_permission': True, 'hand_raised': False})
        else:
            meeting.participant_ids.filtered(
                lambda row: row.participant_role == 'owner'
            ).sudo().write({'speaking_permission': False})
        meeting._sync_live_permissions()
        meeting._notify({
            'type': 'mode_changed',
            'meeting_id': meeting.id,
            'meeting_mode': meeting_mode,
        })
        meeting._log('mode', _('Meeting mode changed to %s.') % meeting_mode)
        return meeting.participants_payload(tournament, meeting_id)

    @api.model
    def livekit_token(self, tournament, meeting_id):
        role = self._require_role(tournament)
        meeting = self._browse_meeting(meeting_id, tournament)
        meeting._ensure_joinable(role)
        LiveKit = self.env['ac.livekit.client']
        if not LiveKit.configured() or not LiveKit.sdk_available():
            return {'ok': False, 'error': 'Meeting service is unavailable.'}
        if not LiveKit.ensure_room(meeting.room_uid, meeting.maximum_participants):
            raise UserError(_('The meeting service is unavailable. Try again shortly.'))
        live_rows = LiveKit.list_participants(meeting.room_uid)
        identity = meeting._identity_for(self.env.user)
        already = any(row.identity == identity for row in live_rows)
        if not already and meeting.maximum_participants and len(live_rows) >= meeting.maximum_participants:
            raise UserError(_('This meeting is full.'))
        participant = meeting._get_or_create_participant(self.env.user, role)
        can_publish = meeting._can_publish(participant)
        token = LiveKit.mint_token(
            identity=identity,
            name=meeting._display_name_for(self.env.user),
            room=meeting.room_uid,
            metadata=meeting._metadata_for(participant),
            can_publish=can_publish,
            room_admin=False,
        )
        participant.sudo().write({
            'join_datetime': fields.Datetime.now(),
            'leave_datetime': False,
            'connection_status': 'connected',
            'speaking_permission': can_publish if participant.participant_role != 'organizer' else True,
        })
        meeting._log('joined', _('%s joined.') % meeting._display_name_for(self.env.user), participant)
        return {
            'ok': True,
            'token': token,
            'url': LiveKit.settings()['public_url'],
            'identity': identity,
            'role': role,
            'can_publish': can_publish,
            'meeting': meeting._meeting_payload(role, live_count=len(live_rows) + (0 if already else 1)),
            'participant': meeting._participant_payload(participant),
            'display_name': meeting._display_name_for(self.env.user),
            'photo': meeting._photo_url(self.env.user),
        }

    @api.model
    def leave_meeting(self, tournament, meeting_id):
        role = self._require_role(tournament)
        meeting = self._browse_meeting(meeting_id, tournament)
        participant = self.env['ac.meeting.participant'].sudo().search([
            ('meeting_id', '=', meeting.id),
            ('user_id', '=', self.env.user.id),
        ], limit=1)
        if participant and participant.connection_status != 'removed':
            participant.write({
                'connection_status': 'disconnected',
                'leave_datetime': fields.Datetime.now(),
                'hand_raised': False,
                'is_muted': True,
            })
            meeting._log('left', _('%s left.') % meeting._display_name_for(self.env.user), participant)
        return {'ok': True, 'role': role}

    @api.model
    def participants_payload(self, tournament, meeting_id):
        role = self._require_role(tournament)
        meeting = self._browse_meeting(meeting_id, tournament)
        if role == 'owner' and meeting.access_mode != 'tournament_owners':
            raise AccessError(_('You cannot join this meeting.'))
        live = meeting._live_map()
        rows = []
        for participant in meeting.participant_ids:
            if participant.connection_status == 'removed':
                continue
            info = live.get(participant.participant_identity) or {}
            if live and participant.participant_identity not in live and participant.connection_status == 'connected':
                info = {'connection_status': 'disconnected', 'is_muted': True}
            rows.append(meeting._participant_payload(participant, info))
        result = {
            'ok': True,
            'role': role,
            'meeting': meeting._meeting_payload(role, live_count=len(live) if live else None),
            'participants': rows,
        }
        if role == 'auctioneer':
            result['owners_meeting_id'] = meeting.id if meeting.state == 'live' else False
            result['owners'] = self._owner_attendance(tournament, meeting if meeting.state == 'live' else None)
        return result

    @api.model
    def set_hand(self, tournament, meeting_id, raised):
        role = self._require_role(tournament)
        if role != 'owner':
            raise AccessError(_('Only owners can raise a hand.'))
        meeting = self._browse_meeting(meeting_id, tournament)
        meeting._ensure_joinable(role)
        participant = meeting._get_or_create_participant(self.env.user, role)
        raised = bool(raised)
        participant.sudo().write({'hand_raised': raised})
        meeting._sync_participant_metadata(participant)
        meeting._notify({
            'type': 'hand_raised' if raised else 'hand_lowered',
            'meeting_id': meeting.id,
            'identity': participant.participant_identity,
            'name': meeting._display_name_for(self.env.user),
        })
        meeting._log(
            'hand_raised' if raised else 'hand_lowered',
            _('%s %s a hand.') % (
                meeting._display_name_for(self.env.user),
                'raised' if raised else 'lowered',
            ),
            participant,
        )
        return {'ok': True, 'hand_raised': raised}

    def _sync_participant_metadata(self, participant):
        self.ensure_one()
        if self.state != 'live':
            return
        try:
            self.env['ac.livekit.client'].update_participant(
                self.room_uid,
                participant.participant_identity,
                self._can_publish(participant),
                metadata=self._metadata_for(participant),
                name=self._display_name_for(participant.user_id),
            )
        except UserError:
            _logger.info('Metadata update skipped for %s', participant.participant_identity)

    def _owner_participant(self, identity):
        self.ensure_one()
        participant = self.env['ac.meeting.participant'].sudo().search([
            ('meeting_id', '=', self.id),
            ('participant_identity', '=', identity),
        ], limit=1)
        if not participant:
            raise UserError(_('Participant not found.'))
        return participant

    @api.model
    def mute_participant(self, tournament, meeting_id, identity, muted=True):
        self._require_organizer(tournament)
        meeting = self._browse_meeting(meeting_id, tournament)
        if meeting.state != 'live':
            raise UserError(_('This meeting room is not available.'))
        participant = meeting._owner_participant(identity)
        if participant.participant_role == 'organizer' and participant.user_id.id != self.env.user.id:
            raise UserError(_('You cannot mute another organizer from this control.'))
        muted = bool(muted)
        if muted:
            self.env['ac.livekit.client'].mute_microphone(meeting.room_uid, identity, True)
            participant.sudo().write({'is_muted': True})
            meeting._notify({
                'type': 'muted',
                'meeting_id': meeting.id,
                'identity': identity,
                'message': _('The organiser muted your microphone.'),
            }, identities=[identity])
            meeting._log('muted', _('%s was muted.') % meeting._display_name_for(participant.user_id), participant)
        else:
            # Remote unmute is consent-based: restore publish rights and ask the owner.
            if participant.participant_role == 'owner' and meeting.meeting_mode == 'controlled':
                participant.sudo().write({'speaking_permission': True, 'hand_raised': False})
                meeting._sync_participant_metadata(participant)
            meeting._notify({
                'type': 'unmute_request',
                'meeting_id': meeting.id,
                'identity': identity,
                'message': _('The organiser asked you to unmute.'),
            }, identities=[identity])
        return meeting.participants_payload(tournament, meeting_id)

    @api.model
    def mute_all(self, tournament, meeting_id):
        self._require_organizer(tournament)
        meeting = self._browse_meeting(meeting_id, tournament)
        if meeting.state != 'live':
            raise UserError(_('This meeting room is not available.'))
        LiveKit = self.env['ac.livekit.client']
        organizer_identity = meeting._identity_for(self.env.user)
        for info in LiveKit.list_participants(meeting.room_uid):
            if info.identity == organizer_identity:
                continue
            LiveKit.mute_microphone(meeting.room_uid, info.identity, True)
        meeting.participant_ids.filtered(
            lambda row: row.participant_identity != organizer_identity
        ).sudo().write({'is_muted': True})
        meeting._notify({
            'type': 'mute_all',
            'meeting_id': meeting.id,
            'message': _('The organiser muted the room.'),
        })
        meeting._log('mute_all', _('The organiser muted the room.'))
        return meeting.participants_payload(tournament, meeting_id)

    @api.model
    def remove_participant_action(self, tournament, meeting_id, identity):
        self._require_organizer(tournament)
        meeting = self._browse_meeting(meeting_id, tournament)
        if meeting.state != 'live':
            raise UserError(_('This meeting room is not available.'))
        participant = meeting._owner_participant(identity)
        if participant.participant_role == 'organizer':
            raise UserError(_('The organiser cannot be removed from the meeting.'))
        self.env['ac.livekit.client'].remove_participant(meeting.room_uid, identity)
        participant.sudo().write({
            'connection_status': 'removed',
            'leave_datetime': fields.Datetime.now(),
            'hand_raised': False,
            'speaking_permission': False,
        })
        meeting._notify({
            'type': 'removed',
            'meeting_id': meeting.id,
            'identity': identity,
        }, identities=[identity])
        meeting._log('removed', _('%s was removed.') % meeting._display_name_for(participant.user_id), participant)
        return meeting.participants_payload(tournament, meeting_id)

    @api.model
    def set_speaking(self, tournament, meeting_id, identity, allowed):
        self._require_organizer(tournament)
        meeting = self._browse_meeting(meeting_id, tournament)
        if meeting.state != 'live':
            raise UserError(_('This meeting room is not available.'))
        participant = meeting._owner_participant(identity)
        if participant.participant_role == 'organizer':
            raise UserError(_('The organiser already has speaking permission.'))
        allowed = bool(allowed)
        participant.sudo().write({
            'speaking_permission': allowed,
            'hand_raised': False if allowed else participant.hand_raised,
        })
        meeting._sync_participant_metadata(participant)
        if not allowed:
            self.env['ac.livekit.client'].mute_microphone(meeting.room_uid, identity, True)
        meeting._notify({
            'type': 'speak_granted' if allowed else 'speak_revoked',
            'meeting_id': meeting.id,
            'identity': identity,
            'can_publish': allowed,
        })
        meeting._log(
            'speak_granted' if allowed else 'speak_revoked',
            _('Speaking permission %s for %s.') % (
                'granted' if allowed else 'revoked',
                meeting._display_name_for(participant.user_id),
            ),
            participant,
        )
        return meeting.participants_payload(tournament, meeting_id)

    @api.model
    def reject_hand(self, tournament, meeting_id, identity):
        self._require_organizer(tournament)
        meeting = self._browse_meeting(meeting_id, tournament)
        participant = meeting._owner_participant(identity)
        participant.sudo().write({'hand_raised': False})
        meeting._sync_participant_metadata(participant)
        meeting._notify({
            'type': 'hand_rejected',
            'meeting_id': meeting.id,
            'identity': identity,
        }, identities=[identity])
        meeting._log('hand_rejected', _('Speak request rejected for %s.') % meeting._display_name_for(participant.user_id), participant)
        return meeting.participants_payload(tournament, meeting_id)

    @api.model
    def apply_webhook(self, event):
        event_name = getattr(event, 'event', '') or ''
        room_name = ''
        identity = ''
        if getattr(event, 'room', None):
            room_name = event.room.name or ''
        if getattr(event, 'participant', None):
            identity = event.participant.identity or ''
        if not room_name:
            return False
        meeting = self.sudo().search([('room_uid', '=', room_name)], limit=1)
        if not meeting:
            return False
        participant = False
        if identity:
            participant = self.env['ac.meeting.participant'].sudo().search([
                ('meeting_id', '=', meeting.id),
                ('participant_identity', '=', identity),
            ], limit=1)
        now = fields.Datetime.now()
        if event_name == 'participant_joined' and participant:
            participant.write({
                'connection_status': 'connected',
                'join_datetime': participant.join_datetime or now,
                'leave_datetime': False,
            })
        elif event_name == 'participant_left' and participant and participant.connection_status != 'removed':
            participant.write({
                'connection_status': 'disconnected',
                'leave_datetime': now,
                'hand_raised': False,
                'is_muted': True,
            })
        return True
