# -*- coding: utf-8 -*-
import base64
import hashlib
import hmac
import json
import re
import time
import uuid
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.tools import html2plaintext, html_escape

PRESENCE_ONLINE_SECONDS = 25
JWT_TTL_SECONDS = 120
MESSAGE_MAX = 2000


def _b64url(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b'=').decode('ascii')


def encode_hs256(payload, secret):
    header = _b64url(json.dumps(
        {'alg': 'HS256', 'typ': 'JWT'}, separators=(',', ':'),
    ).encode('utf-8'))
    body = _b64url(json.dumps(
        payload, separators=(',', ':'),
    ).encode('utf-8'))
    signing = ('%s.%s' % (header, body)).encode('utf-8')
    sig = hmac.new(secret.encode('utf-8'), signing, hashlib.sha256).digest()
    return '%s.%s' % (signing.decode('ascii'), _b64url(sig))


class ConnectSession(models.Model):
    _name = 'ac.connect.session'
    _description = 'Auction floor session'
    _order = 'id desc'

    tournament_id = fields.Many2one(
        'auction.tournament', required=True, ondelete='cascade', index=True,
    )
    channel_id = fields.Many2one('mail.channel', string='Discuss channel', ondelete='set null')
    state = fields.Selection(
        [('open', 'Open'), ('closed', 'Closed')],
        default='closed', required=True, index=True,
    )
    jitsi_room = fields.Char(required=True, copy=False)
    opened_by = fields.Many2one('res.users', ondelete='set null')
    opened_at = fields.Datetime()
    closed_at = fields.Datetime()

    _sql_constraints = [
        ('tournament_unique', 'unique(tournament_id)',
         'A tournament can have only one floor session.'),
    ]

    # ── Access ────────────────────────────────────────────────────────────

    @api.model
    def _role(self, tournament):
        """Return 'auctioneer', 'owner', or False for env.user. No sudo()."""
        user = self.env.user
        if not user or user._is_public():
            return False
        if self._auctioneer_may_operate(user, tournament):
            return 'auctioneer'
        if user.has_group('auction_owner.group_auction_owner') and user.auction_team_id:
            team = user.auction_team_id.sudo()
            if team.owner_user_id.id == user.id and team.tournament_id.id == tournament.id:
                return 'owner'
        return False

    @api.model
    def _auctioneer_may_operate(self, user, tournament):
        if not user or user._is_public():
            return False
        if user.has_group('auction_module.group_auction_group_admin') or user.has_group('base.group_system'):
            return True
        if not user.has_group('auction_auctioneer.group_auctioneer'):
            return False
        allowed = set(user.sudo().tournament_ids.ids)
        if user.tournament_id:
            allowed.add(user.tournament_id.id)
        if allowed:
            return tournament.id in allowed
        active = self.env['auction.tournament'].sudo().search(
            [('active', '=', True)], limit=1,
        )
        return bool(active) and active.id == tournament.id

    @api.model
    def _session_user(self):
        """Signed-in user. Display auction pages render as superuser."""
        uid = False
        try:
            from odoo.http import request
            if request and getattr(request, 'session', None):
                uid = request.session.uid
        except Exception:
            uid = False
        if not uid:
            return self.env['res.users']
        return self.env['res.users'].sudo().browse(uid).exists()

    @api.model
    def _display_meeting_organizer(self, tournament):
        """True when the browser session may start meetings on Player Showcase."""
        user = self._session_user()
        if not user or not tournament:
            return False
        return self._auctioneer_may_operate(user, tournament)

    def _require(self, tournament):
        role = self._role(tournament)
        if not role:
            raise AccessError(_('You cannot join this floor.'))
        return role

    # ── Session lifecycle ─────────────────────────────────────────────────

    @api.model
    def _room_name(self, tournament):
        db = re.sub(r'[^A-Za-z0-9]+', '', self.env.cr.dbname or '') or 'db'
        return 'ac-%s-%s-%s' % (db[:24], tournament.id, uuid.uuid4().hex[:12])

    def _channel(self):
        self.ensure_one()
        return self.with_context(active_test=False).channel_id

    @api.model
    def _find(self, tournament):
        return self.sudo().search([('tournament_id', '=', tournament.id)], limit=1)

    def _participant_partners(self):
        self.ensure_one()
        tournament = self.tournament_id
        Partner = self.env['res.partner'].sudo()
        partners = Partner.browse()
        teams = self.env['auction.team'].sudo().search([
            ('tournament_id', '=', tournament.id),
            ('owner_user_id', '!=', False),
        ])
        partners |= teams.mapped('owner_user_id').filtered('active').mapped('partner_id')
        group = self.env.ref('auction_auctioneer.group_auctioneer')
        auctioneers = self.env['res.users'].sudo().search([
            ('active', '=', True),
            ('groups_id', 'in', group.id),
            '|',
            ('tournament_id', '=', tournament.id),
            ('tournament_ids', 'in', tournament.id),
        ])
        partners |= auctioneers.mapped('partner_id')
        if self.opened_by and self.opened_by.partner_id:
            partners |= self.opened_by.partner_id
        return partners

    def _sync_members(self):
        for session in self:
            channel = session._channel()
            if not channel:
                continue
            wanted = session._participant_partners()
            current = channel.sudo().channel_partner_ids
            missing = wanted - current
            extra = current - wanted
            if missing:
                channel.sudo().add_members(missing.ids)
            if extra:
                self.env['mail.channel.partner'].sudo().search([
                    ('channel_id', '=', channel.id),
                    ('partner_id', 'in', extra.ids),
                ]).unlink()

    def _ensure_channel(self, tournament):
        self.ensure_one()
        channel = self._channel()
        if channel:
            if not channel.active:
                channel.sudo().write({'active': True})
            return channel
        channel = self.env['mail.channel'].sudo().create({
            'name': _('Floor: %s') % (tournament.name or tournament.id),
            'channel_type': 'group',
            'public': 'private',
            'description': _('Private floor for this auction. Not emailed.'),
        })
        self.sudo().write({'channel_id': channel.id})
        return channel

    @api.model
    def open_floor(self, tournament):
        role = self._require(tournament)
        session = self._find(tournament)
        if session and session.state == 'closed' and role != 'auctioneer':
            raise UserError(_('The auctioneer has closed the floor.'))
        now = fields.Datetime.now()
        user = self.env.user
        if session:
            session.sudo().write({
                'state': 'open',
                'opened_by': user.id,
                'opened_at': now,
                'closed_at': False,
                'jitsi_room': session.jitsi_room or self._room_name(tournament),
            })
        else:
            session = self.sudo().create({
                'tournament_id': tournament.id,
                'state': 'open',
                'jitsi_room': self._room_name(tournament),
                'opened_by': user.id,
                'opened_at': now,
            })
        session._ensure_channel(tournament)
        session._sync_members()
        return session

    def action_close(self):
        now = fields.Datetime.now()
        for session in self:
            if session.state != 'open':
                continue
            session.sudo().write({
                'state': 'closed',
                'closed_at': now,
            })
            channel = session._channel()
            if channel and channel.active:
                channel.sudo().write({'active': False})
        return True

    @api.model
    def close_floor(self, tournament):
        if self._role(tournament) != 'auctioneer':
            raise AccessError(_('Only the auctioneer can close the floor.'))
        session = self._find(tournament)
        if session:
            session.action_close()
        return session

    # ── Chat ──────────────────────────────────────────────────────────────

    def _display_name_for(self, user):
        self.ensure_one()
        user = user.sudo()
        team = user.auction_team_id
        if (
            team
            and team.owner_user_id.id == user.id
            and team.tournament_id.id == self.tournament_id.id
            and team.name
        ):
            return team.name
        return user.name or ''

    @api.model
    def post_message(self, tournament, body):
        role = self._require(tournament)
        session = self._find(tournament)
        if not session or session.state != 'open':
            raise UserError(_('The floor is not open.'))
        text = (body or '').replace('\r\n', '\n').replace('\r', '\n').strip()
        if not text:
            raise UserError(_('Message is empty.'))
        if len(text) > MESSAGE_MAX:
            raise UserError(_('Message is too long.'))
        session._sync_members()
        channel = session._channel()
        if not channel:
            raise UserError(_('The floor chat is not available.'))
        user = self.env.user
        escaped = str(html_escape(text)).replace('\n', '<br/>')
        message = channel.sudo().with_context(
            mail_create_nosubscribe=True,
            mail_post_autofollow=False,
            mail_notify_force_send=False,
        ).message_post(
            body='<p>%s</p>' % escaped,
            message_type='comment',
            subtype_xmlid='mail.mt_note',
            author_id=user.partner_id.id,
            partner_ids=[],
            notify_by_email=False,
        )
        return {
            'ok': True,
            'role': role,
            'message': session._message_payload(message),
        }

    def _message_payload(self, message):
        self.ensure_one()
        author = message.author_id
        name = ''
        if author and author.user_ids:
            name = self._display_name_for(author.user_ids[:1])
        if not name and author:
            name = author.name or ''
        return {
            'id': message.id,
            'author': name,
            'body': html2plaintext(message.body or '').strip(),
            'date': fields.Datetime.to_string(message.date) if message.date else '',
        }

    @api.model
    def fetch_messages(self, tournament, after_id=0, limit=50):
        self._require(tournament)
        session = self._find(tournament)
        if not session or not session._channel():
            return {'ok': True, 'messages': []}
        try:
            after_id = int(after_id or 0)
        except (TypeError, ValueError):
            after_id = 0
        limit = max(1, min(int(limit or 50), 50))
        note = self.env.ref('mail.mt_note')
        domain = [
            ('model', '=', 'mail.channel'),
            ('res_id', '=', session._channel().id),
            ('message_type', '=', 'comment'),
            ('subtype_id', '=', note.id),
        ]
        Message = self.env['mail.message'].sudo()
        if after_id:
            domain.append(('id', '>', after_id))
            rows = Message.search(domain, order='id asc', limit=limit)
        else:
            rows = Message.search(domain, order='id desc', limit=limit)
            rows = rows.sorted(key=lambda msg: msg.id)
        return {
            'ok': True,
            'messages': [session._message_payload(row) for row in rows],
        }

    # ── Presence ──────────────────────────────────────────────────────────

    @api.model
    def heartbeat(self, tournament):
        role = self._require(tournament)
        session = self._find(tournament)
        if not session or session.state != 'open':
            return {'ok': True, 'state': session.state if session else 'none', 'role': role}
        Presence = self.env['ac.connect.presence'].sudo()
        row = Presence.search([
            ('session_id', '=', session.id),
            ('user_id', '=', self.env.user.id),
        ], limit=1)
        now = fields.Datetime.now()
        if row:
            row.write({'last_seen': now})
        else:
            Presence.create({
                'session_id': session.id,
                'user_id': self.env.user.id,
                'last_seen': now,
            })
        return {'ok': True, 'state': 'open', 'role': role}

    def _roster(self):
        self.ensure_one()
        cutoff = fields.Datetime.now() - timedelta(seconds=PRESENCE_ONLINE_SECONDS)
        rows = []
        for presence in self.env['ac.connect.presence'].sudo().search([
            ('session_id', '=', self.id),
        ]):
            user = presence.user_id
            if not user:
                continue
            online = bool(presence.last_seen and presence.last_seen >= cutoff)
            role = 'owner'
            if self._auctioneer_may_operate(user, self.tournament_id):
                role = 'auctioneer'
            rows.append({
                'user_id': user.id,
                'name': self._display_name_for(user),
                'role': role,
                'online': online,
            })
        rows.sort(key=lambda row: (not row['online'], (row['name'] or '').lower()))
        return rows

    # ── Jitsi ─────────────────────────────────────────────────────────────

    @api.model
    def _jitsi_settings(self):
        icp = self.env['ir.config_parameter'].sudo()
        raw = (icp.get_param('ac_owner_connect.jitsi_domain') or '').strip()
        raw = re.sub(r'^https?://', '', raw).strip().strip('/')
        domain = raw.split('/')[0] if raw else ''
        app_id = (icp.get_param('ac_owner_connect.jitsi_app_id') or '').strip()
        secret = icp.get_param('ac_owner_connect.jitsi_app_secret') or ''
        return domain, app_id, secret

    @api.model
    def floor_token(self, tournament):
        """Jitsi tokens are no longer issued. Meetings use LiveKit."""
        self._require(tournament)
        return {'ok': False, 'error': 'livekit_meetings', 'role': self._role(tournament)}

    # ── Client payload ────────────────────────────────────────────────────

    @api.model
    def connect_state(self, tournament):
        role = self._require(tournament)
        session = self._find(tournament)
        if session and session.state == 'open':
            session._sync_members()
        payload = {
            'ok': True,
            'role': role,
            'state': 'none',
            'tournament_id': tournament.id,
            'roster': [],
            'display_name': '',
        }
        if not session:
            return payload
        payload.update({
            'state': session.state,
            'session_id': session.id,
            'roster': session._roster() if session.state == 'open' else [],
            'display_name': session._display_name_for(self.env.user),
        })
        return payload
