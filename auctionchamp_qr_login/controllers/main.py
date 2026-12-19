# -*- coding: utf-8 -*-
##############################################################################
#
#  AuctionChamp - Professional Sports Auction Management Platform
#  Copyright (c) 2026 AuctionChamp. All Rights Reserved.
#
##############################################################################
import json
import logging

from odoo import _, http
from odoo.addons.web.controllers.main import ensure_db
from odoo.exceptions import AccessDenied, AccessError, UserError, ValidationError
from odoo.http import request
from odoo.tools import consteq

from odoo.addons.auctionchamp_qr_login.models.qr_login import (
    STATUS_APPROVED,
    STATUS_COMPLETED,
    make_requestor_binding,
)
from odoo.addons.auctionchamp_qr_login.models import qr_redis  # noqa: F401 — rate limits

_logger = logging.getLogger(__name__)


def _json_response(data, status=200):
    # Odoo 15 make_response() has no status kwarg.
    response = request.make_response(
        json.dumps(data),
        headers=[
            ('Content-Type', 'application/json'),
            ('Cache-Control', 'no-store, no-cache, must-revalidate, max-age=0'),
            ('Pragma', 'no-cache'),
        ],
    )
    response.status_code = status
    return response


def _safe_redirect(redirect):
    dest = (redirect or '').strip() or '/web'
    if not dest.startswith('/') or dest.startswith('//'):
        return '/web'
    return dest


def _require_https_in_production():
    """Soft check — log if cleartext behind a misconfigured proxy."""
    try:
        httprequest = request.httprequest
        proto = httprequest.environ.get('HTTP_X_FORWARDED_PROTO', httprequest.scheme)
        if proto != 'https':
            _logger.debug('QR login over non-HTTPS scheme=%s', proto)
    except Exception:
        pass


class AuctionchampQrLoginController(http.Controller):
    """QR generation, polling, scan confirmation, and session handoff."""

    # ------------------------------------------------------------------
    # Requesting device (anonymous)
    # ------------------------------------------------------------------
    @http.route(
        '/auction/qr/create', type='json', auth='none', csrf=False, methods=['POST'])
    def qr_create(self, redirect='/web', **kw):
        _require_https_in_production()
        ensure_db()
        QrLogin = request.env['auctionchamp.qr.login'].sudo()
        ua = request.httprequest.environ.get('HTTP_USER_AGENT', '')
        try:
            data = QrLogin.create_request(
                request.session.sid,
                user_agent=ua,
                redirect=_safe_redirect(redirect),
            )
            return data
        except UserError as e:
            return {'error': e.args[0] if e.args else 'rate_limited'}
        except Exception:
            _logger.exception('QR create failed')
            return {'error': 'create_failed'}

    @http.route(
        '/auction/qr/status/<string:public_id>',
        type='http', auth='none', csrf=False, methods=['GET'])
    def qr_status(self, public_id, **kw):
        ensure_db()
        QrLogin = request.env['auctionchamp.qr.login'].sudo()
        result = QrLogin.get_status_for_requestor(public_id, request.session.sid)
        return _json_response(result)

    @http.route(
        '/auction/qr/complete', type='json', auth='none', csrf=False, methods=['POST'])
    def qr_complete(self, public_id=None, handoff=None, login=None, redirect='/web', **kw):
        """Establish Odoo session via authenticate using the one-time handoff."""
        _require_https_in_production()
        ensure_db()
        if not public_id or not handoff or not login:
            return {'error': 'invalid_request'}

        QrLogin = request.env['auctionchamp.qr.login'].sudo()
        record = QrLogin.search([('public_id', '=', public_id)], limit=1)
        if not record:
            return {'error': 'invalid_request'}
        binding = make_requestor_binding(request.env, request.session.sid)
        if not consteq(record.requestor_binding, binding):
            return {'error': 'invalid_request'}
        status = record._ensure_fresh()
        if status != STATUS_APPROVED:
            return {'error': 'not_approved', 'status': status}
        if not record.user_id or record.user_id.login != login:
            return {'error': 'invalid_request'}

        ip = QrLogin._client_ip()
        if not qr_redis.rate_limit(request.env, 'complete:%s' % ip, limit=30, window=60):
            return {'error': 'rate_limited'}

        try:
            uid = request.session.authenticate(request.db, login, handoff)
        except AccessDenied:
            return {'error': 'auth_failed'}
        except Exception:
            _logger.exception('QR complete authenticate failed')
            return {'error': 'auth_failed'}

        if not uid:
            return {'error': 'auth_failed'}

        # Register device against the post-auth session (sid may have rotated)
        try:
            ua = request.httprequest.environ.get('HTTP_USER_AGENT', '')
            request.env['auctionchamp.user.device'].sudo().register_or_touch(
                request.env.user,
                request.session.sid,
                user_agent=ua,
                ip_address=ip,
            )
        except Exception:
            _logger.debug('Device register after QR login failed', exc_info=True)

        qr_redis.clear_handoff(request.env, public_id)
        return {
            'status': STATUS_COMPLETED,
            'redirect': _safe_redirect(redirect),
            'uid': uid,
        }

    # ------------------------------------------------------------------
    # Mobile authenticated flows
    # ------------------------------------------------------------------
    @http.route(
        '/auction/qr/auth/<string:public_id>',
        type='http', auth='user', website=False, methods=['GET'])
    def qr_auth_page(self, public_id, t=None, **kw):
        """Confirm screen after scanning (or opening) the QR URL."""
        user = request.env.user
        if user._is_public():
            return request.redirect(
                '/web/login?redirect=/auction/qr/auth/%s%s' % (
                    public_id, ('?t=' + t) if t else ''))

        QrLogin = request.env['auctionchamp.qr.login'].sudo()
        error = None
        record = QrLogin.browse()
        if not t:
            error = _('Missing authentication token.')
        else:
            if not qr_redis.rate_limit(
                    request.env, 'scan:%s' % user.id, limit=30, window=60):
                error = _('Too many scan attempts. Please wait.')
            else:
                record = QrLogin.find_by_public_token(public_id, t)
                if not record:
                    error = _('Invalid or unknown QR code.')
                else:
                    try:
                        record.action_mark_scanned(t)
                    except (UserError, AccessDenied, ValidationError) as e:
                        error = e.args[0] if e.args else _('Unable to process QR code.')
                    except Exception:
                        _logger.exception('QR scan mark failed')
                        error = _('Unable to process QR code.')

        return request.render('auctionchamp_qr_login.qr_confirm', {
            'error': error,
            'record': record,
            'public_id': public_id,
            'token': t or '',
            'csrf_token': request.csrf_token(),
        })

    @http.route(
        '/auction/qr/approve', type='http', auth='user', methods=['POST'], csrf=True)
    def qr_approve(self, public_id=None, token=None, **kw):
        user = request.env.user
        QrLogin = request.env['auctionchamp.qr.login'].sudo()
        record = QrLogin.search([('public_id', '=', public_id)], limit=1)
        error = None
        try:
            if not record:
                raise UserError(_('Login request not found.'))
            record.action_approve(user, raw_token=token)
        except (UserError, AccessDenied, ValidationError) as e:
            error = e.args[0] if e.args else _('Approval failed.')
        except Exception:
            _logger.exception('QR approve failed')
            error = _('Approval failed.')
        if error:
            return request.render('auctionchamp_qr_login.qr_confirm_result', {
                'success': False,
                'message': error,
            })
        return request.render('auctionchamp_qr_login.qr_confirm_result', {
            'success': True,
            'message': _('Login approved. You can return to this device.'),
            'approved': True,
        })

    @http.route(
        '/auction/qr/reject', type='http', auth='user', methods=['POST'], csrf=True)
    def qr_reject(self, public_id=None, token=None, **kw):
        user = request.env.user
        QrLogin = request.env['auctionchamp.qr.login'].sudo()
        record = QrLogin.search([('public_id', '=', public_id)], limit=1)
        error = None
        try:
            if not record:
                raise UserError(_('Login request not found.'))
            record.action_reject(user)
        except (UserError, AccessDenied, ValidationError) as e:
            error = e.args[0] if e.args else _('Rejection failed.')
        except Exception:
            _logger.exception('QR reject failed')
            error = _('Rejection failed.')
        if error:
            return request.render('auctionchamp_qr_login.qr_confirm_result', {
                'success': False,
                'message': error,
            })
        return request.render('auctionchamp_qr_login.qr_confirm_result', {
            'success': True,
            'message': _('Login request rejected.'),
            'rejected': True,
        })

    # ------------------------------------------------------------------
    # Security pages
    # ------------------------------------------------------------------
    @http.route(
        '/auction/security/scan', type='http', auth='user', website=False)
    def security_scan(self, **kw):
        return request.render('auctionchamp_qr_login.security_scan', {
            'csrf_token': request.csrf_token(),
        })

    @http.route(
        '/auction/security/devices', type='http', auth='user', website=False)
    def security_devices(self, **kw):
        Device = request.env['auctionchamp.user.device']
        devices = Device.search([
            ('user_id', '=', request.env.user.id),
            ('is_active', '=', True),
        ])
        current_sid = request.session.sid
        return request.render('auctionchamp_qr_login.security_devices', {
            'devices': [d.to_public_dict(current_sid) for d in devices],
            'csrf_token': request.csrf_token(),
        })

    @http.route(
        '/auction/security/devices/revoke',
        type='json', auth='user', methods=['POST'])
    def devices_revoke(self, device_id=None, **kw):
        Device = request.env['auctionchamp.user.device']
        device = Device.browse(int(device_id or 0)).exists()
        if not device or device.user_id != request.env.user:
            return {'error': 'not_found'}
        try:
            device.action_revoke()
        except (UserError, AccessError) as e:
            return {'error': e.args[0] if e.args else 'revoke_failed'}
        return {'ok': True}

    @http.route(
        '/auction/security/devices/logout_others',
        type='json', auth='user', methods=['POST'])
    def devices_logout_others(self, **kw):
        request.env['auctionchamp.user.device'].logout_other_devices()
        return {'ok': True}

    @http.route(
        '/auction/security/devices/logout_all',
        type='json', auth='user', methods=['POST'])
    def devices_logout_all(self, **kw):
        request.env['auctionchamp.user.device'].logout_all_devices(keep_current=True)
        return {'ok': True}
