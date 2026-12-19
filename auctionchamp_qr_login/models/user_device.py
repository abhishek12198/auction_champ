# -*- coding: utf-8 -*-
##############################################################################
#
#  AuctionChamp - Professional Sports Auction Management Platform
#  Copyright (c) 2026 AuctionChamp. All Rights Reserved.
#
##############################################################################
import hashlib
import logging

import odoo
from odoo import api, fields, models, _
from odoo.exceptions import AccessError, UserError
from odoo.http import request

from .qr_login import parse_user_agent

_logger = logging.getLogger(__name__)


def _session_identifier(sid):
    return hashlib.sha256((sid or '').encode('utf-8')).hexdigest()[:16]


class AuctionchampUserDevice(models.Model):
    _name = 'auctionchamp.user.device'
    _description = 'AuctionChamp Authorized Device'
    _order = 'last_login desc'

    user_id = fields.Many2one(
        'res.users', required=True, index=True, ondelete='cascade')
    device_name = fields.Char(required=True)
    browser = fields.Char()
    operating_system = fields.Char()
    ip_address = fields.Char()
    first_login = fields.Datetime(default=fields.Datetime.now)
    last_login = fields.Datetime(default=fields.Datetime.now)
    is_active = fields.Boolean(default=True, index=True)
    # Server-only session id for revocation — never expose via to_public_dict/API
    session_sid = fields.Char(copy=False)
    session_identifier = fields.Char(index=True, copy=False)

    def name_get(self):
        result = []
        for rec in self:
            result.append((rec.id, rec.device_name or _('Device')))
        return result

    @api.model
    def register_or_touch(self, user, session_sid, user_agent='', ip_address=''):
        """Create or refresh a device row for the authenticated session."""
        if not user or not session_sid or user._is_public():
            return self.browse()
        ident = _session_identifier(session_sid)
        meta = parse_user_agent(user_agent)
        Device = self.sudo()
        existing = Device.search([
            ('user_id', '=', user.id),
            ('session_identifier', '=', ident),
        ], limit=1)
        vals = {
            'device_name': meta['device_name'],
            'browser': meta['browser_name'],
            'operating_system': meta['operating_system'],
            'ip_address': ip_address or '',
            'last_login': fields.Datetime.now(),
            'is_active': True,
            'session_sid': session_sid,
        }
        if existing:
            existing.write(vals)
            return existing
        vals.update({
            'user_id': user.id,
            'session_identifier': ident,
            'first_login': fields.Datetime.now(),
        })
        return Device.create(vals)

    def _delete_odoo_session(self, sid):
        if not sid:
            return False
        try:
            store = odoo.http.root.session_store
            session = store.get(sid)
            if session:
                store.delete(session)
                return True
        except Exception:
            _logger.warning('Failed to delete session file for device revoke', exc_info=True)
        return False

    def action_revoke(self):
        for device in self:
            if device.user_id != self.env.user and not self.env.user.has_group('base.group_system'):
                raise AccessError(_('You can only revoke your own devices.'))
            current_sid = request.session.sid if request else None
            # Read sid with sudo so field access is reliable for non-admin users
            sid = device.sudo().session_sid
            if current_sid and sid == current_sid:
                raise UserError(_(
                    'You cannot revoke the device you are currently using. '
                    'Sign out instead.'))
            device._delete_odoo_session(sid)
            device.sudo().write({
                'is_active': False,
                'session_sid': False,
            })
            _logger.info(
                'Device revoked user_id=%s identifier=%s by=%s',
                device.user_id.id, device.session_identifier, self.env.uid,
            )
        return True

    @api.model
    def logout_other_devices(self, user=None):
        user = user or self.env.user
        current_sid = request.session.sid if request else None
        devices = self.sudo().search([
            ('user_id', '=', user.id),
            ('is_active', '=', True),
        ])
        for device in devices:
            sid = device.session_sid
            if current_sid and sid == current_sid:
                continue
            device._delete_odoo_session(sid)
            device.write({'is_active': False, 'session_sid': False})
        return True

    @api.model
    def logout_all_devices(self, user=None, keep_current=True):
        """Invalidate all (or all-other) sessions for the user."""
        user = user or self.env.user
        current_sid = request.session.sid if request else None
        devices = self.sudo().search([
            ('user_id', '=', user.id),
            ('is_active', '=', True),
        ])
        for device in devices:
            sid = device.session_sid
            if keep_current and current_sid and sid == current_sid:
                continue
            device._delete_odoo_session(sid)
            device.write({'is_active': False, 'session_sid': False})
        # Bump nonce so any remaining unknown sessions fail check_session
        user.sudo().write({
            'qr_session_nonce': (user.qr_session_nonce or 0) + 1,
        })
        # Re-bind current session token after nonce bump
        if keep_current and request and request.session.uid == user.id:
            request.session.session_token = user._compute_session_token(request.session.sid)
            request.session.modified = True
        return True

    def to_public_dict(self, current_sid=None):
        self.ensure_one()
        sid = self.sudo().session_sid
        return {
            'id': self.id,
            'device_name': self.device_name,
            'browser': self.browser,
            'operating_system': self.operating_system,
            'ip_address': self.ip_address,
            'first_login': fields.Datetime.to_string(self.first_login) if self.first_login else '',
            'last_login': fields.Datetime.to_string(self.last_login) if self.last_login else '',
            'is_active': bool(self.is_active),
            'session_identifier': self.session_identifier,
            'is_current': bool(current_sid and sid and sid == current_sid),
        }
