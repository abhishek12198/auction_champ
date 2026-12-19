# -*- coding: utf-8 -*-
##############################################################################
#
#  AuctionChamp - Professional Sports Auction Management Platform
#  Copyright (c) 2026 AuctionChamp. All Rights Reserved.
#
##############################################################################
import hashlib
import hmac
import logging
import secrets
from datetime import timedelta

from odoo import api, fields, models, _
from odoo.exceptions import AccessDenied, UserError, ValidationError
from odoo.http import request
from odoo.tools import consteq

from . import qr_redis

_logger = logging.getLogger(__name__)

QR_TTL_SECONDS = 90
STATUS_PENDING = 'pending'
STATUS_SCANNED = 'scanned'
STATUS_APPROVED = 'approved'
STATUS_REJECTED = 'rejected'
STATUS_EXPIRED = 'expired'
STATUS_COMPLETED = 'completed'

STATUS_SELECTION = [
    (STATUS_PENDING, 'Pending'),
    (STATUS_SCANNED, 'Scanned'),
    (STATUS_APPROVED, 'Approved'),
    (STATUS_REJECTED, 'Rejected'),
    (STATUS_EXPIRED, 'Expired'),
    (STATUS_COMPLETED, 'Completed'),
]

# Allowed transitions enforced server-side
_TRANSITIONS = {
    STATUS_PENDING: {STATUS_SCANNED, STATUS_APPROVED, STATUS_REJECTED, STATUS_EXPIRED},
    STATUS_SCANNED: {STATUS_APPROVED, STATUS_REJECTED, STATUS_EXPIRED},
    STATUS_APPROVED: {STATUS_COMPLETED, STATUS_EXPIRED},
    STATUS_REJECTED: set(),
    STATUS_EXPIRED: set(),
    STATUS_COMPLETED: set(),
}


def _sha256(value):
    return hashlib.sha256((value or '').encode('utf-8')).hexdigest()


def _db_secret(env):
    return env['ir.config_parameter'].sudo().get_param('database.secret') or ''


def hash_token(raw_token):
    return _sha256(raw_token)


def make_requestor_binding(env, session_sid):
    secret = _db_secret(env)
    return hmac.new(
        secret.encode('utf-8'),
        (session_sid or '').encode('utf-8'),
        hashlib.sha256,
    ).hexdigest()


def parse_user_agent(ua_string):
    """Lightweight UA parse — no external dependency."""
    ua = ua_string or ''
    browser = 'Unknown'
    os_name = 'Unknown'
    device = 'Unknown Device'

    if 'Edg/' in ua or 'Edge/' in ua:
        browser = 'Edge'
    elif 'Chrome/' in ua and 'Chromium' not in ua:
        browser = 'Chrome'
    elif 'Firefox/' in ua:
        browser = 'Firefox'
    elif 'Safari/' in ua and 'Chrome' not in ua:
        browser = 'Safari'
    elif 'Opera' in ua or 'OPR/' in ua:
        browser = 'Opera'

    if 'Windows' in ua:
        os_name = 'Windows'
        device = 'Windows PC'
    elif 'Android' in ua:
        os_name = 'Android'
        device = 'Android Device'
    elif 'iPhone' in ua or 'iPad' in ua:
        os_name = 'iOS'
        device = 'iPhone' if 'iPhone' in ua else 'iPad'
    elif 'Mac OS' in ua or 'Macintosh' in ua:
        os_name = 'macOS'
        device = 'Mac'
    elif 'Linux' in ua:
        os_name = 'Linux'
        device = 'Linux PC'

    return {
        'browser_name': browser,
        'operating_system': os_name,
        'device_name': '%s · %s' % (device, browser),
    }


class AuctionchampQrLogin(models.Model):
    _name = 'auctionchamp.qr.login'
    _description = 'AuctionChamp QR Login Request'
    _order = 'create_date desc'
    _rec_name = 'public_id'

    public_id = fields.Char(required=True, index=True, copy=False, readonly=True)
    token_hash = fields.Char(required=True, index=True, copy=False, readonly=True)
    requestor_binding = fields.Char(required=True, index=True, copy=False, readonly=True)
    user_id = fields.Many2one('res.users', string='Approved User', index=True, ondelete='cascade')
    device_name = fields.Char()
    browser_name = fields.Char()
    operating_system = fields.Char()
    ip_address = fields.Char()
    status = fields.Selection(STATUS_SELECTION, default=STATUS_PENDING, required=True, index=True)
    expiry_time = fields.Datetime(required=True, index=True)
    scanned_at = fields.Datetime()
    approved_at = fields.Datetime()
    rejected_at = fields.Datetime()
    completed_at = fields.Datetime()
    handoff_hash = fields.Char(copy=False, index=True)
    # PG fallback when Redis cannot hold the raw handoff for the bound requestor
    handoff_cipher = fields.Char(copy=False)
    reject_reason = fields.Char()

    _sql_constraints = [
        ('public_id_uniq', 'unique(public_id)', 'QR public id must be unique.'),
        ('token_hash_uniq', 'unique(token_hash)', 'QR token hash must be unique.'),
    ]

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    @api.model
    def _ttl_seconds(self):
        raw = self.env['ir.config_parameter'].sudo().get_param(
            'auctionchamp_qr_login.ttl_seconds', str(QR_TTL_SECONDS))
        try:
            val = int(raw)
            return max(30, min(val, 300))
        except (TypeError, ValueError):
            return QR_TTL_SECONDS

    def _is_expired(self):
        self.ensure_one()
        return fields.Datetime.now() >= self.expiry_time

    def _ensure_fresh(self):
        self.ensure_one()
        if self.status in (STATUS_EXPIRED, STATUS_COMPLETED, STATUS_REJECTED):
            return self.status
        if self._is_expired():
            self.sudo().write({'status': STATUS_EXPIRED})
            qr_redis.set_status(self.env, self.public_id, STATUS_EXPIRED)
            return STATUS_EXPIRED
        return self.status

    def _transition(self, new_status, values=None):
        self.ensure_one()
        current = self._ensure_fresh()
        allowed = _TRANSITIONS.get(current, set())
        if new_status not in allowed:
            raise ValidationError(_(
                'Invalid QR login state transition: %s → %s') % (current, new_status))
        vals = dict(values or {})
        vals['status'] = new_status
        self.sudo().write(vals)
        qr_redis.set_status(self.env, self.public_id, new_status)
        return True

    @api.model
    def _public_base_url(self):
        """Build an absolute URL that keeps HTTPS behind the reverse proxy."""
        if not request:
            return ''
        httprequest = request.httprequest
        root = (httprequest.url_root or '').rstrip('/')
        proto = (
            httprequest.environ.get('HTTP_X_FORWARDED_PROTO')
            or httprequest.scheme
            or 'http'
        ).split(',')[0].strip().lower()
        host = (httprequest.host or '').split(':')[0].lower()
        if root.startswith('http://') and (
                proto == 'https' or host.endswith('auctionchamp.live')):
            root = 'https://' + root[len('http://'):]
        return root

    @api.model
    def _client_ip(self):
        if not request:
            return ''
        forwarded = request.httprequest.environ.get('HTTP_X_FORWARDED_FOR')
        if forwarded:
            return forwarded.split(',')[0].strip()
        return request.httprequest.environ.get('REMOTE_ADDR') or ''

    @api.model
    def _rate_limit_pg(self, ip_address, limit=20, minutes=1):
        """Fallback rate limit using recent create counts."""
        since = fields.Datetime.now() - timedelta(minutes=minutes)
        count = self.sudo().search_count([
            ('ip_address', '=', ip_address),
            ('create_date', '>=', since),
        ])
        return count < limit

    # ------------------------------------------------------------------
    # Create / poll
    # ------------------------------------------------------------------
    @api.model
    def create_request(self, session_sid, user_agent='', redirect='/web'):
        ip = self._client_ip()
        if not qr_redis.rate_limit(self.env, 'create:%s' % ip, limit=15, window=60):
            raise UserError(_('Too many QR login requests. Please wait and try again.'))
        if not self._rate_limit_pg(ip, limit=20, minutes=1):
            raise UserError(_('Too many QR login requests. Please wait and try again.'))

        raw_token = secrets.token_urlsafe(32)
        public_id = secrets.token_urlsafe(16)
        ttl = self._ttl_seconds()
        meta = parse_user_agent(user_agent)
        binding = make_requestor_binding(self.env, session_sid)
        expiry = fields.Datetime.now() + timedelta(seconds=ttl)

        record = self.sudo().create({
            'public_id': public_id,
            'token_hash': hash_token(raw_token),
            'requestor_binding': binding,
            'device_name': meta['device_name'],
            'browser_name': meta['browser_name'],
            'operating_system': meta['operating_system'],
            'ip_address': ip,
            'status': STATUS_PENDING,
            'expiry_time': expiry,
        })
        qr_redis.set_status(self.env, public_id, STATUS_PENDING, ttl=ttl)

        base = self._public_base_url()
        auth_url = '%s/auction/qr/auth/%s?t=%s' % (base, public_id, raw_token)
        return {
            'public_id': public_id,
            'auth_url': auth_url,
            'expires_at': fields.Datetime.to_string(expiry),
            'ttl_seconds': ttl,
            'status': STATUS_PENDING,
            'redirect': redirect if (redirect or '').startswith('/') and not redirect.startswith('//') else '/web',
        }

    @api.model
    def get_status_for_requestor(self, public_id, session_sid):
        record = self.sudo().search([('public_id', '=', public_id)], limit=1)
        if not record:
            return {'status': 'invalid'}
        binding = make_requestor_binding(self.env, session_sid)
        if not consteq(record.requestor_binding, binding):
            return {'status': 'invalid'}

        cached = qr_redis.get_status(self.env, public_id)
        status = record._ensure_fresh()
        if cached and cached.get('status') == status:
            pass

        result = {
            'status': status,
            'expires_at': fields.Datetime.to_string(record.expiry_time),
        }
        if status == STATUS_APPROVED:
            handoff = qr_redis.pop_handoff(self.env, public_id)
            if not handoff and record.handoff_cipher:
                handoff = record.handoff_cipher
            if handoff and record.user_id:
                result['handoff'] = handoff
                result['login'] = record.user_id.login
                # Keep the cipher until authenticate consumes the handoff so a
                # missed poll/complete can retry within the approval window.
        return result

    # ------------------------------------------------------------------
    # Scan / approve / reject
    # ------------------------------------------------------------------
    def action_mark_scanned(self, raw_token):
        self.ensure_one()
        status = self._ensure_fresh()
        if status == STATUS_EXPIRED:
            raise UserError(_('This QR code has expired. Generate a new code to continue.'))
        if status not in (STATUS_PENDING, STATUS_SCANNED):
            raise UserError(_('This QR login request is no longer available.'))
        if not consteq(self.token_hash, hash_token(raw_token)):
            raise AccessDenied()
        if status == STATUS_PENDING:
            self._transition(STATUS_SCANNED, {
                'scanned_at': fields.Datetime.now(),
            })
        return True

    def action_approve(self, user, raw_token=None):
        self.ensure_one()
        if not user or user._is_public():
            raise AccessDenied()
        # Lock row for atomic approval
        self.env.cr.execute(
            "SELECT id, status, token_hash, expiry_time FROM auctionchamp_qr_login "
            "WHERE id = %s FOR UPDATE",
            (self.id,),
        )
        row = self.env.cr.fetchone()
        if not row:
            raise UserError(_('Login request not found.'))
        self.invalidate_cache()
        status = self._ensure_fresh()
        if status not in (STATUS_PENDING, STATUS_SCANNED):
            raise UserError(_('This login request cannot be approved.'))
        if raw_token is not None and not consteq(self.token_hash, hash_token(raw_token)):
            raise AccessDenied()

        handoff = secrets.token_urlsafe(32)
        # Short grace window so the requesting browser can finish authenticate()
        handoff_ttl = 60
        handoff_expiry = fields.Datetime.now() + timedelta(seconds=handoff_ttl)
        self._transition(STATUS_APPROVED, {
            'user_id': user.id,
            'approved_at': fields.Datetime.now(),
            'expiry_time': handoff_expiry,
            'handoff_hash': hash_token(handoff),
            'handoff_cipher': handoff,  # PG fallback; cleared on status delivery
        })
        qr_redis.set_handoff(self.env, self.public_id, handoff, ttl=handoff_ttl)
        qr_redis.set_status(self.env, self.public_id, STATUS_APPROVED, ttl=handoff_ttl)
        _logger.info(
            'QR login approved public_id=%s user_id=%s ip=%s',
            self.public_id, user.id, self.ip_address,
        )
        return True

    def action_reject(self, user, reason=''):
        self.ensure_one()
        if not user or user._is_public():
            raise AccessDenied()
        self.env.cr.execute(
            "SELECT id FROM auctionchamp_qr_login WHERE id = %s FOR UPDATE",
            (self.id,),
        )
        status = self._ensure_fresh()
        if status not in (STATUS_PENDING, STATUS_SCANNED):
            raise UserError(_('This login request cannot be rejected.'))
        self._transition(STATUS_REJECTED, {
            'user_id': user.id,
            'rejected_at': fields.Datetime.now(),
            'reject_reason': (reason or '')[:200],
            'handoff_hash': False,
            'handoff_cipher': False,
        })
        qr_redis.clear_handoff(self.env, self.public_id)
        _logger.info(
            'QR login rejected public_id=%s user_id=%s',
            self.public_id, user.id,
        )
        return True

    @api.model
    def consume_handoff(self, user_id, raw_handoff):
        """Atomically consume an approved handoff for authenticate()._check_credentials."""
        if not user_id or not raw_handoff:
            return False
        h = hash_token(raw_handoff)
        self.env.cr.execute(
            """
            SELECT id FROM auctionchamp_qr_login
            WHERE user_id = %s
              AND handoff_hash = %s
              AND status = %s
              AND expiry_time >= %s
            FOR UPDATE
            """,
            (user_id, h, STATUS_APPROVED, fields.Datetime.now()),
        )
        row = self.env.cr.fetchone()
        if not row:
            return False
        record = self.browse(row[0])
        record.write({
            'status': STATUS_COMPLETED,
            'completed_at': fields.Datetime.now(),
            'handoff_hash': False,
            'handoff_cipher': False,
        })
        qr_redis.clear_handoff(self.env, record.public_id)
        qr_redis.set_status(self.env, record.public_id, STATUS_COMPLETED, ttl=60)
        return record

    @api.model
    def find_by_public_token(self, public_id, raw_token):
        record = self.sudo().search([('public_id', '=', public_id)], limit=1)
        if not record:
            return self.browse()
        if not consteq(record.token_hash, hash_token(raw_token)):
            return self.browse()
        record._ensure_fresh()
        return record

    # ------------------------------------------------------------------
    # Cleanup
    # ------------------------------------------------------------------
    @api.model
    def cron_cleanup(self):
        now = fields.Datetime.now()
        # Expire stale pending/scanned/approved
        stale = self.sudo().search([
            ('status', 'in', [STATUS_PENDING, STATUS_SCANNED, STATUS_APPROVED]),
            ('expiry_time', '<', now),
        ])
        if stale:
            stale.write({'status': STATUS_EXPIRED, 'handoff_hash': False, 'handoff_cipher': False})

        retention_days = 7
        raw = self.env['ir.config_parameter'].sudo().get_param(
            'auctionchamp_qr_login.retention_days', '7')
        try:
            retention_days = max(1, int(raw))
        except (TypeError, ValueError):
            retention_days = 7
        cutoff = now - timedelta(days=retention_days)
        old = self.sudo().search([
            ('status', 'in', [STATUS_COMPLETED, STATUS_REJECTED, STATUS_EXPIRED]),
            ('create_date', '<', cutoff),
        ])
        if old:
            old.unlink()
        return True
