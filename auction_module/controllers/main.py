# -*- coding: utf-8 -*-
##############################################################################
#
#  AuctionChamp - Professional Sports Auction Management Platform
#
#  Copyright (c) 2026 AuctionChamp.
#  All Rights Reserved.
#
#  CONFIDENTIAL & PROPRIETARY
#
#  This source code, including but not limited to its algorithms, business
#  logic, database structures, models, controllers, views, reports, templates,
#  APIs, documentation, and related materials, constitutes proprietary and
#  confidential information owned exclusively by AuctionChamp.
#
#  This software is protected by applicable copyright laws and international
#  intellectual property treaties. Unauthorized copying, reproduction,
#  modification, distribution, publication, sublicensing, reverse engineering,
#  decompilation, disassembly, disclosure, or use of this software, in whole
#  or in part, is strictly prohibited without the prior written permission of
#  AuctionChamp.
#
#  This software is licensed, not sold. Possession of the source code does not
#  grant any right to copy, modify, redistribute, or create derivative works
#  except as expressly permitted under a valid written license agreement with
#  AuctionChamp.
#
#  Any unauthorized use may result in civil and criminal penalties under
#  applicable intellectual property and copyright laws.
#
#  Company  : AuctionChamp
#  Website  : www.auctionchamp.live
#  Email    : auctionchamp.live@gmail.com
#
#  © 2026 AuctionChamp. All Rights Reserved.
#
##############################################################################


import re
import logging
import threading
import werkzeug
import itertools
import pytz
import babel.dates
from collections import OrderedDict
import base64
import tempfile
import os
import subprocess
import json
import hashlib
import time
from contextlib import contextmanager
from datetime import datetime, timedelta
from odoo import http, fields, api, SUPERUSER_ID
from odoo.api import call_kw
import odoo
from odoo.addons.http_routing.models.ir_http import slug, unslug
from odoo.addons.website.controllers.main import QueryURL
from odoo.addons.portal.controllers.portal import _build_url_w_params
from odoo.http import request
from odoo.service import security as _odoo_security
from odoo.osv import expression
from odoo.tools import html2plaintext
from odoo.tools.misc import get_lang
from odoo.tools import sql
from odoo.tools.image import image_process

_logger = logging.getLogger(__name__)

DISPLAY_AUCTION_TEMPLATES = {
    'standard': 'auction_module.player_template_standard',
    'vanilla': 'auction_module.player_template_new',
    'butterscotch': 'auction_module.player_template_butterscotch',
    'strawberry': 'auction_module.player_template_strawberry',
    'cherry': 'auction_module.player_template_cherry',
    'pistah': 'auction_module.player_template_pistah',
    'lemon': 'auction_module.player_template_lemon',
    'blueberry': 'auction_module.player_template_blueberry',
    'blackberry': 'auction_module.player_template_blackberry',
}


def normalize_card_theme(theme):
    return theme or 'vanilla'

# Process-local snapshot of projector / live-board JSON. Two concurrent
# auctions each get their own key (db + tournament). Unchanged polls skip
# the 20–40 ORM queries that were melting the VPS.
#
# This cache is NOT a correctness layer: it is per-worker, dies on restart,
# and cannot see mutations committed by another worker. Phase 2A shared
# Redis snapshots (keyed by PostgreSQL live_snapshot_seq) are the
# cross-worker cache. Keep this map only as a tertiary ORM-path shortcut.
_LIVE_PAYLOAD_CACHE = {}
_LIVE_PAYLOAD_LOCK = threading.Lock()
_LIVE_PAYLOAD_MAX = 48
_PUBLIC_IMG_CACHE = OrderedDict()
_PUBLIC_IMG_LOCK = threading.Lock()
_PUBLIC_IMG_MAX = 400


def _public_img_cache_get(key):
    with _PUBLIC_IMG_LOCK:
        val = _PUBLIC_IMG_CACHE.get(key)
        if val is not None:
            _PUBLIC_IMG_CACHE.move_to_end(key)
        return val


def _public_img_cache_put(key, val):
    with _PUBLIC_IMG_LOCK:
        _PUBLIC_IMG_CACHE[key] = val
        _PUBLIC_IMG_CACHE.move_to_end(key)
        while len(_PUBLIC_IMG_CACHE) > _PUBLIC_IMG_MAX:
            _PUBLIC_IMG_CACHE.popitem(last=False)


def _public_thumb_disk_path(dbname, etag):
    """Persistent thumbnail path. Survives an Odoo restart, unlike the RAM cache."""
    safe_db = ''.join(
        ch if ch.isalnum() or ch in '-_' else '_' for ch in (dbname or 'db')
    )
    folder = os.path.join(
        odoo.tools.config['data_dir'], 'auction_public_thumbs', safe_db,
    )
    return folder, os.path.join(folder, '%s.jpg' % etag)


def _public_thumb_disk_get(dbname, etag):
    _folder, path = _public_thumb_disk_path(dbname, etag)
    try:
        if os.path.isfile(path) and os.path.getsize(path) > 32:
            with open(path, 'rb') as handle:
                return handle.read()
    except Exception:
        _logger.debug('thumb disk cache read failed', exc_info=True)
    return None


def _public_thumb_disk_put(dbname, etag, data):
    if not data or not etag:
        return
    folder, path = _public_thumb_disk_path(dbname, etag)
    tmp = path + '.tmp'
    try:
        os.makedirs(folder, exist_ok=True)
        with open(tmp, 'wb') as handle:
            handle.write(data)
        os.replace(tmp, path)
    except Exception:
        _logger.debug('thumb disk cache write failed', exc_info=True)
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except Exception:
            pass


# Bump when the public squad face-crop changes, so browsers drop the old thumb.
_SQ_CROP_VERSION = 'face5'
_YUNET_WARNED = False


def _pj_photo_etag(model, record_id, field, write_date, sz):
    extra = _SQ_CROP_VERSION if sz == 'sq' else ''
    return hashlib.md5(
        ('%s:%s:%s:%s:%s:%s' % (
            model, record_id, field, write_date or '', sz, extra,
        )).encode('utf-8')
    ).hexdigest()


def _attachment_checksum(env, model, res_id, field):
    """Checksum of the stored file. Staging a player does not change it.

    ``write_date`` does change when ``is_on_stage`` flips, and using that as
    the photo cache key forced a fresh encode on every next-player call.
    """
    if not env or not res_id:
        return ''
    try:
        env.cr.execute(
            """
            SELECT checksum
              FROM ir_attachment
             WHERE res_model = %s
               AND res_id = %s
               AND res_field = %s
             ORDER BY id DESC
             LIMIT 1
            """,
            (model, int(res_id), field),
        )
        row = env.cr.fetchone()
    except Exception:
        return ''
    return (row[0] or '') if row else ''


def _binary_field_to_bytes(binary):
    """Decode an Odoo Binary value to raw image bytes (no resize)."""
    if not binary:
        return b''
    if isinstance(binary, memoryview):
        binary = binary.tobytes()
    if isinstance(binary, (bytes, bytearray)):
        raw = bytes(binary)
        if raw[:3] == b'\xff\xd8\xff' or raw[:8] == b'\x89PNG\r\n\x1a\n':
            return raw
        if raw[:6] in (b'GIF87a', b'GIF89a') or raw[:2] == b'BM':
            return raw
        if raw[:4] == b'RIFF' and raw[8:12] == b'WEBP':
            return raw
        try:
            return base64.b64decode(raw, validate=False) or raw
        except Exception:
            return raw
    if isinstance(binary, str):
        try:
            return base64.b64decode(binary)
        except Exception:
            return b''
    return b''


def warm_pj_stage_photo(env, player):
    """Put this player's stored card JPEG into the in-worker sz=pj cache.

    Uses ``photo_card`` only — never decodes the original phone photo on the
    auctioneer write path.
    """
    if not player or not player.id:
        return
    try:
        raw = _binary_field_to_bytes(player.photo_card)
        if not raw or len(raw) < 32:
            return
        etag = _pj_photo_etag(
            'auction.team.player', player.id, 'photo', player.write_date, 'pj',
        )
        cache_key = (env.cr.dbname, 'auction.team.player', player.id, 'photo', 'pj', etag)
        _public_img_cache_put(cache_key, raw)
    except Exception:
        _logger.debug('warm pj stage photo failed player=%s', player.id, exc_info=True)


def warm_pj_stage_photos(env, players):
    for player in players:
        warm_pj_stage_photo(env, player)


def _http_response(data, headers=None, cookies=None, status=200):
    """Odoo 15 HttpRequest.make_response() is (data, headers, cookies) only."""
    resp = request.make_response(data, headers=headers, cookies=cookies)
    if status not in (None, 200):
        resp.status_code = int(status)
    return resp


def _auction_web_menu_action_href(menu_xmlid, action_xmlid):
    """Deep-link into the Odoo backend without using a bare /web landing."""
    env = request.env(user=SUPERUSER_ID)
    menu = env.ref(menu_xmlid, raise_if_not_found=False)
    action = env.ref(action_xmlid, raise_if_not_found=False)
    if menu and action:
        return '/web#menu_id=%d&action_id=%d' % (menu.id, action.id)
    if action:
        return '/web#action=%d' % action.id
    return None


def _auction_web_action_href(action_xmlid, record=None):
    """Open a backend window action (optionally on one record)."""
    action = request.env(user=SUPERUSER_ID).ref(
        action_xmlid, raise_if_not_found=False,
    )
    if not action:
        return None
    if record:
        return '/web#id=%d&model=%s&view_type=form&action=%d' % (
            record.id, record._name, action.id,
        )
    return '/web#action=%d' % action.id


def auction_backend_home_url(tournament=None):
    """Backend URL that does not bounce through Player Showcase (/auction/showcase).

    Plain /web re-opens the user's landing app; when that is Player Showcase
    (URL action), they loop back to this rules lock screen.
    """
    user = request.env.user
    # Administrators → admin Tournament(s); optional deep-link to one form.
    if user.has_group('auction_module.group_auction_group_admin'):
        if tournament:
            url = _auction_web_action_href(
                'auction_module.action_auction_tournament', tournament,
            )
            if url:
                return url
        url = _auction_web_menu_action_href(
            'auction_module.menu_action_auction_tournament',
            'auction_module.action_auction_tournament',
        )
        if url:
            return url
    # SaaS account users → their own Tournament(s) menu (not the admin one).
    if user.has_group('ac_saas_manager.group_saas_account_user'):
        url = _auction_web_menu_action_href(
            'ac_saas_manager.menu_saas_tournament',
            'ac_saas_manager.action_saas_tournament',
        )
        if url:
            return url
    # Plain Auction / User organiser → Player Dashboard (no Tournament root menu).
    url = _auction_web_menu_action_href(
        'auction_module.menu_action_player_dashboard',
        'auction_module.action_player_dashboard_client',
    )
    if url:
        return url
    url = _auction_web_action_href('auction_module.action_auction_start_auction')
    if url:
        return url
    return '/web'


def auction_rules_setup_url():
    """Direct link to the Set Auction Rules wizard."""
    return (
        _auction_web_action_href('auction_module.action_auction_start_auction')
        or auction_backend_home_url()
    )


class Auction(http.Controller):

    def _resolve_tournament(self):
        """Return the tournament for the current request.

        Priority:
        1. Navbar / profile working tournament (``get_working_tournament``).
        2. The logged-in user's ``tournament_id``.
        3. The first active tournament (legacy fallback).
        """
        try:
            user = request.env.user.sudo()
            get_working = getattr(user, 'get_working_tournament', None)
            if callable(get_working):
                working = get_working()
                if working:
                    return working
            if user.tournament_id:
                return user.tournament_id
        except Exception:
            pass
        return request.env['auction.tournament'].sudo().search(
            [('active', '=', True)], limit=1
        )

    def _tournament_auction_rules_ready(self, tournament):
        """True when the tournament has at least one auction.auction rule row."""
        if not tournament:
            return False
        if hasattr(tournament, 'has_auction_rules_ready'):
            return bool(tournament.has_auction_rules_ready())
        return bool(request.env['auction.auction'].sudo().search_count([
            ('tournament_id', '=', tournament.id),
        ]))

    def _auction_rules_required_page(self, tournament=None, db_name=None):
        """Themed lock screen: set auction rules before Console / Projector."""
        theme = 'vanilla'
        if tournament:
            theme = tournament.player_display_template or 'vanilla'
        company = request.env['res.company'].sudo().search([], limit=1)
        try:
            db = db_name or getattr(request.env.cr, 'dbname', None) or ''
        except Exception:
            db = db_name or ''
        try:
            html = request.render('auction_module.auction_rules_required', {
                'tournament': tournament,
                'theme': theme,
                'db_name': db,
                'res_company': company,
                'back_url': auction_backend_home_url(tournament),
                'rules_setup_url': auction_rules_setup_url(),
            }, lazy=False)
            response = request.make_response(
                html, [('Content-Type', 'text/html; charset=utf-8')]
            )
            response.status_code = 403
            return response
        except Exception:
            _logger.exception('Failed to render auction rules required page')
            name = (tournament.name if tournament else '') or 'this tournament'
            response = request.make_response(
                '<!DOCTYPE html><html><head><meta charset="utf-8"/>'
                '<title>Set Auction Rules</title></head><body style="font-family:system-ui;padding:48px">'
                '<h2>Set Auction Rules first</h2>'
                '<p>Player Console and Projector stay locked for <strong>%s</strong> '
                'until auction rules are created.</p>'
                '<p><a href="%s">Back to AuctionChamp</a></p></body></html>' % (
                    name, auction_backend_home_url(tournament),
                ),
                [('Content-Type', 'text/html; charset=utf-8')],
            )
            response.status_code = 403
            return response

    @contextmanager
    def _with_db(self, db_name):
        """Open a cursor for *db_name* and inject it into the current request.

        Yields ``True`` on success or ``False`` if the database is unknown.
        The session cookie is never modified, so the same browser can access
        multiple databases without any 404/session conflict.

        Usage inside a route::

            with self._with_db(db_name) as ok:
                if not ok:
                    return self._not_found()
                # request.env now points at db_name
                html = request.render('module.template', ctx, lazy=False)
            return request.make_response(html, [('Content-Type', 'text/html')])
        """
        try:
            registry = odoo.registry(db_name)
        except Exception:
            yield False
            return

        with registry.cursor() as cr:
            # su=True is required: Environment(cr, SUPERUSER_ID, {}) alone
            # leaves env.su=False, so tournament-security mixins and ir.rule
            # still apply as if a normal admin user. Public auction pages
            # (Bid Summary, Players Left, …) must bypass those scopes.
            env = api.Environment(cr, SUPERUSER_ID, {}, True)
            # Save whatever the framework set (may be None for auth="none")
            old_cr, old_uid, old_env, old_context = (
                request._cr, request._uid, request._env, request._context
            )
            request._cr = cr
            request._uid = SUPERUSER_ID
            request._context = {}
            request._env = env
            try:
                yield True
            finally:
                # Restore so Odoo's own teardown doesn't double-close our cr
                request._cr = old_cr
                request._uid = old_uid
                request._env = old_env
                request._context = old_context

    def _resolve_db_for_slug(self, tournament_slug):
        """Return the database that actually contains *tournament_slug*.

        When several databases match the server's ``db_filter`` (or none can be
        inferred from the host), ``db_monodb`` returns ``None`` and blindly
        picking ``db_list()[0]`` sends the visitor to the wrong database, which
        then 404/500s because the slug does not exist there. Instead we probe
        each candidate database and return the first one whose
        ``auction.tournament`` has this slug. Falls back to the monodb / first
        database so single-db setups keep working unchanged.
        """
        from odoo.http import db_monodb, db_list
        mono = db_monodb(request.httprequest)
        candidates = []
        if mono:
            candidates.append(mono)
        try:
            for db in db_list(force=True, httprequest=request.httprequest):
                if db not in candidates:
                    candidates.append(db)
        except Exception:
            pass
        for db in candidates:
            try:
                registry = odoo.registry(db)
            except Exception:
                continue
            try:
                with registry.cursor() as cr:
                    env = api.Environment(cr, SUPERUSER_ID, {})
                    if 'auction.tournament' not in env:
                        continue
                    match = env['auction.tournament'].sudo().search(
                        [('slug', '=', tournament_slug)], limit=1
                    )
                    if match:
                        return db
            except Exception:
                continue
        return mono or (candidates[0] if candidates else None)

    def _not_found(self):
        """Render the branded 404 page with a proper 404 HTTP status.
        Falls back to a plain werkzeug 404 when no DB context is available
        (e.g. called from an auth='none' route before _with_db succeeds).
        """
        if request._env is not None:
            try:
                response = request.render('auction_module.page_not_found', {})
                response.status_code = 404
                return response
            except Exception:
                pass
        # Fallback: plain HTML 404
        return _http_response(
            '<html><head><title>404 Not Found</title></head><body><h1>404 Not Found</h1><p>The requested URL was not found on the server.</p></body></html>',
            status=404,
            headers=[('Content-Type', 'text/html; charset=utf-8')]
        )


    # ── Signed-in access gate (Projector / Player Showcase / Roll Call) ─────

    _ACCESS_PAGE_CSS = (
        '*{box-sizing:border-box}html,body{height:100%;margin:0}'
        'body{font-family:"Segoe UI",system-ui,-apple-system,Roboto,Arial,sans-serif;'
        'background:radial-gradient(ellipse 120% 80% at 50% -10%,#10306a 0%,#07122b 50%,#03060f 100%);'
        'color:#e9eefb;display:flex;align-items:center;justify-content:center;padding:24px}'
        '.card{width:100%;max-width:560px;background:rgba(12,24,52,.82);border:1px solid rgba(242,201,76,.28);'
        'border-radius:18px;padding:40px 36px 30px;text-align:center;'
        'box-shadow:0 24px 70px rgba(0,0,0,.55),0 0 0 1px rgba(255,255,255,.04) inset}'
        '.logo{height:34px;margin-bottom:22px;opacity:.95}'
        '.code{font-size:84px;font-weight:800;line-height:1;letter-spacing:.04em;color:#f2c94c;'
        'text-shadow:0 0 34px rgba(242,201,76,.35)}'
        '.badge{display:inline-block;margin-top:12px;padding:5px 14px;border-radius:99px;'
        'border:1px solid rgba(242,201,76,.5);background:rgba(242,201,76,.1);color:#f2c94c;'
        'font-size:12px;font-weight:700;letter-spacing:.2em;text-transform:uppercase}'
        'h1{font-size:26px;margin:22px 0 10px;font-weight:700}'
        'p{margin:0 0 10px;color:#a9b6d3;font-size:15px;line-height:1.55}'
        '.area{color:#fff;font-weight:600}'
        '.actions{display:flex;gap:12px;justify-content:center;flex-wrap:wrap;margin-top:24px}'
        '.btn{display:inline-block;padding:12px 26px;border-radius:10px;font-weight:700;font-size:15px;'
        'text-decoration:none;border:1px solid rgba(242,201,76,.55);color:#e9eefb}'
        '.btn.primary{background:#f2c94c;color:#101828;border-color:#f2c94c}'
        '.foot{margin-top:26px;padding-top:16px;border-top:1px solid rgba(255,255,255,.08);'
        'font-size:12px;color:#7686a8;letter-spacing:.04em}'
    )

    def _access_denied_page(self, status, area, db_name=None, reason=''):
        """Professional 401 / 403 page for the signed-in-only live screens."""
        from html import escape as _esc
        import urllib.parse as _up
        path = request.httprequest.full_path or request.httprequest.path or '/'
        path = path.rstrip('?')
        login_q = {'redirect': path}
        if db_name:
            login_q['db'] = db_name
        login_url = '/web/login?' + _up.urlencode(login_q)
        if status == 401:
            label = 'Unauthorized'
            title = 'Authentication required'
            msg = (
                'The <span class="area">%s</span> is available only to signed-in '
                'AuctionChamp users. Please sign in with your account to continue.'
            ) % _esc(area)
            if reason == 'expired':
                msg = (
                    'Your session has expired or is no longer valid. Please sign in '
                    'again to open the <span class="area">%s</span>.'
                ) % _esc(area)
            primary = '<a class="btn primary" href="%s">Sign in</a>' % _esc(login_url, quote=True)
        else:
            label = 'Forbidden'
            title = 'Access denied'
            if reason == 'db':
                msg = (
                    'You are signed in to a different AuctionChamp database. Sign out '
                    'and sign in with an account that belongs to this auction to open '
                    'the <span class="area">%s</span>.'
                ) % _esc(area)
            else:
                msg = (
                    'Your account does not have permission to open the '
                    '<span class="area">%s</span>. Please contact your auction '
                    'administrator if you think this is a mistake.'
                ) % _esc(area)
            primary = '<a class="btn primary" href="%s">Switch account</a>' % _esc(
                '/web/session/logout?redirect=' + _up.quote(login_url, safe=''), quote=True)
        html = (
            '<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"/>'
            '<meta name="viewport" content="width=device-width,initial-scale=1"/>'
            '<meta name="robots" content="noindex,nofollow"/>'
            '<title>Error %(code)s &middot; %(title)s</title><style>%(css)s</style></head>'
            '<body><main class="card" role="alert">'
            '<img class="logo" src="/auction_module/static/src/assets/images/logo.svg" alt="Auction Champ"/>'
            '<div class="code">%(code)s</div>'
            '<div class="badge">%(label)s</div>'
            '<h1>%(title)s</h1><p>%(msg)s</p>'
            '<div class="actions">%(primary)s'
            '<a class="btn" href="/web">AuctionChamp home</a></div>'
            '<div class="foot">Error code %(code)s &middot; %(label)s &middot; Secure access required</div>'
            '</main></body></html>'
        ) % {
            'code': status, 'label': label, 'title': title, 'msg': msg,
            'primary': primary, 'css': self._ACCESS_PAGE_CSS,
        }
        return _http_response(
            html, status=status,
            headers=[
                ('Content-Type', 'text/html; charset=utf-8'),
                ('Cache-Control', 'no-store'),
            ],
        )

    def _require_login(self, db_name, area):
        """Return an error response unless a valid internal user is signed in.

        Used by the auth="none" live screens (Projector, Player Showcase,
        Roll Call), which otherwise run as superuser for anyone with the URL.
        Returns ``None`` when access is allowed.
        """
        sess = request.session
        uid = getattr(sess, 'uid', None)
        if not uid:
            return self._access_denied_page(401, area, db_name)
        if getattr(sess, 'db', None) != db_name:
            return self._access_denied_page(403, area, db_name, reason='db')
        try:
            registry = odoo.registry(db_name)
        except Exception:
            return None  # unknown database: the route's own 404 handles it
        try:
            with registry.cursor() as cr:
                env = api.Environment(cr, SUPERUSER_ID, {})
                user = env['res.users'].browse(uid).exists()
                if not user or not user.active:
                    return self._access_denied_page(401, area, db_name, reason='expired')
                if user.share:
                    return self._access_denied_page(403, area, db_name)
                if not _odoo_security.check_session(sess, env):
                    return self._access_denied_page(401, area, db_name, reason='expired')
        except Exception:
            _logger.exception('Access check failed for %s', area)
            return self._access_denied_page(401, area, db_name, reason='expired')
        return None

    # ── Public Live Board access (tournament code gate) ─────────────────────

    @staticmethod
    def _normalize_tournament_code(code):
        """Normalize user input to AC#XXXXXXXXXXXX form when possible."""
        raw = re.sub(r'\s+', '', (code or '').strip().upper())
        if not raw:
            return ''
        if raw.startswith('AC#'):
            return raw
        if raw.startswith('AC') and len(raw) > 2 and raw[2:].replace('#', '').isdigit():
            digits = raw[2:].lstrip('#')
            return 'AC#%s' % digits
        if raw.isdigit():
            return 'AC#%s' % raw
        return raw

    def _live_board_session_key(self, tournament_id):
        return 'ac_live_board_unlocked_%s' % int(tournament_id)

    def _live_board_cookie_name(self, tournament_id):
        return 'ac_lb_%s' % int(tournament_id)

    def _live_board_cookie_token(self, tournament):
        """Stable device token derived from tournament code (no code stored in cookie)."""
        import hashlib
        secret = 'auctionchamp'
        try:
            secret = request.env['ir.config_parameter'].sudo().get_param(
                'database.secret', 'auctionchamp'
            ) or 'auctionchamp'
        except Exception:
            pass
        code = self._normalize_tournament_code(tournament.tournament_code or '')
        raw = '%s|%s|%s' % (tournament.id, code, secret)
        return hashlib.sha256(raw.encode('utf-8')).hexdigest()[:40]

    def _live_board_access_granted(self, tournament):
        """True when the board is open, or after a successful unlock (session/cookie)."""
        if not tournament:
            return False
        # Fresh DB read — avoid stale cache after organiser toggles protection
        try:
            tournament.invalidate_cache(['live_board_code_protected'])
        except Exception:
            pass
        protected = bool(
            tournament.sudo().read(['live_board_code_protected'])[0].get(
                'live_board_code_protected', True
            )
        )
        if not protected:
            return True
        key = self._live_board_session_key(tournament.id)
        if request.session.get(key):
            return True
        cookie = request.httprequest.cookies.get(self._live_board_cookie_name(tournament.id))
        expected = self._live_board_cookie_token(tournament)
        if cookie and expected and cookie == expected:
            # Restore session so subsequent requests in this browser stay unlocked
            request.session[key] = True
            return True
        return False

    def _live_board_grant_access(self, tournament, response=None):
        """Remember unlock for this browser (session + long-lived cookie)."""
        request.session[self._live_board_session_key(tournament.id)] = True
        # Ensure Odoo persists the session on auth='none' routes
        try:
            request.session.is_dirty = True
        except Exception:
            pass
        if response is not None and tournament.tournament_code:
            response.set_cookie(
                self._live_board_cookie_name(tournament.id),
                self._live_board_cookie_token(tournament),
                max_age=60 * 60 * 24 * 30,  # 30 days
                httponly=True,
                samesite='Lax',
                path='/',
            )
        return response

    def _live_board_try_unlock(self, tournament, submitted_code):
        """Validate code against tournament_code; grant session on success."""
        expected = self._normalize_tournament_code(tournament.tournament_code or '')
        given = self._normalize_tournament_code(submitted_code)
        if not expected:
            return False
        if given and expected == given:
            self._live_board_grant_access(tournament)
            return True
        return False

    def _live_board_unlock_redirect(self, db_name, tournament_slug, tournament):
        """Redirect to live board after unlock, attaching remember-cookie."""
        resp = werkzeug.utils.redirect(
            '/%s/%s/auction/live-board' % (db_name, tournament_slug),
            303,
        )
        return self._live_board_grant_access(tournament, response=resp)

    # ── Admin registration unlock (tournament code, once per browser) ─────────

    def _reg_admin_session_key(self, tournament_id):
        return 'ac_reg_admin_unlocked_%s' % int(tournament_id)

    def _reg_admin_cookie_name(self, tournament_id):
        return 'ac_reg_admin_%s' % int(tournament_id)

    def _reg_admin_cookie_token(self, tournament):
        """Device token for admin registration unlock (not the raw code)."""
        import hashlib
        secret = 'auctionchamp'
        try:
            secret = request.env['ir.config_parameter'].sudo().get_param(
                'database.secret', 'auctionchamp'
            ) or 'auctionchamp'
        except Exception:
            pass
        code = self._normalize_tournament_code(tournament.tournament_code or '')
        raw = 'reg-admin|%s|%s|%s' % (tournament.id, code, secret)
        return hashlib.sha256(raw.encode('utf-8')).hexdigest()[:40]

    def _reg_admin_unlocked(self, tournament):
        if not tournament:
            return False
        key = self._reg_admin_session_key(tournament.id)
        if request.session.get(key):
            return True
        cookie = request.httprequest.cookies.get(self._reg_admin_cookie_name(tournament.id))
        expected = self._reg_admin_cookie_token(tournament)
        if cookie and expected and cookie == expected:
            request.session[key] = True
            try:
                request.session.is_dirty = True
            except Exception:
                pass
            return True
        return False

    def _reg_admin_grant(self, tournament, response=None):
        request.session[self._reg_admin_session_key(tournament.id)] = True
        try:
            request.session.is_dirty = True
        except Exception:
            pass
        if response is not None and tournament.tournament_code:
            response.set_cookie(
                self._reg_admin_cookie_name(tournament.id),
                self._reg_admin_cookie_token(tournament),
                max_age=60 * 60 * 24 * 30,
                httponly=True,
                samesite='Lax',
                path='/',
            )
        return response

    def _reg_admin_try_unlock(self, tournament, submitted_code):
        expected = self._normalize_tournament_code(tournament.tournament_code or '')
        given = self._normalize_tournament_code(submitted_code)
        if not expected or not given or expected != given:
            return False
        self._reg_admin_grant(tournament)
        return True

    def _reg_path(self, db_name, tournament_slug, admin=False, tier_slug=None):
        base = '/%s/%s/player/register' % (db_name, tournament_slug)
        if admin:
            return base + '/admin'
        if tier_slug:
            return '%s/%s' % (base, tier_slug)
        return base

    def _reg_capacity(self, tournament, tier=None):
        """Return max_reg, current player count, slots_left, is_full.

        Capacity counts live players in draft / auction / sold / unsold.
        Deleted (recycle-bin) players are not in ``auction.team.player`` and
        are therefore excluded.

        When *tier* is set, capacity is scoped to that tier's max_registrations
        and live players in the tier. Overall tournament capacity is still
        enforced separately by callers on POST.
        """
        live_states = ('draft', 'auction', 'sold', 'unsold')
        if tier:
            max_reg = tier.max_registrations or 0
            current_count = 0
            slots_left = None
            if max_reg > 0:
                current_count = request.env['auction.team.player'].sudo().search_count([
                    ('tournament_id', '=', tournament.id),
                    ('tier_id', '=', tier.id),
                    ('state', 'in', live_states),
                ])
                slots_left = max(0, max_reg - current_count)
            is_full = bool(max_reg > 0 and current_count >= max_reg)
            return max_reg, current_count, slots_left, is_full

        max_reg = tournament.max_registrations or 0
        if hasattr(tournament, '_saas_effective_max_registrations'):
            max_reg = tournament._saas_effective_max_registrations()
        current_count = 0
        slots_left = None
        if max_reg > 0:
            current_count = request.env['auction.team.player'].sudo().search_count([
                ('tournament_id', '=', tournament.id),
                ('state', 'in', live_states),
            ])
            slots_left = max(0, max_reg - current_count)
        is_full = bool(max_reg > 0 and current_count >= max_reg)
        return max_reg, current_count, slots_left, is_full

    def _reg_resolve_locked_tier(self, tournament, tier_slug):
        """Resolve a public registration tier slug, or return False if invalid."""
        if not tier_slug:
            return None
        slug = (tier_slug or '').strip().lower()
        from odoo.addons.auction_module.models.auction_player_tier import (
            _REGISTRATION_SLUG_RESERVED,
        )
        if slug in _REGISTRATION_SLUG_RESERVED:
            return False
        tier = request.env['auction.player.tier'].sudo().search([
            ('tournament_id', '=', tournament.id),
            ('registration_slug', '=', slug),
            ('is_an_icon_tier', '=', False),
            ('mystery', '=', False),
        ], limit=1)
        return tier if tier else False

    def _reg_tier_color_style(self, tier):
        """Return color / ink / rgb for painting the locked-tier registration form."""
        if not tier:
            return {
                'color': '',
                'ink': '#ffffff',
                'rgb': '52,152,219',
            }
        raw = (tier.color or '#3498db').strip()
        if not raw.startswith('#'):
            raw = '#' + raw
        hex6 = raw[1:]
        if len(hex6) == 3:
            hex6 = ''.join(c * 2 for c in hex6)
        if len(hex6) != 6:
            hex6 = '3498db'
            raw = '#3498db'
        try:
            r = int(hex6[0:2], 16)
            g = int(hex6[2:4], 16)
            b = int(hex6[4:6], 16)
        except ValueError:
            r, g, b = 52, 152, 219
            raw = '#3498db'
        # Dark ink on light tiers (e.g. white / yellow)
        ink = '#12243f' if ((r * 299) + (g * 587) + (b * 114)) / 1000 > 170 else '#ffffff'
        return {
            'color': raw,
            'ink': ink,
            'rgb': '%s,%s,%s' % (r, g, b),
        }

    def _reg_football_lookups(self, tournament):
        football_positions = request.env['auction.player.position'].sudo().browse()
        football_styles = request.env['auction.player.style'].sudo().browse()
        football_strengths = request.env['auction.player.strength'].sudo().browse()
        if tournament.tournament_type == 'football':
            football_positions = request.env['auction.player.position'].sudo().search(
                [('active', '=', True), ('sport', '=', 'football')],
                order='sequence asc, name asc')
            football_styles = request.env['auction.player.style'].sudo().search(
                [('active', '=', True), ('sport', '=', 'football')],
                order='sequence asc, name asc')
            football_strengths = request.env['auction.player.strength'].sudo().search(
                [('active', '=', True), ('sport', '=', 'football')],
                order='sequence asc, name asc')
        return football_positions, football_styles, football_strengths

    def _reg_badminton_lookups(self, tournament):
        """Badminton strengths (and optional styles) — never mix with football masters."""
        strengths = request.env['auction.player.strength'].sudo().browse()
        if tournament and tournament.tournament_type == 'badminton':
            strengths = request.env['auction.player.strength'].sudo().search(
                [('active', '=', True), ('sport', '=', 'badminton')],
                order='sequence asc, name asc')
        return strengths

    def _reg_roster_count(self, tournament):
        from odoo.addons.auction_module.services import auction_live_payload as payload_svc
        return payload_svc.registered_player_count(request.env, tournament)

    def _reg_roster_payload(self, tournament, db_name):
        from odoo.addons.auction_module.services import auction_live_payload as payload_svc
        return payload_svc.build_register_roster_payload(
            request.env, tournament, db_name
        )

    def _render_admin_register_unlock(self, tournament, db_name, tournament_slug,
                                      theme='vanilla', error=None, entered_code=''):
        html = request.render('auction_module.admin_registration_unlock_template', {
            'tournament': tournament,
            'theme': theme,
            'db_name': db_name,
            'tournament_slug': tournament_slug,
            'error': error,
            'entered_code': entered_code or '',
        }, lazy=False)
        return request.make_response(html, [('Content-Type', 'text/html; charset=utf-8')])

    def _render_live_board_unlock(self, tournament, db_name, tournament_slug,
                                  theme='vanilla', error=None, entered_code=''):
        html = request.render('auction_module.live_board_unlock_template', {
            'tournament': tournament,
            'theme': theme,
            'db_name': db_name,
            'tournament_slug': tournament_slug,
            'error': error,
            'entered_code': entered_code or '',
        }, lazy=False)
        return request.make_response(html, [('Content-Type', 'text/html; charset=utf-8')])

    @http.route(['/auction/player_selector', '/auction/player_selector/'],
                type='http', auth="none", website=False, sitemap=False)
    def player_selector_legacy(self, **kw):
        """Redirect legacy URL to db+slug prefixed URL."""
        from odoo.http import db_monodb, db_list
        db_name = db_monodb(request.httprequest)
        if not db_name:
            dbs = db_list(force=True, httprequest=request.httprequest)
            db_name = dbs[0] if dbs else None
        if not db_name:
            return self._not_found()
        # Prefer ?t=slug; otherwise resolve via _resolve_tournament (SaaS-aware).
        t_slug = (kw.get('t') or '').strip()
        if not t_slug:
            try:
                with self._with_db(db_name) as ok:
                    if ok:
                        tournament = self._resolve_tournament()
                        t_slug = tournament.slug if tournament else ''
            except Exception:
                t_slug = ''
        target = '/{}/auction/player_selector/{}'.format(
            db_name, t_slug + '/' if t_slug else '')
        return werkzeug.utils.redirect(target, 302)

    @http.route([
        '/<string:db_name>/auction/player_selector/',
        '/<string:db_name>/auction/player_selector/<string:tournament_slug>/',
    ], type='http', auth="none", website=False, sitemap=False)
    def player_selector(self, db_name, tournament_slug=None, **kw):
        denied = self._require_login(db_name, 'Roll Call')
        if denied:
            return denied
        with self._with_db(db_name) as ok:
            if not ok:
                return self._not_found()
            if tournament_slug:
                tournament = request.env['auction.tournament'].sudo().search(
                    [('slug', '=', tournament_slug)], limit=1)
            else:
                # Use resolver (SaaS working tournament) — not "first active".
                tournament = self._resolve_tournament()
            if tournament and not self._tournament_auction_rules_ready(tournament):
                return self._auction_rules_required_page(tournament, db_name=db_name)
            # Resume auction view on the projector (dismiss leftover pool/fixture board)
            if tournament:
                tournament.action_dismiss_projector_board()
            theme = (tournament.player_display_template or 'vanilla') if tournament else 'vanilla'
            Tier = request.env['auction.player.tier'].sudo()
            tiers = Tier.search(
                [('tournament_id', '=', tournament.id)], order='name asc',
            ) if tournament else Tier.browse()
            company = request.env['res.company'].sudo().search([], limit=1)
            html = request.render('auction_module.player_sequence_selector', {
                'tournament': tournament,
                'theme': theme,
                'db_name': db_name,
                'tournament_slug': tournament_slug or (tournament.slug if tournament else ''),
                'tiers': tiers,
                'res_company': company,
            }, lazy=False)
        return request.make_response(html, [('Content-Type', 'text/html; charset=utf-8')])

    #sequence_template_part
    @http.route('/auction/get_players_queue', type='json', auth='public', website=True)
    def get_players_queue(self, tournament_id=None):
        return self._players_queue_payload(tournament_id)

    @http.route('/<string:db_name>/auction/get_players_queue',
                type='json', auth='none', website=False, csrf=False)
    def get_players_queue_db(self, db_name, tournament_id=None):
        """Database-explicit grid so the operator selects players (and IDs)
        from the same database the projector reads from."""
        with self._with_db(db_name) as ok:
            if not ok:
                return []
            return self._players_queue_payload(tournament_id)

    def _players_queue_payload(self, tournament_id=None):
        if tournament_id:
            tournament = request.env['auction.tournament'].sudo().browse(int(tournament_id))
        else:
            tournament = self._resolve_tournament()
        Player = request.env['auction.team.player'].sudo()
        domain = [('state', '!=', 'draft')] + Player._auction_candidate_domain()
        if tournament:
            domain.append(('tournament_id', '=', tournament.id))
        players = Player.search(domain, order='sl_no asc')

        # Build a map of player_id -> sold points from auction.auction.player
        sold_player_ids = [p.id for p in players if p.state == 'sold']
        points_map = {}
        if sold_player_ids:
            lines = request.env['auction.auction.player'].sudo().search(
                [('player_id', 'in', sold_player_ids)])
            for line in lines:
                points_map[line.player_id.id] = line.points

        return [
            {
                'serial': p.sl_no,
                'id': p.id,
                'name': p.name or '',
                'role': p.role or '',
                'tier_id': p.tier_id.id if p.tier_id else False,
                'tier_color': p.tier_color or '',
                'tier_name': p.tier_id.name if p.tier_id else '',
                'is_mystery': bool(p.tier_id and p.tier_id.mystery),
                'mystery_revealed': bool(p.mystery_revealed),
                'state': p.state,
                'team_name': p.assigned_team_id.name if p.state == 'sold' and p.assigned_team_id else '',
                'team_logo': p.assigned_team_id.logo.decode('utf-8') if p.state == 'sold' and p.assigned_team_id and p.assigned_team_id.logo else '',
                'sold_points': points_map.get(p.id, 0) if p.state == 'sold' else 0,
            }
            for p in players
        ]

    def _reopen_pool_payload(self, tournament_id=None, db_name=None):
        """Draft + Unsold players available to reopen into the manual auction grid."""
        if tournament_id:
            tournament = request.env['auction.tournament'].sudo().browse(int(tournament_id))
        else:
            tournament = self._resolve_tournament()
        if not tournament or not tournament.exists():
            return {'draft': [], 'unsold': [], 'draft_count': 0, 'unsold_count': 0}
        Player = request.env['auction.team.player'].sudo().with_context(active_test=False)
        t_domain = [('tournament_id', '=', tournament.id)] + Player._auction_candidate_domain()
        draft_players = Player.search(
            t_domain + [('state', '=', 'draft')], order='sl_no asc, name asc')
        unsold_players = Player.search(
            t_domain + [('state', '=', 'unsold')], order='sl_no asc, name asc')
        db = db_name or ''

        def _row(p):
            role = p.role or ''
            if tournament.tournament_type == 'football' and p.dominant_position_id:
                role = p.dominant_position_id.name or role
            photo_url = ''
            if p.photo and db:
                photo_url = '/%s/auction/public/image/auction.team.player/%d/photo' % (db, p.id)
            return {
                'id': p.id,
                'serial': p.sl_no or 0,
                'name': p.name or '',
                'role': role,
                'tier_id': p.tier_id.id if p.tier_id else False,
                'tier_name': p.tier_id.name if p.tier_id else '',
                'tier_color': p.tier_id.color if p.tier_id else '',
                'photo_url': photo_url,
                'state': p.state,
            }

        return {
            'draft': [_row(p) for p in draft_players],
            'unsold': [_row(p) for p in unsold_players],
            'draft_count': len(draft_players),
            'unsold_count': len(unsold_players),
        }

    @http.route('/auction/get_reopen_pool', type='json', auth='public', website=True)
    def get_reopen_pool(self, tournament_id=None):
        return self._reopen_pool_payload(tournament_id)

    @http.route('/<string:db_name>/auction/get_reopen_pool',
                type='json', auth='none', website=False, csrf=False)
    def get_reopen_pool_db(self, db_name, tournament_id=None):
        with self._with_db(db_name) as ok:
            if not ok:
                return {'draft': [], 'unsold': [], 'draft_count': 0, 'unsold_count': 0}
            return self._reopen_pool_payload(tournament_id, db_name=db_name)

    @http.route('/auction/get_player_data', type='json', auth='public', website=True)
    def get_player_data(self, player_id):
        """Fetch full player data for modal display"""
        player = request.env['auction.team.player'].sudo().browse(int(player_id))

        if not player.exists():
            return {}

        # Convert photo to base64 if exists
        photo_base64 = ""
        if player.photo:
            photo_base64 = player.photo.decode('utf-8') if isinstance(player.photo, bytes) else player.photo

        return {
            'id': player.id,
            'sl_no': player.sl_no,
            'name': player.name,
            'role': player.role or 'N/A',
            'batting_style': player.batting_style or 'N/A',
            'bowling_style': player.bowling_style or 'N/A',
            'contact': player.contact or 'N/A',
            'blood_group': player.blood_group or 'N/A',
            'address': player.address or 'N/A',
            'photo': photo_base64,
            'tournament_id': player.tournament_id.id if player.tournament_id else None,
            'tournament_name': player.tournament_id.name if player.tournament_id else '',
            **_football_display_payload(player),
        }

    @http.route('/auction/player_card/<int:player_id>', type='http', auth='public', website=True)
    def get_player_card(self, player_id):
        """Render the full themed player card page for iframe embedding in the selector drawer."""
        player = request.env['auction.team.player'].sudo().browse(int(player_id))
        if not player.exists():
            return request.not_found()

        tournament = self._resolve_tournament()
        theme = (tournament.player_display_template or 'vanilla') if tournament else 'vanilla'
        auction_ids = request.env['auction.auction'].sudo().search(
            [('tournament_id', '=', tournament.id)] if tournament else [])

        template_ref = DISPLAY_AUCTION_TEMPLATES.get(
            normalize_card_theme(theme), 'auction_module.player_template_new')
        if tournament and tournament.tournament_type in ('football', 'badminton', 'kabaddi'):
            template_ref = 'auction_module.player_template_football'
        return request.render(template_ref, {
            'player':      player,
            'tournament':  tournament,
            'auction_ids': auction_ids,
            'photo_focus_uri': self._player_stage_photo_uri(player),
        })

    @http.route('/auction/player_modal/<int:player_id>', type='http', auth='public', website=True)
    def get_player_modal(self, player_id):
        """Render themed player card for the sequence-selector drawer."""
        player = request.env['auction.team.player'].sudo().browse(int(player_id))
        if not player.exists():
            return request.make_response('{"error": "Player not found"}',
                                         headers=[('Content-Type', 'application/json')])

        tournament = self._resolve_tournament()

        theme = (tournament.player_display_template or 'vanilla') if tournament else 'vanilla'

        _unsold_color = {
            'cherry':       '#DC143C',
            'butterscotch': '#F5C842',
            'strawberry':   '#C2185B',
            'pistah':       '#6BBF4E',
            'lemon':        '#E8C200',
            'standard':     '#F5A623',
            'blackberry':   '#7629D9',
            'blueberry':    '#3B82F6',
        }.get(normalize_card_theme(theme), '#b71c1c')

        _unsold_text = '#090912' if theme in ('butterscotch', 'lemon', 'standard') else '#fff'

        sold_points = 0
        if player.state == 'sold':
            auction_line = request.env['auction.auction.player'].sudo().search(
                [('player_id', '=', player.id)], limit=1)
            sold_points = auction_line.points if auction_line else 0

        html_content = request.env['ir.ui.view']._render_template(
            'auction_module.player_template_modal_content', {
                'player':               player,
                'tournament':           tournament,
                'theme':                theme,
                'unsold_color':         _unsold_color,
                'unsold_text_color':    _unsold_text,
                'sold_display_seconds': tournament.sold_display_seconds if tournament else 5,
                'sold_points':          sold_points,
            })

        return request.make_response(html_content,
                                     headers=[('Content-Type', 'text/html; charset=utf-8')])

    # Model/method pairs the operator console is allowed to invoke through the
    # database-explicit dispatcher below. Keep this tight — the endpoint is
    # auth="none", so only these whitelisted calls may run.
    _CONSOLE_CALL_WHITELIST = {
        'auction.team.player': {
            'action_unsold', 'action_auction', 'action_clear_stage',
            'action_set_on_stage', 'get_sell_teams_data', 'action_sell_from_web',
            'action_reveal_mystery',
            'action_hold_owner_bid_timer', 'action_resume_owner_bid_timer',
        },
        'auction.tournament': {'set_dice_state', 'action_toggle_break_time', 'action_set_break_time'},
        'auction.auction': {'search_read'},
    }

    @http.route('/<string:db_name>/auction/console_call',
                type='json', auth='none', website=False, csrf=False)
    def console_call(self, db_name, model=None, method=None, args=None, kwargs=None):
        """Database-explicit, whitelisted replacement for /web/dataset/call_kw.

        The operator console (player_selector) is served from a ``/<db>/...``
        URL via ``_with_db``, which never binds the session to that database.
        Its mutating actions (sell / unsold / bring-back / dice) previously went
        through ``/web/dataset/call_kw``, which uses the session database. On a
        server whose ``db_filter`` matches several databases, that could execute
        the sale in the wrong database and never reach the projector. Routing
        through the db in the URL guarantees every console action runs against
        the same database the page and projector use.
        """
        allowed = self._CONSOLE_CALL_WHITELIST.get(model)
        if not allowed or method not in allowed:
            return {'error': 'method not allowed'}
        with self._with_db(db_name) as ok:
            if not ok:
                return {'error': 'unknown database'}
            recordset = request.env[model].sudo()
            return call_kw(recordset, method, args or [], kwargs or {})

    @http.route('/auction/player_quick_data/<int:player_id>', type='json', auth='public', website=True)
    def player_quick_data(self, player_id):
        """Single-call endpoint: return all drawer data AND set player on stage atomically.

        Replaces the 2-4 separate callKw round-trips previously used by the player_selector
        JS (read player + read team logo + read sold points + action_set_on_stage) with a
        single HTTP call, dramatically reducing latency especially in production.
        """
        return self._player_quick_data_payload(player_id)

    @http.route('/<string:db_name>/auction/player_quick_data/<int:player_id>',
                type='json', auth='none', website=False, csrf=False)
    def player_quick_data_db(self, db_name, player_id):
        """Database-explicit variant of :meth:`player_quick_data`.

        The operator console is served from a ``/<db>/...`` URL via ``_with_db``,
        which never binds the session to that database. On servers where the
        ``db_filter`` matches several databases, the non-prefixed route above
        resolves to the wrong (session) database, so the player is set on stage
        somewhere the projector never polls. Routing through the db in the path
        guarantees the on-stage write lands in the same database the projector
        reads from.
        """
        with self._with_db(db_name) as ok:
            if not ok:
                return {'error': 'not found'}
            return self._player_quick_data_payload(player_id)

    def _bid_timer_payload(self, player_id=None, tournament_id=None):
        """Owner-bid countdown for the on-stage (or named) player."""
        Player = request.env['auction.team.player'].sudo()
        player = Player.browse()
        if player_id:
            try:
                player = Player.browse(int(player_id))
            except (TypeError, ValueError):
                player = Player.browse()
        if not player or not player.exists():
            domain = [('is_on_stage', '=', True)]
            if tournament_id:
                try:
                    domain.append(('tournament_id', '=', int(tournament_id)))
                except (TypeError, ValueError):
                    pass
            player = Player.search(domain, limit=1)
        if not player or not player.exists() or not hasattr(player, 'get_owner_bid_timer_state'):
            return {'enabled': False}
        try:
            # try_automatic=True resolves Sold/Unsold when Fully Automated Auction
            # is enabled and the owner bid window has frozen (auction_owner).
            state = player.get_owner_bid_timer_state(try_automatic=True)
        except TypeError:
            try:
                state = player.get_owner_bid_timer_state()
            except Exception:
                return {'enabled': False}
        except Exception:
            return {'enabled': False}
        # Re-browse after try_automatic may have sold/unsold the player.
        player = Player.browse(player.id)
        state['player_id'] = player.id
        state['state'] = player.state or ''
        tournament = player.tournament_id
        display_secs = int(tournament.sold_display_seconds or 5) if tournament else 5
        if display_secs < 1:
            display_secs = 5
        state['display_seconds'] = display_secs
        state['tournament_id'] = tournament.id if tournament else False
        # Enough detail for display_auction to run the same Sold/Unsold → next
        # player UI even when another console's poll already consumed auto_result.
        queue_remaining = 0
        if tournament and player.state in ('sold', 'unsold'):
            try:
                queue_remaining = Player.search_count(
                    [
                        ('tournament_id', '=', tournament.id),
                        ('state', '=', 'auction'),
                    ] + Player._auction_candidate_domain()
                )
            except Exception:
                queue_remaining = 0
        if player.state == 'sold':
            team = player.assigned_team_id
            final_point = 0
            try:
                sale = request.env['auction.auction.player'].sudo().search(
                    [('player_id', '=', player.id)], order='id desc', limit=1
                )
                if sale:
                    final_point = int(sale.points or 0)
                    if not team and sale.auction_id:
                        team = sale.auction_id.team_id
            except Exception:
                pass
            is_mystery = bool(player.tier_id and player.tier_id.mystery)
            awaiting_reveal = bool(is_mystery and not player.mystery_revealed)
            state['result_ui'] = {
                'success': True,
                'kind': 'sold',
                'player_id': player.id,
                'player_name': 'Mystery Player' if awaiting_reveal else (player.name or ''),
                'team_id': team.id if team else False,
                'team_name': team.name if team else '',
                'final_point': final_point,
                'display_seconds': display_secs,
                'tournament_id': tournament.id if tournament else False,
                'queue_remaining': queue_remaining,
                'awaiting_reveal': awaiting_reveal,
                'is_mystery': is_mystery,
            }
        elif player.state == 'unsold':
            state['result_ui'] = {
                'success': True,
                'kind': 'unsold',
                'player_id': player.id,
                'player_name': player.name or '',
                'display_seconds': display_secs,
                'tournament_id': tournament.id if tournament else False,
                'queue_remaining': queue_remaining,
            }
        return state

    @http.route(['/auction/bid_timer', '/<string:db_name>/auction/bid_timer'],
                type='http', auth='public', csrf=False, website=False)
    def bid_timer(self, db_name=None, player_id=None, tournament_id=None, **kw):
        payload = {'enabled': False}
        if db_name:
            with self._with_db(db_name) as ok:
                if ok:
                    payload = self._bid_timer_payload(player_id, tournament_id)
        else:
            payload = self._bid_timer_payload(player_id, tournament_id)
        return request.make_response(
            json.dumps(payload),
            headers=[('Content-Type', 'application/json')],
        )

    def _bid_timer_action(self, action, player_id=None, tournament_id=None):
        payload = self._bid_timer_payload(player_id, tournament_id)
        pid = payload.get('player_id')
        if not pid:
            return payload
        player = request.env['auction.team.player'].sudo().browse(pid)
        method = (
            'action_hold_owner_bid_timer'
            if action == 'hold'
            else 'action_resume_owner_bid_timer'
        )
        if not player.exists() or not hasattr(player, method):
            return payload
        try:
            state = getattr(player, method)()
        except Exception:
            _logger.exception('bid timer %s failed player=%s', action, pid)
            return payload
        if not isinstance(state, dict):
            return self._bid_timer_payload(pid, tournament_id)
        state = dict(state)
        state['player_id'] = player.id
        state['state'] = player.state or ''
        return state

    @http.route(
        ['/auction/bid_timer/hold', '/<string:db_name>/auction/bid_timer/hold'],
        type='http', auth='public', csrf=False, website=False,
        methods=['GET', 'POST'],
    )
    def bid_timer_hold(self, db_name=None, player_id=None, tournament_id=None, **kw):
        payload = {'enabled': False}
        if db_name:
            with self._with_db(db_name) as ok:
                if ok:
                    payload = self._bid_timer_action('hold', player_id, tournament_id)
        else:
            payload = self._bid_timer_action('hold', player_id, tournament_id)
        return request.make_response(
            json.dumps(payload),
            headers=[('Content-Type', 'application/json')],
        )

    @http.route(
        ['/auction/bid_timer/resume', '/<string:db_name>/auction/bid_timer/resume'],
        type='http', auth='public', csrf=False, website=False,
        methods=['GET', 'POST'],
    )
    def bid_timer_resume(self, db_name=None, player_id=None, tournament_id=None, **kw):
        payload = {'enabled': False}
        if db_name:
            with self._with_db(db_name) as ok:
                if ok:
                    payload = self._bid_timer_action('resume', player_id, tournament_id)
        else:
            payload = self._bid_timer_action('resume', player_id, tournament_id)
        return request.make_response(
            json.dumps(payload),
            headers=[('Content-Type', 'application/json')],
        )

    def _player_quick_data_payload(self, player_id):
        player = request.env['auction.team.player'].sudo().browse(player_id)
        if not player.exists():
            return {'error': 'not found'}

        # Tier min/max lockout: do not leave an unbidable player on stage.
        if player.all_active_teams_tier_blocked():
            player.clear_on_stage()
            tournament = player.tournament_id
            db = getattr(request, 'db', None) or getattr(request.session, 'db', None) or request.env.cr.dbname
            resume_url = self._display_auction_url(db, tournament)
            call_players = self._tier_lock_should_call_players(tournament)
            return {
                'error': 'tier_locked',
                'force_queue_empty': not call_players,
                'force_call_players': call_players,
                'message': (
                    'No team can bid on this player under current tier min/max rules. '
                    + (
                        'Opening Call Players so you can load the next tier…'
                        if call_players else
                        'Opening Auction Queue Empty…'
                    )
                ),
                'queue_empty_url': resume_url,
                'call_players_url': resume_url,
            }

        # Set on stage in the same DB transaction — projector sees the update immediately
        try:
            player.action_set_on_stage()
        except Exception as exc:
            _logger.exception(
                'action_set_on_stage failed for player %s', player_id
            )
            return {
                'error': 'stage_failed',
                'message': str(exc) or 'Could not put player on stage',
            }

        # Fast cached stage JPEG (sz=pj) — same path as projector thumbs.
        # Warm the worker cache so the drawer img request is a cache hit.
        db = getattr(request, 'db', None) or getattr(request.session, 'db', None) or ''
        try:
            warm_pj_stage_photo(request.env, player)
        except Exception:
            _logger.debug('warm drawer photo failed player=%s', player_id, exc_info=True)
        photo_url = _pj_player_photo_url(db, player, projector_size=True) if db else ''
        if not photo_url and _pj_has_binary(player, 'photo'):
            photo_url = '/web/image/auction.team.player/%d/photo' % player.id

        result = {
            'id': player.id,
            'sl_no': player.sl_no,
            'name': player.name or '',
            'role': player.role or '',
            'batting_style': player.batting_style or '',
            'bowling_style': player.bowling_style or '',
            'contact': player.contact or '',
            'masked_contact': player.masked_contact or '',
            'photo': '',
            'photo_url': photo_url,
            'state': player.state or '',
            'tier_id': [player.tier_id.id, player.tier_id.name] if player.tier_id else False,
            'tier_color': player.tier_color or '',
            'assigned_team_id': [player.assigned_team_id.id, player.assigned_team_id.name] if player.assigned_team_id else False,
            'team_logo': '',
            'team_logo_url': '',
            'team_name': '',
            'sold_points': 0,
            'base_price': int(player.effective_base_price or player.base_price or 0),
            'icon_player': bool(player.icon_player),
            'is_mystery': bool(player.tier_id and player.tier_id.mystery),
            'mystery_revealed': bool(player.mystery_revealed),
        }

        if player.state == 'sold' and player.assigned_team_id:
            result['team_name'] = player.assigned_team_id.name or ''
            if _pj_has_binary(player.assigned_team_id, 'logo'):
                if db:
                    result['team_logo_url'] = (
                        '/%s/auction/public/image/auction.team/%d/logo' % (
                            db, player.assigned_team_id.id))
                else:
                    result['team_logo_url'] = (
                        '/web/image/auction.team/%d/logo' % player.assigned_team_id.id)
            auction_line = request.env['auction.auction.player'].sudo().search(
                [('player_id', '=', player_id)], limit=1)
            result['sold_points'] = auction_line.points if auction_line else 0

        if hasattr(player, 'get_owner_bid_timer_state'):
            try:
                result['timer'] = player.get_owner_bid_timer_state()
            except Exception:
                result['timer'] = {'enabled': False}

        result.update(_football_display_payload(player))

        # Redact identity for unrevealed mystery players (drawer / projector sync)
        if result['is_mystery'] and not result['mystery_revealed']:
            result.update({
                'name': 'Mystery Player',
                'role': '???',
                'sl_no': 0,
                'photo': '',
                'photo_url': '',
                'batting_style': '',
                'bowling_style': '',
                'contact': '',
                'masked_contact': '',
                'icon_player': False,
                'dominant_position': '???',
                'preferred_foot': '',
                'secondary_positions': '',
                'age': '',
                'height': '',
                'weight': '',
                'work_rate': '',
                'blood_group': '',
                'mobile': '',
                'location': '',
                'use_other_attributes': False,
                'other_attributes': [],
                'playing_styles': [],
                'strengths': [],
                'badminton_category': '',
                'badminton_style': '',
                'skill_level': '',
                'preferred_hand': '',
                'kabaddi_role': '',
                'previous_club': '',
            })
            # Keep tier name hidden while locked (base price stays)
            if result.get('tier_id'):
                result['tier_id'] = [result['tier_id'][0], 'Mystery']
        return result

    @http.route('/<string:db_name>/auction/player_clear_stage/<int:player_id>',
                type='json', auth='none', website=False, csrf=False)
    def player_clear_stage_db(self, db_name, player_id):
        """Database-explicit clear-stage so the projector returns to waiting."""
        with self._with_db(db_name) as ok:
            if not ok:
                return {'error': 'not found'}
            player = request.env['auction.team.player'].sudo().browse(player_id)
            if not player.exists():
                return {'error': 'not found'}
            try:
                player.action_clear_stage()
            except Exception:
                _logger.exception(
                    'action_clear_stage failed for player %s', player_id
                )
                # Last resort: clear stage flag so projector can return to waiting
                try:
                    player.sudo().with_context(saas_skip_freeze=True).write(
                        {'is_on_stage': False}
                    )
                except Exception:
                    pass
            return {'success': True}

    @http.route('/auction/player_correction_teams/<int:player_id>', type='json', auth='user', website=True)
    def player_correction_teams(self, player_id):
        """Fast single-call replacement for get_all_teams_for_correction via callKw."""
        player = request.env['auction.team.player'].sudo().browse(player_id)
        if not player.exists():
            return []
        return player.get_all_teams_for_correction()

    @http.route('/auction/player_update_sale', type='json', auth='user', website=True)
    def player_update_sale(self, player_id, new_points, new_team_id):
        """Fast single-call replacement for action_update_sale via callKw."""
        player = request.env['auction.team.player'].browse(int(player_id))
        if not player.exists():
            return {'success': False, 'error': 'Player not found'}
        return player.action_update_sale(int(new_points), int(new_team_id))

    # @http.route('/auction/get_players_queue', type='http', auth='public', website=True)
    # def get_players_queue(self):
    #
    #     players = request.env['auction.team.player'].sudo().get_auction_players(
    #     )
    #
    #     result = [
    #         {'serial': p.serial_number}
    #         for p in players
    #     ]
    #
    #     return json.dumps(result)
    #history part
    @http.route('/live_updates', type='http', auth='public', website=True)
    def live_updates_page(self):
        tournament_id = self._resolve_tournament()
        return request.render('auction_module.live_updates_template', {'tournament': tournament_id})

    @http.route('/get_live_updates', type='json', auth='public')
    def get_live_updates(self):
        records = request.env['auction.history'].sudo().search([], order='create_date desc', limit=100)
        return [
            {
                'message': rec.message,
                'timestamp': rec.create_date.replace(tzinfo=pytz.utc).astimezone(pytz.timezone('Asia/Kolkata')).strftime('%d-%m-%Y %I:%M:%S %p'),
                'avatar_base64':rec.player_photo,
                'avatar_team':  rec.team_id and rec.team_id.logo or False,
                # 'author': rec.author
            }
            for rec in records
        ]

    @http.route(['''/auction/show/team/balance1'''], type='http', auth="public", website=True, sitemap=True)
    def auction_team_balance_test(self, **kwargs):
        auctions = request.env['auction.auction'].sudo().search([])
        tournament = auctions.mapped('tournament_id')
        # result = request.render("auction_module.auction_details_show", {'teams': auctions, 'tournament': tournament})
        data = json.dumps({'team_name': 'KCB Machismo', 'balance': 1000})
        headers = [('Content-Type', 'application/json'),
                   ('Cache-Control', 'no-store')]
        return request.make_response(data, headers)



    @http.route(['''/auction/show/team/balance'''], type='http', auth="none", website=False)
    def auction_team_balance_legacy(self, **kwargs):
        """Redirect legacy /auction/show/team/balance URL to the db-slug-based URL."""
        from odoo.http import db_monodb, db_list
        db_name = db_monodb(request.httprequest)
        if not db_name:
            # If multiple DBs exist, pick the first one
            dbs = db_list(force=True, httprequest=request.httprequest)
            if dbs:
                db_name = dbs[0]
            else:
                return self._not_found()
        
        with self._with_db(db_name) as ok:
            if not ok:
                return self._not_found()
            tournament = request.env['auction.tournament'].sudo().search([('active', '=', True)], limit=1)
            if tournament and tournament.slug:
                return werkzeug.utils.redirect('/{}/{}/auction/show/team/balance'.format(db_name, tournament.slug), 301)
        return self._not_found()

    @http.route(['''/<string:tournament_slug>/auction/show/team/balance'''], type='http', auth="none", website=False)
    def auction_team_balance_slug_legacy(self, tournament_slug, **kwargs):
        """Redirect old slug-only URL to db-prefixed URL."""
        from odoo.http import db_monodb, db_list
        db_name = db_monodb(request.httprequest)
        if not db_name:
            # If multiple DBs exist, pick the first one
            dbs = db_list(force=True, httprequest=request.httprequest)
            if dbs:
                db_name = dbs[0]
            else:
                return self._not_found()
        return werkzeug.utils.redirect('/{}/{}/auction/show/team/balance'.format(db_name, tournament_slug), 301)

    def _balance_auction_records(self, tournament):
        """Auctions for Bid Summary — ignore tournament-security scopes.

        Also match via team.tournament_id so rows still appear when
        ``auction.auction.tournament_id`` was left empty (common SaaS
        edge case after rules were set from a team list).
        """
        Auction = request.env['auction.auction'].sudo().with_context(
            auction_skip_tournament_security=True,
            active_test=True,
        )
        return Auction.search([
            '|',
            ('tournament_id', '=', tournament.id),
            ('team_id.tournament_id', '=', tournament.id),
        ])

    def _render_bid_summary_unavailable(self, db_name, tournament, reason='no_rules'):
        theme = tournament.player_display_template or 'vanilla'
        company = request.env['res.company'].sudo().search([], limit=1)
        return request.render('auction_module.bid_summary_unavailable', {
            'tournament': tournament,
            'theme': theme,
            'db_name': db_name,
            'res_company': company,
            'unavailable_reason': reason,
        }, lazy=False)

    def _render_team_balance(self, db_name, tournament, tournament_slug, **kwargs):
        """Shared Bid Summary renderer (HTML)."""
        auctions = self._balance_auction_records(tournament)
        if not auctions:
            return self._render_bid_summary_unavailable(
                db_name, tournament, reason='no_rules',
            )
        # Prefetch relations used by the balance page / max_call compute so
        # QWeb does not trigger per-team SQL while rendering list+grid+mobile.
        auctions.mapped('team_id')
        auctions.mapped('player_ids.tier_id')
        auctions.mapped('tier_limit_ids.tier_id')
        auctions.mapped('auction_bid_slab_ids')
        # Force max_call under the sudo/skip-security env before QWeb.
        for auction in auctions:
            auction.max_call
        theme = tournament.player_display_template or 'vanilla'
        access_type = 'internal' if request.session.uid else 'public'
        balance_template_map = {
            'pistah': 'auction_module.auction_details_show_pistah',
            'blueberry': 'auction_module.auction_details_show_blackberry',
        }
        template_ref = balance_template_map.get(theme, 'auction_module.auction_details_show')
        q = request.httprequest.args
        from_projector = (kwargs.get('from') or q.get('from') or '') == 'projector'
        mode = kwargs.get('mode') or q.get('mode') or (
            'light' if theme in ('lemon', 'strawberry', 'standard') else 'dark')
        if mode not in ('dark', 'light'):
            mode = 'dark'
        company = request.env['res.company'].sudo().search([], limit=1)
        slug = tournament_slug or tournament.slug or ''
        from odoo.addons.auction_module.services.auction_live_payload import (
            player_bucket_counts,
        )
        # View Tiers only when multiple non-icon tiers exist (single tier = no value).
        Tier = request.env['auction.player.tier'].sudo()
        non_icon_tier_ids = set(Tier.search([
            ('tournament_id', '=', tournament.id),
            ('is_an_icon_tier', '=', False),
        ]).ids)
        if len(non_icon_tier_ids) <= 1 and auctions:
            for tl in auctions.mapped('tier_limit_ids'):
                if tl.tier_id and not tl.tier_id.is_an_icon_tier:
                    non_icon_tier_ids.add(tl.tier_id.id)
        return request.render(template_ref, {
            'teams': auctions,
            'tournament': tournament,
            'type': access_type,
            'theme': theme,
            'db_name': db_name,
            'tournament_slug': slug,
            'from_projector': from_projector,
            'mode': mode,
            'res_company': company,
            'player_counts': player_bucket_counts(request.env, tournament),
            'show_tiers_btn': len(non_icon_tier_ids) > 1,
            'sse_enabled': request.env['ir.config_parameter'].sudo().get_param(
                'auction.sse.enabled', 'False'
            ) in ('True', 'true', '1'),
        }, lazy=False)

    @http.route(['''/<string:db_name>/<string:tournament_slug>/auction/show/team/balance'''], type='http', auth="none", website=False)
    def auction_team_balance(self, db_name, tournament_slug, **kwargs):
        with self._with_db(db_name) as ok:
            if not ok:
                return self._not_found()
            Tournament = request.env['auction.tournament'].sudo().with_context(
                auction_skip_tournament_security=True,
            )
            tournament = Tournament.search([('slug', '=', tournament_slug)], limit=1)
            if not tournament:
                return self._not_found()
            try:
                html = self._render_team_balance(
                    db_name, tournament, tournament_slug, **kwargs
                )
            except Exception:
                _logger.exception(
                    'Bid Summary render failed db=%s slug=%s', db_name, tournament_slug
                )
                return _http_response(
                    '<!DOCTYPE html><html><body style="font-family:system-ui;padding:24px">'
                    '<h2>Bid Summary unavailable</h2>'
                    '<p>Could not render the bid summary for this tournament. '
                    'Confirm auction rules are set, then refresh.</p>'
                    '</body></html>',
                    [
                        ('Content-Type', 'text/html; charset=utf-8'),
                        ('Cache-Control', 'private, max-age=0, must-revalidate'),
                    ],
                    status=500,
                )
        return request.make_response(html, [
            ('Content-Type', 'text/html; charset=utf-8'),
            ('Cache-Control', 'private, max-age=0, must-revalidate'),
            ('X-Frame-Options', 'SAMEORIGIN'),
        ])

    @http.route(['''/auction/show/team/balance/json'''], type='http', auth="none", website=False)
    def auction_team_balance_json_legacy(self, **kwargs):
        """Redirect legacy /auction/show/team/balance/json URL to the db-slug-based URL."""
        from odoo.http import db_monodb, db_list
        db_name = db_monodb(request.httprequest)
        if not db_name:
            # If multiple DBs exist, pick the first one
            dbs = db_list(force=True, httprequest=request.httprequest)
            if dbs:
                db_name = dbs[0]
            else:
                return self._not_found()
        
        with self._with_db(db_name) as ok:
            if not ok:
                return self._not_found()
            tournament = request.env['auction.tournament'].sudo().search([('active', '=', True)], limit=1)
            if tournament and tournament.slug:
                return werkzeug.utils.redirect('/{}/{}/auction/show/team/balance/json'.format(db_name, tournament.slug), 301)
        return self._not_found()

    @http.route(['''/<string:tournament_slug>/auction/show/team/balance/json'''], type='http', auth="none", website=False)
    def auction_team_balance_json_slug_legacy(self, tournament_slug, **kwargs):
        """Redirect old slug-only URL to db-prefixed URL."""
        from odoo.http import db_monodb, db_list
        db_name = db_monodb(request.httprequest)
        if not db_name:
            # If multiple DBs exist, pick the first one
            dbs = db_list(force=True, httprequest=request.httprequest)
            if dbs:
                db_name = dbs[0]
            else:
                return self._not_found()
        return werkzeug.utils.redirect('/{}/{}/auction/show/team/balance/json'.format(db_name, tournament_slug), 301)

    def _team_tier_breakdown(self, auction):
        """Per-tier recruited / max for Bid Summary View Tiers modal."""
        tiers = []
        if not auction or not auction.tier_limit_ids:
            return tiers
        for tl in auction.tier_limit_ids:
            tier = tl.tier_id
            if not tier or tier.is_an_icon_tier:
                continue
            recruited = sum(
                1 for line in auction.player_ids
                if line.player_id and line.player_id.tier_id
                and line.player_id.tier_id.id == tier.id
            )
            min_p = int(tl.min_players or 0)
            max_p = int(tl.max_players or 0)
            tiers.append({
                'id': tier.id,
                'name': tier.name or 'Tier',
                'color': tier.color or '#3498db',
                'count': recruited,
                'min': min_p,
                'max': max_p,
                'range': auction._format_tier_range_label(min_p, max_p),
            })
        return tiers

    def _minimal_team_squad_payload(self, db_name, tournament, team_id):
        """Live-board-style minimal squad for Bid Summary eye peek."""
        env = request.env
        team = env['auction.team'].sudo().browse(int(team_id))
        if not team.exists():
            return None
        auction = env['auction.auction'].sudo().search([
            ('tournament_id', '=', tournament.id),
            ('team_id', '=', team.id),
        ], limit=1)
        if not auction:
            return None

        def pub_img(model, record_id, field):
            return '/%s/auction/public/image/%s/%d/%s' % (db_name, model, record_id, field)

        is_football = (tournament.tournament_type == 'football')
        players_payload = []
        for line in auction.player_ids:
            if not line.player_id:
                continue
            p = line.player_id
            pos_code = ''
            pos_name = ''
            if is_football and p.dominant_position_id:
                pos_code = (p.dominant_position_id.code or '').strip().upper()
                pos_name = p.dominant_position_id.name or ''
                if not pos_code and pos_name:
                    parts = [w for w in pos_name.replace('-', ' ').split() if w]
                    pos_code = ''.join(w[0] for w in parts).upper()[:3]
            entry = {
                'name': p.name or '',
                'photo_url': pub_img('auction.team.player', p.id, 'photo') if p.photo else '',
                'role': p.role or '',
                'position_code': pos_code,
                'position_name': pos_name,
                'points': line.points,
            }
            if p.tier_id and p.tier_id.mystery and not p.mystery_revealed:
                entry.update({
                    'name': '???',
                    'photo_url': '/auction_module/static/img/default_icon.png',
                    'role': '???',
                    'position_code': '?',
                    'position_name': '???',
                })
            players_payload.append(entry)

        return {
            'id': team.id,
            'name': team.name or '',
            'logo_url': pub_img('auction.team', team.id, 'logo') if team.logo else '',
            'remaining_points': auction.remaining_points,
            'manager': team.manager or auction.manager or '',
            'players': players_payload,
            'tiers': self._team_tier_breakdown(auction),
        }

    @http.route(
        ['/<string:db_name>/<string:tournament_slug>/auction/team/<int:team_id>/squad/json'],
        type='http', auth='none', website=False, csrf=False,
    )
    def auction_team_squad_json(self, db_name, tournament_slug, team_id, **kwargs):
        """Minimal squad JSON for Bid Summary eye button (same shape as live board)."""
        with self._with_db(db_name) as ok:
            if not ok:
                return _http_response(
                    json.dumps({'error': 'unknown database'}),
                    headers=[('Content-Type', 'application/json')],
                    status=404,
                )
            Tournament = request.env['auction.tournament'].sudo().with_context(
                auction_skip_tournament_security=True,
            )
            tournament = Tournament.search([('slug', '=', tournament_slug)], limit=1)
            if not tournament:
                return _http_response(
                    json.dumps({'error': 'tournament not found'}),
                    headers=[('Content-Type', 'application/json')],
                    status=404,
                )
            payload = self._minimal_team_squad_payload(db_name, tournament, team_id)
            if not payload:
                return _http_response(
                    json.dumps({'error': 'team not found'}),
                    headers=[('Content-Type', 'application/json')],
                    status=404,
                )
            return request.make_response(
                json.dumps(payload),
                headers=[
                    ('Content-Type', 'application/json'),
                    ('Cache-Control', 'no-store'),
                ],
            )

    @http.route(['''/<string:db_name>/<string:tournament_slug>/auction/show/team/balance/json'''], type='http', auth="none", website=False)
    def auction_team_balance_json(self, db_name, tournament_slug, **kwargs):
        with self._with_db(db_name) as ok:
            if not ok:
                return request.make_response(
                    json.dumps({'error': 'unknown database'}),
                    headers=[('Content-Type', 'application/json')]
                )
            Tournament = request.env['auction.tournament'].sudo().with_context(
                auction_skip_tournament_security=True,
            )
            tournament = Tournament.search([('slug', '=', tournament_slug)], limit=1)
            if not tournament:
                return request.make_response(
                    json.dumps({'error': 'tournament not found'}),
                    headers=[('Content-Type', 'application/json')]
                )
            from odoo.addons.auction_module.services.auction_live_snapshot_service import (
                get_or_rebuild_snapshot,
            )
            payload = get_or_rebuild_snapshot(request.env, tournament, 'bal') or {'teams': []}
            data = json.dumps(payload)
        headers = [('Content-Type', 'application/json'), ('Cache-Control', 'max-age=3')]
        return request.make_response(data, headers)

    @http.route(
        ['/<string:db_name>/<string:tournament_slug>/auction/squad'],
        type='http', auth='none', website=False,
    )
    def auction_squad_screen(self, db_name, tournament_slug, **kwargs):
        """Full-screen squad board. Live updates come from the balance Redis socket."""
        with self._with_db(db_name) as ok:
            if not ok:
                return self._not_found()
            Tournament = request.env['auction.tournament'].sudo().with_context(
                auction_skip_tournament_security=True,
            )
            tournament = Tournament.search([('slug', '=', tournament_slug)], limit=1)
            if not tournament:
                return self._not_found()
            try:
                from odoo.addons.auction_module.services.auction_live_snapshot_service import (
                    get_or_rebuild_snapshot,
                )
                get_or_rebuild_snapshot(request.env, tournament, 'bal')
            except Exception:
                _logger.debug('squad view snapshot warm failed', exc_info=True)
            desc = (tournament.description or '').strip()
            edition = desc if desc and len(desc) <= 32 else ''
            logo_url = ''
            if tournament.with_context(bin_size=True).logo:
                logo_url = '/%s/auction/public/image/auction.tournament/%s/logo' % (
                    db_name, tournament.id,
                )
            sse_enabled = request.env['ir.config_parameter'].sudo().get_param(
                'auction.sse.enabled', 'False'
            ) in ('True', 'true', '1')
            html = request.render('auction_module.auction_squad_screen', {
                'tournament': tournament,
                'db_name': db_name,
                'tournament_slug': tournament_slug,
                'edition': edition,
                'logo_url': logo_url,
                'sse_enabled': sse_enabled,
            }, lazy=False)
        return request.make_response(html, [
            ('Content-Type', 'text/html; charset=utf-8'),
            ('Cache-Control', 'private, max-age=0, must-revalidate'),
            ('X-Frame-Options', 'SAMEORIGIN'),
        ])

    @http.route(
        ['/<string:db_name>/<string:tournament_slug>/auction/show/team/balance/players.json'],
        type='http', auth='none', website=False,
    )
    def auction_team_balance_players_json(self, db_name, tournament_slug, **kwargs):
        """Paginated Sold / Unsold / In-auction players for Bid Summary boards."""
        with self._with_db(db_name) as ok:
            if not ok:
                return _http_response(
                    json.dumps({'error': 'unknown database'}),
                    headers=[('Content-Type', 'application/json')],
                    status=404,
                )
            Tournament = request.env['auction.tournament'].sudo().with_context(
                auction_skip_tournament_security=True,
            )
            tournament = Tournament.search([('slug', '=', tournament_slug)], limit=1)
            if not tournament:
                return _http_response(
                    json.dumps({'error': 'tournament not found'}),
                    headers=[('Content-Type', 'application/json')],
                    status=404,
                )
            from odoo.addons.auction_module.services.auction_live_snapshot_service import (
                get_or_rebuild_snapshot,
            )
            from odoo.addons.auction_module.services.auction_live_payload import (
                slice_balance_players,
            )
            snap = get_or_rebuild_snapshot(request.env, tournament, 'bal') or {}
            payload = slice_balance_players(
                snap,
                kwargs.get('bucket') or 'sold',
                offset=kwargs.get('offset') or 0,
                limit=kwargs.get('limit') or 100,
                team_id=kwargs.get('team_id'),
                query=kwargs.get('q') or kwargs.get('query') or '',
            )
            data = json.dumps(payload)
        return request.make_response(data, [
            ('Content-Type', 'application/json'),
            ('Cache-Control', 'private, max-age=0, must-revalidate'),
        ])

    def _tournament_all_squads_full(self, tournament):
        """True when every team in the tournament has a full squad (no slots left)."""
        if not tournament:
            return False
        auctions = request.env['auction.auction'].sudo().search([
            ('tournament_id', '=', tournament.id),
        ])
        if not auctions:
            return False
        return all((auc.remaining_players_count or 0) <= 0 for auc in auctions)

    def _tournament_has_callable_pool(self, tournament):
        """True when Draft or Unsold players remain to call onto the stage."""
        if not tournament:
            return False
        Player = request.env['auction.team.player'].sudo().with_context(active_test=False)
        t_domain = [('tournament_id', '=', tournament.id)]
        return bool(
            Player.search_count(t_domain + [('state', '=', 'draft')])
            or Player.search_count(t_domain + [('state', '=', 'unsold')])
        )

    def _tier_lock_should_call_players(self, tournament):
        """Tier-blocked In-Auction pool → Call Players when more tiers can still be loaded.

        Example: Allrounder min filled so more allrounders are unbuyable, but Batter
        draft players remain and squads still have slots — open Call Players, not
        Mark as Unsold. When squads are full or nothing is left to call, use Queue Empty.
        """
        if not tournament:
            return False
        if self._tournament_all_squads_full(tournament):
            return False
        return self._tournament_has_callable_pool(tournament)

    def _display_auction_queue_empty_preview(
            self, force_queue_empty=False, queue_empty_url='',
            force_call_players=False):
        """Tiny HTML for preview=1 when nobody is left In Auction.

        Prefetch during the sold countdown must not render the full Resume /
        Thank You page — that work belongs on the real navigation after the
        overlay duration.

        ``force_queue_empty`` / ``force_call_players`` tell the operator UI to
        leave the stuck card for the resume screen (Call Players or Mark Unsold).
        """
        attrs = ['data-auction-queue="empty"']
        if force_queue_empty or force_call_players:
            if force_call_players:
                attrs.append('data-force-call-players="1"')
            if force_queue_empty:
                attrs.append('data-force-queue-empty="1"')
            if queue_empty_url:
                safe = (
                    queue_empty_url
                    .replace('&', '&amp;')
                    .replace('"', '&quot;')
                    .replace('<', '')
                    .replace('>', '')
                )
                attrs.append('data-queue-empty-url="%s"' % safe)
                if force_call_players:
                    attrs.append('data-call-players-url="%s"' % safe)
        return (
            '<!DOCTYPE html><html><body %s></body></html>' % ' '.join(attrs)
        )

    def _display_auction_url(self, db_name, tournament):
        """Operator display_auction URL (resolves to next player or Queue Empty)."""
        db = db_name or request.env.cr.dbname
        if tournament and tournament.slug:
            return '/%s/auction/display_auction/%s/' % (db, tournament.slug)
        return '/%s/auction/display_auction/' % db

    def _stuck_auction_queue_response(self, tournament, db_name, auction_ids=None, preview=False):
        """Resume when remaining In-Auction players are unbuyable under tier rules.

        - Squads still have room + Draft/Unsold left → Call Players (pick next tier).
        - Squads full, or nothing left to call → Auction Queue Empty / Mark as Unsold.
        """
        if not tournament:
            return None
        empty_url = self._display_auction_url(db_name, tournament)
        call_players = self._tier_lock_should_call_players(tournament)
        if preview:
            return request.make_response(
                self._display_auction_queue_empty_preview(
                    force_queue_empty=not call_players,
                    force_call_players=call_players,
                    queue_empty_url=empty_url,
                ),
                [('Content-Type', 'text/html; charset=utf-8')],
            )
        PlayerActive = request.env['auction.team.player'].sudo()
        Player = PlayerActive.with_context(active_test=False)
        t_domain = [('tournament_id', '=', tournament.id)]
        if auction_ids is None:
            auction_ids = request.env['auction.auction'].sudo().search(t_domain)
        theme = tournament.player_display_template or 'vanilla'
        sold_count = Player.search_count(t_domain + [('state', '=', 'sold')])
        draft_count = Player.search_count(t_domain + [('state', '=', 'draft')])
        unsold_count = Player.search_count(t_domain + [('state', '=', 'unsold')])
        draft_players = Player.search(
            t_domain + [('state', '=', 'draft')],
            order='sl_no asc, name asc',
        )
        unsold_players = Player.search(
            t_domain + [('state', '=', 'unsold')],
            order='sl_no asc, name asc',
        )
        auction_players = PlayerActive.search(
            t_domain + [('state', '=', 'auction')] + PlayerActive._auction_candidate_domain(),
            order='sl_no asc, name asc',
        )
        stalled_players, live_auction = self._resume_split_stalled_players(
            tournament, auction_players,
        )
        # Squads still have room + stalled In-Auction → same Call Players layout
        # so operators can Back to Draft / Mark Unsold even with an empty draft pool.
        if (
            not call_players
            and stalled_players
            and not self._tournament_all_squads_full(tournament)
        ):
            call_players = True
        # Call Players: only offer Draft/Unsold in tiers teams can still take
        # (e.g. hide Bowler when remaining slots are reserved for Batter mins).
        if call_players:
            draft_players = self._resume_filter_callable_players(tournament, draft_players)
            unsold_players = self._resume_filter_callable_players(tournament, unsold_players)
            draft_count = len(draft_players)
            unsold_count = len(unsold_players)
        # No In-Auction left → normal empty-queue resume / thank-you path via redirect.
        if not auction_players and not call_players:
            return werkzeug.utils.redirect(empty_url, 302)
        # Call Players: still open resume even if the In-Auction pool is empty
        # (all blocked players were cleared) but Draft/Unsold remain.
        if not auction_players and call_players:
            auction_players = PlayerActive.browse()
            stalled_players = PlayerActive.browse()
            live_auction = PlayerActive.browse()
        tiers = self._resume_tiers(
            tournament,
            draft_players | unsold_players | stalled_players | live_auction,
            callable_only=bool(call_players),
        )
        html = self._render_auction_resume(
            tournament, db_name, theme, auction_ids,
            draft_players, unsold_players,
            # Squads-full UI lists everyone still In Auction; Call Players
            # keeps buyable ones aside and shows unbuyable ones as Stalled.
            auction_players if not call_players else live_auction,
            draft_count, unsold_count, sold_count,
            len(auction_players) if not call_players else len(live_auction),
            tiers, squads_full=not call_players,
            stalled_players=stalled_players if call_players else PlayerActive.browse(),
        )
        return request.make_response(
            html, [('Content-Type', 'text/html; charset=utf-8')]
        )

    def _tournament_active_auctions(self, tournament):
        """Auctions that still have squad slots and purse left."""
        if not tournament:
            return request.env['auction.auction'].sudo().browse()
        auctions = request.env['auction.auction'].sudo().search([
            ('tournament_id', '=', tournament.id),
        ])
        return auctions.filtered(
            lambda a: (a.remaining_players_count or 0) > 0 and (a.remaining_points or 0) > 0
        )

    def _tier_callable_by_any_team(self, tournament, tier_id):
        """True if at least one active team can still take one more of ``tier_id``."""
        if not tournament or not tier_id:
            return True
        for auction in self._tournament_active_auctions(tournament):
            if not auction.tier_add_block_reason(tier_id):
                return True
        return False

    def _resume_callable_tier_ids(self, tournament):
        """Tier ids that at least one team can still recruit under min/max rules."""
        Tier = request.env['auction.player.tier'].sudo()
        if not tournament:
            return set()
        tiers = Tier.search([
            ('tournament_id', '=', tournament.id),
            ('is_an_icon_tier', '=', False),
        ])
        return {
            tier.id for tier in tiers
            if self._tier_callable_by_any_team(tournament, tier.id)
        }

    def _resume_filter_callable_players(self, tournament, players):
        """Keep Draft/Unsold players whose tier can still be recruited."""
        if not players:
            return players
        callable_ids = self._resume_callable_tier_ids(tournament)
        return players.filtered(
            lambda p: (
                not p.tier_id
                or p.tier_id.is_an_icon_tier
                or p.tier_id.id in callable_ids
            )
        )

    def _resume_split_stalled_players(self, tournament, auction_players):
        """Split In-Auction into stalled (nobody can buy) vs still buyable."""
        Player = request.env['auction.team.player'].sudo()
        if not auction_players:
            return Player.browse(), Player.browse()
        stalled_ids = []
        live_ids = []
        for player in auction_players:
            if player.any_team_can_take():
                live_ids.append(player.id)
            else:
                stalled_ids.append(player.id)
        return Player.browse(stalled_ids), Player.browse(live_ids)

    def _resume_tiers(self, tournament, players, callable_only=False):
        """Tiers offered on the resume screen. Icon Tier is not a choice here."""
        Tier = request.env['auction.player.tier'].sudo()
        tiers = Tier.browse()
        if tournament:
            tiers = Tier.search([
                ('tournament_id', '=', tournament.id),
                ('is_an_icon_tier', '=', False),
            ], order='name asc')
        if not tiers:
            tiers = players.mapped('tier_id').filtered(
                lambda tier: tier and not tier.is_an_icon_tier
            )
        if callable_only and tournament:
            callable_ids = self._resume_callable_tier_ids(tournament)
            tiers = tiers.filtered(lambda t: t.id in callable_ids)
        return tiers

    def _render_auction_resume(self, tournament, db_name, theme, auction_ids,
                               draft_players, unsold_players, auction_players,
                               draft_count, unsold_count, sold_count, auction_count,
                               tiers, squads_full=False, stalled_players=None):
        Player = request.env['auction.team.player'].sudo()
        stalled_players = stalled_players if stalled_players is not None else Player.browse()
        return request.render('auction_module.auction_resume_template', {
            'tournament': tournament,
            'theme': theme,
            'db_name': db_name,
            'draft_players': draft_players,
            'unsold_players': unsold_players,
            'auction_players': auction_players,
            'stalled_players': stalled_players,
            'draft_count': draft_count,
            'unsold_count': unsold_count,
            'sold_count': sold_count,
            'auction_count': auction_count,
            'stalled_count': len(stalled_players),
            'auction_ids': auction_ids,
            'tiers': tiers,
            'squads_full': bool(squads_full),
        }, lazy=False)

    def _display_auction_thank_you_response(self, tournament, db_name):
        """Thank You screen after Declare Auction Complete, or when nothing is left to call."""
        auction_ids = request.env['auction.auction'].sudo().search(
            [('tournament_id', '=', tournament.id)] if tournament else []
        )
        theme = tournament.player_display_template if tournament else 'vanilla'
        Player = request.env['auction.team.player'].sudo().with_context(active_test=False)
        t_domain = [('tournament_id', '=', tournament.id)] if tournament else [('id', '=', False)]
        sold_count = Player.search_count(t_domain + [('state', '=', 'sold')])
        draft_count = Player.search_count(t_domain + [('state', '=', 'draft')])
        unsold_count = Player.search_count(t_domain + [('state', '=', 'unsold')])
        teams_payload = []
        for auc in auction_ids:
            team = auc.team_id
            logo_url = ''
            if team and team.logo and db_name:
                logo_url = '/%s/auction/public/image/auction.team/%d/logo' % (db_name, team.id)
            players_payload = []
            for line in auc.player_ids:
                p = line.player_id
                if not p:
                    continue
                photo_url = ''
                if p.photo and db_name:
                    photo_url = '/%s/auction/public/image/auction.team.player/%d/photo' % (db_name, p.id)
                role = p.role or ''
                if tournament and tournament.tournament_type == 'football' and p.dominant_position_id:
                    role = p.dominant_position_id.name or role
                players_payload.append({
                    'name': p.name or '',
                    'role': role,
                    'points': line.points or 0,
                    'photo_url': photo_url,
                    'tier': p.tier_id.name if p.tier_id else '',
                    'icon': bool(p.icon_player),
                })
            teams_payload.append({
                'id': auc.id,
                'name': team.name if team else 'Team',
                'logo_url': logo_url,
                'manager': (team.manager if team else '') or '',
                'player_count': len(players_payload),
                'spent': (auc.total_point or 0) - (auc.remaining_points or 0),
                'remaining': auc.remaining_points or 0,
                'total_point': auc.total_point or 0,
                'players': players_payload,
            })
        html = request.render("auction_module.thank_you_template", {
            'tournament': tournament,
            'theme': theme,
            'auction_ids': auction_ids,
            'sold_count': sold_count,
            'draft_count': draft_count,
            'unsold_count': unsold_count,
            'db_name': db_name,
            'teams_payload': teams_payload,
            'teams_json': json.dumps(teams_payload),
            'can_reopen': bool(draft_count or unsold_count),
        }, lazy=False)
        return request.make_response(html, [('Content-Type', 'text/html; charset=utf-8')])

    def _resume_mark_auction_unsold(self, tournament, players=None):
        """Mark In-Auction players as unsold (squads-full or stalled exit path)."""
        Player = request.env['auction.team.player'].sudo()
        if players is None:
            players = Player.search(
                [
                    ('tournament_id', '=', tournament.id),
                    ('state', '=', 'auction'),
                ] + Player._auction_candidate_domain()
            )
        else:
            players = players.exists().filtered(
                lambda p: p.tournament_id.id == tournament.id and p.state == 'auction'
            )
        if not players:
            return players
        for player in players:
            player.write({'state': 'unsold', 'is_on_stage': False})
            message = (player.name or 'Player') + ' is Unsold!'
            player.create_unsold_auction_history(
                message,
                tournament_id=tournament.id,
                player=player,
            )
        tournament.sudo().write({
            'stamp_player_id': False,
            'stamp_state': False,
            'stamp_expires_at': False,
        })
        return players

    @http.route(['''/auction/display_auction/'''], type='http', auth="none", website=False, sitemap=False)
    def display_auction_legacy(self, **kwargs):
        """Redirect legacy URL to db-prefixed URL, preserving ?t= tournament slug."""
        from odoo.http import db_monodb, db_list
        db_name = db_monodb(request.httprequest)
        if not db_name:
            # If multiple DBs exist, pick the first one
            dbs = db_list(force=True, httprequest=request.httprequest)
            if dbs:
                db_name = dbs[0]
            else:
                return self._not_found()
        slug = kwargs.get('t', '')
        target = '/{}/auction/display_auction/{}'.format(db_name, slug + '/' if slug else '')
        return werkzeug.utils.redirect(target, 301)

    @http.route([
        '''/<string:db_name>/auction/display_auction/''',
        '''/<string:db_name>/auction/display_auction/<string:tournament_slug>/''',
    ], type='http', auth="none", website=False, sitemap=False)
    def display_auction(self, db_name, tournament_slug=None, **kwargs):
        denied = self._require_login(db_name, 'Player Showcase')
        if denied:
            return denied
        with self._with_db(db_name) as ok:
            if not ok:
                return self._not_found()
            # Resolve tournament: prefer slug in URL, fall back to active flag (legacy)
            if tournament_slug:
                tournament_id = request.env['auction.tournament'].sudo().search(
                    [('slug', '=', tournament_slug)], limit=1
                )
            else:
                tournament_id = request.env['auction.tournament'].sudo().search(
                    [('active', '=', True)], limit=1
                )
            if tournament_id and not self._tournament_auction_rules_ready(tournament_id):
                return self._auction_rules_required_page(tournament_id, db_name=db_name)
            exclude_id = kwargs.get('exclude', 0)
            preview = str(kwargs.get('preview', '') or '') in ('1', 'true', 'True')
            # Declare Complete must win over leftover In-Auction players.
            # Otherwise display_auction stages the next card and Live stays on.
            if tournament_id and tournament_id.auction_declared_complete:
                if preview:
                    return request.make_response(
                        self._display_auction_queue_empty_preview(),
                        [('Content-Type', 'text/html; charset=utf-8')],
                    )
                return self._display_auction_thank_you_response(tournament_id, db_name)
            # Opening Player Showcase / display_auction must take the projector
            # back to the live player — do not leave a prior pool/fixture board up.
            # Skip for preview=1 prefetch so we do not flicker the board mid-countdown.
            if tournament_id and not preview:
                tournament_id.action_dismiss_projector_board()

            auction_ids = request.env['auction.auction'].sudo().search(
                [('tournament_id', '=', tournament_id.id)] if tournament_id else []
            )
            all_squads_full = self._tournament_all_squads_full(tournament_id)
            PlayerActive = request.env['auction.team.player'].sudo()
            t_domain_active = (
                [('tournament_id', '=', tournament_id.id)] if tournament_id else [('id', '=', False)]
            )
            auction_queue_count = PlayerActive.search_count(
                t_domain_active + [('state', '=', 'auction')] + PlayerActive._auction_candidate_domain()
            )

            # All squads full but players still In Auction → Auction Queue Empty
            # resume with bulk-unsold (do not keep presenting unbuyable players).
            if tournament_id and all_squads_full and auction_queue_count > 0:
                stuck = self._stuck_auction_queue_response(
                    tournament_id, db_name, auction_ids=auction_ids, preview=preview,
                )
                if stuck:
                    return stuck

            # If no explicit "next player" request, resume the player already on stage
            if not exclude_id:
                on_stage_domain = [('is_on_stage', '=', True), ('state', '=', 'auction')]
                if tournament_id:
                    on_stage_domain.append(('tournament_id', '=', tournament_id.id))
                player = request.env['auction.team.player'].sudo().search(on_stage_domain, limit=1)
                if player and player._kept_out_of_auction():
                    player = None
            else:
                player = None

            # On-stage player nobody can buy (tier mins) → clear and pick another.
            if player and player.all_active_teams_tier_blocked():
                player.clear_on_stage()
                player = None

            # No on-stage player (or caller wants next) → pick one.
            # preview=1 (prefetch during countdown) must not flip is_on_stage
            # so the projector keeps showing the current player until commit.
            if not player:
                player = request.env['auction.team.player'].sudo().get_random_player(
                    exclude_id=exclude_id,
                    tournament_id=tournament_id,
                    commit_stage=not preview,
                )
            if player:
                if player.all_active_teams_tier_blocked():
                    player.clear_on_stage()
                    player = None
            if player:
                chosen = tournament_id.player_display_template if tournament_id else 'vanilla'
                template_ref = DISPLAY_AUCTION_TEMPLATES.get(
                    normalize_card_theme(chosen), 'auction_module.player_template_new')
                # Always use the themed presentation (Sold / Unsold / Next Player).
                # Football attributes are already rendered inside those themes —
                # do not swap to player_template_football (card-only, no controls).
                html = request.render(template_ref, {
                    'player': player,
                    'tournament': tournament_id,
                    'auction_ids': auction_ids,
                    'db_name': db_name,
                    'res_company': request.env['res.company'].sudo().search([], limit=1),
                    'photo_focus_uri': self._player_stage_photo_uri(player),
                }, lazy=False)
            else:
                # Pool still has In-Auction players, but none are buyable under
                # current tier min/max — Call Players (next tier) or Queue Empty.
                if tournament_id and auction_queue_count > 0:
                    stuck = self._stuck_auction_queue_response(
                        tournament_id, db_name, auction_ids=auction_ids, preview=preview,
                    )
                    if stuck:
                        return stuck
                theme = tournament_id.player_display_template if tournament_id else 'vanilla'
                t_domain = [('tournament_id', '=', tournament_id.id)] if tournament_id else [('id', '=', False)]
                # active_test=False so archived players still count for routing decisions
                Player = request.env['auction.team.player'].sudo().with_context(active_test=False)
                sold_count = Player.search_count(t_domain + [('state', '=', 'sold')])
                draft_count = Player.search_count(t_domain + [('state', '=', 'draft')])
                unsold_count = Player.search_count(t_domain + [('state', '=', 'unsold')])
                auction_count = PlayerActive.search_count(
                    t_domain + [('state', '=', 'auction')] + PlayerActive._auction_candidate_domain()
                )
                declared_done = bool(tournament_id and tournament_id.auction_declared_complete)
                if auction_count:
                    player = PlayerActive.get_random_player(
                        tournament_id=tournament_id,
                        commit_stage=not preview,
                    )
                    if player and not player.all_active_teams_tier_blocked():
                        _picked = tournament_id.player_display_template if tournament_id else 'vanilla'
                        html = request.render(
                            DISPLAY_AUCTION_TEMPLATES.get(
                                normalize_card_theme(_picked), 'auction_module.player_template_new'),
                            {
                                'player': player,
                                'tournament': tournament_id,
                                'auction_ids': auction_ids,
                                'db_name': db_name,
                                'res_company': request.env['res.company'].sudo().search([], limit=1),
                                'photo_focus_uri': self._player_stage_photo_uri(player),
                            },
                            lazy=False,
                        )
                        return request.make_response(
                            html, [('Content-Type', 'text/html; charset=utf-8')]
                        )
                    if player:
                        player.clear_on_stage()
                    if tournament_id:
                        stuck = self._stuck_auction_queue_response(
                            tournament_id, db_name, auction_ids=auction_ids, preview=preview,
                        )
                        if stuck:
                            return stuck

                if preview:
                    return request.make_response(
                        self._display_auction_queue_empty_preview(),
                        [('Content-Type', 'text/html; charset=utf-8')],
                    )

                def _thank_you_html():
                    teams_payload = []
                    for auc in auction_ids:
                        team = auc.team_id
                        logo_url = ''
                        if team and team.logo and db_name:
                            logo_url = '/%s/auction/public/image/auction.team/%d/logo' % (db_name, team.id)
                        players_payload = []
                        for line in auc.player_ids:
                            p = line.player_id
                            if not p:
                                continue
                            photo_url = ''
                            if p.photo and db_name:
                                photo_url = '/%s/auction/public/image/auction.team.player/%d/photo' % (db_name, p.id)
                            role = p.role or ''
                            if tournament_id and tournament_id.tournament_type == 'football' and p.dominant_position_id:
                                role = p.dominant_position_id.name or role
                            players_payload.append({
                                'name': p.name or '',
                                'role': role,
                                'points': line.points or 0,
                                'photo_url': photo_url,
                                'tier': p.tier_id.name if p.tier_id else '',
                                'icon': bool(p.icon_player),
                            })
                        teams_payload.append({
                            'id': auc.id,
                            'name': team.name if team else 'Team',
                            'logo_url': logo_url,
                            'manager': (team.manager if team else '') or '',
                            'player_count': len(players_payload),
                            'spent': (auc.total_point or 0) - (auc.remaining_points or 0),
                            'remaining': auc.remaining_points or 0,
                            'total_point': auc.total_point or 0,
                            'players': players_payload,
                        })
                    return request.render("auction_module.thank_you_template", {
                        'tournament': tournament_id,
                        'theme': theme,
                        'auction_ids': auction_ids,
                        'sold_count': sold_count,
                        'draft_count': draft_count,
                        'unsold_count': unsold_count,
                        'db_name': db_name,
                        'teams_payload': teams_payload,
                        'teams_json': json.dumps(teams_payload),
                        'can_reopen': bool(draft_count or unsold_count),
                    }, lazy=False)

                # Routing (In-Auction queue empty):
                # - Declared complete → Thank You
                # - Any Draft or Unsold left → Resume (operator can open them)
                # - Sold only (nothing left to open) → Thank You
                # - No players at all → Welcome
                if declared_done:
                    html = _thank_you_html()
                elif draft_count > 0 or unsold_count > 0:
                    draft_players = Player.search(
                        t_domain + [('state', '=', 'draft')],
                        order='sl_no asc, name asc',
                    )
                    unsold_players = Player.search(
                        t_domain + [('state', '=', 'unsold')],
                        order='sl_no asc, name asc',
                    )
                    auction_left = PlayerActive.search(
                        t_domain + [('state', '=', 'auction')]
                        + PlayerActive._auction_candidate_domain(),
                        order='sl_no asc, name asc',
                    )
                    stalled_players, live_auction = self._resume_split_stalled_players(
                        tournament_id, auction_left,
                    )
                    draft_players = self._resume_filter_callable_players(
                        tournament_id, draft_players,
                    )
                    unsold_players = self._resume_filter_callable_players(
                        tournament_id, unsold_players,
                    )
                    tiers = self._resume_tiers(
                        tournament_id,
                        draft_players | unsold_players | stalled_players,
                        callable_only=True,
                    )
                    html = self._render_auction_resume(
                        tournament_id, db_name, theme, auction_ids,
                        draft_players, unsold_players, live_auction,
                        len(draft_players), len(unsold_players), sold_count,
                        len(live_auction),
                        tiers, squads_full=False,
                        stalled_players=stalled_players,
                    )
                elif sold_count:
                    html = _thank_you_html()
                else:
                    html = request.render("auction_module.welcome_message_template", {
                        'tournament': tournament_id,
                        'theme': theme,
                        'db_name': db_name,
                    }, lazy=False)
        return request.make_response(html, [('Content-Type', 'text/html; charset=utf-8')])

    def _resume_resolve_tournament(self, db_name, tournament_slug):
        """Resolve tournament inside an already-opened db context."""
        if not tournament_slug:
            return request.env['auction.tournament'].sudo().browse()
        return request.env['auction.tournament'].sudo().search(
            [('slug', '=', tournament_slug)], limit=1
        )

    def _resume_parse_player_ids(self):
        """Accept player ids from form field, query string, or JSON body."""
        import json as _json
        ids = []
        values = request.httprequest.values
        # Repeated fields or single comma-separated value
        raw_list = values.getlist('player_ids') if hasattr(values, 'getlist') else []
        if not raw_list:
            raw = values.get('player_ids') or request.params.get('player_ids')
            if raw not in (None, False, ''):
                raw_list = [raw]
        for item in raw_list:
            ids.extend(str(item).split(','))
        if not ids:
            try:
                body = request.httprequest.get_data(as_text=True) or ''
                if body.strip().startswith('{'):
                    data = _json.loads(body)
                    for item in (data.get('player_ids') or []):
                        ids.append(str(item))
            except Exception:
                pass
        out = []
        for x in ids:
            x = str(x).strip()
            if x.isdigit():
                out.append(int(x))
        return out

    def _resume_open_players(self, tournament, player_ids):
        """Move draft/unsold players to auction and stage the next presentation player.

        Skips tiers no active team can still take (min/max squad-slot rules), so
        calling Bowlers cannot empty the Draft count while leaving them stalled.
        """
        Player = request.env['auction.team.player'].sudo()
        players = Player.browse(player_ids).exists().filtered(
            lambda p: p.tournament_id.id == tournament.id
            and not p._kept_out_of_auction()
            and p.state in ('draft', 'unsold')
        )
        players = self._resume_filter_callable_players(tournament, players)
        if not players:
            return players
        # Direct write — avoid notify_success (breaks on auth=none / public env)
        players.write({'state': 'auction'})
        tournament.sudo().write({
            'auction_declared_complete': False,
            'live_board_active': True,
        })
        # Put a player on stage so display_auction shows the presentation immediately
        try:
            Player.get_random_player(tournament_id=tournament)
        except Exception:
            pass
        return players

    def _resume_stalled_players(self, tournament):
        """In-Auction players no active team can buy under current tier rules."""
        Player = request.env['auction.team.player'].sudo()
        if not tournament:
            return Player.browse()
        auction_players = Player.search(
            [
                ('tournament_id', '=', tournament.id),
                ('state', '=', 'auction'),
            ] + Player._auction_candidate_domain(),
            order='sl_no asc, name asc',
        )
        stalled, _live = self._resume_split_stalled_players(tournament, auction_players)
        return stalled

    def _resume_stalled_to_draft(self, tournament):
        """Return stalled In-Auction players to Draft (callable again later)."""
        players = self._resume_stalled_players(tournament)
        if not players:
            return players
        players.write({
            'state': 'draft',
            'is_on_stage': False,
            'current_bid': 0,
            'current_bid_team_id': False,
        })
        tournament.sudo().write({
            'stamp_player_id': False,
            'stamp_state': False,
            'stamp_expires_at': False,
        })
        return players

    @http.route(
        [
            '/<string:db_name>/auction/display_auction/<string:tournament_slug>/resume/open',
            '/<string:db_name>/auction/display_auction/<string:tournament_slug>/resume/open/',
        ],
        type='http', auth='none', website=False, csrf=False, methods=['POST', 'GET'],
    )
    def display_auction_resume_open(self, db_name, tournament_slug, **kw):
        """Open Draft and/or Unsold players into auction, then resume presentation."""
        import json as _json
        result = {'ok': False, 'error': 'Unknown error', 'redirect': None, 'opened': 0}
        with self._with_db(db_name) as ok:
            if not ok:
                result['error'] = 'Database not found'
            else:
                tournament = self._resume_resolve_tournament(db_name, tournament_slug)
                display_url = '/%s/auction/display_auction/%s/' % (db_name, tournament_slug)
                result['redirect'] = display_url
                if not tournament:
                    result['error'] = 'Tournament not found'
                else:
                    player_ids = self._resume_parse_player_ids()
                    if not player_ids:
                        result['error'] = 'No players selected'
                    else:
                        players = self._resume_open_players(tournament, player_ids)
                        if not players:
                            result['error'] = 'No eligible players found'
                        else:
                            opened = len(players)
                            result = {
                                'ok': True,
                                'opened': opened,
                                'redirect': display_url,
                                'error': None,
                            }
                            wants_json = 'application/json' in (
                                request.httprequest.headers.get('Accept') or ''
                            )
                            if not wants_json:
                                title = (
                                    'Loading player for auction'
                                    if opened == 1 else
                                    'Loading players for auction'
                                )
                                return self._showcase_loading_page(
                                    display_url, tournament, title=title,
                                )
        wants_json = 'application/json' in (request.httprequest.headers.get('Accept') or '')
        if result.get('ok') and not wants_json:
            return werkzeug.utils.redirect(result['redirect'], 303)
        status = 200 if result.get('ok') else 400
        return _http_response(
            _json.dumps(result),
            headers=[('Content-Type', 'application/json')],
            status=status,
        )

    @http.route(
        [
            '/<string:db_name>/auction/display_auction/<string:tournament_slug>/resume/complete',
            '/<string:db_name>/auction/display_auction/<string:tournament_slug>/resume/complete/',
        ],
        type='http', auth='none', website=False, csrf=False, methods=['POST', 'GET'],
    )
    def display_auction_resume_complete(self, db_name, tournament_slug, **kw):
        """Declare auction complete and go to the Thank You screen.

        Also clears on-stage / dice so the projector switches to its Thank You
        ceremony on the next poll (not stuck on a leftover player card), and
        stops the public Live Board.
        """
        import json as _json
        display_url = '/%s/auction/display_auction/%s/' % (db_name, tournament_slug)
        result = {'ok': False, 'error': 'Unknown error', 'redirect': display_url}
        with self._with_db(db_name) as ok:
            if not ok:
                result['error'] = 'Database not found'
            else:
                tournament = self._resume_resolve_tournament(db_name, tournament_slug)
                if not tournament:
                    result['error'] = 'Tournament not found'
                else:
                    Player = request.env['auction.team.player'].sudo().with_context(
                        saas_skip_freeze=True,
                    )
                    on_stage = Player.search([
                        ('tournament_id', '=', tournament.id),
                        ('is_on_stage', '=', True),
                    ])
                    if on_stage:
                        on_stage.write({'is_on_stage': False})
                    try:
                        tournament.set_dice_state('idle', 0)
                    except Exception:
                        pass
                    tournament.sudo().with_context(saas_skip_freeze=True).write({
                        'auction_declared_complete': True,
                        'live_board_active': False,
                        'stamp_player_id': False,
                        'stamp_state': False,
                        'stamp_expires_at': False,
                        'break_time_active': False,
                        # Thank You must override live pool/fixture board on projector
                        'projector_board_mode': 'idle',
                        'projector_board_reveal_until': False,
                    })
                    result = {'ok': True, 'redirect': display_url, 'error': None}
        wants_json = 'application/json' in (request.httprequest.headers.get('Accept') or '')
        if result.get('ok') and not wants_json:
            return werkzeug.utils.redirect(result['redirect'], 303)
        status = 200 if result.get('ok') else 400
        return _http_response(
            _json.dumps(result),
            headers=[('Content-Type', 'application/json')],
            status=status,
        )

    @http.route(
        [
            '/<string:db_name>/auction/display_auction/<string:tournament_slug>/resume/mark-unsold',
            '/<string:db_name>/auction/display_auction/<string:tournament_slug>/resume/mark-unsold/',
        ],
        type='http', auth='none', website=False, csrf=False, methods=['POST', 'GET'],
    )
    def display_auction_resume_mark_unsold(self, db_name, tournament_slug, **kw):
        """Mark all remaining In-Auction players as unsold when every squad is full."""
        import json as _json
        display_url = '/%s/auction/display_auction/%s/' % (db_name, tournament_slug)
        result = {'ok': False, 'error': 'Unknown error', 'redirect': display_url, 'marked': 0}
        with self._with_db(db_name) as ok:
            if not ok:
                result['error'] = 'Database not found'
            else:
                tournament = self._resume_resolve_tournament(db_name, tournament_slug)
                if not tournament:
                    result['error'] = 'Tournament not found'
                elif not self._tournament_all_squads_full(tournament):
                    result['error'] = 'Team squads are not all full yet'
                else:
                    players = self._resume_mark_auction_unsold(tournament)
                    result = {
                        'ok': True,
                        'redirect': display_url,
                        'marked': len(players),
                        'error': None,
                    }
        wants_json = 'application/json' in (request.httprequest.headers.get('Accept') or '')
        if result.get('ok') and not wants_json:
            return werkzeug.utils.redirect(result['redirect'], 303)
        status = 200 if result.get('ok') else 400
        return _http_response(
            _json.dumps(result),
            headers=[('Content-Type', 'application/json')],
            status=status,
        )

    @http.route(
        [
            '/<string:db_name>/auction/display_auction/<string:tournament_slug>/resume/stalled-unsold',
            '/<string:db_name>/auction/display_auction/<string:tournament_slug>/resume/stalled-unsold/',
        ],
        type='http', auth='none', website=False, csrf=False, methods=['POST', 'GET'],
    )
    def display_auction_resume_stalled_unsold(self, db_name, tournament_slug, **kw):
        """Mark stalled (unbuyable In-Auction) players as Unsold."""
        import json as _json
        display_url = '/%s/auction/display_auction/%s/' % (db_name, tournament_slug)
        result = {'ok': False, 'error': 'Unknown error', 'redirect': display_url, 'marked': 0}
        with self._with_db(db_name) as ok:
            if not ok:
                result['error'] = 'Database not found'
            else:
                tournament = self._resume_resolve_tournament(db_name, tournament_slug)
                if not tournament:
                    result['error'] = 'Tournament not found'
                else:
                    stalled = self._resume_stalled_players(tournament)
                    if not stalled:
                        result['error'] = 'No stalled players to mark unsold'
                    else:
                        players = self._resume_mark_auction_unsold(tournament, players=stalled)
                        result = {
                            'ok': True,
                            'redirect': display_url,
                            'marked': len(players),
                            'error': None,
                        }
        wants_json = 'application/json' in (request.httprequest.headers.get('Accept') or '')
        if result.get('ok') and not wants_json:
            return werkzeug.utils.redirect(result['redirect'], 303)
        status = 200 if result.get('ok') else 400
        return _http_response(
            _json.dumps(result),
            headers=[('Content-Type', 'application/json')],
            status=status,
        )

    @http.route(
        [
            '/<string:db_name>/auction/display_auction/<string:tournament_slug>/resume/stalled-to-draft',
            '/<string:db_name>/auction/display_auction/<string:tournament_slug>/resume/stalled-to-draft/',
        ],
        type='http', auth='none', website=False, csrf=False, methods=['POST', 'GET'],
    )
    def display_auction_resume_stalled_to_draft(self, db_name, tournament_slug, **kw):
        """Return stalled In-Auction players to Draft."""
        import json as _json
        display_url = '/%s/auction/display_auction/%s/' % (db_name, tournament_slug)
        result = {'ok': False, 'error': 'Unknown error', 'redirect': display_url, 'moved': 0}
        with self._with_db(db_name) as ok:
            if not ok:
                result['error'] = 'Database not found'
            else:
                tournament = self._resume_resolve_tournament(db_name, tournament_slug)
                if not tournament:
                    result['error'] = 'Tournament not found'
                else:
                    players = self._resume_stalled_to_draft(tournament)
                    if not players:
                        result['error'] = 'No stalled players to move'
                    else:
                        result = {
                            'ok': True,
                            'redirect': display_url,
                            'moved': len(players),
                            'error': None,
                        }
        wants_json = 'application/json' in (request.httprequest.headers.get('Accept') or '')
        if result.get('ok') and not wants_json:
            return werkzeug.utils.redirect(result['redirect'], 303)
        status = 200 if result.get('ok') else 400
        return _http_response(
            _json.dumps(result),
            headers=[('Content-Type', 'application/json')],
            status=status,
        )

    @http.route(
        [
            '/<string:db_name>/auction/display_auction/<string:tournament_slug>/resume/reopen',
            '/<string:db_name>/auction/display_auction/<string:tournament_slug>/resume/reopen/',
        ],
        type='http', auth='none', website=False, csrf=False, methods=['POST', 'GET'],
    )
    def display_auction_resume_reopen(self, db_name, tournament_slug, **kw):
        """Clear declared-complete and start the public Live Board again."""
        display_url = '/%s/auction/display_auction/%s/' % (db_name, tournament_slug)
        with self._with_db(db_name) as ok:
            if ok:
                tournament = self._resume_resolve_tournament(db_name, tournament_slug)
                if tournament:
                    tournament.sudo().write({
                        'auction_declared_complete': False,
                        'live_board_active': True,
                    })
        return werkzeug.utils.redirect(display_url, 303)

    @http.route(
        [
            '/<string:db_name>/auction/display_auction/<string:tournament_slug>/print-roster',
            '/<string:db_name>/auction/display_auction/<string:tournament_slug>/print-roster/',
        ],
        type='http', auth='none', website=False, csrf=False, methods=['GET', 'POST'],
    )
    def display_auction_print_roster(self, db_name, tournament_slug, **kw):
        """Print squad roster PDF for one or more teams (same report as button_print_roster)."""
        with self._with_db(db_name) as ok:
            if not ok:
                return self._not_found()
            tournament = self._resume_resolve_tournament(db_name, tournament_slug)
            if not tournament:
                return self._not_found()

            raw = kw.get('ids') or request.params.get('ids') or ''
            if isinstance(raw, (list, tuple)):
                raw_parts = []
                for item in raw:
                    raw_parts.extend(str(item).split(','))
            else:
                raw_parts = str(raw).split(',')
            auction_ids = []
            for part in raw_parts:
                part = str(part).strip()
                if part.isdigit():
                    auction_ids.append(int(part))
            # Deduplicate while preserving order
            seen = set()
            auction_ids = [i for i in auction_ids if not (i in seen or seen.add(i))]
            if not auction_ids:
                return _http_response(
                    'No teams selected.',
                    headers=[('Content-Type', 'text/plain; charset=utf-8')],
                    status=400,
                )

            Auction = request.env['auction.auction'].sudo()
            auctions = Auction.search([
                ('id', 'in', auction_ids),
                ('tournament_id', '=', tournament.id),
            ])
            # Keep selection order
            by_id = {a.id: a for a in auctions}
            ordered = Auction.browse([i for i in auction_ids if i in by_id])
            if not ordered:
                return _http_response(
                    'No matching teams found for this tournament.',
                    headers=[('Content-Type', 'text/plain; charset=utf-8')],
                    status=404,
                )

            try:
                report = request.env.ref('auction_module.action_report_auction_players').sudo()
                pdf_files = self._roster_pdfs_per_team(report, ordered, db_name)
            except Exception:
                _logger.exception(
                    'Roster PDF failed for tournament=%s auctions=%s',
                    tournament.id, ordered.ids,
                )
                return _http_response(
                    'Could not generate roster PDF.',
                    headers=[('Content-Type', 'text/plain; charset=utf-8')],
                    status=500,
                )

            if len(pdf_files) == 1:
                filename, pdf_content = pdf_files[0]
                return request.make_response(
                    pdf_content,
                    headers=[
                        ('Content-Type', 'application/pdf'),
                        ('Content-Length', str(len(pdf_content))),
                        ('Content-Disposition', 'attachment; filename="%s"' % filename),
                    ],
                )

            import io
            import zipfile
            zip_buf = io.BytesIO()
            used_names = {}
            with zipfile.ZipFile(zip_buf, 'w', zipfile.ZIP_DEFLATED) as zf:
                for name, content in pdf_files:
                    base = name
                    if base in used_names:
                        used_names[base] += 1
                        stem = base[:-4] if base.lower().endswith('.pdf') else base
                        name = '%s_%d.pdf' % (stem, used_names[base])
                    else:
                        used_names[base] = 1
                    zf.writestr(name, content)
            zip_content = zip_buf.getvalue()
            tourn_safe = re.sub(r'[^\w\-]+', '_', tournament.name or 'Auction').strip('_') or 'Auction'
            zip_name = '%s_Squad_Rosters.zip' % tourn_safe
            return request.make_response(
                zip_content,
                headers=[
                    ('Content-Type', 'application/zip'),
                    ('Content-Length', str(len(zip_content))),
                    ('Content-Disposition', 'attachment; filename="%s"' % zip_name),
                ],
            )

    @http.route(
        [
            '/<string:db_name>/auction/display_auction/<string:tournament_slug>/print-squad-poster',
            '/<string:db_name>/auction/display_auction/<string:tournament_slug>/print-squad-poster/',
        ],
        type='http', auth='none', website=False, csrf=False, methods=['GET', 'POST'],
    )
    def display_auction_print_squad_poster(self, db_name, tournament_slug, **kw):
        """JPG squad posters for the selected teams, packed as one ZIP.

        Same team selection as Print Squad on the Thank You page. Uses the
        Pillow squad-poster renderer from auction_champ_ai when installed.
        """
        with self._with_db(db_name) as ok:
            if not ok:
                return self._not_found()
            tournament = self._resume_resolve_tournament(db_name, tournament_slug)
            if not tournament:
                return self._not_found()

            raw = kw.get('ids') or request.params.get('ids') or ''
            if isinstance(raw, (list, tuple)):
                raw_parts = []
                for item in raw:
                    raw_parts.extend(str(item).split(','))
            else:
                raw_parts = str(raw).split(',')
            auction_ids = []
            for part in raw_parts:
                part = str(part).strip()
                if part.isdigit():
                    auction_ids.append(int(part))
            seen = set()
            auction_ids = [i for i in auction_ids if not (i in seen or seen.add(i))]
            if not auction_ids:
                return _http_response(
                    'No teams selected.',
                    headers=[('Content-Type', 'text/plain; charset=utf-8')],
                    status=400,
                )

            Auction = request.env['auction.auction'].sudo()
            if not hasattr(Auction, '_ai_squad_poster_zip'):
                return _http_response(
                    'Squad posters are not available. Install AuctionChamp AI.',
                    headers=[('Content-Type', 'text/plain; charset=utf-8')],
                    status=501,
                )

            auctions = Auction.search([
                ('id', 'in', auction_ids),
                ('tournament_id', '=', tournament.id),
            ])
            by_id = {a.id: a for a in auctions}
            ordered = Auction.browse([i for i in auction_ids if i in by_id])
            if not ordered:
                return _http_response(
                    'No matching teams found for this tournament.',
                    headers=[('Content-Type', 'text/plain; charset=utf-8')],
                    status=404,
                )

            try:
                filename, payload = ordered._ai_squad_poster_zip()
            except Exception as exc:
                _logger.exception(
                    'Squad poster ZIP failed for tournament=%s auctions=%s',
                    tournament.id, ordered.ids,
                )
                detail = ''
                try:
                    from odoo.exceptions import UserError
                    if isinstance(exc, UserError):
                        detail = str(exc.args[0] if exc.args else exc)
                except Exception:
                    detail = ''
                return _http_response(
                    detail or 'Could not generate squad posters.',
                    headers=[('Content-Type', 'text/plain; charset=utf-8')],
                    status=500,
                )

            return request.make_response(
                payload,
                headers=[
                    ('Content-Type', 'application/zip'),
                    ('Content-Length', str(len(payload))),
                    ('Content-Disposition', 'attachment; filename="%s"' % filename),
                ],
            )

    def _roster_pdf_filename(self, auction):
        team_name = (auction.team_id.name if auction.team_id else 'Team') or 'Team'
        safe = re.sub(r'[^\w\-]+', '_', team_name).strip('_') or 'Team'
        return '%s_Squad_Roster.pdf' % safe

    def _roster_split_pdf_evenly(self, pdf_bytes, n_docs):
        """Split a combined roster PDF into one PDF per team.

        Handles common wkhtmltopdf layouts:
        - exactly N pages (1 page/team)
        - N+1 pages (trailing blank)
        - K*N pages (same page count per team)
        """
        if n_docs <= 1 or not pdf_bytes:
            return None
        import io
        try:
            try:
                from odoo.tools.pdf import PdfFileReader, PdfFileWriter
            except ImportError:
                try:
                    from PyPDF2 import PdfFileReader, PdfFileWriter
                except ImportError:
                    from PyPDF2 import PdfReader as PdfFileReader, PdfWriter as PdfFileWriter

            reader = PdfFileReader(io.BytesIO(pdf_bytes), strict=False)
            if hasattr(reader, 'getNumPages'):
                n_pages = reader.getNumPages()
                pages = [reader.getPage(i) for i in range(n_pages)]
            else:
                pages = list(reader.pages)
                n_pages = len(pages)
            if n_pages < n_docs:
                return None

            # Drop a single trailing blank page when present
            if n_pages == n_docs + 1:
                pages = pages[:n_docs]
                n_pages = n_docs

            if n_pages % n_docs != 0:
                return None
            chunk = n_pages // n_docs
            out = []
            for i in range(n_docs):
                writer = PdfFileWriter()
                for page in pages[i * chunk:(i + 1) * chunk]:
                    if hasattr(writer, 'addPage'):
                        writer.addPage(page)
                    else:
                        writer.add_page(page)
                buf = io.BytesIO()
                writer.write(buf)
                out.append(buf.getvalue())
            return out
        except Exception:
            _logger.warning('Could not split combined roster PDF', exc_info=True)
            return None

    def _roster_pdfs_per_team(self, report, auctions, db_name):
        """Build one PDF per auction using a single wkhtmltopdf pass when possible."""
        auctions = auctions.exists()
        if not auctions:
            return []

        names = [self._roster_pdf_filename(a) for a in auctions]
        if len(auctions) == 1:
            pdf_content, _mime = report._render_qweb_pdf(auctions.ids)
            return [(names[0], pdf_content)]

        # One render for all teams (much faster than N separate wkhtmltopdf runs)
        combined, _mime = report._render_qweb_pdf(auctions.ids)
        split = self._roster_split_pdf_evenly(combined, len(auctions))
        if split:
            return list(zip(names, split))

        # Page counts uneven — render each team once in parallel (still separate PDFs)
        from concurrent.futures import ThreadPoolExecutor, as_completed
        auction_ids = auctions.ids
        id_to_name = dict(zip(auction_ids, names))
        results = {}

        def _render_one(auction_id):
            registry = odoo.registry(db_name)
            with registry.cursor() as cr:
                env = api.Environment(cr, SUPERUSER_ID, {})
                rep = env.ref('auction_module.action_report_auction_players').sudo()
                pdf_content, _mime = rep._render_qweb_pdf([auction_id])
                return auction_id, pdf_content

        workers = min(4, len(auction_ids))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(_render_one, aid) for aid in auction_ids]
            for fut in as_completed(futures):
                aid, pdf_content = fut.result()
                results[aid] = pdf_content

        return [(id_to_name[aid], results[aid]) for aid in auction_ids]

    def _remaining_players_ctx(self, tournament, theme):
        """Build the render context for the Remaining Players drawer."""
        t_domain = [('tournament_id', '=', tournament.id)] if tournament else []
        Player = request.env['auction.team.player'].sudo()
        on_stage = Player.search(t_domain + [('is_on_stage', '=', True)], limit=1)
        on_stage_id = on_stage.id if on_stage else False
        players = Player.search(
            t_domain + [('state', '=', 'auction')] + Player._auction_candidate_domain(),
            order='sl_no asc',
        )
        # Group players by tier (preserving encounter order). The player
        # currently on stage is shown in a dedicated block above the list.
        tier_map = {}
        tier_order = []
        for p in players:
            if on_stage_id and p.id == on_stage_id:
                continue
            key = p.tier_id.id if p.tier_id else 0
            if key not in tier_map:
                tier_order.append(key)
                tier_map[key] = {
                    'tier_name': p.tier_id.name if p.tier_id else 'General',
                    'color':     p.tier_id.color if p.tier_id else '#7f8c8d',
                    'players':   [],
                }
            tier_map[key]['players'].append(p)
        tier_groups = [tier_map[k] for k in tier_order]
        return {
            'tier_groups':      tier_groups,
            'on_stage_player':  on_stage if on_stage else False,
            'total_count':      len(players),
            'theme':            theme,
            'res_company':      request.env['res.company'].sudo().search([], limit=1),
        }

    @http.route('/auction/display_auction/remaining-players', type='http', auth='public', website=True, sitemap=False)
    def display_remaining_players(self, **kwargs):
        """Standalone page loaded inside the Remaining Players drawer iframe (legacy single-db)."""
        tournament = self._resolve_tournament()
        theme = kwargs.get('theme', '') or (tournament.player_display_template if tournament else '') or 'vanilla'
        return request.render('auction_module.remaining_players_template',
                              self._remaining_players_ctx(tournament, theme))

    @http.route('/<string:db_name>/<string:tournament_slug>/auction/display_auction/remaining-players',
                type='http', auth='none', website=False, sitemap=False)
    def display_remaining_players_db(self, db_name, tournament_slug, **kwargs):
        """DB-aware variant so the drawer loads on multi-database instances."""
        with self._with_db(db_name) as ok:
            if not ok:
                return self._not_found()
            tournament = request.env['auction.tournament'].sudo().search(
                [('slug', '=', tournament_slug)], limit=1)
            theme = kwargs.get('theme', '') or (tournament.player_display_template if tournament else '') or 'vanilla'
            html = request.render('auction_module.remaining_players_template',
                                  self._remaining_players_ctx(tournament, theme), lazy=False)
        return request.make_response(html, [('Content-Type', 'text/html; charset=utf-8')])

    def _team_players_render(self, team_id, tournament_slug=None, db_name=None, **kwargs):
        """Build (template_ref, ctx) for a team's squad/roster page.

        Tournament resolution (multi-active tournaments):
        1. Explicit *tournament_slug* from the URL
        2. The team's own ``tournament_id``
        3. Legacy ``_resolve_tournament()`` fallback
        """
        player_data_list = []
        team = request.env['auction.team'].sudo().browse(team_id)

        tournament = request.env['auction.tournament'].sudo()
        if tournament_slug:
            tournament = tournament.search([('slug', '=', tournament_slug)], limit=1)
        if not tournament and team.exists():
            tournament = team.tournament_id
        if not tournament:
            tournament = self._resolve_tournament()

        auction_domain = [('auction_id.team_id', '=', team_id)]
        if tournament:
            auction_domain.append(('auction_id.tournament_id', '=', tournament.id))
        team_players = request.env['auction.auction.player'].sudo().search(auction_domain)

        theme = (tournament.player_display_template if tournament else None) or 'vanilla'
        is_kabaddi_team = bool(tournament and tournament.tournament_type == 'kabaddi')
        icon_players = request.env['auction.team.player'].sudo().get_icon_players(team_id)
        if icon_players:
            for icon in icon_players:
                player_data = {
                    'name': icon.name,
                    'photo': icon.photo,
                    'point': 'ICON',
                    'role': icon.role,
                    'batting_style': '' if is_kabaddi_team else icon.batting_style,
                    'bowling_style': '' if is_kabaddi_team else icon.bowling_style,
                    'current_team': (icon.current_team or '') if is_kabaddi_team else '',
                    'contact': icon.contact,
                    'p_type': icon.p_type,
                    'tier_color': icon.tier_id.color if icon.tier_id else '#01cfff',
                    'tier_name': icon.tier_id.name if icon.tier_id else 'Icon',
                    'is_icon': True,
                }
                player_data_list.append(player_data)
        if team_players:
            for player in team_players:
                player_data = {
                    'name': player.player_id.name,
                    'photo': player.player_id.photo,
                    'point': player.points,
                    'role': player.player_id.role,
                    'batting_style': '' if is_kabaddi_team else player.player_id.batting_style,
                    'bowling_style': '' if is_kabaddi_team else player.player_id.bowling_style,
                    'current_team': (player.player_id.current_team or '') if is_kabaddi_team else '',
                    'contact': player.player_id.contact,
                    'p_type': player.player_id.p_type,
                    'tier_color': player.player_id.tier_id.color if player.player_id.tier_id else '#01cfff',
                    'tier_name': player.player_id.tier_id.name if player.player_id.tier_id else '',
                    'is_icon': False,
                }
                player_data_list.append(player_data)
        players_template_map = {
            'pistah': 'auction_module.auction_team_players_template_pistah',
            'blueberry': 'auction_module.auction_team_players_template_blackberry',
        }
        template_ref = players_template_map.get(theme, 'auction_module.auction_team_players_template')
        resolved_slug = tournament_slug or (tournament.slug if tournament else '')
        q = request.httprequest.args
        from_projector = (kwargs.get('from') or q.get('from') or '') == 'projector'
        mode = kwargs.get('mode') or q.get('mode') or (
            'light' if theme in ('lemon', 'strawberry', 'standard') else 'dark')
        if mode not in ('dark', 'light'):
            mode = 'dark'
        ctx = {
            'players': player_data_list,
            'team': team,
            'tournament': tournament,
            'theme': theme,
            'db_name': db_name or request.env.cr.dbname,
            'tournament_slug': resolved_slug,
            'from_projector': from_projector,
            'mode': mode,
        }
        return template_ref, ctx

    @http.route('/auction/get/players/team/<int:team_id>', type='http', auth='public', website=True)
    def get_team_players(self, team_id, **kwargs):
        template_ref, ctx = self._team_players_render(team_id, **kwargs)
        return request.render(template_ref, ctx)

    @http.route('/<string:db_name>/auction/get/players/team/<int:team_id>',
                type='http', auth='none', website=False, sitemap=False)
    def get_team_players_db(self, db_name, team_id, **kwargs):
        """DB-aware variant so the roster loads on multi-database instances."""
        with self._with_db(db_name) as ok:
            if not ok:
                return self._not_found()
            template_ref, ctx = self._team_players_render(team_id, db_name=db_name, **kwargs)
            html = request.render(template_ref, ctx, lazy=False)
        return request.make_response(html, [('Content-Type', 'text/html; charset=utf-8')])

    @http.route('/<string:db_name>/<string:tournament_slug>/auction/get/players/team/<int:team_id>',
                type='http', auth='none', website=False, sitemap=False)
    def get_team_players_db_slug(self, db_name, tournament_slug, team_id, **kwargs):
        """Canonical squad URL scoped by database + tournament slug."""
        with self._with_db(db_name) as ok:
            if not ok:
                return self._not_found()
            template_ref, ctx = self._team_players_render(
                team_id, tournament_slug=tournament_slug, db_name=db_name, **kwargs)
            html = request.render(template_ref, ctx, lazy=False)
        return request.make_response(html, [('Content-Type', 'text/html; charset=utf-8')])

    @http.route('/get_players/<int:team_id>', type='json', auth="user", methods=['POST'], csrf=False)
    def get_players(self, team_id):
        team = request.env['auction.team'].browse(team_id)
        try:

            players = request.env['auction.auction.player'].search([('auction_id.team_id', '=', team_id)])


            player_data = []
            icon_players = team.key_player_ids
            if icon_players:
                for icon_player in icon_players:
                        player_data.append({
                            'name': icon_player.name,
                            'points': 'ICON PLAYER',
                            'role': icon_player.role,
                            'contact': icon_player.contact,
                            'c': icon_player.photo
                        })
            if players:
                for player in players:
                    player_data.append({
                        'name': player.player_id.name,
                        'points': player.points,
                        'role': player.player_id.role,
                        'contact': player.contact,
                        'photo': player.player_id.photo
                    })
            else:
                return {'status': 'error', 'message': 'No players found', 'team': team.name}
            return {'status': 'success', 'players': player_data, 'team': team.name, 'team_obj': team}

        except Exception as e:
            # Log the exception
            return {'status': 'error', 'message': str(e), 'team': team.name}

    # @http.route('/get_players/<int:team_id>', type='http', auth="user", csrf=False)
    # def get_players(self, team_id):
    #     players = request.env['auction.auction.player'].search([('auction_id.team_id', '=', team_id)])
    #     team = request.env['auction.team'].browse(team_id)
    #
    #     player_data = []
    #     print(players, "===============>")
    #     for player in players:
    #         player_data.append({
    #             'name': player.player_id.name,
    #             'points': player.points,
    #             'role': player.player_id.role,
    #             'contact': player.contact
    #         })
    #
    #     return {'status': 'success', 'players': player_data, 'team': team.name}

    @http.route('/player_card/download', type='http', auth="public", website=True)
    def download_player_card(self,  **kwargs):

        tournament = self._resolve_tournament()

        players = request.env['auction.team.player'].sudo().search([('state', 'in', ['draft', 'auction'])], limit=3)
        html_content = ''
        if players:
            for player in players:
                html_content += request.env['ir.ui.view']._render_template('auction_module.player_card_template', {
                    'player': player,
                    'tournament': tournament
                })
                # Add a page break after each player card
        # Convert HTML to PDF
        # paper_format = request.env.ref('auction_module.paperformat_euro_landscaoe')
        report_obj = request.env.ref('auction_module.action_player_card_print_template')
        pdf = report_obj._run_wkhtmltopdf(
            [html_content], header=None, footer=None
        )

        pdfhttpheaders = [
            ('Content-Type', 'application/pdf'),
            ('Content-Length', len(pdf)),
            ('Content-Disposition', 'attachment; filename="Player Cards.pdf"')
        ]
        return request.make_response(pdf, headers=pdfhttpheaders)

    @http.route('/player_card/download_images', type='http', auth="public", website=True)
    def download_player_cards_as_images(self, **kwargs):
        tournament = self._resolve_tournament()


        # Fetch all players related to the tournament
        players = request.env['auction.team.player'].sudo().get_auction_players(tournament_id=tournament)

        image_paths = []
        with tempfile.TemporaryDirectory() as tmpdirname:
            for player in players:
                # Render the HTML for the player
                html_content = request.env['ir.ui.view']._render_template('auction_module.player_card_template', {
                    'player': player,
                    'tournament': tournament
                })
                # Save the HTML to a temporary file
                html_file = os.path.join(tmpdirname, f"player_{player.id}.html")
                with open(html_file, 'w') as f:
                    f.write(html_content)

                # Convert the HTML to an image using wkhtmltoimage
                image_file = os.path.join(tmpdirname, f"player_{player.id}.jpg")
                command = [
                    'wkhtmltoimage',
                    '--quality', '75',
                    '--width', '1080',
                    '--disable-smart-width',
                    '--format', 'jpg',
                    html_file, image_file
                ]
                # command = ['wkhtmltoimage', '--quality', '100', '--format', 'jpg', html_file, image_file]
                subprocess.run(command, check=True)

                image_paths.append(image_file)

            # Create a ZIP file containing all the images
            zip_file_path = os.path.join(tmpdirname, "player_cards.zip")
            command = ['zip', '-j', zip_file_path] + image_paths
            subprocess.run(command, check=True)

            with open(zip_file_path, 'rb') as f:
                zip_data = f.read()

        # Serve the ZIP file for download
        response = request.make_response(
            zip_data,
            headers=[
                ('Content-Type', 'application/zip'),
                ('Content-Disposition', 'attachment; filename="player_cards.zip"'),
            ]
        )
        return response

    @http.route('/auction/live', type='http', auth='public', website=True)
    def auction_live_page(self, **kw):
        return request.render('auction_module.auction_live_page')

    @http.route('/auction/my/live-board', type='http', auth='user', website=False)
    def my_live_board_redirect(self, **kw):
        """Menu shortcut: resolve the current user's tournament and redirect to its live board."""
        user = request.env['res.users'].sudo().browse(request.uid)
        tournament = user.tournament_id
        if not tournament:
            # Admin has no specific tournament — fall back to active tournament
            is_admin = request.env.user.has_group('auction_module.group_auction_group_admin')
            if is_admin:
                tournament = request.env['auction.tournament'].sudo().search(
                    [('active', '=', True)], limit=1
                )
        if tournament and tournament.slug:
            db_name = request.env.cr.dbname
            resp = request.redirect('/{}/{}/auction/live-board'.format(db_name, tournament.slug))
            return self._live_board_grant_access(tournament, response=resp)
        return request.redirect('/web')

    @http.route('/auction/my/team-balance', type='http', auth='user', website=False)
    def my_team_balance_redirect(self, **kw):
        """Menu shortcut: resolve the current user's tournament and redirect to its points table."""
        tournament = request.env.user.sudo().tournament_id
        if not tournament:
            tournament = request.env['auction.tournament'].sudo().search(
                [('active', '=', True)], limit=1
            )
        if tournament and tournament.slug:
            return request.redirect('/{}/auction/show/team/balance'.format(tournament.slug))
        return request.redirect('/web')

    # ─────────────────────────────────────────────────────────────────
    #  PAYMENT MARKER  (web page + toggle JSON endpoint)
    # ─────────────────────────────────────────────────────────────────

    def _get_pm_access(self):
        """Return (has_access: bool, is_admin: bool). Calls has_group once per group (cached in Odoo)."""
        user = request.env.user
        is_admin = user.has_group('auction_module.group_auction_group_admin')
        has_access = (
            is_admin
            or user.has_group('auction_module.group_auction_group')
            or user.has_group('auction_module.group_auction_payment_marker')
        )
        return has_access, is_admin

    def _check_payment_marker_access(self):
        """Kept for backward compat — delegates to _get_pm_access."""
        has_access, _ = self._get_pm_access()
        return has_access

    @staticmethod
    def _safe_json(data):
        """JSON-encode data and escape <, >, & so it is safe inside a <script> tag in XML."""
        s = json.dumps(data, ensure_ascii=False)
        return s.replace('&', r'\u0026').replace('<', r'\u003c').replace('>', r'\u003e')

    def _pm_user_can_access_tournament(self, tournament):
        """True when the current user may open Payment Tracker for ``tournament``.

        Accepts:
        - Auction admins
        - Working / profile tournament (incl. SaaS session switcher)
        - Any tournament in ``user.tournament_ids``
        - Tournaments owned by the user's SaaS account
        """
        if not tournament:
            return False
        _has_access, is_admin = self._get_pm_access()
        if is_admin:
            return True

        user = request.env.user.sudo()
        tid = tournament.id

        working = self._resolve_tournament()
        if working and working.id == tid:
            return True

        if user.tournament_id and user.tournament_id.id == tid:
            return True

        try:
            if tid in (user.tournament_ids.ids or []):
                return True
        except Exception:
            pass

        # SaaS organiser: any tournament on their account
        try:
            account = getattr(tournament, 'saas_account_id', False)
            if account and account.user_id and account.user_id.id == user.id:
                return True
        except Exception:
            pass

        return False

    def _resolve_payment_marker_url(self, tournament_id=None):
        """Resolve the Payment Tracker page URL for the current user.

        Returns ``(url, error_message)``. Used by the client action and the
        legacy redirect route so SaaS / non-SaaS share one code path.
        """
        has_access, is_admin = self._get_pm_access()
        if not has_access:
            return None, 'Access denied'

        env = request.env
        db_name = env.cr.dbname
        tournament = env['auction.tournament']

        if tournament_id:
            try:
                tid = int(tournament_id)
            except (TypeError, ValueError):
                return None, 'Invalid tournament'
            tournament = env['auction.tournament'].sudo().browse(tid)
            if not tournament.exists():
                return None, 'Tournament not found'
            if not self._pm_user_can_access_tournament(tournament):
                return None, 'Access denied — wrong tournament'
        else:
            tournament = self._resolve_tournament()
            if not tournament and is_admin:
                tournament = env['auction.tournament'].sudo().search(
                    [('active', '=', True)], limit=1
                )
            if tournament and not self._pm_user_can_access_tournament(tournament):
                tournament = env['auction.tournament']

        if not tournament or not tournament.slug:
            return None, (
                'No tournament assigned. Ask an administrator to assign a '
                'tournament, or create one first.'
            )

        url = '/{}/{}/auction/payment-marker'.format(db_name, tournament.slug)
        return url, None

    def _payment_marker_payload(self, tournament):
        """Build the Payment Tracker data dict (players, stats, teams, URLs)."""
        env = request.env
        db_name = env.cr.dbname
        tournament_id = tournament.id
        tournament_slug = tournament.slug or ''
        _has_access, is_admin = self._get_pm_access()
        tournament_choices, show_tournament_filter, is_saas = (
            self._pm_tournament_filter_meta()
        )

        PLAYER_FIELDS = [
            'id', 'sl_no', 'name', 'role', 'contact',
            'state', 'amount_paid', 'payment_url',
            'assigned_team_id', 'tier_id',
        ]
        rows = env['auction.team.player'].sudo().with_context(
            auction_skip_tournament_security=True,
        ).search_read(
            [('tournament_id', '=', tournament_id)],
            fields=PLAYER_FIELDS,
            order='sl_no asc, name asc',
        )

        to_mark_ids = [r['id'] for r in rows if r['payment_url'] and not r['amount_paid']]
        if to_mark_ids:
            env['auction.team.player'].sudo().with_context(
                auction_skip_tournament_security=True,
            ).browse(to_mark_ids).write({'amount_paid': True})
            mark_set = set(to_mark_ids)
            for r in rows:
                if r['id'] in mark_set:
                    r['amount_paid'] = True

        proof_ids = set()
        if rows:
            env.cr.execute(
                """
                SELECT DISTINCT res_id
                  FROM ir_attachment
                 WHERE res_model = 'auction.team.player'
                   AND res_field = 'payment_proof'
                   AND res_id = ANY(%s)
                """,
                ([r['id'] for r in rows],),
            )
            proof_ids = {row[0] for row in env.cr.fetchall()}

        team_ids = list({r['assigned_team_id'][0] for r in rows if r['assigned_team_id']})
        teams_map = {}
        if team_ids:
            for t in env['auction.team'].sudo().with_context(
                auction_skip_tournament_security=True,
            ).browse(team_ids).read(['id', 'name', 'manager', 'logo']):
                teams_map[t['id']] = {
                    'name':     t['name'] or '',
                    'manager':  t['manager'] or '',
                    'has_logo': bool(t['logo']),
                }

        def _mask(c):
            c = str(c or '')
            return (c[0] + 'X' * (len(c) - 2) + c[-1]) if len(c) > 2 else c

        STATE_LABELS = {
            'draft': 'Draft', 'auction': 'In Auction',
            'sold': 'Sold', 'unsold': 'Unsold',
        }
        players_data = []
        for r in rows:
            team_id = r['assigned_team_id'][0] if r['assigned_team_id'] else None
            team = teams_map.get(team_id, {})
            players_data.append({
                'id':                r['id'],
                'sl_no':             r['sl_no'] or 0,
                'name':              r['name'] or '',
                'role':              r['role'] or '',
                'contact':           r['contact'] or '',
                'masked_contact':    _mask(r['contact']),
                'state':             r['state'],
                'state_label':       STATE_LABELS.get(r['state'], r['state']),
                'amount_paid':       bool(r['amount_paid']),
                'has_payment_url':   bool(r['payment_url']),
                'proof_att_id':      1 if r['id'] in proof_ids else 0,
                'proof_data':        '',
                'team':              team.get('name', ''),
                'manager':           team.get('manager', ''),
                'tier':              r['tier_id'][1] if r['tier_id'] else '',
            })

        total = len(players_data)
        paid_total = sum(1 for p in players_data if p['amount_paid'])
        by_state = {st: [0, 0] for st in ('draft', 'auction', 'sold', 'unsold')}
        for p in players_data:
            bucket = by_state.get(p['state'])
            if bucket:
                bucket[0] += 1
                if p['amount_paid']:
                    bucket[1] += 1

        logo_url = ''
        if tournament.logo:
            logo_url = '/web/image/auction.tournament/%s/logo' % tournament.id

        return {
            'ok': True,
            'tournament': {
                'id': tournament.id,
                'name': tournament.name or '',
                'slug': tournament_slug,
                'logo_url': logo_url,
            },
            'players': players_data,
            'stats': {
                'total': total,
                'paid': paid_total,
                'unpaid': total - paid_total,
                'by_state': {
                    st: {'total': v[0], 'paid': v[1]} for st, v in by_state.items()
                },
            },
            'teams': sorted(
                [{'id': tid, 'name': t['name'], 'has_logo': t['has_logo']}
                 for tid, t in teams_map.items()],
                key=lambda t: t['name'],
            ),
            'urls': {
                'toggle': '/{}/{}/auction/payment-marker/toggle'.format(
                    db_name, tournament_slug
                ),
                'proof_base': '/{}/{}/auction/payment-marker/proof/'.format(
                    db_name, tournament_slug
                ),
                'upload': '/{}/{}/auction/payment-marker/upload-proof'.format(
                    db_name, tournament_slug
                ),
                'unlink': '/{}/{}/auction/payment-marker/unlink-proof'.format(
                    db_name, tournament_slug
                ),
            },
            'is_admin': is_admin,
            'page_size': 40,
            'show_tournament_filter': show_tournament_filter,
            'tournaments': tournament_choices,
            'is_saas': is_saas,
        }

    def _pm_tournament_filter_meta(self):
        """In-page tournament dropdown is unused: navbar badge is the selector.

        Always hide the filter. Data still follows Active / working tournament.
        """
        is_saas = False
        try:
            Acc = request.env['ac.saas.account']
            is_saas = bool(Acc._get_account_for_user())
        except Exception:
            is_saas = False
        return [], False, is_saas

    def _render_payment_marker_page(self, tournament, embed=False):
        """Build the Payment Tracker HTML response for a resolved tournament."""
        env = request.env
        payload = self._payment_marker_payload(tournament)
        company = env['res.company'].sudo().search([], limit=1)
        html = request.render('auction_module.payment_marker_template', {
            'tournament':     tournament,
            'players_json':   self._safe_json(payload['players']),
            'stats_json':     self._safe_json(payload['stats']),
            'teams_json':     self._safe_json(payload['teams']),
            'toggle_url':     payload['urls']['toggle'],
            'proof_base_url': payload['urls']['proof_base'],
            'upload_url':     payload['urls']['upload'],
            'unlink_url':     payload['urls']['unlink'],
            'validate_proofs_url': payload['urls'].get('validate_proofs') or '',
            'mark_unpaid_url': payload['urls'].get('mark_unpaid') or '',
            'ai_payment_proof_check': bool(payload.get('ai_payment_proof_check')),
            'is_admin':       payload['is_admin'],
            'res_company':    company,
            'embed':          bool(embed),
        }, lazy=False)
        headers = [
            ('Content-Type', 'text/html; charset=utf-8'),
            ('X-Frame-Options', 'SAMEORIGIN'),
            ('Cache-Control', 'private, max-age=0, must-revalidate'),
        ]
        return request.make_response(html, headers)

    def _resolve_pm_tournament_record(self, tournament_id=None):
        """Return (tournament, error) for Payment Tracker routes."""
        has_access, is_admin = self._get_pm_access()
        if not has_access:
            return request.env['auction.tournament'], 'Access denied'

        env = request.env
        tournament = env['auction.tournament']

        if tournament_id:
            try:
                tid = int(tournament_id)
            except (TypeError, ValueError):
                return tournament, 'Invalid tournament'
            tournament = env['auction.tournament'].sudo().browse(tid)
            if not tournament.exists():
                return env['auction.tournament'], 'Tournament not found'
            if not self._pm_user_can_access_tournament(tournament):
                return env['auction.tournament'], 'Access denied — wrong tournament'
            return tournament, None

        tournament = self._resolve_tournament()
        if not tournament and is_admin:
            tournament = env['auction.tournament'].sudo().search(
                [('active', '=', True)], limit=1
            )
        if not tournament:
            return env['auction.tournament'], (
                'No tournament assigned. Ask an administrator to assign a '
                'tournament, or create one first.'
            )
        if not self._pm_user_can_access_tournament(tournament):
            return env['auction.tournament'], 'Access denied — wrong tournament'
        return tournament, None

    @http.route('/auction/payment-marker/resolve', type='json', auth='user', website=False)
    def payment_marker_resolve(self, tournament_id=None, **kw):
        """JSON helper for legacy callers (embed URL). Prefer /data for client action."""
        tournament, error = self._resolve_pm_tournament_record(tournament_id=None)
        if error:
            return {'ok': False, 'error': error}
        embed_url = '/auction/payment-marker/embed'
        if tournament:
            embed_url += '?tournament_id=%s' % int(tournament.id)
        return {
            'ok': True,
            'url': embed_url,
            'tournament_id': tournament.id,
            'slug': tournament.slug or '',
        }

    @http.route('/auction/payment-marker/data', type='json', auth='user', website=False)
    def payment_marker_data(self, tournament_id=None, **kw):
        """JSON payload for the native Payment Tracker client action."""
        tournament, error = self._resolve_pm_tournament_record(tournament_id=None)
        if error:
            return {'ok': False, 'error': error}
        return self._payment_marker_payload(tournament)

    @http.route('/auction/payment-marker/embed', type='http', auth='user', website=False)
    def payment_marker_embed(self, tournament_id=None, **kw):
        """Auth'd embed page used by the backend client-action iframe."""
        tournament, error = self._resolve_pm_tournament_record(
            tournament_id=tournament_id or kw.get('tournament_id')
        )
        if error == 'Access denied' or error == 'Access denied — wrong tournament':
            return werkzeug.exceptions.Forbidden()
        if error or not tournament:
            return request.make_response(
                '<html><body style="font-family:sans-serif;padding:40px">'
                '<h2>Payment Tracker</h2>'
                '<p>%s</p></body></html>' % (
                    error or 'No tournament assigned.'
                ),
                [('Content-Type', 'text/html; charset=utf-8')]
            )
        return self._render_payment_marker_page(tournament, embed=True)

    @http.route('/auction/my/payment-marker', type='http', auth='user', website=False)
    def payment_marker_redirect(self, **kw):
        """Legacy bookmark URL → canonical payment-marker page (or error HTML)."""
        url, error = self._resolve_payment_marker_url(
            tournament_id=kw.get('tournament_id')
        )
        if error == 'Access denied':
            return werkzeug.exceptions.Forbidden()
        if error or not url:
            return request.make_response(
                '<html><body style="font-family:sans-serif;padding:40px">'
                '<h2>No tournament assigned</h2>'
                '<p>%s</p>'
                '<a href="/web">&#8592; Back</a></body></html>' % (
                    error or 'Ask an administrator to assign a tournament to your user profile.'
                ),
                [('Content-Type', 'text/html; charset=utf-8')]
            )
        embed = kw.get('embed')
        if embed:
            # Prefer dedicated embed route when possible
            tid = kw.get('tournament_id')
            if tid:
                return werkzeug.utils.redirect(
                    '/auction/payment-marker/embed?tournament_id=%s' % tid, 302
                )
            return werkzeug.utils.redirect('/auction/payment-marker/embed', 302)
        return werkzeug.utils.redirect(url, 302)

    @http.route('/<string:db_name>/<string:tournament_slug>/auction/payment-marker',
                type='http', auth='none', website=False)
    def payment_marker_page(self, db_name, tournament_slug, **kw):
        """Render the Payment Tracker web page (shareable / bookmark URL)."""
        # ── 1: Pin the URL's DB into the session (needed in multi-db mode) ──
        if request.session.db != db_name:
            try:
                valid_dbs = http.db_list(force=True)
            except Exception:
                valid_dbs = []
            if valid_dbs and db_name not in valid_dbs:
                return self._not_found()
            request.session.db = db_name
            return werkzeug.utils.redirect(request.httprequest.url, 302)

        # ── 2: Not logged in? Send to login (now bound to db_name), then back ──
        if not request.session.uid:
            target = request.httprequest.path
            qs = request.httprequest.query_string.decode()
            if qs:
                target += '?' + qs
            return werkzeug.utils.redirect(
                '/web/login?' + werkzeug.urls.url_encode({'redirect': target}), 302
            )

        # ── 3: auth='none' leaves uid unset — bind env to the logged-in user ──
        request.uid = request.session.uid
        request._env = None

        has_access, _is_admin = self._get_pm_access()
        if not has_access:
            return werkzeug.exceptions.Forbidden()

        tournament = request.env['auction.tournament'].sudo().search(
            [('slug', '=', tournament_slug)], limit=1
        )
        if not tournament:
            return self._not_found()

        if not self._pm_user_can_access_tournament(tournament):
            return werkzeug.exceptions.Forbidden()

        embed = str(kw.get('embed') or '').lower() in ('1', 'true', 'yes')
        return self._render_payment_marker_page(tournament, embed=embed)

    @http.route('/<string:db_name>/<string:tournament_slug>/auction/payment-marker/toggle',
                type='json', auth='user', website=False, csrf=False)
    def payment_marker_toggle(self, db_name, tournament_slug, player_id, paid, **kw):
        """Toggle amount_paid on a player. ≤3 DB hits (access cached, one read, one write)."""
        has_access, _is_admin = self._get_pm_access()
        if not has_access:
            return {'error': 'Access denied'}
        try:
            pid = int(player_id)
            env = request.env

            tourn = env['auction.tournament'].sudo().search(
                [('slug', '=', tournament_slug)], limit=1
            )
            if not tourn:
                return {'error': 'Tournament not found'}

            if not self._pm_user_can_access_tournament(tourn):
                return {'error': 'Access denied — wrong tournament'}

            rows = env['auction.team.player'].sudo().with_context(
                auction_skip_tournament_security=True,
            ).search_read(
                [('id', '=', pid), ('tournament_id', '=', tourn.id)],
                ['id'], limit=1
            )
            if not rows:
                return {'error': 'Player not found'}

            new_val = bool(paid)
            env['auction.team.player'].sudo().with_context(
                auction_skip_tournament_security=True,
            ).browse(pid).write({'amount_paid': new_val})
            return {'success': True, 'amount_paid': new_val}
        except Exception:
            _logger.exception('payment_marker_toggle error')
            return {'error': 'Server error'}

    @http.route('/<string:db_name>/<string:tournament_slug>/auction/payment-marker/proof/<int:player_id>',
                type='http', auth='user', website=True, csrf=False)
    def payment_marker_proof(self, db_name, tournament_slug, player_id, **kw):
        """Serve payment proof image directly from filestore — no access check complexity."""
        has_access, _ = self._get_pm_access()
        if not has_access:
            return request.not_found()

        env = request.env
        env.cr.execute(
            "SELECT store_fname, db_datas, mimetype FROM ir_attachment "
            "WHERE res_model='auction.team.player' AND res_field='payment_proof' "
            "AND res_id = %s ORDER BY id DESC LIMIT 1",
            (player_id,)
        )
        row = env.cr.fetchone()
        if not row:
            return request.not_found()

        store_fname, db_datas, mimetype = row
        content = None

        if store_fname:
            filepath = os.path.join(
                odoo.tools.config['data_dir'], 'filestore', env.cr.dbname, store_fname
            )
            if os.path.exists(filepath):
                with open(filepath, 'rb') as f:
                    content = f.read()

        if content is None and db_datas:
            content = base64.b64decode(db_datas)

        if content is None:
            return request.not_found()

        return request.make_response(content, headers=[
            ('Content-Type', mimetype or 'image/jpeg'),
            ('Cache-Control', 'private, max-age=3600'),
            ('Content-Length', str(len(content))),
        ])

    @http.route('/<string:db_name>/<string:tournament_slug>/auction/payment-marker/upload-proof',
                type='http', auth='user', website=True, csrf=False, methods=['POST'])
    def payment_marker_upload_proof(self, db_name, tournament_slug, **kw):
        """Upload payment proof screenshot, save to payment_proof field, mark player as paid."""
        def _json(data):
            return request.make_response(
                json.dumps(data),
                headers=[('Content-Type', 'application/json')],
            )

        has_access, _ = self._get_pm_access()
        if not has_access:
            return _json({'error': 'Access denied'})

        try:
            player_id = int(kw.get('player_id') or request.httprequest.form.get('player_id', 0))
        except (ValueError, TypeError):
            return _json({'error': 'Invalid player_id'})

        upload_file = request.httprequest.files.get('file')
        if not player_id or not upload_file:
            return _json({'error': 'Missing player_id or file'})

        env = request.env
        tournament = env['auction.tournament'].sudo().search(
            [('slug', '=', tournament_slug)], limit=1
        )
        if not tournament:
            return _json({'error': 'Tournament not found'})

        if not self._pm_user_can_access_tournament(tournament):
            return _json({'error': 'Access denied — wrong tournament'})

        player = env['auction.team.player'].sudo().with_context(
            auction_skip_tournament_security=True,
        ).search(
            [('id', '=', player_id), ('tournament_id', '=', tournament.id)], limit=1
        )
        if not player:
            return _json({'error': 'Player not found'})

        file_bytes = upload_file.read()
        # Binary field expects base64-encoded string, not bytes
        b64_str = base64.b64encode(file_bytes).decode('ascii')

        player.with_context(auction_skip_tournament_security=True).write({
            'payment_proof': b64_str,
            'amount_paid':   True,
        })

        # Build thumbnail data URI for immediate display
        proof_data = ''
        try:
            from PIL import Image as PILImage
            import io as _io
            img = PILImage.open(_io.BytesIO(file_bytes))
            img.thumbnail((900, 1200), PILImage.LANCZOS)
            buf = _io.BytesIO()
            img.save(buf, format='JPEG', quality=82, optimize=True)
            proof_data = 'data:image/jpeg;base64,' + base64.b64encode(buf.getvalue()).decode('ascii')
        except Exception:
            mime = upload_file.content_type or 'image/jpeg'
            proof_data = 'data:{};base64,{}'.format(mime, b64_str)

        return _json({'success': True, 'proof_data': proof_data})

    @http.route('/<string:db_name>/<string:tournament_slug>/auction/payment-marker/unlink-proof',
                type='http', auth='user', website=True, csrf=False, methods=['POST'])
    def payment_marker_unlink_proof(self, db_name, tournament_slug, **kw):
        """Remove payment proof attachment from a player record."""
        def _json(data):
            return request.make_response(
                json.dumps(data),
                headers=[('Content-Type', 'application/json')],
            )

        has_access, _ = self._get_pm_access()
        if not has_access:
            return _json({'error': 'Access denied'})

        try:
            player_id = int(kw.get('player_id') or request.httprequest.form.get('player_id', 0))
        except (ValueError, TypeError):
            return _json({'error': 'Invalid player_id'})

        if not player_id:
            return _json({'error': 'Missing player_id'})

        env = request.env
        tournament = env['auction.tournament'].sudo().search(
            [('slug', '=', tournament_slug)], limit=1
        )
        if not tournament:
            return _json({'error': 'Tournament not found'})

        if not self._pm_user_can_access_tournament(tournament):
            return _json({'error': 'Access denied — wrong tournament'})

        player = env['auction.team.player'].sudo().with_context(
            auction_skip_tournament_security=True,
        ).search(
            [('id', '=', player_id), ('tournament_id', '=', tournament.id)], limit=1
        )
        if not player:
            return _json({'error': 'Player not found'})

        # Clear the binary field — Odoo will delete the ir.attachment automatically
        player.with_context(auction_skip_tournament_security=True).write({
            'payment_proof': False,
        })

        return _json({'success': True})

    @http.route([
        '/auction/projector',
        '/auction/projector/',
        '/auction/projector/<string:tournament_slug>',
        '/auction/projector/<string:tournament_slug>/',
    ], type='http', auth="none", website=False, sitemap=False)
    def projector_legacy(self, tournament_slug=None, **kw):
        """Redirect legacy URL to db+slug prefixed URL."""
        from odoo.http import db_monodb, db_list
        slug = tournament_slug or kw.get('t', '')
        # When a slug is known, resolve the DB that actually contains it so
        # multi-database servers (db_filter matching several DBs) don't redirect
        # to the wrong database, where the tournament/players don't exist.
        if slug:
            db_name = self._resolve_db_for_slug(slug)
        else:
            db_name = db_monodb(request.httprequest)
            if not db_name:
                dbs = db_list(force=True, httprequest=request.httprequest)
                db_name = dbs[0] if dbs else None
        if not db_name:
            return self._not_found()
        target = '/{}/auction/projector/{}'.format(db_name, slug + '/' if slug else '')
        return werkzeug.utils.redirect(target, 302)

    @http.route([
        '/<string:db_name>/auction/projector/',
        '/<string:db_name>/auction/projector/<string:tournament_slug>/',
    ], type='http', auth="none", website=False, sitemap=False)
    def auction_projector(self, db_name, tournament_slug=None, **kw):
        denied = self._require_login(db_name, 'Projector')
        if denied:
            return denied
        with self._with_db(db_name) as ok:
            if not ok:
                return self._not_found()
            if tournament_slug:
                tournament = request.env['auction.tournament'].sudo().search(
                    [('slug', '=', tournament_slug)], limit=1)
            else:
                tournament = request.env['auction.tournament'].sudo().search(
                    [('active', '=', True)], limit=1)
            if tournament and not self._tournament_auction_rules_ready(tournament):
                return self._auction_rules_required_page(tournament, db_name=db_name)
            # First hit: themed splash (same pattern as Player Showcase), then load.
            if not kw.get('ready'):
                slug = tournament_slug or (tournament.slug if tournament else '')
                if slug:
                    target = '/{}/auction/projector/{}/?ready=1'.format(db_name, slug)
                else:
                    target = '/{}/auction/projector/?ready=1'.format(db_name)
                return self._showcase_loading_page(
                    target, tournament, title='Loading Players…', preload_stamp=True)
            theme = (tournament.player_display_template or 'vanilla') if tournament else 'vanilla'
            sport = (tournament.tournament_type or 'cricket') if tournament else 'cricket'
            mode = 'light' if theme in ('lemon', 'strawberry', 'standard') else 'dark'
            company = request.env['res.company'].sudo().search([], limit=1)
            stage_photo_url = ''
            if tournament:
                Player = request.env['auction.team.player'].sudo()
                on_stage = Player.search([
                    ('tournament_id', '=', tournament.id),
                    ('is_on_stage', '=', True),
                ] + Player._auction_candidate_domain(), limit=1)
                if on_stage:
                    stage_photo_url = _pj_player_photo_url(db_name, on_stage)
            html = request.render('auction_module.projector_template', {
                'tournament': tournament,
                'theme': theme,
                'mode': mode,
                'sport': sport,
                'db_name': db_name,
                'tournament_slug': tournament_slug or (tournament.slug if tournament else ''),
                'res_company': company,
                'stage_photo_url': stage_photo_url,
                'sse_enabled': request.env['ir.config_parameter'].sudo().get_param(
                    'auction.sse.enabled', 'False'
                ) in ('True', 'true', '1'),
            }, lazy=False)
        return request.make_response(html, [('Content-Type', 'text/html; charset=utf-8')])

    def _youtube_overlay_page(self, db_name, tournament_slug, page='obs'):
        """OBS-transparent overlay or public Watch page; same pj live feed.

        Missing slug still renders the canvas (AUCTION NOT LIVE) so OBS never
        lands on an opaque Odoo 404. Auction-rules gate is skipped for the
        same reason — idle overlay is broadcast-safe.
        """
        with self._with_db(db_name) as ok:
            if not ok:
                return self._not_found()
            tournament = request.env['auction.tournament'].sudo().search(
                [('slug', '=', tournament_slug)], limit=1)
            overlay_status = 'ok' if tournament else 'missing'
            theme = (tournament.player_display_template if tournament else None) or 'vanilla'
            sport = (tournament.tournament_type if tournament else None) or 'cricket'
            mode = 'light' if theme in ('lemon', 'strawberry', 'standard') else 'dark'
            company = request.env['res.company'].sudo().search([], limit=1)
            embed_id = tournament.youtube_embed_id() if (page == 'watch' and tournament) else ''
            logo_url = ''
            if tournament and tournament.logo:
                ver = ''
                if tournament.write_date:
                    try:
                        ver = str(int(fields.Datetime.from_string(
                            tournament.write_date).timestamp()))
                    except Exception:
                        ver = ''
                logo_url = '/%s/auction/public/image/auction.tournament/%d/logo' % (
                    db_name, tournament.id)
                if ver:
                    logo_url += '?v=' + ver
            sse_enabled = False
            if tournament:
                sse_enabled = request.env['ir.config_parameter'].sudo().get_param(
                    'auction.sse.enabled', 'False'
                ) in ('True', 'true', '1')
            html = request.render('auction_module.youtube_overlay_template', {
                'tournament': tournament,
                'theme': theme,
                'mode': mode,
                'sport': sport,
                'page': page,
                'db_name': db_name,
                'tournament_slug': (tournament.slug if tournament else tournament_slug) or tournament_slug,
                'res_company': company,
                'youtube_embed_id': embed_id,
                'tournament_logo_url': logo_url,
                'overlay_status': overlay_status,
                'sse_enabled': sse_enabled,
            }, lazy=False)
        return request.make_response(html, [('Content-Type', 'text/html; charset=utf-8')])

    @http.route([
        '/<string:db_name>/auction/yt-overlay/<string:tournament_slug>/',
        '/<string:db_name>/auction/yt-overlay/<string:tournament_slug>',
    ], type='http', auth='none', website=False, sitemap=False)
    def auction_youtube_overlay(self, db_name, tournament_slug, **kw):
        return self._youtube_overlay_page(db_name, tournament_slug, page='obs')

    @http.route([
        '/<string:db_name>/<string:tournament_slug>/auction/watch',
        '/<string:db_name>/<string:tournament_slug>/auction/watch/',
    ], type='http', auth='none', website=False, sitemap=False)
    def auction_youtube_watch(self, db_name, tournament_slug, **kw):
        return self._youtube_overlay_page(db_name, tournament_slug, page='watch')

    @http.route([
        '/<string:db_name>/auction/projector/<string:tournament_slug>/data',
    ], type='json', auth="none", website=False, sitemap=False, csrf=False)
    def auction_projector_data(self, db_name, tournament_slug, **kw):
        with self._with_db(db_name) as ok:
            if not ok:
                return {'player': None}
            tournament = request.env['auction.tournament'].sudo().search(
                [('slug', '=', tournament_slug)], limit=1)
            if not tournament:
                return {'player': None}
            from odoo.addons.auction_module.services.auction_live_snapshot_service import (
                get_or_rebuild_snapshot,
            )
            payload = get_or_rebuild_snapshot(request.env, tournament, 'pj')
            return payload or {'player': None}

    @http.route([
        '/<string:db_name>/auction/yt-overlay/<string:tournament_slug>/data',
    ], type='json', auth='none', website=False, sitemap=False, csrf=False)
    def auction_youtube_overlay_data(self, db_name, tournament_slug, **kw):
        """Nginx fallback for overlay polls — same Redis `pj` snapshot as projector."""
        return self.auction_projector_data(db_name, tournament_slug, **kw)

    @http.route([
        '/<string:db_name>/auction/projector/<string:tournament_slug>/squad',
    ], type='json', auth='none', website=False, sitemap=False, csrf=False)
    def auction_projector_squad(self, db_name, tournament_slug, **kw):
        """All-team squad board for the projector overlay (minimal roster view)."""
        with self._with_db(db_name) as ok:
            if not ok:
                return {'sport': 'cricket', 'teams': []}
            tournament = request.env['auction.tournament'].sudo().search(
                [('slug', '=', tournament_slug)], limit=1)
            return _pj_squad(tournament, db_name)

    @http.route([
        '/<string:db_name>/auction/projector/<string:tournament_slug>/remaining',
    ], type='json', auth='none', website=False, sitemap=False, csrf=False)
    def auction_projector_remaining(self, db_name, tournament_slug, **kw):
        """Remaining auction-pool players for the projector overlay (kanban-style)."""
        with self._with_db(db_name) as ok:
            if not ok:
                return {'sport': 'cricket', 'count': 0, 'players': []}
            tournament = request.env['auction.tournament'].sudo().search(
                [('slug', '=', tournament_slug)], limit=1)
            return _pj_remaining_players(tournament, db_name)

    @http.route([
        '/<string:db_name>/auction/projector/<string:tournament_slug>/boards/close',
    ], type='json', auth='none', website=False, sitemap=False, csrf=False)
    def auction_projector_boards_close(self, db_name, tournament_slug, **kw):
        """Hide the live pool/fixture board on the projector."""
        with self._with_db(db_name) as ok:
            if not ok:
                return {'ok': False}
            tournament = request.env['auction.tournament'].sudo().search(
                [('slug', '=', tournament_slug)], limit=1)
            if tournament:
                tournament.sudo().write({
                    'projector_board_mode': 'idle',
                    'projector_board_reveal_until': False,
                })
            return {'ok': True}

    @http.route([
        '/<string:db_name>/auction/projector/<string:tournament_slug>/boards/show',
    ], type='json', auth='none', website=False, sitemap=False, csrf=False)
    def auction_projector_boards_show(self, db_name, tournament_slug, mode='pools', **kw):
        """Manually show saved pools or fixtures on the projector."""
        with self._with_db(db_name) as ok:
            if not ok:
                return {'ok': False}
            tournament = request.env['auction.tournament'].sudo().search(
                [('slug', '=', tournament_slug)], limit=1)
            if not tournament:
                return {'ok': False}
            mode = mode if mode in ('pools', 'fixtures') else 'pools'
            if mode == 'pools' and not tournament.pool_draw_json:
                return {'ok': False, 'error': 'No pool draw saved'}
            if mode == 'fixtures' and not tournament.fixture_schedule_json:
                return {'ok': False, 'error': 'No fixture saved'}
            tournament.sudo().write({
                'projector_board_mode': mode,
                'projector_board_reveal_until': False,
            })
            return {'ok': True, 'boards': _pj_boards(tournament, db_name)}

    def _showcase_loading_page(self, redirect_url, tournament=None, title=None, preload_stamp=False):
        """Lightweight splash before Player Console / Projector loads.

        Must render eagerly (lazy=False): callers often use this inside
        ``_with_db``, which closes the cursor on exit — deferred QWeb would
        then hit ``Unable to use a closed cursor`` when reading tournament.
        """
        theme = 'lemon'
        if tournament:
            theme = tournament.player_display_template or 'lemon'
        html = request.render('auction_module.auction_showcase_loading', {
            'redirect_url': redirect_url,
            'tournament': tournament,
            'theme': theme,
            'loading_title': title or 'Loading Player Console…',
            'preload_stamp': bool(preload_stamp),
        }, lazy=False)
        return request.make_response(
            html, [('Content-Type', 'text/html; charset=utf-8')]
        )

    def _showcase_target_url(self, tournament):
        """Resolve Player Console URL for the tournament algorithm."""
        if not tournament:
            return '/auction/display_auction'
        db_name = request.env.cr.dbname
        if tournament.slug:
            if tournament.player_appearance_algorithm == 'linear':
                return '/{}/auction/player_selector/{}/'.format(db_name, tournament.slug)
            return '/{}/auction/display_auction/{}/'.format(db_name, tournament.slug)
        if tournament.player_appearance_algorithm == 'linear':
            return '/auction/player_selector'
        return '/auction/display_auction'

    def _redirect_queue_empty_if_tier_locked(self, player, db_name, tournament, preview=False):
        """If no team can take ``player`` due to tier min/max, open Call Players or Queue Empty."""
        if not player or not player.exists():
            return None
        if not player.all_active_teams_tier_blocked():
            return None
        tour = tournament or player.tournament_id
        player.clear_on_stage()
        return self._stuck_auction_queue_response(
            tour, db_name, preview=preview,
        )

    @http.route('/auction/showcase', type='http', auth='user', website=True)
    def auction_showcase(self, **kw):
        """Show a brief loading splash, then open the Player Console."""
        tournament = self._resolve_tournament()
        if tournament and not self._tournament_auction_rules_ready(tournament):
            return self._auction_rules_required_page(tournament)
        if tournament:
            tournament.action_dismiss_projector_board()
        target = self._showcase_target_url(tournament)
        return self._showcase_loading_page(target, tournament)

    @http.route('/auction/status/data', type='http', auth='public', website=True, csrf=False)
    def auction_status_data(self, last_id=0, **kw):

        last_id = int(last_id or 0)

        records = request.env['auction.history'].sudo().search(
            [('id', '>', last_id)],
            order='id asc',
            limit=20
        )

        data = []
        for rec in records:
            data.append({
                'id': int(rec.id),
                'message': str(rec.message or ''),
                'image_url': f"/web/image/auction.history/{rec.id}/player_photo",
            })

        payload = {
            'records': data,
            'last_id': int(data[-1]['id']) if data else last_id
        }

        return request.make_response(
            json.dumps(payload),
            headers=[('Content-Type', 'application/json')]
        )

    # ─────────────────────────────────────────────────────────────────
    #  PUBLIC LIVE AUCTION BOARD
    # ─────────────────────────────────────────────────────────────────

    # Whitelist of models and fields that public users may fetch images from.
    _PUBLIC_IMAGE_FIELDS = {
        'auction.team.player': ['photo'],
        'auction.team':        ['logo', 'owner_photo'],
        'auction.tournament':  [
            'logo', 'poster_image', 'social_share_image',
            'pool_draw_snapshot', 'fixture_schedule_snapshot',
        ],
        'auction.history':     ['player_photo'],
        'auction.advertiser':  ['image'],
        'res.company':         ['favicon'],
        'auction.champ.jersey.team': ['team_logo', 'sponsor_logo', 'jersey_design'],
    }

    @staticmethod
    def _image_mimetype(image_bytes):
        """Detect the image mimetype from its magic bytes.

        The stored images are usually JPEG but were previously served as
        image/png. A CDN/reverse-proxy in front of the production server can
        reject or mis-cache a response whose declared Content-Type does not
        match its actual bytes, which shows up as broken images in the browser.
        """
        if image_bytes[:3] == b'\xff\xd8\xff':
            return 'image/jpeg'
        if image_bytes[:8] == b'\x89PNG\r\n\x1a\n':
            return 'image/png'
        if image_bytes[:6] in (b'GIF87a', b'GIF89a'):
            return 'image/gif'
        if image_bytes[:4] == b'RIFF' and image_bytes[8:12] == b'WEBP':
            return 'image/webp'
        if image_bytes[:2] == b'BM':
            return 'image/bmp'
        # Windows ICO (common for company favicon)
        if image_bytes[:4] == b'\x00\x00\x01\x00':
            return 'image/x-icon'
        head_src = image_bytes
        if head_src.startswith(b'\xef\xbb\xbf'):
            head_src = head_src[3:]
        head = head_src.lstrip()[:256].lower()
        if head.startswith(b'<svg') or (head.startswith(b'<?xml') and b'<svg' in head):
            return 'image/svg+xml'
        return 'image/jpeg'

    def _public_image_raw_bytes(self, binary):
        """Decode an Odoo Binary value to image bytes without raising."""
        if not binary:
            return b''
        if isinstance(binary, memoryview):
            binary = binary.tobytes()
        if isinstance(binary, (bytes, bytearray)):
            raw = bytes(binary)
            if raw[:3] == b'\xff\xd8\xff' or raw[:8] == b'\x89PNG\r\n\x1a\n':
                return raw
            if raw[:6] in (b'GIF87a', b'GIF89a') or raw[:2] == b'BM':
                return raw
            if raw[:4] == b'RIFF' and raw[8:12] == b'WEBP':
                return raw
            try:
                decoded = base64.b64decode(raw, validate=False)
                return decoded or raw
            except Exception:
                return raw
        if isinstance(binary, str):
            try:
                return base64.b64decode(binary)
            except Exception:
                return b''
        return b''

    def _public_image_bytes(self, binary, model, field, **kw):
        """Decode binary image; optionally downscale player photos.

        ``sz=pj`` — projector stage card. ``sz=bs`` — Bid Summary thumbnail.
        ``sz=reg`` / ``sz=rt`` — registration roster square thumbnail
        (EXIF-correct, upper-center crop — not face-zoom).
        ``sz=sq`` — public View Squads thumbnail (face-centered, or saved poster crop).
        """
        sz = (kw.get('sz') or '').lower()
        if model == 'auction.team.player' and field == 'photo' and binary and sz == 'sq':
            try:
                from io import BytesIO
                im = self._sp_open_image(binary)
                cropped = None
                crop_override = kw.get('crop_override')
                if im is not None and crop_override and isinstance(crop_override, dict):
                    try:
                        from PIL import Image
                        w, h = im.size
                        cl = max(0.0, min(1.0, float(crop_override.get('l', 0))))
                        ct = max(0.0, min(1.0, float(crop_override.get('t', 0))))
                        csw = max(0.05, min(1.0, float(crop_override.get('sw', 1))))
                        csh = max(0.05, min(1.0, float(crop_override.get('sh', 1))))
                        cl = min(cl, 1.0 - csw)
                        ct = min(ct, 1.0 - csh)
                        left = max(0, min(w - 1, int(round(cl * w))))
                        top = max(0, min(h - 1, int(round(ct * h))))
                        right = max(left + 1, min(w, int(round((cl + csw) * w))))
                        bottom = max(top + 1, min(h, int(round((ct + csh) * h))))
                        side = min(right - left, bottom - top, w - left, h - top)
                        if side >= 8:
                            cropped = im.crop(
                                (left, top, left + side, top + side)
                            ).resize((384, 384), Image.LANCZOS)
                    except Exception:
                        cropped = None
                if cropped is None and im is not None:
                    try:
                        cropped = self._sp_face_fill_crop(im, out_w=384, out_h=384)
                    except Exception:
                        cropped = None
                if cropped is None and im is not None:
                    try:
                        cropped = self._sp_roster_thumb_crop(im, out_w=384, out_h=384)
                    except Exception:
                        cropped = None
                if cropped is not None:
                    buf = BytesIO()
                    cropped.convert('RGB').save(buf, format='JPEG', quality=88, optimize=True)
                    return buf.getvalue()
            except Exception:
                _logger.warning('public image sz=sq face crop failed', exc_info=True)
            return self._public_image_raw_bytes(binary)
        if model == 'auction.team.player' and field == 'photo' and binary and sz in ('reg', 'rt'):
            try:
                from PIL import Image
                from io import BytesIO
                im = self._sp_open_image(binary)
                if im is None:
                    raise ValueError('unreadable player photo')
                cropped = self._sp_roster_thumb_crop(im, out_w=384, out_h=384)
                buf = BytesIO()
                cropped.convert('RGB').save(buf, format='JPEG', quality=88, optimize=True)
                return buf.getvalue()
            except Exception:
                _logger.debug('public image sz=%s roster crop failed', sz, exc_info=True)
                try:
                    binary = image_process(
                        binary, size=(384, 384), quality=88, output_format='JPEG',
                    ) or binary
                except Exception:
                    _logger.debug('public image sz=%s resize fallback failed', sz, exc_info=True)
        elif model == 'auction.team.player' and field == 'photo' and binary and sz in ('pj', 'bs', 'hero', 'ov'):
            # hero: projector stage. Matches stored photo cap (1200×1650) so
            # first paint is not a multi-megabyte download, sharper than
            # the 264×300 print card. Cached after the first encode.
            # ov: OBS overlay photo column (~376px). Sharp enough at 2x, and
            # much faster to encode and download than the projector hero.
            if sz == 'bs':
                size, quality = (96, 96), 70
            elif sz == 'ov':
                size, quality = (720, 960), 76
            elif sz == 'hero':
                size, quality = (1200, 1650), 82
            else:
                size, quality = (480, 640), 78
            try:
                binary = image_process(
                    binary, size=size, quality=quality, output_format='JPEG',
                ) or binary
            except Exception:
                _logger.debug('public image sz=%s resize failed', sz, exc_info=True)
        return self._public_image_raw_bytes(binary)

    def _public_image_headers(self, image_bytes, etag=None, immutable=False):
        headers = [
            ('Content-Type', self._image_mimetype(image_bytes) if image_bytes else 'image/jpeg'),
            ('Cache-Control', (
                'public, max-age=31536000, immutable'
                if immutable else
                'public, max-age=86400, stale-while-revalidate=604800'
            )),
        ]
        if etag:
            headers.append(('ETag', '"%s"' % etag))
        return headers

    def _public_image_response(self, image_bytes, etag=None, immutable=False):
        return request.make_response(
            image_bytes,
            headers=self._public_image_headers(image_bytes, etag=etag, immutable=immutable),
        )

    def _serve_whitelisted_image(self, model, record_id, field, **kw):
        """Serve a public image with ETag 304 and an in-worker thumb cache."""
        allowed_fields = self._PUBLIC_IMAGE_FIELDS.get(model)
        if not allowed_fields or field not in allowed_fields:
            return request.not_found()
        try:
            record_id = int(record_id)
        except (TypeError, ValueError):
            return request.not_found()
        sz = (kw.get('sz') or '').lower()
        if sz not in ('pj', 'bs', 'reg', 'rt', 'sq', 'hero', 'ov'):
            sz = ''

        Model = request.env[model].sudo().with_context(active_test=False)
        table = Model._table
        request.env.cr.execute(
            'SELECT write_date FROM "%s" WHERE id = %%s' % table,
            (record_id,),
        )
        row = request.env.cr.fetchone()
        if not row:
            return request.not_found()
        ver_src = row[0]
        if model == 'auction.team.player' and field == 'photo':
            checksum = _attachment_checksum(request.env, model, record_id, field)
            if checksum:
                ver_src = checksum
        etag = _pj_photo_etag(model, record_id, field, ver_src, sz)
        inm = (request.httprequest.headers.get('If-None-Match') or '')
        inm = inm.replace('W/', '').replace('"', '').strip()
        immutable = bool(kw.get('v') or sz)
        if inm == etag:
            # Odoo 15 request.make_response() does not accept status=.
            resp = request.make_response(b'', headers=[
                ('ETag', '"%s"' % etag),
                ('Cache-Control', (
                    'public, max-age=31536000, immutable' if immutable
                    else 'public, max-age=86400, stale-while-revalidate=604800'
                )),
            ])
            resp.status_code = 304
            return resp

        cache_key = None
        if sz in ('pj', 'bs', 'reg', 'rt', 'sq', 'hero', 'ov'):
            cache_key = (request.env.cr.dbname, model, record_id, field, sz, etag)
            hit = _public_img_cache_get(cache_key)
            # sq, hero, and ov survive a worker restart. ov is the player
            # console photo; the first encode is the slow one.
            if not hit and sz in ('sq', 'hero', 'ov'):
                hit = _public_thumb_disk_get(request.env.cr.dbname, etag)
                if hit:
                    _public_img_cache_put(cache_key, hit)
            if hit:
                return self._public_image_response(hit, etag=etag, immutable=True)

        record = Model.browse(record_id)
        binary = None
        used_card = False
        # Stage cards: prefer the stored print-card JPEG so the first projector
        # hit does not decode a multi-MB original (that resize used to stall
        # the single worker for 3–4s and starve /data + attributes).
        if sz == 'pj' and model == 'auction.team.player' and field == 'photo':
            try:
                card = record.photo_card
            except Exception:
                card = None
            if card:
                binary = card
                used_card = True
        if not binary:
            binary = getattr(record, field, None)
        if not binary:
            try:
                request.env.cr.execute(
                    'SELECT "%s" FROM "%s" WHERE id = %%s' % (field, table),
                    (record_id,),
                )
                raw_row = request.env.cr.fetchone()
                binary = raw_row[0] if raw_row else None
            except Exception:
                binary = None
        if not binary:
            return request.not_found()
        # Poster frames are wide compositions. Forcing that rectangle into
        # the square card starts at its top-left and leaves the face small
        # or off to one side. The card always detects the face instead.
        crop_override = None
        try:
            if used_card:
                image_bytes = self._public_image_raw_bytes(binary)
                if not image_bytes or len(image_bytes) < 32:
                    used_card = False
                    binary = getattr(record, field, None)
                    image_bytes = self._public_image_bytes(
                        binary, model, field, sz=sz, crop_override=crop_override,
                    ) if binary else b''
            else:
                image_bytes = self._public_image_bytes(
                    binary, model, field, sz=sz, crop_override=crop_override,
                )
        except Exception:
            _logger.warning(
                'public image failed %s/%s/%s sz=%s', model, record_id, field, sz,
                exc_info=True,
            )
            image_bytes = self._public_image_raw_bytes(binary)
        if not image_bytes:
            return request.not_found()
        if cache_key:
            _public_img_cache_put(cache_key, image_bytes)
            if sz in ('sq', 'hero', 'ov'):
                _public_thumb_disk_put(request.env.cr.dbname, etag, image_bytes)
        return self._public_image_response(image_bytes, etag=etag, immutable=immutable)

    @http.route('/auction/public/image/<string:model>/<int:record_id>/<string:field>',
                type='http', auth='public', website=False, csrf=False)
    def auction_public_image(self, model, record_id, field, **kw):
        """Serve binary images to unauthenticated users for the public live-board."""
        return self._serve_whitelisted_image(model, record_id, field, **kw)

    @http.route('/<string:db_name>/auction/public/image/<string:model>/<int:record_id>/<string:field>',
                type='http', auth='none', website=False, csrf=False)
    def auction_public_image_db(self, db_name, model, record_id, field, **kw):
        """Same as auction_public_image but with an explicit db_name in the URL.

        Used by the public live-board in multi-database setups where no session
        exists and Odoo cannot infer the database automatically.
        """
        with self._with_db(db_name) as ok:
            if not ok:
                return self._not_found()
            response = self._serve_whitelisted_image(model, record_id, field, **kw)
        return response

    def _serve_social_preview_jpeg(self, tournament=None):
        """1200×630 JPEG for WhatsApp/Open Graph crawlers (no auth)."""
        from odoo.addons.auction_module.services import social_preview as seo
        rec = tournament if (tournament and tournament.id) else None
        jpeg = seo.cached_og_jpeg(rec)
        etag = hashlib.md5(jpeg).hexdigest()
        inm = (request.httprequest.headers.get('If-None-Match') or '').replace('"', '').strip()
        headers = [
            ('Content-Type', 'image/jpeg'),
            ('Cache-Control', 'public, max-age=86400'),
            ('ETag', '"%s"' % etag),
        ]
        if inm == etag:
            resp = request.make_response(b'', headers=headers)
            resp.status_code = 304
            return resp
        return request.make_response(jpeg, headers=headers)

    @http.route('/auction/social-preview.jpg', type='http', auth='none', website=False, csrf=False)
    def auction_social_preview_brand(self, **kw):
        """Fallback Auction Champ OG image when no tournament is in the URL."""
        return self._serve_social_preview_jpeg(None)

    @http.route([
        '/favicon.ico',
        '/<string:db_name>/favicon.ico',
    ], type='http', auth='none', website=False, csrf=False, sitemap=False)
    def auction_root_favicon(self, db_name=None, **kw):
        """Root favicon — same mark as the company tab icon."""
        import base64
        import os
        from odoo.modules.module import get_resource_path
        from odoo.tools.image import image_process
        data = None
        ctype = 'image/png'
        try:
            company = request.env['res.company'].sudo().search([], limit=1)
            if company and company.favicon:
                processed = image_process(company.favicon, size=(64, 64))
                data = base64.b64decode(processed)
        except Exception:
            data = None
        if not data:
            path = None
            ctype = 'image/svg+xml'
            for name, mime in (
                ('favicon.png', 'image/png'),
                ('favicon.svg', 'image/svg+xml'),
            ):
                cand = get_resource_path('auction_module', 'static', 'description', name)
                if cand and os.path.exists(cand):
                    path = cand
                    ctype = mime
                    break
            if not path:
                return self._not_found()
            with open(path, 'rb') as fav:
                data = fav.read()
        etag = hashlib.md5(data).hexdigest()
        inm = (request.httprequest.headers.get('If-None-Match') or '').replace('"', '').strip()
        headers = [
            ('Content-Type', ctype),
            ('Cache-Control', 'public, max-age=3600'),
            ('ETag', '"%s"' % etag),
        ]
        if inm == etag:
            resp = request.make_response(b'', headers=headers)
            resp.status_code = 304
            return resp
        return request.make_response(data, headers=headers)

    @http.route(
        '/<string:db_name>/<string:tournament_slug>/auction/social-preview.jpg',
        type='http', auth='none', website=False, csrf=False,
    )
    def auction_social_preview_tournament(self, db_name, tournament_slug, **kw):
        with self._with_db(db_name) as ok:
            if not ok:
                return self._serve_social_preview_jpeg(None)
            tournament = request.env['auction.tournament'].sudo().search(
                [('slug', '=', tournament_slug)], limit=1
            )
            return self._serve_social_preview_jpeg(tournament or None)

    def _live_board_image_url(self, db_name, model, record_id, field, sz=''):
        url = '/%s/auction/public/image/%s/%d/%s' % (db_name, model, record_id, field)
        if sz:
            url += '?sz=%s' % sz
            if sz == 'sq':
                url += '&v=%s' % _SQ_CROP_VERSION
        return url

    def _live_board_social_links(self):
        """"Stay Connected" links for the break screen, from Website Settings."""
        if 'auction.website.config' not in request.env:
            return {}
        config = request.env['auction.website.config'].sudo().search([], limit=1)
        if not config:
            return {}
        links = {}
        for key in ('instagram', 'youtube', 'facebook'):
            url = (config['social_%s' % key] or '').strip()
            if url.lower().startswith(('http://', 'https://')):
                links[key] = url
        # The stored default is a "+91 XXXXX XXXXX" placeholder.
        phone = re.sub(r'\D', '', config.contact_phone or '')
        if len(phone) >= 10:
            links['whatsapp'] = 'https://wa.me/%s' % phone
        return links

    def _live_board_squad_teams(self, tournament, db_name):
        """Sold and icon players grouped by team for the public squad page."""
        Team = request.env['auction.team'].sudo().with_context(active_test=False)
        Player = request.env['auction.team.player'].sudo().with_context(active_test=False)
        teams = Team.search(
            [('tournament_id', '=', tournament.id)],
            order='name asc',
        )
        auctions = request.env['auction.auction'].sudo().with_context(
            active_test=False,
        ).search([
            ('tournament_id', '=', tournament.id),
        ])
        lines = request.env['auction.auction.player'].sudo().search(
            [('auction_id', 'in', auctions.ids)]
        ) if auctions else request.env['auction.auction.player'].sudo().browse()
        points_by_player = {}
        team_by_player = {}
        for line in lines:
            player = line.player_id
            team = line.auction_id.team_id
            if not player or not team:
                continue
            points_by_player[player.id] = line.points or 0
            team_by_player[player.id] = team.id

        assigned = Player.search([
            ('tournament_id', '=', tournament.id),
            ('assigned_team_id', '!=', False),
            '|', ('state', '=', 'sold'), ('icon_player', '=', True),
        ])
        by_team = {team.id: [] for team in teams}
        seen = set()
        is_football = tournament.tournament_type == 'football'

        def _add(player, team_id):
            if not player or not team_id or player.id in seen or team_id not in by_team:
                return
            seen.add(player.id)
            tier = player.tier_id
            is_icon = bool(player.icon_player) or bool(tier and tier.is_an_icon_tier)
            is_mystery = bool(tier and tier.mystery) and not is_icon
            tier_sequence = int(tier.sequence or 0) if tier else 0
            tier_id = int(tier.id) if tier else 0
            role = player.role or ''
            if is_football and player.dominant_position_id:
                role = player.dominant_position_id.name or role
            points = points_by_player.get(player.id) or 0
            if points and not is_icon:
                try:
                    points_label = tournament.format_points(points) or ''
                except Exception:
                    points_label = '{:,}'.format(int(points))
            else:
                points_label = ''
            photo_url = ''
            if _pj_has_binary(player, 'photo'):
                photo_url = self._live_board_image_url(
                    db_name, 'auction.team.player', player.id, 'photo', sz='sq',
                )
            by_team[team_id].append({
                'id': player.id,
                'points': int(points),
                'name': player.name or '',
                'role': role,
                'points_label': points_label,
                'photo_url': photo_url,
                'is_icon': is_icon,
                'is_mystery': is_mystery,
                'tier_sequence': tier_sequence,
                'tier_id': tier_id,
                'jersey': (player.jersy_number or '').strip(),
                'status': 'ICON' if is_icon else ('MYSTERY' if is_mystery else 'Sold'),
            })

        for player in assigned:
            _add(player, player.assigned_team_id.id)
        for player_id, team_id in team_by_player.items():
            if player_id in seen:
                continue
            _add(Player.browse(player_id), team_id)

        auction_by_team = {}
        for auc in auctions:
            team_id = auc.team_id.id
            if not team_id:
                continue
            current = auction_by_team.get(team_id)
            if not current or (auc.active and not current.active):
                auction_by_team[team_id] = auc

        def _points_label(amount):
            try:
                return tournament.format_points(amount or 0) or '0'
            except Exception:
                return '{:,}'.format(int(amount or 0))

        blocks = []
        for team in teams:
            players = by_team.get(team.id) or []
            def _squad_order(row):
                if row.get('is_icon'):
                    group = 0
                elif row.get('is_mystery'):
                    group = 1
                else:
                    group = 2
                return (
                    group,
                    int(row.get('tier_sequence') or 0) if group == 2 else 0,
                    int(row.get('tier_id') or 0) if group == 2 else 0,
                    (row.get('name') or '').lower(),
                )
            players.sort(key=_squad_order)
            auc = auction_by_team.get(team.id)
            total_points = int(auc.total_point or 0) if auc else 0
            remaining = int(auc.remaining_points or 0) if auc else 0
            spent_points = max(total_points - remaining, 0)
            max_players = int(auc.max_players or 0) if auc else 0
            owner = (team.manager or '').strip()
            logo_url = ''
            if _pj_has_binary(team, 'logo'):
                logo_url = self._live_board_image_url(
                    db_name, 'auction.team', team.id, 'logo',
                )
            owner_photo_url = ''
            if owner and _pj_has_binary(team, 'owner_photo'):
                owner_photo_url = self._live_board_image_url(
                    db_name, 'auction.team', team.id, 'owner_photo',
                )
            blocks.append({
                'name': team.name or 'Team',
                'logo_url': logo_url,
                'owner_name': owner,
                'owner_photo_url': owner_photo_url,
                'players': players,
                'squad_count': len(players),
                'max_players': max_players,
                'total_label': _points_label(total_points),
                'spent_label': _points_label(spent_points),
                'remaining_label': _points_label(remaining),
            })
        return blocks

    def _live_board_break_info(self, tournament, db_name):
        """Data behind the four buttons on the Break Time screen."""
        hidden = set(request.env['auction.team.player'].sudo().with_context(
            active_test=False,
        ).search([
            ('tournament_id', '=', tournament.id),
            ('tier_id.mystery', '=', True),
            ('mystery_revealed', '=', False),
        ]).ids)

        teams, sold, ranked = [], [], []
        for block in self._live_board_squad_teams(tournament, db_name):
            players = []
            for row in block['players']:
                player = {
                    'name': row['name'],
                    'role': row['role'],
                    'photo_url': row['photo_url'],
                    'price': row['points_label'],
                    'tag': '' if row['status'] == 'Sold' else row['status'],
                }
                if row['id'] in hidden:
                    player.update(name='???', role='', photo_url='')
                players.append(player)
                if row['points'] > 0:
                    ranked.append(dict(
                        player, team=block['name'], points=row['points'],
                        price=tournament.format_points(row['points'])))
                if not row['is_icon']:
                    sold.append(dict(player, team=block['name'], points=row['points']))
            teams.append({
                'name': block['name'],
                'logo_url': block['logo_url'],
                'count': block['squad_count'],
                'max': block['max_players'],
                'remaining': block['remaining_label'] if block['max_players'] else '',
                'players': players,
            })
        sold.sort(key=lambda p: (-p['points'], p['name'].lower()))
        ranked.sort(key=lambda p: (-p['points'], p['name'].lower()))

        # Last 10 sold / unsold calls. The board feed only keeps five.
        results = _pj_recent_results(tournament, db_name, env=request.env, limit=10)
        times = {
            rec.id: pytz.utc.localize(rec.create_date).astimezone(
                pytz.timezone('Asia/Kolkata')).strftime('%I:%M %p')
            for rec in request.env['auction.history'].sudo().browse(
                [r['id'] for r in results])
        }
        # Also catches old history rows that carry no player link.
        hidden_names = set(request.env['auction.team.player'].sudo().browse(
            list(hidden)).mapped('name'))
        transactions = []
        for row in results:
            masked = row['player_name'] in hidden_names
            transactions.append({
                'player': '???' if masked else row['player_name'],
                'photo_url': '' if masked else row['player_photo_url'],
                'team': row['team_name'],
                'logo_url': row['team_logo_url'],
                'sold': row['kind'] == 'sold',
                'price': tournament.format_points(row['points']) if row['points'] else '',
                'time': times.get(row['id'], ''),
            })

        return {
            'teams': teams,
            'sold': sold,
            'mvp': ranked[:10],
            'transactions': transactions,
        }

    def _live_board_auction_complete(self, tournament):
        """True when the auction is finished and the public page should show squads.

        Matches the projector: declared complete, or every player is already
        sold and nothing is left in draft, auction, or unsold.
        """
        if not tournament:
            return False
        if tournament.auction_declared_complete:
            return True
        try:
            phase = _pj_wait_phase(tournament, audience='viewers').get('phase')
            return phase == 'completed'
        except Exception:
            _logger.debug('live board completion check failed', exc_info=True)
            return bool(tournament.auction_declared_complete)

    def _live_board_event_facts(self, tournament):
        """Auction date and venue for the public teaser."""
        date_label = ''
        if tournament.auction_date:
            try:
                date_label = tournament.auction_date.strftime('%A, %d %b %Y')
            except Exception:
                date_label = str(tournament.auction_date)
        elif tournament.tournament_date_display:
            date_label = tournament.tournament_date_display
        venue = (tournament.auction_venue or '').strip() or (tournament.get_venue_label() or '')
        return date_label, venue

    def _live_board_tournament_facts(self, tournament):
        """Tournament date and venue for the public profile."""
        date_label = ''
        try:
            date_label = tournament.format_tournament_dates() or ''
        except Exception:
            date_label = ''
        if not date_label:
            date_label = tournament.tournament_date_display or ''
        if not date_label and tournament.auction_date:
            try:
                date_label = tournament.auction_date.strftime('%d %b %Y')
            except Exception:
                date_label = str(tournament.auction_date)
        venue = (tournament.get_venue_label() or '').strip() or (tournament.auction_venue or '').strip()
        return date_label, venue

    def _live_board_profile_stats(self, tournament):
        """Registrations, sold, and unsold counts for the public profile."""
        Player = request.env['auction.team.player'].sudo().with_context(active_test=False)
        domain = [
            ('tournament_id', '=', tournament.id),
        ] + Player._auction_candidate_domain()
        registrations = Player.search_count(domain + [
            ('state', 'in', ('draft', 'auction', 'sold', 'unsold')),
        ])
        sold = Player.search_count(domain + [('state', '=', 'sold')])
        unsold = Player.search_count(domain + [('state', '=', 'unsold')])
        return registrations, sold, unsold

    def _live_board_serialize_top_bid_lines(self, lines, tournament, db_name,
                                             hero_first=True):
        """Turn auction.auction.player lines into Power Pick card payloads."""
        is_football = tournament.tournament_type == 'football'
        out = []
        for rank, line in enumerate(lines, 1):
            player = line.player_id
            if not player:
                continue
            team = line.auction_id.team_id or player.assigned_team_id
            role = (player.role or '').strip()
            if is_football and player.dominant_position_id:
                role = (player.dominant_position_id.name or role or '').strip()
            try:
                role = tournament._top_bid_role(player) or role
            except Exception:
                pass
            points = int(line.points or 0)
            try:
                points_label = tournament.format_points(points) or ''
            except Exception:
                points_label = '{:,}'.format(points) if points else ''
            photo_url = ''
            if _pj_has_binary(player, 'photo'):
                # Hero (rank 1) gets a larger public crop; list rows stay square.
                use_hero = bool(hero_first and rank == 1)
                photo_url = self._live_board_image_url(
                    db_name, 'auction.team.player', player.id, 'photo',
                    sz='hero' if use_hero else 'sq',
                )
            team_logo_url = ''
            if team and _pj_has_binary(team, 'logo'):
                team_logo_url = self._live_board_image_url(
                    db_name, 'auction.team', team.id, 'logo',
                )
            out.append({
                'rank': rank,
                'name': (player.name or '').strip().upper(),
                'role': (role or 'Player').strip().upper(),
                'points': points,
                'points_label': points_label,
                'photo_url': photo_url,
                'team_name': ((team.name if team else '') or '').strip().upper(),
                'team_logo_url': team_logo_url,
            })
        return out

    def _live_board_top_bids(self, tournament, db_name, limit=10, tier=None):
        """Highest sold bids for the finished live-board profile (icon tier excluded)."""
        if not tournament:
            return []
        try:
            lines = tournament.sudo()._top_bid_pool(tier)[: max(1, int(limit or 10))]
        except Exception:
            _logger.debug('live board top bids failed', exc_info=True)
            return []
        return self._live_board_serialize_top_bid_lines(
            lines, tournament, db_name, hero_first=True,
        )

    def _live_board_power_picks(self, tournament, db_name, limit=10):
        """Power Picks for the profile tab.

        One auction tier with sales → flat overall list (no tier headers).
        Two or more auction tiers with sales → tier-wise sections.
        Icon/reserved tiers stay excluded (same as overall top bids).
        """
        empty = {'grouped': False, 'bids': [], 'groups': []}
        if not tournament:
            return empty
        limit = max(1, int(limit or 10))
        try:
            Tier = request.env['auction.player.tier'].sudo()
            auction_tiers = Tier.search([
                ('tournament_id', '=', tournament.id),
                ('is_an_icon_tier', '=', False),
            ], order='sequence asc, name asc, id asc')
            tiers_with_sales = []
            for tier in auction_tiers:
                pool = tournament.sudo()._top_bid_pool(tier)
                if pool:
                    tiers_with_sales.append((tier, pool))
        except Exception:
            _logger.debug('live board power picks tiers failed', exc_info=True)
            return {
                'grouped': False,
                'bids': self._live_board_top_bids(tournament, db_name, limit=limit),
                'groups': [],
            }

        if len(tiers_with_sales) <= 1:
            return {
                'grouped': False,
                'bids': self._live_board_top_bids(tournament, db_name, limit=limit),
                'groups': [],
            }

        groups = []
        for tier, pool in tiers_with_sales:
            lines = pool[:limit]
            bids = self._live_board_serialize_top_bid_lines(
                lines, tournament, db_name, hero_first=True,
            )
            if not bids:
                continue
            groups.append({
                'tier_id': tier.id,
                'tier_name': (tier.name or 'Tier').strip().upper(),
                'tier_color': (tier.color or '') or '',
                'count': len(bids),
                'bids': bids,
            })
        if len(groups) <= 1:
            # Safety: fall back to flat if only one group actually rendered
            return {
                'grouped': False,
                'bids': self._live_board_top_bids(tournament, db_name, limit=limit),
                'groups': [],
            }
        return {
            'grouped': True,
            'bids': [],
            'groups': groups,
        }

    def _live_board_icon_groups(self, tournament, db_name):
        """Reserved/icon players grouped by icon-tier category for the profile tab."""
        if not tournament:
            return []
        Tier = request.env['auction.player.tier'].sudo()
        Player = request.env['auction.team.player'].sudo().with_context(active_test=False)
        icon_tiers = Tier.search([
            ('tournament_id', '=', tournament.id),
            ('is_an_icon_tier', '=', True),
        ], order='sequence asc, name asc, id asc')
        players = Player.search([
            ('tournament_id', '=', tournament.id),
            '|',
            ('icon_player', '=', True),
            ('tier_id.is_an_icon_tier', '=', True),
        ], order='name asc, id asc')
        buckets = {tier.id: [] for tier in icon_tiers}
        orphan = []  # icon players without a reserved tier

        for player in players:
            tier = player.tier_id
            team = player.assigned_team_id
            if not team:
                # Fall back to auction sale team when assigned_team is empty
                line = request.env['auction.auction.player'].sudo().search([
                    ('player_id', '=', player.id),
                    ('auction_id.tournament_id', '=', tournament.id),
                ], limit=1, order='id desc')
                team = line.auction_id.team_id if line else False
            try:
                role = tournament._top_bid_role(player)
            except Exception:
                role = (player.role or '').strip() or 'Player'
            photo_url = ''
            if _pj_has_binary(player, 'photo'):
                photo_url = self._live_board_image_url(
                    db_name, 'auction.team.player', player.id, 'photo', sz='sq',
                )
            team_logo_url = ''
            if team and _pj_has_binary(team, 'logo'):
                team_logo_url = self._live_board_image_url(
                    db_name, 'auction.team', team.id, 'logo',
                )
            row = {
                'name': (player.name or '').strip().upper(),
                'role': (role or 'Player').strip().upper(),
                'photo_url': photo_url,
                'team_name': ((team.name if team else '') or '').strip().upper(),
                'team_logo_url': team_logo_url,
            }
            if tier and tier.id in buckets:
                buckets[tier.id].append(row)
            else:
                orphan.append(row)

        groups = []
        for tier in icon_tiers:
            rows = buckets.get(tier.id) or []
            if not rows:
                continue
            groups.append({
                'tier_id': tier.id,
                'tier_name': (tier.name or 'Icon').strip().upper(),
                'tier_color': (tier.color or '') or '',
                'players': rows,
                'count': len(rows),
            })
        if orphan:
            groups.append({
                'tier_id': 0,
                'tier_name': 'ICON PLAYERS',
                'tier_color': '',
                'players': orphan,
                'count': len(orphan),
            })
        return groups

    def _live_board_registered_players(self, tournament, db_name):
        """Public registered-player photo + name for the incomplete calendar profile."""
        if not tournament:
            return []
        Player = request.env['auction.team.player'].sudo()
        players = Player.search([
            ('tournament_id', '=', tournament.id),
            ('active', '=', True),
        ], order='sl_no asc, name asc, id asc')
        out = []
        for player in players:
            name = (player.name or '').strip()
            if not name:
                continue
            photo_url = ''
            if _pj_has_binary(player, 'photo'):
                photo_url = self._live_board_image_url(
                    db_name, 'auction.team.player', player.id, 'photo', sz='sq',
                )
            out.append({'name': name, 'photo_url': photo_url})
        return out

    def _live_board_profile_boards(self, tournament, db_name):
        """Public pool groups + fixture matches for the website tournament profile."""
        empty = {'pools': [], 'fixture': False}
        if not tournament:
            return empty
        Wizard = request.env['auction.team.pool.wizard'].sudo()
        pools = []
        fixture = False
        raw_pools = getattr(tournament, 'pool_draw_json', None) or ''
        raw_fixture = getattr(tournament, 'fixture_schedule_json', None) or ''
        if raw_pools:
            try:
                data = json.loads(raw_pools)
                pools, _tname = Wizard._client_build_pools(
                    data.get('structure') or [],
                    data.get('pool_names') or [],
                )
            except Exception:
                _logger.debug('profile pools parse failed', exc_info=True)
                pools = []
        if raw_fixture:
            try:
                fixture = Wizard._client_refresh_fixture(json.loads(raw_fixture))
                if fixture and not fixture.get('matches'):
                    fixture = False
            except Exception:
                _logger.debug('profile fixture parse failed', exc_info=True)
                fixture = False

        def _public_team(team_payload):
            if not team_payload:
                return team_payload
            tid = team_payload.get('id')
            out = dict(team_payload)
            if tid and out.get('logo_url'):
                out['logo_url'] = self._live_board_image_url(
                    db_name, 'auction.team', int(tid), 'logo',
                )
            return out

        public_pools = []
        for pool in pools or []:
            public_pools.append({
                'index': pool.get('index'),
                'name': pool.get('name') or '',
                'teams': [_public_team(dict(t)) for t in (pool.get('teams') or [])],
            })
        public_fixture = False
        if fixture:
            matches = []
            for match in fixture.get('matches') or []:
                row = {
                    'group': match.get('group') or '',
                    'section': match.get('section') or '',
                    'team_a': _public_team(dict(match.get('team_a') or {})),
                    'team_b': _public_team(dict(match.get('team_b') or {})),
                }
                # Optional schedule fields — legacy fixtures simply omit these
                for key in (
                    'stage', 'stage_label', 'time', 'time_label',
                    'time_minutes', 'day_offset', 'match_date',
                ):
                    if match.get(key) not in (None, False, ''):
                        row[key] = match.get(key)
                matches.append(row)
            if matches:
                public_fixture = {
                    'tournament': fixture.get('tournament') or '',
                    'subtitle': fixture.get('subtitle') or '',
                    'fixture_type': fixture.get('fixture_type') or '',
                    'matches': matches,
                }
                if isinstance(fixture.get('schedule'), dict) and fixture.get('schedule'):
                    public_fixture['schedule'] = fixture.get('schedule')
        return {
            'pools': public_pools,
            'fixture': public_fixture,
        }

    def _render_live_board_profile(
        self, tournament, db_name, theme, profile_url=None, back_url=None,
        auction_complete=None, website_profile=False,
    ):
        """Public tournament profile (finished auction, or incomplete calendar preview)."""
        if auction_complete is None:
            auction_complete = bool(self._live_board_auction_complete(tournament))
        else:
            auction_complete = bool(auction_complete)
        website_profile = bool(website_profile)
        logo_url = ''
        if _pj_has_binary(tournament, 'logo'):
            logo_url = self._live_board_image_url(
                db_name, 'auction.tournament', tournament.id, 'logo',
            )
        poster_url = ''
        if _pj_has_binary(tournament, 'poster_image'):
            poster_url = self._live_board_image_url(
                db_name, 'auction.tournament', tournament.id, 'poster_image',
            )
        date_label, venue = self._live_board_tournament_facts(tournament)
        dates = []
        try:
            dates = tournament._iter_tournament_dates() or []
        except Exception:
            dates = []
        date_start = dates[0].strftime('%d %b %Y') if dates else date_label
        date_end = dates[-1].strftime('%d %b %Y') if len(dates) > 1 else ''
        sport_label = ''
        try:
            sport_label = dict(
                tournament._fields['tournament_type'].selection or []
            ).get(tournament.tournament_type) or ''
        except Exception:
            sport_label = tournament.tournament_type or ''
        season = (tournament.description or '').strip()
        if len(season) > 80:
            season = ''
        registrations, sold_count, unsold_count = self._live_board_profile_stats(tournament)
        teams = self._live_board_squad_teams(tournament, db_name)
        power_picks = (
            self._live_board_power_picks(tournament, db_name, limit=10)
            if auction_complete else {'grouped': False, 'bids': [], 'groups': []}
        )
        top_bids = power_picks.get('bids') or []
        top_bid_groups = power_picks.get('groups') or []
        top_bids_grouped = bool(power_picks.get('grouped') and top_bid_groups)
        # Overview "highest bid" always uses overall (cross-tier) ranking
        overall_top = (
            self._live_board_top_bids(tournament, db_name, limit=1)
            if auction_complete else []
        )
        if top_bids_grouped:
            highest_bid = overall_top[0] if overall_top else None
        else:
            highest_bid = top_bids[0] if top_bids else (
                overall_top[0] if overall_top else None
            )
        icon_groups = self._live_board_icon_groups(tournament, db_name)
        show_registered = (
            (not auction_complete) and bool(tournament.show_registered_players)
        )
        registered_players = (
            self._live_board_registered_players(tournament, db_name)
            if show_registered else []
        )
        roles = sorted({
            (player.get('role') or '').strip()
            for team in teams
            for player in team.get('players') or []
            if not player.get('is_icon') and (player.get('role') or '').strip()
        }) if auction_complete else []
        show_registration_cta = (
            website_profile and bool(tournament.publish_registration_on_website)
        )
        registration_open = bool(tournament.registration_open)
        show_reg_link = (
            show_registration_cta
            and registration_open
            and bool(tournament.registration_url)
        )
        show_live_link = (
            website_profile
            and bool(tournament.publish_live_board_on_website)
            and bool(tournament.live_board_url)
        )
        boards = (
            self._live_board_profile_boards(tournament, db_name)
            if website_profile else {'pools': [], 'fixture': False}
        )
        profile_pools = boards.get('pools') or []
        profile_fixture = boards.get('fixture') or False
        return request.render('auction_module.live_board_profile_template', {
            'tournament': tournament,
            'theme': theme,
            'db_name': db_name,
            'logo_url': logo_url,
            'poster_url': poster_url,
            'date_label': date_label,
            'date_start': date_start,
            'date_end': date_end,
            'venue': venue,
            'sport_label': sport_label,
            'season_label': season,
            'organizer_name': (tournament.organizer_name or '').strip(),
            'organizer_uid_name': (
                (tournament.organizer_uid.name or '').strip()
                if tournament.organizer_uid else ''
            ),
            'registrations': registrations,
            'sold_count': sold_count,
            'unsold_count': unsold_count,
            'team_count': len(teams),
            'teams': teams,
            'top_bids': top_bids,
            'top_bids_grouped': top_bids_grouped,
            'top_bid_groups': top_bid_groups,
            'highest_bid': highest_bid,
            'icon_groups': icon_groups,
            'roles': roles,
            'auction_complete': auction_complete,
            'show_registered_players': show_registered,
            'registered_players': registered_players,
            'website_profile': website_profile,
            'show_registration_cta': show_registration_cta,
            'show_registration_link': show_reg_link,
            'registration_open': registration_open,
            'show_live_board_link': show_live_link,
            'registration_url': tournament.registration_url or '',
            'live_board_url': tournament.live_board_url or '',
            'profile_pools': profile_pools,
            'profile_fixture': profile_fixture,
            'show_pools_tab': bool(profile_pools),
            'show_fixtures_tab': bool(
                profile_fixture and profile_fixture.get('matches')
            ),
            'squads_url': '/%s/%s/auction/squads' % (db_name, tournament.slug),
            'profile_url': profile_url or (
                '/%s/%s/tournament/profile' % (db_name, tournament.slug)
            ),
            'back_url': back_url or '',
        }, lazy=False)

    def _render_live_board_squads(self, tournament, db_name, theme):
        logo_url = ''
        if _pj_has_binary(tournament, 'logo'):
            logo_url = self._live_board_image_url(
                db_name, 'auction.tournament', tournament.id, 'logo',
            )
        date_label, venue = self._live_board_tournament_facts(tournament)
        return request.render('auction_module.live_board_squads_template', {
            'tournament': tournament,
            'theme': theme,
            'db_name': db_name,
            'teams': self._live_board_squad_teams(tournament, db_name),
            'logo_url': logo_url,
            'date_label': date_label,
            'venue': venue,
            'profile_url': '/%s/%s/tournament/profile' % (db_name, tournament.slug),
        }, lazy=False)

    @http.route('/auction/live-board', type='http', auth='none', website=False)
    def auction_live_board_legacy(self, **kw):
        """Redirect legacy /auction/live-board URL to the db-slug-based URL."""
        from odoo.http import db_monodb, db_list
        db_name = db_monodb(request.httprequest)
        if not db_name:
            # If multiple DBs exist, pick the first one
            dbs = db_list(force=True, httprequest=request.httprequest)
            if dbs:
                db_name = dbs[0]
            else:
                return self._not_found()
        
        with self._with_db(db_name) as ok:
            if not ok:
                return self._not_found()
            tournament = request.env['auction.tournament'].sudo().search(
                [('active', '=', True)], limit=1
            )
            if tournament and tournament.slug:
                return werkzeug.utils.redirect('/{}/{}/auction/live-board'.format(db_name, tournament.slug), 301)
        return self._not_found()

    @http.route('/<string:tournament_slug>/auction/live-board', type='http', auth='none', website=False)
    def auction_live_board_slug_legacy(self, tournament_slug, **kw):
        """Redirect old slug-only URL to db-prefixed URL."""
        db_name = self._resolve_db_for_slug(tournament_slug)
        if not db_name:
            return self._not_found()
        return werkzeug.utils.redirect('/{}/{}/auction/live-board'.format(db_name, tournament_slug), 301)

    @http.route('/<string:db_name>/<string:tournament_slug>/auction/live-board',
                type='http', auth='none', website=False, methods=['GET', 'POST'], csrf=False)
    def auction_live_board(self, db_name, tournament_slug, **kw):
        with self._with_db(db_name) as ok:
            if not ok:
                return self._not_found()
            env = request.env
            tournament = env['auction.tournament'].sudo().search(
                [('slug', '=', tournament_slug)], limit=1
            )

            if not tournament:
                return self._not_found()

            theme = tournament.player_display_template or 'vanilla'

            has_rules = env['auction.auction'].sudo().search_count(
                [('tournament_id', '=', tournament.id)]
            ) > 0
            has_players = env['auction.team.player'].sudo().search_count([]) > 0
            auction_ready = has_rules and has_players

            declared_complete = self._live_board_auction_complete(tournament)
            page_ctx = {
                'tournament': tournament,
                'theme': theme,
                'db_name': db_name,
            }
            # Live feed stays up while the board is on. Otherwise:
            # no rules → the existing waiting page, rules set → start teaser,
            # declared complete → squads.
            if tournament.live_board_active and auction_ready:
                pass
            elif declared_complete:
                html = self._render_live_board_profile(tournament, db_name, theme)
            elif has_rules:
                logo_url = ''
                if _pj_has_binary(tournament, 'logo'):
                    logo_url = self._live_board_image_url(
                        db_name, 'auction.tournament', tournament.id, 'logo',
                    )
                date_label, venue = self._live_board_event_facts(tournament)
                html = request.render('auction_module.live_board_teaser_template', dict(
                    page_ctx,
                    logo_url=logo_url,
                    date_label=date_label,
                    venue=venue,
                ), lazy=False)
            elif not auction_ready:
                html = request.render('auction_module.welcome_message_template', page_ctx, lazy=False)
            else:
                html = request.render('auction_module.live_board_offline_template', page_ctx, lazy=False)

            if tournament.live_board_active and auction_ready:
                # Optional Tournament Code gate (see live_board_code_protected).
                # When protected: unlock once, then remember via session + cookie.
                if not self._live_board_access_granted(tournament):
                    entered = (kw.get('tournament_code') or '').strip()
                    if request.httprequest.method == 'POST':
                        if not (tournament.tournament_code or '').strip():
                            return self._render_live_board_unlock(
                                tournament, db_name, tournament_slug, theme=theme,
                                error='This tournament has no access code yet. Ask the organiser to open the tournament form and share the Tournament Code.',
                                entered_code=entered,
                            )
                        if self._live_board_try_unlock(tournament, entered):
                            return self._live_board_unlock_redirect(
                                db_name, tournament_slug, tournament,
                            )
                        return self._render_live_board_unlock(
                            tournament, db_name, tournament_slug, theme=theme,
                            error='Invalid tournament code. Please check with the organiser.',
                            entered_code=entered,
                        )
                    return self._render_live_board_unlock(
                        tournament, db_name, tournament_slug, theme=theme,
                    )

                html = request.render('auction_module.public_live_board_template', {
                    'tournament': tournament,
                    'theme': theme,
                    'db_name': db_name,
                    'tournament_slug': tournament_slug,
                    'sse_enabled': request.env['ir.config_parameter'].sudo().get_param(
                        'auction.sse.enabled', 'False'
                    ) in ('True', 'true', '1'),
                    'social_links': self._live_board_social_links(),
                    # Lets the break countdown ignore a wrong viewer clock.
                    'server_now_ms': int(time.time() * 1000),
                }, lazy=False)
        return request.make_response(html, [('Content-Type', 'text/html; charset=utf-8')])

    @http.route('/<string:db_name>/<string:tournament_slug>/tournament/profile',
                type='http', auth='none', website=False, sitemap=False)
    def tournament_profile(self, db_name, tournament_slug, **kw):
        """Public tournament profile. Same page the finished live-board link opens."""
        with self._with_db(db_name) as ok:
            if not ok:
                return self._not_found()
            tournament = request.env['auction.tournament'].sudo().search(
                [('slug', '=', tournament_slug)], limit=1
            )
            if not tournament or not self._live_board_auction_complete(tournament):
                return werkzeug.utils.redirect(
                    '/%s/%s/auction/live-board' % (db_name, tournament_slug), 302,
                )
            theme = tournament.player_display_template or 'vanilla'
            html = self._render_live_board_profile(tournament, db_name, theme)
        return request.make_response(html, [('Content-Type', 'text/html; charset=utf-8')])

    @http.route('/<string:db_name>/<string:tournament_slug>/auction/squads',
                type='http', auth='none', website=False, sitemap=False)
    def auction_squads(self, db_name, tournament_slug, **kw):
        """Squad list reached from the completed-auction tournament profile."""
        with self._with_db(db_name) as ok:
            if not ok:
                return self._not_found()
            tournament = request.env['auction.tournament'].sudo().search(
                [('slug', '=', tournament_slug)], limit=1
            )
            if not tournament or not self._live_board_auction_complete(tournament):
                return werkzeug.utils.redirect(
                    '/%s/%s/auction/live-board' % (db_name, tournament_slug), 302,
                )
            theme = tournament.player_display_template or 'vanilla'
            html = self._render_live_board_squads(tournament, db_name, theme)
        return request.make_response(html, [('Content-Type', 'text/html; charset=utf-8')])

    @http.route('/auction/live-board/data', type='http', auth='none', website=False, csrf=False)
    def auction_live_board_data_legacy(self, **kw):
        """Redirect legacy /auction/live-board/data URL to the db-slug-based URL."""
        from odoo.http import db_monodb, db_list
        db_name = db_monodb(request.httprequest)
        if not db_name:
            # If multiple DBs exist, pick the first one
            dbs = db_list(force=True, httprequest=request.httprequest)
            if dbs:
                db_name = dbs[0]
            else:
                return self._not_found()
        
        with self._with_db(db_name) as ok:
            if not ok:
                return self._not_found()
            tournament = request.env['auction.tournament'].sudo().search(
                [('active', '=', True)], limit=1
            )
            if tournament and tournament.slug:
                return werkzeug.utils.redirect('/{}/{}/auction/live-board/data'.format(db_name, tournament.slug), 301)
        return self._not_found()

    @http.route('/<string:tournament_slug>/auction/live-board/data', type='http', auth='none', website=False, csrf=False)
    def auction_live_board_data_slug_legacy(self, tournament_slug, **kw):
        """Redirect old slug-only URL to db-prefixed URL."""
        db_name = self._resolve_db_for_slug(tournament_slug)
        if not db_name:
            return self._not_found()
        return werkzeug.utils.redirect('/{}/{}/auction/live-board/data'.format(db_name, tournament_slug), 301)

    @http.route('/<string:db_name>/<string:tournament_slug>/auction/live-board/data', type='http', auth='none', website=False, csrf=False)
    def auction_live_board_data(self, db_name, tournament_slug, **kw):
        with self._with_db(db_name) as ok:
            if not ok:
                return request.make_response(
                    json.dumps({'error': 'unknown database'}),
                    headers=[('Content-Type', 'application/json')]
                )
            env = request.env
            tournament = env['auction.tournament'].sudo().search(
                [('slug', '=', tournament_slug)], limit=1
            )

            if not tournament:
                return request.make_response(
                    json.dumps({'error': 'tournament not found'}),
                    headers=[('Content-Type', 'application/json')]
                )

            if not tournament.live_board_active:
                return request.make_response(
                    json.dumps({
                        'live_board_active': False,
                        'auction_complete': bool(self._live_board_auction_complete(tournament)),
                        'has_rules': bool(self._tournament_auction_rules_ready(tournament)),
                    }),
                    headers=[('Content-Type', 'application/json'), ('Cache-Control', 'no-store')]
                )

            if not self._live_board_access_granted(tournament):
                return _http_response(
                    json.dumps({
                        'error': 'locked',
                        'message': 'Tournament code required',
                        'live_board_active': True,
                    }),
                    headers=[('Content-Type', 'application/json')],
                    status=403,
                )

            from odoo.addons.auction_module.services.auction_live_snapshot_service import (
                get_or_rebuild_snapshot,
            )
            result = get_or_rebuild_snapshot(env, tournament, 'lb') or {
                'live_board_active': True,
                'no_auction': True,
            }
            body = json.dumps(result)

        return request.make_response(
            body,
            headers=[('Content-Type', 'application/json'), ('Cache-Control', 'no-store')]
        )

    @http.route('/<string:db_name>/<string:tournament_slug>/auction/live-board/break-info',
                type='http', auth='none', website=False, csrf=False)
    def auction_live_board_break_info(self, db_name, tournament_slug, **kw):
        headers = [('Content-Type', 'application/json'), ('Cache-Control', 'no-store')]
        with self._with_db(db_name) as ok:
            tournament = ok and request.env['auction.tournament'].sudo().search(
                [('slug', '=', tournament_slug)], limit=1
            )
            if not tournament or not tournament.live_board_active:
                return _http_response(
                    json.dumps({'error': 'not found'}), headers=headers, status=404,
                )
            # Same Tournament Code gate as the board itself.
            if not self._live_board_access_granted(tournament):
                return _http_response(
                    json.dumps({'error': 'locked'}), headers=headers, status=403,
                )
            body = json.dumps(self._live_board_break_info(tournament, db_name))
        return request.make_response(body, headers)

    # ── Auction Dashboard ─────────────────────────────────────────────────────

    @http.route('/auction/dashboard', type='http', auth='user', website=True)
    def auction_dashboard(self, **kw):
        tournament = self._resolve_tournament()
        payment_tracker_url = ''
        if tournament and tournament.slug:
            db_name = request.env.cr.dbname
            payment_tracker_url = '/{}/{}/auction/payment-marker'.format(db_name, tournament.slug)
        return request.render('auction_module.auction_dashboard_template', {
            'tournament': tournament,
            'payment_tracker_url': payment_tracker_url,
        })

    @http.route('/auction/dashboard/data', type='http', auth='user', website=False, csrf=False)
    def auction_dashboard_data(self, **kw):
        env = request.env
        tournament = self._resolve_tournament()

        # Always count ALL players by state (not filtered by tournament).
        # This ensures the registration pie chart always shows real data,
        # even if some players were created without a tournament link.
        draft_count   = env['auction.team.player'].sudo().search_count([('state', '=', 'draft')])
        auction_count = env['auction.team.player'].sudo().search_count([('state', '=', 'auction')])
        sold_count    = env['auction.team.player'].sudo().search_count([('state', '=', 'sold')])
        unsold_count  = env['auction.team.player'].sudo().search_count([('state', '=', 'unsold')])

        def pub_img(model, record_id, field):
            return '/auction/public/image/%s/%d/%s' % (model, record_id, field)

        auc_domain = [('tournament_id', '=', tournament.id)] if tournament else []
        auctions = env['auction.auction'].sudo().search(auc_domain)

        # Look up the on-stage player once so tier-based max_call caps are applied.
        on_stage_domain = [('is_on_stage', '=', True)]
        if tournament:
            on_stage_domain.append(('tournament_id', '=', tournament.id))
        on_stage = env['auction.team.player'].sudo().search(
            on_stage_domain, limit=1
        )
        player_on_stage = on_stage if on_stage else None

        teams_data = []
        for auc in auctions:
            team = auc.team_id
            if not team:
                continue

            top_player_line = env['auction.auction.player'].sudo().search(
                [('auction_id', '=', auc.id)],
                order='points desc',
                limit=1,
            )

            top_player_info = None
            if top_player_line:
                player = top_player_line.player_id
                top_player_info = {
                    'name': player.name or '',
                    'photo_url': pub_img('auction.team.player', player.id, 'photo') if player.photo else '',
                    'points': top_player_line.points,
                    'role': player.role or '',
                }

            teams_data.append({
                'id': team.id,
                'name': team.name or '',
                'manager': team.manager or '',
                'logo_url': pub_img('auction.team', team.id, 'logo') if team.logo else '',
                'total_points': auc.total_point,
                'remaining_points': auc.remaining_points,
                'remaining_players': auc.remaining_players_count,
                'max_players': auc.max_players,
                'max_call': auc.get_max_bid_for_team(auc, player_on_stage),
                'players_bought': len(auc.player_ids),
                'top_player': top_player_info,
            })

        result = {
            'player_counts': {
                'draft':   draft_count,
                'auction': auction_count,
                'sold':    sold_count,
                'unsold':  unsold_count,
            },
            'teams': teams_data,
            'tournament': {
                'name':        tournament.name        if tournament else '',
                'description': tournament.description if tournament else '',
                'logo_url':    pub_img('auction.tournament', tournament.id, 'logo') if tournament and tournament.logo else '',
            },
        }

        return request.make_response(
            json.dumps(result),
            headers=[('Content-Type', 'application/json'), ('Cache-Control', 'no-store')],
        )

    # ── Player Detail Dashboard ───────────────────────────────────────────────

    @http.route('/auction/player-dashboard/data', type='http', auth='user', website=False, csrf=False)
    def player_dashboard_data(self, **kw):
        headers = [
            ('Content-Type', 'application/json; charset=utf-8'),
            ('Cache-Control', 'no-store'),
        ]
        fallback = {
            'error': 'dashboard_failed',
            'total': 0,
            'state_counts': {'draft': 0, 'auction': 0, 'sold': 0, 'unsold': 0},
            'icon_count': 0,
            'paid_count': 0,
            'unpaid_count': 0,
            'draft_players': [],
            'daily': [],
            'roles': [],
            'positions': [],
            'tournament_type': 'cricket',
            'tiers': [],
            'team_player_counts': [],
            'icon_players': [],
            'tournament_id': None,
            'tournament_name': '',
            'tournament_logo': '',
            'tournaments': [],
            'show_tournament_filter': False,
            'view_ids': {},
        }
        try:
            tour = self._resolve_pd_tournament(kw.get('tournament_id'))
            if tour:
                fallback['tournament_id'] = tour.id
                fallback['tournament_name'] = tour.name or ''
                fallback['tournament_type'] = tour.tournament_type or 'cricket'
        except Exception:
            _logger.exception('player_dashboard tournament resolve failed')
        try:
            data = request.env['auction.team.player'].get_player_dashboard_data(
                kw.get('tournament_id'),
            )
            if data.get('tournament_id'):
                fallback['tournament_id'] = data['tournament_id']
                fallback['tournament_name'] = data.get('tournament_name') or ''
            return request.make_response(
                json.dumps(data, default=str),
                headers=headers,
            )
        except Exception:
            _logger.exception('player_dashboard_data failed')
            return request.make_response(json.dumps(fallback), headers=headers)

    def _pd_read_group_counts(self, Player, domain, groupby_field):
        """Map groupby value → count without loading player rows."""
        groups = Player.read_group(domain, [groupby_field], [groupby_field], lazy=False)
        out = {}
        for g in groups:
            out[g.get(groupby_field)] = g.get('__count') or 0
        return out

    def _player_dashboard_data_payload(self, **kw):
        env = request.env
        skip_ctx = {'auction_skip_tournament_security': True}
        Player    = env['auction.team.player'].sudo().with_context(**skip_ctx)
        AucPlayer = env['auction.auction.player'].sudo().with_context(**skip_ctx)

        def pub_img(model, rec_id, field):
            return '/auction/public/image/%s/%d/%s' % (model, rec_id, field)

        # ── Tournament scope: navbar Active Tournament ───────────────────────
        tournament_choices, show_tournament_filter, _is_saas = (
            self._pm_tournament_filter_meta()
        )
        user_tournament = self._resolve_pd_tournament(kw.get('tournament_id'))

        if user_tournament:
            t_domain = [('tournament_id', '=', user_tournament.id)]
        else:
            # No accessible tournament → show nothing (do not leak all data)
            t_domain = [('id', '=', False)]

        # ── Aggregates (read_group — never load every player row) ─────────────
        states = ['draft', 'auction', 'sold', 'unsold']
        state_counts = {s: 0 for s in states}
        for key, n in self._pd_read_group_counts(Player, t_domain, 'state').items():
            if key in state_counts:
                state_counts[key] = n
        total = sum(state_counts.values())

        tournament_type = (user_tournament.tournament_type if user_tournament else 'cricket') or 'cricket'
        is_football = tournament_type == 'football'

        # ── Last 10 draft players (never read photo binaries) ────────────────
        last_draft = Player.search_read(
            t_domain + [('state', '=', 'draft')],
            ['name', 'role', 'tier_id', 'base_price', 'create_date', 'dominant_position_id'],
            order='create_date desc',
            limit=10,
        )
        draft_ids = [row['id'] for row in last_draft]
        draft_photo_ids = set(Player.search([
            ('id', 'in', draft_ids or [0]),
            ('photo', '!=', False),
        ]).ids) if draft_ids else set()
        draft_players = []
        for p in last_draft:
            if is_football:
                pos = p.get('dominant_position_id')
                display_role = (pos[1] if pos else '') or (p.get('role') or '')
            else:
                display_role = p.get('role') or ''
            tier = p.get('tier_id')
            create_date = p.get('create_date')
            draft_players.append({
                'name':        p.get('name') or '',
                'role':        display_role,
                'tier':        tier[1] if tier else '',
                'base_price':  p.get('base_price') or 0,
                'photo_url':   pub_img('auction.team.player', p['id'], 'photo') if p['id'] in draft_photo_ids else '',
                'create_date': create_date.strftime('%d %b %Y') if create_date else '',
            })

        # ── Last 5 days daily registrations ──────────────────────────────────
        tz = pytz.timezone('Asia/Kolkata')
        today_local = datetime.now(tz).date()
        day_labels = []
        day_keys = {}
        for i in range(4, -1, -1):
            day = today_local - timedelta(days=i)
            day_labels.append(day)
            day_keys[day.isoformat()] = day.strftime('%d %b')
        range_start = tz.localize(datetime(
            day_labels[0].year, day_labels[0].month, day_labels[0].day, 0, 0, 0,
        )).astimezone(pytz.utc).replace(tzinfo=None)
        daily_counts = {day.strftime('%d %b'): 0 for day in day_labels}
        try:
            day_groups = Player.read_group(
                t_domain + [('create_date', '>=', fields.Datetime.to_string(range_start))],
                ['create_date'],
                ['create_date:day'],
                lazy=False,
            )
            for g in day_groups:
                raw = g.get('create_date:day') or g.get('create_date')
                iso = ''
                if hasattr(raw, 'strftime'):
                    iso = raw.strftime('%Y-%m-%d')
                elif isinstance(raw, str) and len(raw) >= 10:
                    iso = raw[:10]
                label = day_keys.get(iso)
                if label:
                    daily_counts[label] += g.get('__count') or 0
        except Exception:
            _logger.debug('player dashboard daily read_group fallback', exc_info=True)
        daily = [{'label': day.strftime('%d %b'), 'count': daily_counts[day.strftime('%d %b')]}
                 for day in day_labels]

        # ── Role / position / tier / team via read_group ─────────────────────
        role_counts = {}
        for key, n in self._pd_read_group_counts(Player, t_domain, 'role').items():
            role = ((key or 'Unknown').strip() or 'Unknown')
            role_counts[role] = role_counts.get(role, 0) + n
        position_counts = {}
        if is_football:
            for key, n in self._pd_read_group_counts(Player, t_domain, 'dominant_position_id').items():
                pos_name = (key[1] if key else 'Unknown')
                pos_name = (pos_name or 'Unknown').strip() or 'Unknown'
                position_counts[pos_name] = position_counts.get(pos_name, 0) + n
        tier_counts = {}
        for key, n in self._pd_read_group_counts(Player, t_domain, 'tier_id').items():
            tier_name = key[1] if key else 'No Tier'
            tier_counts[tier_name] = tier_counts.get(tier_name, 0) + n
        team_counts = {}
        for key, n in self._pd_read_group_counts(Player, t_domain, 'assigned_team_id').items():
            if not key:
                continue
            team_counts[key[1] or 'Unknown'] = team_counts.get(key[1] or 'Unknown', 0) + n
        roles = [{'label': k, 'count': v} for k, v in sorted(role_counts.items(), key=lambda x: -x[1])]
        positions = [{'label': k, 'count': v} for k, v in sorted(position_counts.items(), key=lambda x: -x[1])]
        tiers = [{'label': k, 'count': v} for k, v in sorted(tier_counts.items(), key=lambda x: -x[1])]
        team_player_counts = [{'label': k, 'count': v}
                               for k, v in sorted(team_counts.items(), key=lambda x: -x[1])]

        # ── Icon / paid flags ─────────────────────────────────────────────────
        icon_count = 0
        for key, n in self._pd_read_group_counts(Player, t_domain, 'icon_player').items():
            if key:
                icon_count += n
        paid_count = unpaid_count = 0
        for key, n in self._pd_read_group_counts(Player, t_domain, 'amount_paid').items():
            if key:
                paid_count += n
            else:
                unpaid_count += n

        # ── Icon / Key players with team assignment ───────────────────────────
        icon_rows = Player.search_read(
            t_domain + [('icon_player', '=', True)],
            ['name', 'role', 'tier_id', 'assigned_team_id', 'dominant_position_id'],
            order='assigned_team_id, name',
        )
        icon_ids = [row['id'] for row in icon_rows]
        icon_photo_ids = set(Player.search([
            ('id', 'in', icon_ids or [0]),
            ('photo', '!=', False),
        ]).ids) if icon_ids else set()
        team_logo_ids = set()
        team_ids = [
            row['assigned_team_id'][0]
            for row in icon_rows
            if row.get('assigned_team_id')
        ]
        if team_ids:
            team_logo_ids = set(env['auction.team'].sudo().search([
                ('id', 'in', team_ids),
                ('logo', '!=', False),
            ]).ids)
        icon_list = []
        icon_points = {}
        if icon_ids:
            for line in AucPlayer.search_read(
                [('player_id', 'in', icon_ids)],
                ['player_id', 'points'],
                order='points desc',
            ):
                pid = line['player_id'][0] if line.get('player_id') else False
                if pid and pid not in icon_points:
                    icon_points[pid] = line.get('points') or 0
        for p in icon_rows:
            if is_football:
                pos = p.get('dominant_position_id')
                display_role = (pos[1] if pos else '') or (p.get('role') or '')
            else:
                display_role = p.get('role') or ''
            team = p.get('assigned_team_id')
            team_id = team[0] if team else False
            tier = p.get('tier_id')
            icon_list.append({
                'name':      p.get('name') or '',
                'role':      display_role,
                'tier':      tier[1] if tier else '',
                'team':      team[1] if team else 'Unassigned',
                'team_logo': pub_img('auction.team', team_id, 'logo')
                             if team_id and team_id in team_logo_ids else '',
                'points':    icon_points.get(p['id'], 0),
                'photo_url': pub_img('auction.team.player', p['id'], 'photo') if p['id'] in icon_photo_ids else '',
            })

        # ── Resolve view IDs ─────────────────────────────────────────────────
        def _ref(xml_id):
            try:
                return request.env.ref('auction_module.' + xml_id).id
            except Exception:
                return False

        result = {
            'total':             total,
            'state_counts':      state_counts,
            'icon_count':        icon_count,
            'paid_count':        paid_count,
            'unpaid_count':      unpaid_count,
            'draft_players':     draft_players,
            'daily':             daily,
            'roles':             roles,
            'positions':         positions,
            'tournament_type':   tournament_type,
            'tiers':             tiers,
            'team_player_counts': team_player_counts,
            'icon_players':      icon_list,
            'tournament_id':     user_tournament.id if user_tournament else None,
            'tournament_name':   user_tournament.name if user_tournament else '',
            'tournament_logo':   (
                pub_img('auction.tournament', user_tournament.id, 'logo')
                if user_tournament and env['auction.tournament'].sudo().search_count([
                    ('id', '=', user_tournament.id),
                    ('logo', '!=', False),
                ]) else ''
            ),
            'tournaments': tournament_choices,
            'show_tournament_filter': show_tournament_filter,
            'view_ids': {
                'kanban': _ref('view_auction_team_player_kanban'),
                'list':   _ref('view_auction_team_player_tree'),
            },
        }
        return request.make_response(
            json.dumps(result),
            headers=[('Content-Type', 'application/json; charset=utf-8'), ('Cache-Control', 'no-store')],
        )

    def _resolve_pd_tournament(self, tournament_id=None):
        """Player Dashboard follows the navbar Active Tournament."""
        env = request.env
        Tournament = env['auction.tournament'].sudo().with_context(active_test=False)
        user = env.user.sudo().with_context(active_test=False)

        if tournament_id:
            try:
                tid = int(tournament_id)
            except (TypeError, ValueError):
                tid = 0
            if tid:
                rec = Tournament.browse(tid).exists()
                if rec:
                    return rec

        tournament = Tournament.browse()
        get_working = getattr(user, 'get_working_tournament', None)
        if callable(get_working):
            try:
                tournament = get_working()
            except Exception:
                tournament = Tournament.browse()
        if not tournament:
            tournament = user.tournament_id or user.tournament_ids[:1]
        return tournament

    # ── Squad Poster (Instagram 4:5 · 1080×1350, export 2160×2700) ─────────────

    SP_CANVAS_W = 1080
    SP_CANVAS_H = 1350

    def _sp_b64_uri(self, binary, mime='image/jpeg', size=None, quality=95):
        """Binary field → data URI; optional resize for crisp poster cards."""
        if not binary:
            return ''
        raw = binary
        try:
            if size:
                processed = image_process(raw, size=size, quality=quality)
                if processed:
                    raw = processed
        except Exception:
            pass
        if isinstance(raw, bytes):
            raw = raw.decode('ascii')
        return 'data:%s;base64,%s' % (mime, raw)

    def _sp_logo_uri(self, binary, size=(360, 360)):
        """
        Team/tournament logo → PNG on a transparent square.

        Conservative plate removal only: edge-flood when 3+ corners are a solid
        white/black plate. Never globally deletes white (preserves white logo art).
        If unsure, keeps the original mark intact.
        """
        if not binary:
            return ''
        from io import BytesIO
        from PIL import Image
        try:
            raw = binary
            if isinstance(raw, str):
                raw = base64.b64decode(raw)
            elif isinstance(raw, bytes):
                try:
                    Image.open(BytesIO(raw)).verify()
                    # verify() exhausts; reopen below
                except Exception:
                    try:
                        raw = base64.b64decode(raw)
                    except Exception:
                        pass

            src = Image.open(BytesIO(raw if isinstance(raw, (bytes, bytearray)) else base64.b64decode(binary)))
            try:
                from PIL import ImageOps
                src = ImageOps.exif_transpose(src)
            except Exception:
                pass

            rgba = src.convert('RGBA')
            tw, th = size

            def _fit(img, use_mask=True):
                img = img.copy()
                img.thumbnail((tw - 8, th - 8), Image.LANCZOS)
                canvas = Image.new('RGBA', (tw, th), (0, 0, 0, 0))
                ow, oh = img.size
                if use_mask:
                    canvas.paste(img, ((tw - ow) // 2, (th - oh) // 2), img)
                else:
                    canvas.paste(img, ((tw - ow) // 2, (th - oh) // 2))
                buf = BytesIO()
                canvas.save(buf, format='PNG', optimize=True)
                return 'data:image/png;base64,%s' % base64.b64encode(buf.getvalue()).decode('ascii')

            # Already transparent artwork — never re-key
            if 'A' in src.getbands():
                a0, _a1 = rgba.split()[-1].getextrema()
                if a0 < 250:
                    return _fit(rgba, use_mask=True)

            w, h = rgba.size
            if w < 8 or h < 8:
                return _fit(rgba, use_mask=False)

            pix = rgba.load()

            def _is_white(r, g, b, a):
                return a >= 20 and r >= 242 and g >= 242 and b >= 242

            def _is_black(r, g, b, a):
                return a >= 20 and r <= 14 and g <= 14 and b <= 14

            corners = [
                pix[2, 2], pix[w - 3, 2], pix[2, h - 3], pix[w - 3, h - 3]
            ]
            white_n = sum(1 for c in corners if _is_white(c[0], c[1], c[2], c[3]))
            black_n = sum(1 for c in corners if _is_black(c[0], c[1], c[2], c[3]))
            mode = 'white' if white_n >= 3 else ('black' if black_n >= 3 else None)

            if not mode:
                # No clear plate — keep logo as-is (white details preserved)
                return _fit(rgba, use_mask=False)

            match = _is_white if mode == 'white' else _is_black
            work = rgba.copy()
            wp = work.load()
            visited = [[False] * w for _ in range(h)]
            stack = []
            for x in range(w):
                stack.append((x, 0))
                stack.append((x, h - 1))
            for y in range(h):
                stack.append((0, y))
                stack.append((w - 1, y))
            cleared = 0
            while stack:
                x, y = stack.pop()
                if x < 0 or y < 0 or x >= w or y >= h or visited[y][x]:
                    continue
                visited[y][x] = True
                r, g, b, a = wp[x, y]
                if not match(r, g, b, a):
                    continue
                wp[x, y] = (r, g, b, 0)
                cleared += 1
                stack.extend(((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)))

            total = float(w * h)
            bbox = work.split()[-1].getbbox()
            # Require a real plate removal that still leaves a solid mark
            if not bbox or cleared < total * 0.10 or cleared > total * 0.70:
                return _fit(rgba, use_mask=False)

            return _fit(work.crop(bbox), use_mask=True)
        except Exception:
            _logger.exception('Squad poster logo clean failed; falling back')
            return self._sp_b64_uri(binary, mime='image/png', size=size, quality=95)

    def _sp_open_image(self, binary):
        """Decode an Odoo binary/base64 field into a PIL RGB image."""
        from io import BytesIO
        from PIL import Image, ImageOps
        raw = self._public_image_raw_bytes(binary)
        if not raw:
            return None
        try:
            im = Image.open(BytesIO(raw))
            try:
                im = ImageOps.exif_transpose(im)
            except Exception:
                pass
            return im.convert('RGB')
        except Exception:
            return None

    def _sp_detect_face_box(self, im):
        """
        Best-effort face box (x, y, w, h) in image pixels.
        Prefer OpenCV Haar when available; otherwise YCbCr skin-blob + head bias.
        """
        W, H = im.size
        # 1) OpenCV Haar (frontal + alt) — strongest when package is installed
        cv_box = self._sp_detect_face_opencv(im)
        if cv_box:
            return cv_box

        # 2) YCbCr skin blob in upper torso (works for Indian skin tones without cv2)
        skin_box = self._sp_detect_face_skin(im)
        if skin_box:
            return skin_box

        # 3) Soft center-of-mass skin heuristic
        cx, cy, conf = self._sp_estimate_face_center(im, with_confidence=True)
        if conf >= 0.008:
            fw = int(min(W, H) * (0.38 if H > W * 1.25 else 0.46))
            fh = int(fw * 1.15)  # face boxes are slightly taller than wide
            x = int(cx * W - fw / 2.0)
            y = int(cy * H - fh * 0.42)
            x = max(0, min(x, W - fw))
            y = max(0, min(y, H - fh))
            return x, y, max(24, fw), max(24, fh)

        # 4) Portrait fallback — upper-center (typical jersey / selfie / full-body head)
        fw = int(min(W, H) * (0.42 if H > W * 1.35 else 0.50))
        fh = int(fw * 1.20)
        x = max(0, (W - fw) // 2)
        # For tall full-body shots, head is usually in the top ~22% of the frame
        y = max(0, int(H * (0.04 if H > W * 1.35 else 0.06)))
        if y + fh > H:
            y = max(0, H - fh)
        return x, y, fw, fh

    def _sp_yunet_detector(self):
        """Return (factory, model path) for YuNet, or a reason it cannot run.

        Production was cropping with the skin-color guess because this lookup
        failed there, while the local venv found ``cv2.FaceDetectorYN``.
        """
        global _YUNET_WARNED
        try:
            import cv2
        except Exception as exc:
            reason = 'OpenCV is not installed (%s)' % exc
        else:
            factory = None
            if hasattr(cv2, 'FaceDetectorYN') and hasattr(cv2.FaceDetectorYN, 'create'):
                factory = cv2.FaceDetectorYN.create
            elif hasattr(cv2, 'FaceDetectorYN_create'):
                factory = cv2.FaceDetectorYN_create
            else:
                face_mod = getattr(cv2, 'face', None)
                if face_mod is not None and hasattr(face_mod, 'FaceDetectorYN'):
                    factory = face_mod.FaceDetectorYN.create
            if factory is None:
                reason = 'this OpenCV build has no FaceDetectorYN (%s)' % getattr(cv2, '__version__', '?')
            else:
                names = ('face_detection_yunet_2023mar.onnx',)
                paths = []
                try:
                    from odoo.modules.module import get_resource_path
                    found = get_resource_path('auction_module', 'data', names[0])
                    if found:
                        paths.append(found)
                except Exception:
                    pass
                paths.append(os.path.abspath(os.path.join(
                    os.path.dirname(__file__), '..', 'data', names[0],
                )))
                model = next((path for path in paths if path and os.path.isfile(path)), None)
                if not model:
                    reason = 'YuNet model file is missing from auction_module/data'
                else:
                    return factory, model
        if not _YUNET_WARNED:
            _YUNET_WARNED = True
            _logger.warning('squad face centering is off: %s', reason)
        return None

    def _sp_detect_face_yunet(self, im):
        """Return (x, y, w, h) from OpenCV YuNet, or None.

        OpenCV 5 dropped Haar cascades, so the old detector always missed and
        the squad crop fell back to the top of the photo.
        """
        try:
            from odoo.addons.auction_module.services.yunet_guard import detect_faces
            width, height = im.size
            if width < 16 or height < 16:
                return None
            max_side = 800
            scale = 1.0
            work = im
            if max(width, height) > max_side:
                scale = max_side / float(max(width, height))
                work = im.resize((
                    max(32, int(width * scale)),
                    max(32, int(height * scale)),
                ))
            faces = [
                face for face in detect_faces(work)
                if face[4] >= 0.6 and face[2] >= 12 and face[3] >= 12
            ]
            if not faces:
                return None
            best = None
            best_rank = -1.0
            for row in faces:
                x, y, fw, fh = float(row[0]), float(row[1]), float(row[2]), float(row[3])
                score = float(row[-1])
                if score < 0.6 or fw < 12 or fh < 12:
                    continue
                rank = fw * fh * score
                if rank > best_rank:
                    best_rank = rank
                    best = (x, y, fw, fh)
            if not best:
                return None
            x, y, fw, fh = best
            if scale != 1.0:
                inv = 1.0 / scale
                x, y, fw, fh = x * inv, y * inv, fw * inv, fh * inv
            x = int(round(x))
            y = int(round(y))
            fw = max(24, int(round(fw)))
            fh = max(24, int(round(fh)))
            x = max(0, min(x, width - 1))
            y = max(0, min(y, height - 1))
            fw = min(fw, width - x)
            fh = min(fh, height - y)
            if fw < 16 or fh < 16:
                return None
            return x, y, fw, fh
        except Exception:
            global _YUNET_WARNED
            if not _YUNET_WARNED:
                _YUNET_WARNED = True
                _logger.warning('squad face centering is off', exc_info=True)
            return None

    def _sp_detect_face_opencv(self, im):
        """Return (x,y,w,h) via YuNet, then Haar cascades, or None."""
        yunet_box = self._sp_detect_face_yunet(im)
        if yunet_box:
            return yunet_box
        try:
            import cv2
            import numpy as np
            import os
        except Exception:
            return None
        try:
            W, H = im.size
            # Work on a moderate-size copy for speed / stability
            scale = 1.0
            work = im
            max_side = 720
            if max(W, H) > max_side:
                scale = max_side / float(max(W, H))
                nw, nh = max(32, int(W * scale)), max(32, int(H * scale))
                work = im.resize((nw, nh), resample=1)
            arr = np.array(work.convert('RGB'))
            gray = cv2.cvtColor(arr, cv2.COLOR_RGB2GRAY)
            gray = cv2.equalizeHist(gray)
            base = getattr(cv2.data, 'haarcascades', '') or ''
            names = (
                'haarcascade_frontalface_default.xml',
                'haarcascade_frontalface_alt2.xml',
                'haarcascade_frontalface_alt.xml',
                'haarcascade_profileface.xml',
            )
            cascades = []
            for name in names:
                for cp in (
                    os.path.join(base, name) if base else '',
                    '/usr/share/opencv4/haarcascades/' + name,
                    '/usr/share/opencv/haarcascades/' + name,
                ):
                    if cp and os.path.exists(cp):
                        c = cv2.CascadeClassifier(cp)
                        if not c.empty():
                            cascades.append(c)
                            break
            if not cascades:
                return None

            w0, h0 = work.size
            min_sz = (max(28, w0 // 14), max(28, h0 // 14))
            candidates = []
            # One cascade + one scale pass — enough for posters, much faster on load
            faces = cascades[0].detectMultiScale(
                gray, scaleFactor=1.1, minNeighbors=4, minSize=min_sz,
                flags=cv2.CASCADE_SCALE_IMAGE,
            )
            for (x, y, fw, fh) in faces:
                candidates.append((int(x), int(y), int(fw), int(fh)))

            if not candidates:
                return None

            best = None
            best_score = -1
            for (x, y, fw, fh) in candidates:
                area = fw * fh
                if area < (w0 * h0) * 0.01:
                    continue
                cy = y + fh / 2.0
                if cy > h0 * 0.82:
                    continue
                # Prefer larger faces higher in frame (headshots / standing portraits)
                height_bias = 1.45 if cy < h0 * 0.40 else (1.15 if cy < h0 * 0.55 else 0.85)
                aspect = fw / float(max(1, fh))
                aspect_bias = 1.2 if 0.65 <= aspect <= 1.15 else 0.75
                score = area * height_bias * aspect_bias
                if score > best_score:
                    best_score = score
                    best = (x, y, fw, fh)
            if not best:
                return None
            # Map back to original coordinates
            if scale != 1.0:
                inv = 1.0 / scale
                x, y, fw, fh = best
                best = (
                    int(round(x * inv)),
                    int(round(y * inv)),
                    max(24, int(round(fw * inv))),
                    max(24, int(round(fh * inv))),
                )
            return best
        except Exception:
            return None

    def _sp_detect_face_skin(self, im):
        """
        Find the dominant face-like skin blob using YCbCr thresholds.
        Returns (x,y,w,h) or None.
        """
        W, H = im.size
        if W < 16 or H < 16:
            return None
        # Search upper 70% — faces rarely sit in the bottom band of portraits
        search_h = max(16, int(H * 0.72))
        # Downsample for speed
        tw = min(160, W)
        th = max(24, int(search_h * (tw / float(W))))
        small = im.convert('RGB').resize((tw, th), resample=1)
        pix = small.load()

        # Binary skin mask
        mask = [[0] * tw for _ in range(th)]
        skin_n = 0
        for y in range(th):
            # Prefer upper rows
            for x in range(tw):
                r, g, b = pix[x, y]
                # YCbCr (integer approx)
                yv = int(0.299 * r + 0.587 * g + 0.114 * b)
                cb = int(128 - 0.168736 * r - 0.331264 * g + 0.5 * b)
                cr = int(128 + 0.5 * r - 0.418688 * g - 0.081312 * b)
                # Broad skin ellipse covering fair → deep brown
                skin = (
                    80 <= yv <= 255
                    and 77 <= cb <= 135
                    and 133 <= cr <= 180
                    and r > 40 and g > 20 and b > 10
                    and abs(r - g) > 5
                )
                # Extra pass for deeper tones (lower Y, still Cb/Cr skin-ish)
                if (not skin) and 35 <= yv <= 140 and 80 <= cb <= 130 and 130 <= cr <= 175 and r >= g >= b:
                    skin = True
                if not skin:
                    continue
                mask[y][x] = 1
                skin_n += 1

        if skin_n < max(30, tw * th * 0.012):
            return None

        # Connected components (4-connected) — keep the best face-like blob
        seen = [[0] * tw for _ in range(th)]
        best = None
        best_score = -1
        dirs = ((1, 0), (-1, 0), (0, 1), (0, -1))
        for y0 in range(th):
            for x0 in range(tw):
                if not mask[y0][x0] or seen[y0][x0]:
                    continue
                # BFS
                stack = [(x0, y0)]
                seen[y0][x0] = 1
                minx = maxx = x0
                miny = maxy = y0
                area = 0
                sx = sy = 0
                while stack:
                    x, y = stack.pop()
                    area += 1
                    sx += x
                    sy += y
                    if x < minx: minx = x
                    if x > maxx: maxx = x
                    if y < miny: miny = y
                    if y > maxy: maxy = y
                    for dx, dy in dirs:
                        nx, ny = x + dx, y + dy
                        if 0 <= nx < tw and 0 <= ny < th and mask[ny][nx] and not seen[ny][nx]:
                            seen[ny][nx] = 1
                            stack.append((nx, ny))
                if area < max(40, tw * th * 0.015):
                    continue
                bw = maxx - minx + 1
                bh = maxy - miny + 1
                if bw < 6 or bh < 6:
                    continue
                cx = sx / float(area)
                cy = sy / float(area)
                # Reject huge torso / jersey blobs (common false positive)
                if area > tw * th * 0.28:
                    continue
                if bh > th * 0.55 and cy > th * 0.40:
                    continue
                aspect = bw / float(bh)
                # Faces are roughly square / slightly tall; reject wide jersey bands
                if aspect < 0.45 or aspect > 1.55:
                    continue
                # Strongly prefer blobs in the upper half (heads, not mid-torso)
                if cy > th * 0.62:
                    continue
                center_bias = 1.0 - min(1.0, abs(cx / float(tw) - 0.5) * 1.6)
                height_bias = 1.55 if cy < th * 0.35 else (1.2 if cy < th * 0.50 else 0.65)
                fill = area / float(max(1, bw * bh))
                if fill < 0.28:
                    continue
                # Prefer compact face-sized blobs over large patches
                size_penalty = 1.0
                face_frac = area / float(tw * th)
                if face_frac > 0.16:
                    size_penalty = 0.7
                score = area * (0.55 + 0.45 * center_bias) * height_bias * (0.7 + 0.3 * fill) * size_penalty
                if score > best_score:
                    best_score = score
                    # Expand box slightly to include hair / chin, map to full image
                    pad_x = int(bw * 0.18)
                    pad_y_top = int(bh * 0.35)  # more hair room
                    pad_y_bot = int(bh * 0.18)
                    minx2 = max(0, minx - pad_x)
                    miny2 = max(0, miny - pad_y_top)
                    maxx2 = min(tw - 1, maxx + pad_x)
                    maxy2 = min(th - 1, maxy + pad_y_bot)
                    sx_scale = W / float(tw)
                    sy_scale = search_h / float(th)
                    x = int(minx2 * sx_scale)
                    y = int(miny2 * sy_scale)
                    fw = max(24, int((maxx2 - minx2 + 1) * sx_scale))
                    fh = max(24, int((maxy2 - miny2 + 1) * sy_scale))
                    x = max(0, min(x, W - fw))
                    y = max(0, min(y, H - fh))
                    best = (x, y, fw, fh)
        return best

    def _sp_estimate_face_center(self, im, with_confidence=False):
        """
        Rough face/head anchor via skin mass in the upper frame.
        Returns (cx, cy) or (cx, cy, confidence).
        """
        w, h = im.size
        if w < 8 or h < 8:
            return (0.5, 0.22, 0.0) if with_confidence else (0.5, 0.22)
        search_h = max(8, int(h * 0.65))
        region = im.convert('RGB').crop((0, 0, w, search_h))
        sw = max(56, min(200, w // 2))
        sh = max(56, min(200, search_h // 2))
        small = region.resize((sw, sh), resample=1)
        pixels = small.load()
        xs = ys = n = 0.0
        for y in range(sh):
            row_w = 2.0 if y < sh * 0.45 else (1.1 if y < sh * 0.72 else 0.25)
            for x in range(sw):
                r, g, b = pixels[x, y]
                yv = int(0.299 * r + 0.587 * g + 0.114 * b)
                cb = int(128 - 0.168736 * r - 0.331264 * g + 0.5 * b)
                cr = int(128 + 0.5 * r - 0.418688 * g - 0.081312 * b)
                skin = (77 <= cb <= 135 and 133 <= cr <= 180 and r > 35)
                if (not skin) and 35 <= yv <= 150 and 80 <= cb <= 130 and 130 <= cr <= 175 and r >= g:
                    skin = True
                if not skin:
                    continue
                col_w = 1.4 - abs((x / float(sw)) - 0.5)
                wgt = row_w * max(0.2, col_w)
                xs += x * wgt
                ys += y * wgt
                n += wgt
        conf = n / float(max(1, sw * sh))
        if n < max(8, sw * sh * 0.005):
            out = (0.5, 0.18, conf)
            return out if with_confidence else out[:2]
        cx = (xs / n) / float(sw)
        cy = ((ys / n) / float(sh)) * (search_h / float(h))
        cx = max(0.18, min(0.82, cx))
        cy = max(0.06, min(0.50, cy))
        out = (cx, cy, conf)
        return out if with_confidence else out[:2]

    def _sp_face_crop_box(self, im, box=None):
        """Return (left, top, side) square crop box for a PIL image (face-centered)."""
        W, H = im.size
        if W < 4 or H < 4:
            side = max(1, min(W, H))
            return 0, 0, side

        src = im.convert('RGB')
        if box:
            fx, fy, fw, fh = box
        else:
            fx, fy, fw, fh = self._sp_detect_face_box(src)
        fw = max(16, int(fw))
        fh = max(16, int(fh))

        face_cx = fx + fw / 2.0
        eyes_y = fy + fh * 0.42
        face_span = max(fw, fh * 0.92, 1)
        # Face fills about half the square so the head sits in the middle.
        side = int(round(face_span / 0.52))
        side = max(96, side)

        def _cap(v):
            try:
                return max(48, int(v))
            except Exception:
                return 48

        caps = [min(W, H), side]
        if eyes_y > 8:
            caps.append(_cap(eyes_y / 0.42))
        if (H - eyes_y) > 8:
            caps.append(_cap((H - eyes_y) / 0.58))
        if face_cx > 8:
            caps.append(_cap(face_cx / 0.50))
        if (W - face_cx) > 8:
            caps.append(_cap((W - face_cx) / 0.50))
        side = max(48, min(caps))

        left = int(round(face_cx - side * 0.50))
        top = int(round(eyes_y - side * 0.42))
        left = max(0, min(left, W - side))
        top = max(0, min(top, H - side))
        return left, top, side

    def _sp_roster_thumb_crop(self, im, out_w=384, out_h=384):
        """Consistent square roster thumbnail.

        Face-detection was zooming some photos and clipping others off-center.
        This path is deterministic: honour EXIF orientation, take the largest
        square from the upper-centre (heads sit there on portraits), then
        downscale. No Haar / skin heuristic.
        """
        from PIL import Image, ImageOps
        try:
            im = ImageOps.exif_transpose(im)
        except Exception:
            pass
        src = im.convert('RGB')
        width, height = src.size
        if width < 4 or height < 4:
            return src.resize((out_w, out_h), Image.LANCZOS)
        side = min(width, height)
        left = (width - side) // 2
        if height > width:
            top = int(round((height - side) * 0.10))
        else:
            top = 0
        top = max(0, min(top, height - side))
        left = max(0, min(left, width - side))
        cropped = src.crop((left, top, left + side, top + side))
        return cropped.resize((out_w, out_h), Image.LANCZOS)

    def _sp_face_fill_crop(self, im, out_w=640, out_h=640):
        """
        Full-bleed square crop for player cards (fills the placeholder 100%).

        Face-centered with hairroom when the source allows it. The crop window
        always stays inside the image — no letterboxing, no mirroring.
        """
        from PIL import Image
        W, H = im.size
        if W < 4 or H < 4:
            return im.resize((out_w, out_h), Image.LANCZOS)

        src = im.convert('RGB')
        # Skin-color fallback locks onto trophies and walls. The public square
        # uses YuNet only; without a face it keeps the upper square.
        box = self._sp_detect_face_yunet(src)
        if not box:
            return self._sp_roster_thumb_crop(im, out_w, out_h)
        left, top, side = self._sp_face_crop_box(src, box=box)
        side = max(1, min(side, src.size[0], src.size[1]))
        left = max(0, min(left, src.size[0] - side))
        top = max(0, min(top, src.size[1] - side))
        cropped = src.crop((left, top, left + side, top + side))
        return cropped.resize((out_w, out_h), Image.LANCZOS)

    def _da_face_portrait_crop(self, im, out_w=720, out_h=1000):
        """Portrait crop with the detected face in the upper third of the frame.

        Used by live display (Blackberry / Pistah) so full-body shots still
        show the player's face instead of empty space or legs.
        """
        from PIL import Image
        src = im.convert('RGB') if im.mode != 'RGB' else im
        W, H = src.size
        if W < 8 or H < 8:
            return src.resize((out_w, out_h), Image.LANCZOS)
        fx, fy, fw, fh = self._sp_detect_face_box(src)
        face_cx = fx + fw / 2.0
        eyes_y = fy + fh * 0.38
        aspect = out_w / float(out_h)
        crop_h = H
        crop_w = int(round(crop_h * aspect))
        if crop_w > W:
            crop_w = W
            crop_h = int(round(crop_w / aspect))
        crop_w = max(8, min(crop_w, W))
        crop_h = max(8, min(crop_h, H))
        left = int(round(face_cx - crop_w * 0.50))
        top = int(round(eyes_y - crop_h * 0.28))
        left = max(0, min(left, W - crop_w))
        top = max(0, min(top, H - crop_h))
        cropped = src.crop((left, top, left + crop_w, top + crop_h))
        return cropped.resize((out_w, out_h), Image.LANCZOS)

    def _player_stage_photo_uri(self, player):
        """Face-centered portrait data-URI for the live auction photo panel."""
        from odoo.tools.image import image_data_uri
        raw = self._sp_photo_binary(player) if player else False
        if not raw:
            return ''
        try:
            from io import BytesIO
            im = self._sp_open_image(raw)
            if im is None:
                return image_data_uri(raw)
            cropped = self._da_face_portrait_crop(im, 720, 1000)
            buf = BytesIO()
            cropped.save(buf, format='JPEG', quality=86, optimize=True)
            return 'data:image/jpeg;base64,%s' % base64.b64encode(buf.getvalue()).decode('ascii')
        except Exception:
            _logger.debug('stage photo face crop failed', exc_info=True)
            try:
                return image_data_uri(raw)
            except Exception:
                return ''

    def _sp_photo_binary(self, player):
        """Load full player photo bytes (never bin_size placeholders)."""
        if not player:
            return False
        raw = player.with_context(bin_size=False).photo
        if not raw:
            return False
        # Guard: bin_size context sometimes leaks as "12.3 Kb" strings
        if isinstance(raw, str) and (
            raw.strip().endswith('Kb') or raw.strip().endswith('Mb')
            or raw.strip().endswith('bytes') or raw.strip().endswith('Gb')
        ):
            return False
        if isinstance(raw, bytes) and len(raw) < 32:
            return False
        return raw

    def _sp_photo_uri(self, binary, size=(420, 420)):
        """
        Player photo → face-centered square data URI for uniform placeholders.
        """
        pack = self._sp_photo_pack(binary, size=size)
        return pack.get('crop_uri') or ''

    def _sp_photo_full_uri(self, binary, max_side=720):
        """Full player photo from DB (no face-crop) for manual pan/zoom editing."""
        pack = self._sp_photo_pack(binary, max_side=max_side)
        return pack.get('full_uri') or ''

    def _sp_photo_full_bytes(self, binary, max_side=1280):
        """Uncropped JPEG bytes for the photo editor (original framing)."""
        if not binary:
            return b''
        from io import BytesIO
        try:
            im = self._sp_open_image(binary)
            if im is None:
                return b''
            try:
                from PIL import ImageOps
                im = ImageOps.exif_transpose(im)
            except Exception:
                pass
            if im.mode != 'RGB':
                im = im.convert('RGB')
            w, h = im.size
            side_max = max(w, h)
            if side_max > max_side > 0:
                scale = float(max_side) / float(side_max)
                im = im.resize(
                    (max(1, int(w * scale)), max(1, int(h * scale))),
                    Image.BILINEAR,
                )
            buf = BytesIO()
            im.save(buf, format='JPEG', quality=88, optimize=True)
            return buf.getvalue()
        except Exception:
            _logger.exception('Squad poster full photo encode failed')
            return b''

    def _sp_photo_pack(self, binary, size=(420, 420), max_side=720,
                       crop_override=None, include_full=True):
        """
        Build cropped card URI + optional full photo URI + crop rect.

        Crop rect (l,t,sw,sh) is normalized to the full image dimensions so the
        editor can open already framed like the poster card.
        Optional crop_override uses a previously saved manual frame (skips face
        detect — big speed win on repeat loads).

        include_full=False for page HTML (full photos are lazy-fetched).
        """
        empty = {'crop_uri': '', 'full_uri': '', 'crop': None}
        if not binary:
            return empty
        from io import BytesIO
        from PIL import Image
        try:
            im = self._sp_open_image(binary)
            if im is None:
                raise ValueError('unreadable image')
            try:
                from PIL import ImageOps
                im = ImageOps.exif_transpose(im)
            except Exception:
                pass
            im = im.copy()
            if im.mode != 'RGB':
                im = im.convert('RGB')

            w, h = im.size
            side_max = max(w, h)
            if side_max > max_side and side_max > 0:
                scale = float(max_side) / float(side_max)
                im = im.resize(
                    (max(1, int(w * scale)), max(1, int(h * scale))),
                    Image.BILINEAR,
                )
                w, h = im.size

            used_override = False
            left = top = side = None
            auto_crop = None

            if crop_override and isinstance(crop_override, dict):
                try:
                    cl = float(crop_override.get('l', 0))
                    ct = float(crop_override.get('t', 0))
                    csw = float(crop_override.get('sw', 1))
                    csh = float(crop_override.get('sh', 1))
                    csw = max(0.05, min(1.0, csw))
                    csh = max(0.05, min(1.0, csh))
                    cl = max(0.0, min(1.0 - csw, cl))
                    ct = max(0.0, min(1.0 - csh, ct))
                    ol = int(round(cl * w))
                    ot = int(round(ct * h))
                    oright = int(round((cl + csw) * w))
                    obottom = int(round((ct + csh) * h))
                    ol = max(0, min(w - 1, ol))
                    ot = max(0, min(h - 1, ot))
                    oright = max(ol + 1, min(w, oright))
                    obottom = max(ot + 1, min(h, obottom))
                    oside = min(oright - ol, obottom - ot)
                    if oside < 1:
                        raise ValueError('empty crop')
                    left, top, side = ol, ot, oside
                    crop = {
                        'l': float(left) / float(w),
                        't': float(top) / float(h),
                        'sw': float(side) / float(w),
                        'sh': float(side) / float(h),
                    }
                    # Cheap geometric auto for Reset (skip OpenCV on saved crops)
                    fw = int(min(w, h) * (0.42 if h > w * 1.35 else 0.50))
                    ax = max(0, (w - fw) // 2)
                    ay = max(0, int(h * (0.04 if h > w * 1.35 else 0.06)))
                    if ay + fw > h:
                        ay = max(0, h - fw)
                    auto_crop = {
                        'l': float(ax) / float(w),
                        't': float(ay) / float(h),
                        'sw': float(fw) / float(w),
                        'sh': float(fw) / float(h),
                    }
                    used_override = True
                except Exception:
                    used_override = False
                    left = top = side = None

            if left is None:
                # Largest upper-centre square. Face detection was zooming
                # some players and clipping others, and it made every poster
                # load wait on a detector pass.
                side = min(w, h)
                left = (w - side) // 2
                top = int(round((h - side) * 0.08)) if h > w else 0
                top = max(0, min(top, h - side))
                left = max(0, min(left, w - side))
                auto_crop = {
                    'l': float(left) / float(w),
                    't': float(top) / float(h),
                    'sw': float(side) / float(w),
                    'sh': float(side) / float(h),
                }
                crop = dict(auto_crop)

            cropped = im.crop((left, top, left + side, top + side)).resize(
                (size[0], size[1]), Image.BILINEAR
            )

            buf_c = BytesIO()
            cropped.save(buf_c, format='JPEG', quality=80, optimize=True)
            crop_uri = 'data:image/jpeg;base64,%s' % base64.b64encode(
                buf_c.getvalue()
            ).decode('ascii')

            full_uri = ''
            if include_full:
                buf_f = BytesIO()
                im.save(buf_f, format='JPEG', quality=78, optimize=True)
                full_uri = 'data:image/jpeg;base64,%s' % base64.b64encode(
                    buf_f.getvalue()
                ).decode('ascii')

            return {
                'crop_uri': crop_uri,
                'full_uri': full_uri,
                'crop': crop,
                'auto_crop': auto_crop,
                'manual': used_override,
            }
        except Exception:
            _logger.exception('Squad poster photo pack failed; falling back')
            try:
                processed = image_process(binary, size=size, quality=80)
                raw = processed or binary
            except Exception:
                raw = binary
            if isinstance(raw, bytes):
                try:
                    raw = raw.decode('ascii')
                except Exception:
                    raw = base64.b64encode(raw).decode('ascii')
            uri = 'data:image/jpeg;base64,%s' % raw
            return {
                'crop_uri': uri,
                'full_uri': uri,
                'crop': {'l': 0.0, 't': 0.0, 'sw': 1.0, 'sh': 1.0},
                'auto_crop': {'l': 0.0, 't': 0.0, 'sw': 1.0, 'sh': 1.0},
                'manual': False,
            }

    def _sp_initials(self, name):
        parts = [w for w in (name or 'P').split() if w]
        return ''.join(p[0] for p in parts[:2]).upper() or '?'

    def _sp_name_lines(self, name, max_lines=3):
        """Split a brand name into stacked sports-poster lines."""
        parts = [w for w in (name or '').strip().split() if w]
        if not parts:
            return ['']
        if len(parts) == 1:
            return parts[:1]
        if len(parts) == 2 or max_lines <= 2:
            mid = max(1, len(parts) // 2)
            return [' '.join(parts[:mid]), ' '.join(parts[mid:])]
        if len(parts) >= 3 and max_lines >= 3:
            # Prefer one word per line when 3 words; otherwise pack leading words
            if len(parts) == 3:
                return parts[:3]
            if len(parts) == 4:
                return [' '.join(parts[:2]), parts[2], parts[3]]
            mid = max(1, len(parts) - 2)
            return [' '.join(parts[:mid]), parts[-2], parts[-1]]
        mid = max(1, len(parts) // 2)
        return [' '.join(parts[:mid]), ' '.join(parts[mid:])]

    def _sp_team_type_scale(self, name, lines=None):
        """
        Font sizes for team wordmark so long names stay clear of the center logo.
        Returns CSS pixel sizes: line1 (abbr / first), body, only (single-line).
        """
        text = (name or '').strip()
        lines = list(lines or self._sp_name_lines(text, max_lines=3))
        longest = max((len(l) for l in lines), default=len(text))
        chars = len(text.replace(' ', ''))
        nlines = max(1, len([l for l in lines if l]))
        # Shrink more when few long lines (overlap / clip risk)
        if longest >= 14 or chars >= 24:
            return {'line1': 42, 'body': 38, 'only': 42}
        if longest >= 11 or chars >= 18:
            return {'line1': 52, 'body': 46, 'only': 50}
        if longest >= 9 or chars >= 14 or nlines >= 3:
            return {'line1': 64, 'body': 54, 'only': 60}
        if longest >= 7 or chars >= 11:
            return {'line1': 76, 'body': 64, 'only': 70}
        return {'line1': 88, 'body': 72, 'only': 82}

    def _sp_tourn_title_parts(self, name, season_label=''):
        """
        Title stack: LINE1 (gold) / HERO (gold flame) / LINE3 (silver).
        Example: PHYSICAL / MONSOON / PREMIER LEAGUE.

        Uses tournament name only. Season/description only fills gaps when the
        name is a short venue brand — never duplicates words already in the name.
        """
        hero_words = {
            'monsoon', 'champions', 'champion', 'super', 'masters', 'elite',
            'royal', 'thunder', 'blaze', 'inferno', 'empire', 'premier',
            'world', 'national', 'cup', 'trophy', 'slam', 'classic', 'legends',
            'pro', 'prime', 'grand', 'united',
        }
        # Prefer these as the big flame hero when present
        hero_priority = (
            'monsoon', 'champions', 'champion', 'super', 'inferno', 'blaze',
            'thunder', 'premier', 'cup', 'trophy',
        )

        def _tokens(text):
            out = []
            for w in (text or '').strip().split():
                if not w:
                    continue
                if w.upper() == 'SEASON':
                    break
                # skip trailing year-only tokens from title body
                if re.fullmatch(r'20\d{2}', w):
                    continue
                out.append(w)
            return out

        name_parts = _tokens(name)
        season_parts = _tokens(season_label)

        use_parts = list(name_parts)
        name_has_hero = any(w.lower() in hero_words for w in name_parts)
        season_has_hero = any(w.lower() in hero_words for w in season_parts)
        # Borrow league phrase from season when the tournament name has no hero word
        # (venue-style names like "ESTADIO MUD TURF") — never merge both (avoids duplicates).
        if season_parts and season_has_hero and not name_has_hero and len(season_parts) >= 2:
            use_parts = list(season_parts)

        # Deduplicate consecutive / repeated tokens (case-insensitive)
        deduped = []
        seen_l = set()
        for w in use_parts:
            key = w.lower()
            if key in seen_l:
                continue
            seen_l.add(key)
            deduped.append(w)
        parts = deduped

        if not parts:
            return {'line1': '', 'hero': 'TOURNAMENT', 'line3': ''}
        if len(parts) == 1:
            return {'line1': '', 'hero': parts[0].upper(), 'line3': ''}

        hero_i = None
        for pref in hero_priority:
            for i, w in enumerate(parts):
                if w.lower() == pref:
                    hero_i = i
                    break
            if hero_i is not None:
                break
        if hero_i is None:
            for i, w in enumerate(parts):
                if w.lower() in hero_words:
                    hero_i = i
                    break
        if hero_i is None:
            # PHYSICAL MONSOON style: first word line1, second hero, rest line3
            hero_i = 1 if len(parts) >= 2 else 0

        line1 = ' '.join(parts[:hero_i]).strip().upper()
        hero = parts[hero_i].upper()
        line3 = ' '.join(parts[hero_i + 1:]).strip().upper()
        return {'line1': line1, 'hero': hero, 'line3': line3}

    def _sp_hashtag(self, team_name):
        raw = re.sub(r'[^A-Za-z0-9]', '', team_name or '')
        return ('#' + raw.upper()) if raw else ''

    def _sp_role_label(self, player, sport):
        if sport == 'football':
            if player.dominant_position_id and player.dominant_position_id.name:
                return player.dominant_position_id.name
        return (player.role or '').strip()

    def _sp_is_wk(self, role):
        lo = (role or '').lower()
        return any(k in lo for k in ('wicket', 'keeper', 'wk'))

    def _sp_category(self, role, sport):
        lo = (role or '').lower()
        if sport == 'football':
            if any(k in lo for k in ('goal', 'gk', 'keeper')):
                return 'Goalkeepers'
            if any(k in lo for k in ('back', 'defend', 'centre-back', 'center-back', 'cb', 'lb', 'rb')):
                return 'Defenders'
            if any(k in lo for k in ('mid', 'dm', 'cm', 'am', 'wing')):
                return 'Midfielders'
            if any(k in lo for k in ('striker', 'forward', 'attack', 'st', 'cf')):
                return 'Forwards'
            return 'Squad'
        if self._sp_is_wk(lo):
            return 'Wicket Keepers'
        if any(k in lo for k in ('all round', 'all-round', 'allround')):
            return 'All-Rounders'
        if any(k in lo for k in ('bowl', 'spin', 'pace', 'fast', 'medium')):
            return 'Bowlers'
        if any(k in lo for k in ('bat', 'open', 'middle', 'finish')):
            return 'Batters'
        return 'Squad'

    def _sp_strike_force(self, players, sport='cricket'):
        """Role tallies for the Strike Force band under the squad grid."""
        n = len(players or [])
        cats = {}
        for pl in (players or []):
            cat = pl.get('category') or 'Squad'
            cats[cat] = cats.get(cat, 0) + 1

        def _fmt(v):
            try:
                return '%02d' % int(v)
            except Exception:
                return '00'

        if sport == 'football':
            items = [
                {'key': 'players', 'value': _fmt(n), 'label': 'PLAYERS', 'icon': 'players'},
                {'key': 'mid', 'value': _fmt(cats.get('Midfielders', 0)), 'label': 'MIDFIELDERS', 'icon': 'allround'},
                {'key': 'def', 'value': _fmt(cats.get('Defenders', 0) + cats.get('Goalkeepers', 0)), 'label': 'DEFENDERS', 'icon': 'batter'},
                {'key': 'fwd', 'value': _fmt(cats.get('Forwards', 0)), 'label': 'FORWARDS', 'icon': 'bowler'},
            ]
        else:
            ar = cats.get('All-Rounders', 0)
            bat = cats.get('Batters', 0) + cats.get('Wicket Keepers', 0)
            bowl = cats.get('Bowlers', 0)
            # Fold unclassified into batters so totals stay sensible
            other = cats.get('Squad', 0)
            bat += other
            items = [
                {'key': 'players', 'value': _fmt(n), 'label': 'PLAYERS', 'icon': 'players'},
                {'key': 'ar', 'value': _fmt(ar), 'label': 'ALL-ROUNDERS', 'icon': 'allround'},
                {'key': 'bat', 'value': _fmt(bat), 'label': 'BATTERS', 'icon': 'batter'},
                {'key': 'bowl', 'value': _fmt(bowl), 'label': 'BOWLER' if bowl == 1 else 'BOWLERS', 'icon': 'bowler'},
            ]
        filled = 0
        for it in items:
            try:
                filled += 1 if int(it.get('value') or 0) > 0 else 0
            except Exception:
                pass
        return {
            'title': 'THE STRIKE FORCE',
            'tagline': '',
            'items': items,
            'show': False,
        }

    def _sp_grid_shape(self, n):
        """Rows/cols from total roster so 10 fill 2 rows and 15 fill 3."""
        n = max(0, int(n or 0))
        if n <= 0:
            return 1, 5
        if n <= 5:
            return 1, n
        if n <= 10:
            rows = 2
        elif n <= 15:
            rows = 3
        elif n <= 20:
            rows = 4
        else:
            rows = (n + 5) // 6
            return rows, 6
        cols = (n + rows - 1) // rows
        return rows, cols

    def _sp_grid_cols(self, n):
        return self._sp_grid_shape(n)[1]

    def _sp_row_gap(self, n_rows):
        n_rows = int(n_rows or 1)
        if n_rows <= 1:
            return 12
        if n_rows <= 2:
            return 10
        return 8

    def _sp_player_rows(self, players, cols):
        """Split players into rows so incomplete last rows can be centered."""
        cols = max(1, int(cols or 1))
        rows = []
        plist = list(players or [])
        for i in range(0, len(plist), cols):
            rows.append(plist[i:i + cols])
        return rows

    def _sp_side_cols(self, n):
        return 3

    def _sp_bottom_cols(self, n):
        return 4

    def _sp_fmt_num(self, n):
        try:
            return '{:,}'.format(int(n or 0))
        except Exception:
            return str(n or 0)

    def _sp_build_context(self, auction, group=False):
        team = auction.team_id
        tournament = auction.tournament_id
        sport = (tournament.tournament_type or 'cricket') if tournament else 'cricket'
        theme = (tournament.player_display_template or 'vanilla') if tournament else 'vanilla'

        icon_ids = set(team.key_player_ids.ids) if team else set()
        players_out = []
        ages = []
        bid_vals = []

        # Preserve existing order: key/icon players first, then auction lines
        seen = set()
        ordered = []
        if team:
            for p in team.key_player_ids:
                if p.id not in seen:
                    ordered.append(('icon', p, 0))
                    seen.add(p.id)
        for line in auction.player_ids:
            p = line.player_id
            if not p or p.id in seen:
                if p and p.id in seen:
                    for i, item in enumerate(ordered):
                        if item[1].id == p.id and not item[2]:
                            ordered[i] = (item[0], item[1], int(line.points or 0))
                continue
            ordered.append(('sold', p, int(line.points or 0)))
            seen.add(p.id)

        for kind, p, pts in ordered:
            role = self._sp_role_label(p, sport)
            is_icon = bool(p.icon_player) or (p.id in icon_ids) or kind == 'icon'
            photo_bin = self._sp_photo_binary(p)
            crop_override = None
            raw_crop = (getattr(p, 'squad_poster_crop', None) or '').strip()
            if raw_crop:
                try:
                    parsed = json.loads(raw_crop)
                    if isinstance(parsed, dict) and 'l' in parsed and 'sw' in parsed:
                        crop_override = parsed
                except Exception:
                    crop_override = None
            # Card crops only on page load — full photos lazy-loaded in editor
            pack = self._sp_photo_pack(
                photo_bin, crop_override=crop_override, include_full=False
            ) if photo_bin else {
                'crop_uri': '', 'full_uri': '', 'crop': None,
                'auto_crop': None, 'manual': False,
            }
            photo = pack.get('crop_uri') or ''
            photo_crop = pack.get('crop')
            photo_crop_auto = pack.get('auto_crop') or photo_crop
            photo_manual = bool(pack.get('manual'))
            jersey_raw = (p.jersy_number or '').strip()
            jersey = ''
            if jersey_raw:
                try:
                    jersey = '%02d' % int(jersey_raw)
                except Exception:
                    jersey = jersey_raw[:4]
            # Do not fall back to sl_no — poster no longer shows numbers on cards
            tier_name = ''
            tier_color = ''
            if p.tier_id:
                tier_name = (p.tier_id.name or '').strip()
                tier_color = (p.tier_id.color or '') or ''
            if pts:
                bid_vals.append(pts)
            if getattr(p, 'age', None):
                try:
                    ages.append(int(p.age))
                except Exception:
                    pass
            # Capsule default = reserved/icon tier name (not hardcoded "ICON PLAYER")
            icon_badge_default = (tier_name or 'ICON').upper()
            icon_label = (getattr(p, 'squad_poster_icon_label', None) or '').strip()
            if not icon_label:
                icon_label = icon_badge_default
            else:
                icon_label = icon_label.upper()
            players_out.append({
                'id': p.id,
                'name': (p.name or '').upper(),
                'role': (role or '').upper(),
                'tier': tier_name,
                'tier_color': tier_color,
                'photo_uri': photo,
                'photo_full_uri': '',
                'photo_crop': photo_crop,
                'photo_crop_auto': photo_crop_auto,
                'photo_manual': photo_manual,
                'initials': self._sp_initials(p.name),
                'jersey': jersey,
                'squad_no': jersey,
                'is_icon': is_icon,
                'icon_badge': icon_label,
                'icon_badge_default': icon_badge_default,
                'is_wk': self._sp_is_wk(role),
                'points': int(pts or 0),
                'category': self._sp_category(role, sport),
            })

        # Sort: icons first, then points DESC
        players_out.sort(key=lambda pl: (
            0 if pl.get('is_icon') else 1,
            -int(pl.get('points') or 0),
            (pl.get('name') or '').lower(),
        ))

        # Icons stay first (already sorted). Every registered player is in the grid.
        icon_players = [pl for pl in players_out if pl.get('is_icon')]
        rest_players = [pl for pl in players_out if not pl.get('is_icon')]
        has_icon = bool(icon_players)
        icon_hero = icon_players[0] if icon_players else None

        side_players = []
        bottom_players = []
        grid_players = list(players_out)
        sym_players = list(players_out)

        groups = []
        if group and players_out:
            order = (
                ['Goalkeepers', 'Defenders', 'Midfielders', 'Forwards', 'Squad']
                if sport == 'football'
                else ['Batters', 'All-Rounders', 'Bowlers', 'Wicket Keepers', 'Squad']
            )
            cat_alias = {
                'All Rounders': 'All-Rounders',
                'All Rounder': 'All-Rounders',
            }
            bucket = {}
            for pl in players_out:
                cat = cat_alias.get(pl['category'], pl['category'])
                pl['category'] = cat
                bucket.setdefault(cat, []).append(pl)
            for label in order:
                if bucket.get(label):
                    groups.append({'label': label.upper(), 'players': bucket[label]})
            for label, pls in bucket.items():
                if label not in order:
                    groups.append({'label': (label or 'Squad').upper(), 'players': pls})

        total_purse = int(auction.total_point or 0)
        remaining = int(auction.remaining_points or 0)
        spent = max(total_purse - remaining, 0)
        n_players = len(players_out)
        n_grid = n_players
        grid_source = rest_players if has_icon else players_out
        grid_rows, grid_cols = self._sp_grid_shape(len(grid_source) or n_players)
        side_cols = 3
        bottom_cols = 5
        row_gap = self._sp_row_gap(grid_rows)
        sparse_squad = False
        has_bottom = False
        player_rows = self._sp_player_rows(grid_source, grid_cols)
        strike_force = self._sp_strike_force(players_out, sport=sport)

        stats = {
            'players': n_players,
            'budget': self._sp_fmt_num(total_purse),
            'spent': self._sp_fmt_num(spent),
            'remaining': self._sp_fmt_num(remaining),
            'owner': (team.manager or '') if team else '',
            'highest': self._sp_fmt_num(max(bid_vals)) if bid_vals else '',
            'lowest': self._sp_fmt_num(min(bid_vals)) if bid_vals else '',
            'avg_age': '',
        }
        if ages:
            stats['avg_age'] = str(int(round(sum(ages) / float(len(ages)))))

        venue = ''
        date_label = ''
        season_label = ''
        season_raw = ''
        team_count = 0
        sponsors = []
        tourn_logo = ''
        bg_uri = ''
        tournament_name = 'Tournament'
        organizer_name = ''
        if tournament:
            tournament_name = (tournament.name or '').strip() or 'Tournament'
            venue = (tournament.auction_venue or '').strip() or tournament.get_venue_label()
            if tournament.auction_date:
                try:
                    date_label = tournament.auction_date.strftime('%d %b %Y')
                except Exception:
                    date_label = str(tournament.auction_date)
            else:
                date_label = tournament.format_tournament_dates(fmt='%d %b %Y') or ''
            season_raw = (tournament.description or '').strip()
            season_label = season_raw
            if len(season_label) > 48:
                season_label = season_label[:45] + '…'
            team_count = len(tournament.team_ids)
            tourn_logo = self._sp_logo_uri(tournament.logo, size=(320, 320))
            for adv in (tournament.advertiser_ids or []):
                if not adv.image:
                    continue
                sponsors.append({
                    'name': adv.name or 'Sponsor',
                    'uri': self._sp_logo_uri(adv.image, size=(360, 360)),
                })
                if len(sponsors) >= 10:
                    break
            if tournament.poster_image:
                bg_uri = self._sp_b64_uri(
                    tournament.poster_image, mime='image/jpeg',
                    size=(self.SP_CANVAS_W, self.SP_CANVAS_H), quality=82,
                )
            else:
                bg_uri = ''
            organizer_name = (tournament.organizer_name or '').strip()

        team_name = ((team.name if team else '') or 'Team').strip()
        manager = ((team.manager if team else '') or '').strip()
        owner_photo_uri = ''
        owner_photo_crop = None
        owner_photo_crop_auto = None
        if team and team.owner_photo:
            owner_override = None
            raw_owner_crop = (team.squad_poster_owner_crop or '').strip()
            if raw_owner_crop:
                try:
                    parsed_owner = json.loads(raw_owner_crop)
                    if isinstance(parsed_owner, dict) and 'l' in parsed_owner and 'sw' in parsed_owner:
                        owner_override = parsed_owner
                except Exception:
                    owner_override = None
            owner_pack = self._sp_photo_pack(
                team.owner_photo,
                size=(320, 320),
                crop_override=owner_override,
                include_full=False,
            )
            owner_photo_uri = owner_pack.get('crop_uri') or ''
            owner_photo_crop = owner_pack.get('crop')
            owner_photo_crop_auto = owner_pack.get('auto_crop') or owner_photo_crop
        team_name_lines = self._sp_name_lines(team_name, max_lines=3)
        team_type = self._sp_team_type_scale(team_name, lines=team_name_lines)
        # Reference copy hierarchy — overridable later via tournament fields if added
        motto = ''
        battle_cry = ''
        footer_slogan = ''
        tagline = ''

        sport_label = (sport or 'cricket').title()
        sport_icon = '🏏' if sport == 'cricket' else ('⚽' if sport == 'football' else '🏅')
        tourn_parts = self._sp_tourn_title_parts(tournament_name, season_label=season_raw or season_label)
        # Season chip under the title — keep "SEASON N" only (avoid repeating league words)
        _sm = re.search(r'(SEASON\s*\d+)', (season_raw or season_label or ''), flags=re.I)
        if _sm:
            season_label = _sm.group(1).upper()
        elif not season_label:
            season_label = 'SEASON'

        return {
            'theme': theme,
            'sport': sport,
            'sport_label': sport_label,
            'sport_icon': sport_icon,
            'tournament_name': tournament_name,
            'tournament_name_lines': self._sp_name_lines(tournament_name, max_lines=3),
            'tourn_line1': tourn_parts.get('line1') or '',
            'tourn_hero': tourn_parts.get('hero') or tournament_name,
            'tourn_line3': tourn_parts.get('line3') or '',
            'season_label': season_label,
            'organizer_name': organizer_name,
            'venue': venue,
            'date_label': date_label,
            'team_count': team_count,
            'tourn_logo_uri': tourn_logo,
            'team_name': team_name,
            'team_name_lines': team_name_lines,
            'team_type_line1': team_type['line1'],
            'team_type_body': team_type['body'],
            'team_type_only': team_type['only'],
            'team_logo_uri': self._sp_logo_uri(team.logo, size=(360, 360)) if team else '',
            'players': players_out,
            'player_rows': player_rows,
            'grid_players': grid_players if has_icon else players_out,
            'side_players': side_players,
            'bottom_players': bottom_players,
            'sym_players': sym_players,
            'icon_player': icon_hero if has_icon else None,
            'icon_players': icon_players if has_icon else [],
            'icon_count': len(icon_players) if has_icon else 0,
            'has_icon': has_icon,
            'has_bottom': has_bottom,
            'sparse_squad': sparse_squad,
            'side_cols': side_cols,
            'bottom_cols': bottom_cols,
            'grouped': bool(group and groups),
            'groups': groups if group else [],
            'grid_cols': grid_cols,
            'grid_rows': grid_rows,
            'row_gap': row_gap,
            'palette': 'ember-orange',
            'dense': '1',
            'stats': stats,
            'manager': manager,
            'manager_initials': self._sp_initials(manager),
            'manager_photo_uri': owner_photo_uri,
            'manager_photo_crop': owner_photo_crop,
            'manager_photo_crop_auto': owner_photo_crop_auto,
            'sponsors': sponsors,
            'has_sponsors': bool(sponsors),
            'strike_force': strike_force,
            'player_count': n_players,
            'bg_uri': bg_uri,
            'tagline': tagline,
            'motto': motto,
            'battle_cry': battle_cry,
            'footer_slogan': footer_slogan,
            'hashtag': self._sp_hashtag(team_name),
            'brand_url': 'www.auctionchamp.live',
            'canvas_w': self.SP_CANVAS_W,
            'canvas_h': self.SP_CANVAS_H,
            'res_company': request.env.company,
            'db_name': request.session.db or '',
        }

    def _sp_bind_db_and_user(self, db_name=None):
        """
        Pin session DB (multi-db safe) and require a logged-in user.
        Returns a redirect Response if the caller should stop, else None.
        """
        if db_name:
            if request.session.db != db_name:
                try:
                    valid_dbs = http.db_list(force=True)
                except Exception:
                    valid_dbs = []
                if valid_dbs and db_name not in valid_dbs:
                    return request.not_found()
                request.session.db = db_name
                return werkzeug.utils.redirect(request.httprequest.url, 302)
        elif not request.session.db:
            # Last resort: single matching DB
            try:
                from odoo.http import db_monodb
                mono = db_monodb(request.httprequest)
            except Exception:
                mono = None
            if mono:
                request.session.db = mono
                return werkzeug.utils.redirect(request.httprequest.url, 302)
            return request.not_found()

        if not request.session.uid:
            target = request.httprequest.path
            qs = request.httprequest.query_string.decode() if request.httprequest.query_string else ''
            if qs:
                target += '?' + qs
            return werkzeug.utils.redirect(
                '/web/login?' + werkzeug.urls.url_encode({'redirect': target}), 302
            )

        # auth='none' leaves uid unset — bind env to the logged-in user
        request.uid = request.session.uid
        request._env = None
        return None

    def _sp_render_poster_page(self, auction_id, **kw):
        """Build the squad poster HTML response (shared by db / non-db routes)."""
        auction = request.env['auction.auction'].sudo().browse(auction_id)
        if not auction.exists():
            return request.not_found()
        group = str(kw.get('group') or '').lower() in ('1', 'true', 'yes')
        ctx = self._sp_build_context(auction, group=group)
        projector_mode = str(
            kw.get('projector') or request.params.get('projector') or ''
        ).lower() in ('1', 'true', 'yes')
        embed_mode = str(
            kw.get('embed') or request.params.get('embed') or ''
        ).lower() in ('1', 'true', 'yes')
        ctx['projector_mode'] = projector_mode
        ctx['embed_mode'] = embed_mode
        html = request.render('auction_module.squad_poster_template', ctx, lazy=False)
        if isinstance(html, bytes):
            body = html
        else:
            body = str(html or '').encode('utf-8')
        if projector_mode:
            # Clean projector iframe — no crop editor / photo maps
            return request.make_response(
                body,
                headers=[('Content-Type', 'text/html; charset=utf-8')],
            )
        photo_map = {}
        crop_map = {}
        auto_map = {}
        label_map = {}
        for pl in (ctx.get('players') or []):
            pid = pl.get('id')
            if not pid:
                continue
            sid = str(pid)
            # Full photos are lazy-loaded — do not embed megabytes of base64
            if pl.get('photo_crop'):
                crop_map[sid] = pl.get('photo_crop')
            if pl.get('photo_crop_auto'):
                auto_map[sid] = pl.get('photo_crop_auto')
            if pl.get('is_icon') and pl.get('icon_badge'):
                label_map[sid] = pl.get('icon_badge')
        if ctx.get('manager_photo_crop'):
            crop_map['owner'] = ctx.get('manager_photo_crop')
        if ctx.get('manager_photo_crop_auto'):
            auto_map['owner'] = ctx.get('manager_photo_crop_auto')
        db_name = request.session.db or ''
        map_tag = (
            b'\n<script>window.__spAuctionId='
            + str(int(auction_id)).encode('utf-8')
            + b';window.__spDbName='
            + json.dumps(db_name).encode('utf-8')
            + b';window.__spFullPhotos='
            + json.dumps(photo_map).encode('utf-8')
            + b';window.__spPhotoCrops='
            + json.dumps(crop_map).encode('utf-8')
            + b';window.__spAutoCrops='
            + json.dumps(auto_map).encode('utf-8')
            + b';window.__spIconLabels='
            + json.dumps(label_map).encode('utf-8')
            + b';</script>'
        )
        editor_tag = (
            map_tag
            + b'\n<script src="/auction_module/static/src/js/squad_poster_editor.js?v=325">'
            + b'</script>\n</body>'
        )
        if b'squad_poster_editor.js' not in body:
            if b'</body>' in body:
                body = body.replace(b'</body>', editor_tag, 1)
            elif b'</BODY>' in body:
                body = body.replace(b'</BODY>', editor_tag, 1)
            else:
                body = body + editor_tag
        return request.make_response(
            body,
            headers=[('Content-Type', 'text/html; charset=utf-8')],
        )

    @http.route(['/auction/squad-poster/<int:auction_id>/full-photo-img/<int:player_id>',
                 '/<string:db_name>/auction/squad-poster/<int:auction_id>/full-photo-img/<int:player_id>'],
                type='http', auth='user', website=False, csrf=False)
    def squad_poster_full_photo_img(self, auction_id, player_id, db_name=None, **kw):
        """Serve the original (uncropped) player photo for the crop editor."""
        redirect = self._sp_bind_db_and_user(db_name=db_name)
        if redirect is not None:
            return redirect
        auction = request.env['auction.auction'].sudo().browse(auction_id)
        if not auction.exists():
            return request.not_found()
        player = request.env['auction.team.player'].sudo().browse(int(player_id))
        if not player.exists():
            return request.not_found()
        raw = self._sp_photo_full_bytes(self._sp_photo_binary(player))
        if not raw:
            return request.not_found()
        return request.make_response(raw, headers=[
            ('Content-Type', 'image/jpeg'),
            ('Cache-Control', 'private, max-age=300'),
        ])

    @http.route(['/auction/squad-poster/<int:auction_id>/owner-full-photo-img',
                 '/<string:db_name>/auction/squad-poster/<int:auction_id>/owner-full-photo-img'],
                type='http', auth='user', website=False, csrf=False)
    def squad_poster_owner_full_photo_img(self, auction_id, db_name=None, **kw):
        """Serve the original (uncropped) owner photo for the crop editor."""
        redirect = self._sp_bind_db_and_user(db_name=db_name)
        if redirect is not None:
            return redirect
        auction = request.env['auction.auction'].sudo().browse(auction_id)
        if not auction.exists() or not auction.team_id or not auction.team_id.owner_photo:
            return request.not_found()
        raw = self._sp_photo_full_bytes(auction.team_id.owner_photo)
        if not raw:
            return request.not_found()
        return request.make_response(raw, headers=[
            ('Content-Type', 'image/jpeg'),
            ('Cache-Control', 'private, max-age=300'),
        ])

    @http.route(['/auction/squad-poster/<int:auction_id>/full-photo/<int:player_id>',
                 '/<string:db_name>/auction/squad-poster/<int:auction_id>/full-photo/<int:player_id>'],
                type='json', auth='user', website=False)
    def squad_poster_full_photo(self, auction_id, player_id, db_name=None, **kw):
        """Lazy-load full player photo for the squad poster editor."""
        auction = request.env['auction.auction'].sudo().browse(auction_id)
        if not auction.exists():
            return {'ok': False, 'error': 'auction_not_found'}
        player = request.env['auction.team.player'].sudo().browse(int(player_id))
        if not player.exists():
            return {'ok': False, 'error': 'player_not_found'}
        photo_bin = self._sp_photo_binary(player)
        if not photo_bin:
            return {'ok': False, 'error': 'no_photo'}
        pack = self._sp_photo_pack(photo_bin, include_full=True, max_side=720)
        uri = pack.get('full_uri') or pack.get('crop_uri') or ''
        if not uri:
            return {'ok': False, 'error': 'encode_failed'}
        return {'ok': True, 'uri': uri, 'player_id': int(player_id)}

    @http.route(['/auction/squad-poster/<int:auction_id>/owner-full-photo',
                 '/<string:db_name>/auction/squad-poster/<int:auction_id>/owner-full-photo'],
                type='json', auth='user', website=False)
    def squad_poster_owner_full_photo(self, auction_id, db_name=None, **kw):
        """Lazy-load full owner photo for the squad poster editor."""
        auction = request.env['auction.auction'].sudo().browse(auction_id)
        if not auction.exists() or not auction.team_id:
            return {'ok': False, 'error': 'auction_not_found'}
        photo_bin = auction.team_id.owner_photo
        if not photo_bin:
            return {'ok': False, 'error': 'no_photo'}
        pack = self._sp_photo_pack(photo_bin, include_full=True, max_side=720)
        uri = pack.get('full_uri') or pack.get('crop_uri') or ''
        if not uri:
            return {'ok': False, 'error': 'encode_failed'}
        return {'ok': True, 'uri': uri, 'player_id': 'owner'}

    @http.route(['/auction/squad-poster/<int:auction_id>/photo-crops',
                 '/<string:db_name>/auction/squad-poster/<int:auction_id>/photo-crops'],
                type='json', auth='user', website=False)
    def squad_poster_save_crops(self, auction_id, crops=None, clear_ids=None,
                                icon_labels=None, db_name=None, **kw):
        """Persist manual pan/zoom crop windows and icon badge labels."""
        auction = request.env['auction.auction'].sudo().browse(auction_id)
        if not auction.exists():
            return {'ok': False, 'error': 'auction_not_found'}
        Player = request.env['auction.team.player'].sudo()
        saved = 0
        cleared = 0
        labels_saved = 0
        for pid, crop in (crops or {}).items():
            try:
                player = Player.browse(int(pid))
            except Exception:
                continue
            if not player.exists():
                continue
            if not isinstance(crop, dict):
                continue
            try:
                payload = {
                    'l': float(crop.get('l', 0)),
                    't': float(crop.get('t', 0)),
                    'sw': float(crop.get('sw', 1)),
                    'sh': float(crop.get('sh', 1)),
                }
            except Exception:
                continue
            player.write({'squad_poster_crop': json.dumps(payload)})
            saved += 1
        for pid in (clear_ids or []):
            try:
                player = Player.browse(int(pid))
            except Exception:
                continue
            if player.exists() and player.squad_poster_crop:
                player.write({'squad_poster_crop': False})
                cleared += 1
        for pid, label in (icon_labels or {}).items():
            try:
                player = Player.browse(int(pid))
            except Exception:
                continue
            if not player.exists():
                continue
            text = (label or '').strip()
            if not text:
                text = False
            elif len(text) > 28:
                text = text[:28]
            player.write({'squad_poster_icon_label': text})
            labels_saved += 1
        team = auction.team_id
        owner_saved = 0
        owner_cleared = 0
        if team:
            if kw.get('clear_owner'):
                if team.squad_poster_owner_crop:
                    team.write({'squad_poster_owner_crop': False})
                    owner_cleared = 1
            else:
                owner_crop = kw.get('owner_crop')
                if isinstance(owner_crop, dict) and 'l' in owner_crop and 'sw' in owner_crop:
                    try:
                        payload = {
                            'l': float(owner_crop.get('l', 0)),
                            't': float(owner_crop.get('t', 0)),
                            'sw': float(owner_crop.get('sw', 1)),
                            'sh': float(owner_crop.get('sh', 1)),
                        }
                    except Exception:
                        payload = None
                    if payload:
                        team.write({'squad_poster_owner_crop': json.dumps(payload)})
                        owner_saved = 1
        return {
            'ok': True,
            'saved': saved,
            'cleared': cleared,
            'labels_saved': labels_saved,
            'owner_saved': owner_saved,
            'owner_cleared': owner_cleared,
        }

    @http.route([
        '/<string:db_name>/auction/projector/<string:tournament_slug>/squad-poster/<int:auction_id>',
    ], type='http', auth='none', website=False, sitemap=False, csrf=False)
    def auction_projector_squad_poster(self, db_name, tournament_slug, auction_id, **kw):
        """Public projector-safe squad poster (no login). Used by the PPT deck."""
        with self._with_db(db_name) as ok:
            if not ok:
                return self._not_found()
            tournament = request.env['auction.tournament'].sudo().search(
                [('slug', '=', tournament_slug)], limit=1)
            if not tournament:
                return self._not_found()
            # Only after auction is officially complete (same logic as Thank You)
            wait = _pj_wait_phase(tournament)
            if wait.get('phase') != 'completed':
                return _http_response(
                    '<!DOCTYPE html><html><body style="font-family:system-ui;padding:24px;'
                    'background:#111;color:#eee"><h2>Squad Posters locked</h2>'
                    '<p>Available only after the auction is officially complete.</p>'
                    '</body></html>',
                    headers=[('Content-Type', 'text/html; charset=utf-8')],
                    status=403,
                )
            auction = request.env['auction.auction'].sudo().browse(int(auction_id))
            if not auction.exists() or auction.tournament_id.id != tournament.id:
                return self._not_found()
            return self._sp_render_poster_page(auction.id, projector=1, **kw)

    @http.route(['/auction/squad-poster/<int:auction_id>',
                 '/<string:db_name>/auction/squad-poster/<int:auction_id>'],
                type='http', auth='none', website=False, csrf=False)
    def squad_poster_page(self, auction_id, db_name=None, **kw):
        """Premium 4:5 Instagram squad poster (1080×1350, export 2160×2700)."""
        redirect = self._sp_bind_db_and_user(db_name=db_name)
        if redirect is not None:
            return redirect
        return self._sp_render_poster_page(auction_id, **kw)

    # ── Player Registration Form ──────────────────────────────────────────────

    @http.route('/player/register', type='http', auth='none', website=False,
                methods=['GET'], csrf=False)
    def player_register_legacy(self, **kw):
        """Redirect legacy /player/register URL to the db-slug-based URL."""
        from odoo.http import db_monodb, db_list
        db_name = db_monodb(request.httprequest)
        if not db_name:
            # If multiple DBs exist, pick the first one
            dbs = db_list(force=True, httprequest=request.httprequest)
            if dbs:
                db_name = dbs[0]
            else:
                return self._not_found()
        
        with self._with_db(db_name) as ok:
            if not ok:
                return self._not_found()
            tournament = request.env['auction.tournament'].sudo().search(
                [('active', '=', True)], limit=1
            )
            if tournament and tournament.slug:
                return werkzeug.utils.redirect('/{}/{}/player/register'.format(
                    db_name, tournament.slug), 301)
        return self._not_found()

    @http.route('/<string:tournament_slug>/player/register', type='http', auth='none', website=False,
                methods=['GET'], csrf=False)
    def player_register_slug_legacy(self, tournament_slug, **kw):
        """Redirect old /<slug>/player/register to the db-prefixed URL."""
        from odoo.http import db_monodb, db_list
        db_name = db_monodb(request.httprequest)
        if not db_name:
            # If multiple DBs exist, pick the first one
            dbs = db_list(force=True, httprequest=request.httprequest)
            if dbs:
                db_name = dbs[0]
            else:
                return self._not_found()
        return werkzeug.utils.redirect('/{}/{}/player/register'.format(
            db_name, tournament_slug), 301)

    @http.route('/<string:db_name>/<string:tournament_slug>/player/register', type='http', auth='none', website=False,
                methods=['GET', 'POST'], csrf=False)
    def player_register(self, db_name, tournament_slug, **kw):
        """Public player self-registration form. Creates a draft player record."""
        return self._player_register_core(db_name, tournament_slug, admin=False, **kw)

    @http.route('/<string:db_name>/<string:tournament_slug>/player/register/admin', type='http',
                auth='none', website=False, methods=['GET', 'POST'], csrf=False)
    def player_register_admin(self, db_name, tournament_slug, **kw):
        """Organiser registration: unlock once with tournament code, ignore public open flag.

        Stays available while live player count (draft/auction/sold/unsold) is
        below max_registrations. When the allotment is full, both public and
        admin URLs show squad complete.
        """
        return self._player_register_core(db_name, tournament_slug, admin=True, **kw)

    @http.route(
        '/<string:db_name>/<string:tournament_slug>/player/register/<string:tier_slug>',
        type='http', auth='none', website=False, methods=['GET', 'POST'], csrf=False,
    )
    def player_register_tier(self, db_name, tournament_slug, tier_slug, **kw):
        """Public registration locked to one regular (non-icon, non-mystery) tier."""
        return self._player_register_core(
            db_name, tournament_slug, admin=False, tier_slug=tier_slug, **kw
        )

    @http.route(
        '/<string:tournament_slug>/player/register/<string:tier_slug>',
        type='http', auth='none', website=False, methods=['GET'], csrf=False,
    )
    def player_register_tier_slug_legacy(self, tournament_slug, tier_slug, **kw):
        """Redirect old /<slug>/player/register/<tier> to the db-prefixed URL."""
        from odoo.http import db_monodb, db_list
        db_name = db_monodb(request.httprequest)
        if not db_name:
            dbs = db_list(force=True, httprequest=request.httprequest)
            if dbs:
                db_name = dbs[0]
            else:
                return self._not_found()
        return werkzeug.utils.redirect(
            '/%s/%s/player/register/%s' % (db_name, tournament_slug, tier_slug), 301,
        )

    def _reg_has_poster(self, tournament):
        """True when a poster file exists, without reading the image into the page."""
        if not tournament:
            return False
        return bool(request.env['ir.attachment'].sudo().search_count([
            ('res_model', '=', 'auction.tournament'),
            ('res_id', '=', tournament.id),
            ('res_field', '=', 'poster_image'),
        ]))

    def _reg_poster_src(self, db_name, tournament_slug, tournament):
        if not self._reg_has_poster(tournament):
            return ''
        stamp = ''
        if tournament.write_date:
            stamp = tournament.write_date.strftime('%Y%m%d%H%M%S')
        return '/%s/%s/player/register/poster?v=%s' % (db_name, tournament_slug, stamp or '0')

    def _reg_poster_jpeg(self, tournament, max_side=1100, quality=74):
        """Small JPEG for the registration form. The stored poster is left unchanged."""
        stamp = tournament.write_date.strftime('%Y%m%d%H%M%S') if tournament.write_date else '0'
        cache = getattr(type(self), '_reg_poster_jpeg_cache', None)
        if cache is None:
            cache = {}
            type(self)._reg_poster_jpeg_cache = cache
        key = (tournament.id, stamp, max_side, quality)
        hit = cache.get(key)
        if hit:
            return hit
        binary_val = tournament.poster_image
        if not binary_val:
            return b''
        from io import BytesIO
        from PIL import Image
        raw = binary_val
        if isinstance(raw, str):
            raw = base64.b64decode(raw)
        elif isinstance(raw, bytes):
            try:
                Image.open(BytesIO(raw)).verify()
            except Exception:
                try:
                    raw = base64.b64decode(raw)
                except Exception:
                    return b''
        try:
            im = Image.open(BytesIO(raw))
            try:
                from PIL import ImageOps
                im = ImageOps.exif_transpose(im)
            except Exception:
                pass
            if im.mode not in ('RGB', 'L'):
                im = im.convert('RGB')
            try:
                resample = Image.Resampling.LANCZOS
            except AttributeError:
                resample = Image.LANCZOS
            im.thumbnail((max_side, max_side), resample)
            out = BytesIO()
            im.save(out, format='JPEG', quality=quality, optimize=True)
            data = out.getvalue()
        except Exception:
            _logger.exception('Registration poster compress failed for tournament %s', tournament.id)
            return b''
        if len(cache) > 24:
            cache.clear()
        cache[key] = data
        return data

    @http.route(
        '/<string:db_name>/<string:tournament_slug>/player/register/poster',
        type='http', auth='none', website=False, methods=['GET'], csrf=False,
    )
    def player_register_poster(self, db_name, tournament_slug, **kw):
        """Compressed poster for the registration form."""
        with self._with_db(db_name) as ok:
            if not ok:
                return self._not_found()
            tournament = request.env['auction.tournament'].sudo().search(
                [('slug', '=', tournament_slug)], limit=1
            )
            if not tournament:
                return self._not_found()
            data = self._reg_poster_jpeg(tournament)
            if not data:
                return self._not_found()
            return request.make_response(data, headers=[
                ('Content-Type', 'image/jpeg'),
                ('Cache-Control', 'public, max-age=604800'),
            ])

    def _player_register_core(self, db_name, tournament_slug, admin=False, tier_slug=None, **kw):
        with self._with_db(db_name) as ok:
            if not ok:
                return self._not_found()

            tournament = request.env['auction.tournament'].sudo().search(
                [('slug', '=', tournament_slug)], limit=1
            )
            if not tournament:
                return self._not_found()

            locked_tier = False
            if tier_slug:
                locked_tier = self._reg_resolve_locked_tier(tournament, tier_slug)
                if not locked_tier:
                    return self._not_found()

            theme = tournament.player_display_template or 'vanilla'
            poster_src = self._reg_poster_src(db_name, tournament_slug, tournament)
            register_path = self._reg_path(
                db_name, tournament_slug, admin=admin,
                tier_slug=(locked_tier.registration_slug if locked_tier else None),
            )
            football_positions, football_styles, football_strengths = self._reg_football_lookups(tournament)
            badminton_strengths = self._reg_badminton_lookups(tournament)
            # Overall tournament capacity (always)
            overall_max, overall_count, overall_left, overall_full = self._reg_capacity(tournament)
            # Display/capacity for this form (tier-scoped when locked)
            if locked_tier:
                max_reg, current_count, slots_left, tier_full = self._reg_capacity(
                    tournament, tier=locked_tier,
                )
                # Unlimited tier: still show overall capacity on the form
                if max_reg <= 0:
                    max_reg, current_count, slots_left, _ov = self._reg_capacity(tournament)
                is_full = bool(overall_full or tier_full)
            else:
                max_reg, current_count, slots_left, is_full = (
                    overall_max, overall_count, overall_left, overall_full,
                )
            roster_count = self._reg_roster_count(tournament)
            sse_enabled = request.env['ir.config_parameter'].sudo().get_param(
                'auction.sse.enabled', 'False'
            ) in ('True', 'true', '1')

            # Admin path: require tournament-code unlock once per browser
            if admin:
                if request.httprequest.method == 'POST' and request.params.get('admin_unlock'):
                    code = request.params.get('tournament_code') or ''
                    if self._reg_admin_try_unlock(tournament, code):
                        resp = werkzeug.utils.redirect(register_path, 303)
                        return self._reg_admin_grant(tournament, response=resp)
                    return self._render_admin_register_unlock(
                        tournament, db_name, tournament_slug, theme=theme,
                        error='Invalid tournament code. Please try again.',
                        entered_code=code,
                    )
                if not self._reg_admin_unlocked(tournament):
                    return self._render_admin_register_unlock(
                        tournament, db_name, tournament_slug, theme=theme,
                    )

            # Gate:
            #  - public: closed when registration_open is False OR allotment full
            #  - admin:  closed only when allotment full (can register while public is closed)
            tournament_logo_src = ''
            if tournament.logo:
                try:
                    tournament_logo_src = self._sp_logo_uri(tournament.logo, size=(360, 360))
                except Exception:
                    _logger.exception(
                        'player_register: logo plate removal failed for tournament %s',
                        tournament.id,
                    )
            public_closed = (not tournament.registration_open) and not admin
            if public_closed or is_full:
                if overall_full and tournament.registration_open:
                    try:
                        tournament.sudo().write({'registration_open': False})
                    except Exception:
                        _logger.warning(
                            'player_register: could not auto-close registration for tournament %s',
                            tournament.id, exc_info=True,
                        )
                tiers_all = request.env['auction.player.tier'].sudo().search(
                    [('is_an_icon_tier', '=', False), ('tournament_id', '=', tournament.id)],
                    order='name asc'
                )
                if locked_tier:
                    tiers_all = locked_tier
                tier_style = self._reg_tier_color_style(locked_tier)
                closed_ctx = {
                    'tournament': tournament,
                    'tiers': tiers_all,
                    'theme': theme,
                    'db_name': db_name,
                    'tournament_slug': tournament_slug,
                    'registration_closed': True,
                    'slots_left': 0,
                    'max_registrations': max_reg,
                    'current_count': current_count,
                    'positions': football_positions,
                    'styles': football_styles,
                    'strengths': football_strengths,
                    'badminton_strengths': badminton_strengths,
                    'payment_proof_required': bool(tournament.payment_proof_required),
                    'admin_registration': admin,
                    'register_path': register_path,
                    'roster_count': roster_count,
                    'sse_enabled': sse_enabled,
                    'locked_tier': locked_tier,
                    'locked_tier_color': tier_style['color'],
                    'locked_tier_ink': tier_style['ink'],
                    'locked_tier_rgb': tier_style['rgb'],
                    'tournament_logo_src': tournament_logo_src,
                    'poster_src': poster_src,
                }
                closed_ctx = self._registration_form_ctx(closed_ctx, tournament)
                html = request.render(
                    'auction_module.player_registration_form', closed_ctx, lazy=False,
                )
                return request.make_response(html, [('Content-Type', 'text/html; charset=utf-8')])

            if locked_tier:
                tiers = locked_tier
            else:
                tiers = request.env['auction.player.tier'].sudo().search(
                    [('is_an_icon_tier', '=', False), ('tournament_id', '=', tournament.id)],
                    order='name asc'
                )

            tier_style = self._reg_tier_color_style(locked_tier)
            base_ctx = {
                'tournament': tournament,
                'tiers': tiers,
                'theme': theme,
                'db_name': db_name,
                'tournament_slug': tournament_slug,
                'slots_left': slots_left,
                'max_registrations': max_reg,
                'current_count': current_count,
                'positions': football_positions,
                'styles': football_styles,
                'strengths': football_strengths,
                'badminton_strengths': badminton_strengths,
                'payment_proof_required': bool(tournament.payment_proof_required),
                'admin_registration': admin,
                'register_path': register_path,
                'roster_count': roster_count,
                'sse_enabled': sse_enabled,
                'locked_tier': locked_tier,
                'locked_tier_color': tier_style['color'],
                'locked_tier_ink': tier_style['ink'],
                'locked_tier_rgb': tier_style['rgb'],
                'tournament_logo_src': tournament_logo_src,
                'poster_src': poster_src,
            }
            base_ctx = self._registration_form_ctx(base_ctx, tournament)

            if request.httprequest.method == 'POST':
                # Ignore unlock-only posts that somehow reach here
                if admin and request.params.get('admin_unlock'):
                    return werkzeug.utils.redirect(register_path, 303)
                posted_token = _registration_submit_token(request.httprequest.form)
                if posted_token:
                    posted_name = (request.httprequest.form.get('name') or '').strip()
                    posted_contact = _normalize_registration_contact(
                        request.httprequest.form.get('contact') or ''
                    )
                    already = _find_recent_registration(
                        request.env, tournament, posted_token, posted_name, posted_contact,
                    )
                    if already:
                        from urllib.parse import urlencode
                        qs_params = {'success': '1', 'player_id': already.id}
                        if 'ac.payment.transaction' in request.env:
                            tx = request.env['ac.payment.transaction'].sudo().search([
                                ('tournament_id', '=', tournament.id),
                                ('player_id', '=', already.id),
                                ('state', 'in', ('draft', 'pending', 'paid')),
                            ], limit=1, order='id desc')
                            if tx and tx.access_token:
                                qs_params['pay_token'] = tx.access_token
                        qs = urlencode(qs_params)
                        return werkzeug.utils.redirect('%s?%s' % (register_path, qs), 303)
                try:
                    # Re-check capacity under race before create
                    _om, _oc, _ol, overall_full_now = self._reg_capacity(tournament)
                    if overall_full_now:
                        return werkzeug.utils.redirect(register_path, 303)
                    if locked_tier:
                        _tm, _tc, _tl, tier_full_now = self._reg_capacity(
                            tournament, tier=locked_tier,
                        )
                        if tier_full_now:
                            return werkzeug.utils.redirect(register_path, 303)

                    pay_resp = self._registration_payment_post(
                        db_name, tournament_slug, tournament, dict(base_ctx)
                    )
                    if pay_resp is not None:
                        return pay_resp

                    vals = _build_player_vals_from_post(
                        request, tournament, locked_tier=locked_tier,
                    )
                    if vals.get('payment_proof'):
                        self._registration_validate_payment_proof(
                            tournament, vals.get('payment_proof'),
                        )
                    # Enforce per-tier capacity even on the general register form
                    post_tier = locked_tier
                    if not post_tier and vals.get('tier_id'):
                        post_tier = request.env['auction.player.tier'].sudo().browse(
                            vals['tier_id']
                        ).exists()
                    if post_tier and post_tier.is_registration_eligible():
                        _tm2, _tc2, _tl2, tier_full_post = self._reg_capacity(
                            tournament, tier=post_tier,
                        )
                        if tier_full_post:
                            raise ValueError(
                                'Registration for the "%s" category is full. '
                                'Please choose another category or contact the organiser.'
                                % (post_tier.name or 'selected')
                            )
                    player, created = _create_registration_player(
                        request.env, tournament, vals,
                    )
                    if created:
                        try:
                            self._registration_after_create(player, db_name)
                        except Exception:
                            _logger.exception(
                                'registration after-create hook failed for player %s',
                                player.id,
                            )
                    # Close public registration when allotment hits max
                    _om2, _oc2, _ol2, full_after = self._reg_capacity(tournament)
                    if created and full_after and tournament.registration_open:
                        try:
                            tournament.sudo().write({'registration_open': False})
                        except Exception:
                            _logger.warning(
                                'player_register: could not auto-close after create for tournament %s',
                                tournament.id, exc_info=True,
                            )
                    from urllib.parse import urlencode
                    qs = urlencode({'success': '1', 'player_id': player.id})
                    return werkzeug.utils.redirect('%s?%s' % (register_path, qs), 303)
                except Exception as e:
                    ctx = dict(base_ctx, error=str(e))
                    try:
                        html = request.render('auction_module.player_registration_form', ctx, lazy=False)
                    except Exception:
                        _logger.exception(
                            'player_register: template render failed for tournament %s (slug=%s)',
                            tournament.id, tournament_slug,
                        )
                        return request.make_response(
                            b'<h1>Registration page temporarily unavailable. Please try again.</h1>',
                            [('Content-Type', 'text/html; charset=utf-8')],
                        )
                    return request.make_response(html, [('Content-Type', 'text/html; charset=utf-8')])

            success = kw.get('success') == '1'
            try:
                player_id_str = kw.get('player_id', '')
                player_id = int(player_id_str) if player_id_str else None
            except (ValueError, TypeError):
                player_id = None

            ctx = dict(base_ctx, success=success, player_id=player_id)
            ctx = self._registration_payment_get_ctx(ctx, tournament, kw)
            ctx = self._registration_success_ctx(ctx, tournament, kw)

            try:
                html = request.render('auction_module.player_registration_form', ctx, lazy=False)
            except Exception:
                _logger.exception(
                    'player_register: template render failed for tournament %s (slug=%s)',
                    tournament.id, tournament_slug,
                )
                return request.make_response(
                    b'<h1>Registration page temporarily unavailable. Please try again.</h1>',
                    [('Content-Type', 'text/html; charset=utf-8')],
                )
            return request.make_response(html, [('Content-Type', 'text/html; charset=utf-8')])

    def _registration_payment_post(self, db_name, tournament_slug, tournament, render_ctx):
        """Hook for payment gateway modules. Return an HTTP response to take over POST, or None."""
        return None

    def _registration_payment_get_ctx(self, ctx, tournament, kw):
        """Hook for payment gateway modules to enrich the registration GET context."""
        return ctx

    def _registration_form_ctx(self, ctx, tournament):
        """Hook to enrich the public registration form context (AI checks, gateways, etc.)."""
        return ctx

    def _registration_validate_payment_proof(self, tournament, payment_proof_b64):
        """Optional AI / fraud hooks. Raise ValueError to reject the upload."""
        return None

    def _registration_after_create(self, player, db_name):
        """Hook after a public registration creates a player (notify / WhatsApp / email)."""
        return None

    def _registration_success_ctx(self, ctx, tournament, kw):
        """Hook to enrich registration success page context."""
        return ctx

    @http.route('/<string:db_name>/<string:tournament_slug>/player/check_mobile',
                type='json', auth='none', website=False, csrf=False, methods=['POST'])
    def player_check_mobile(self, db_name, tournament_slug, mobile=None, **kw):
        """Check if a mobile number is already registered for this tournament."""
        with self._with_db(db_name) as ok:
            if not ok or not mobile:
                return {'duplicate': False}
            tournament = request.env['auction.tournament'].sudo().search(
                [('slug', '=', tournament_slug)], limit=1
            )
            if not tournament:
                return {'duplicate': False}
            unique = bool(tournament.player_contact_unique)
            if unique:
                existing = _find_tournament_contact_player(request.env, tournament, mobile)
                if existing:
                    return {
                        'duplicate': True,
                        'unique': True,
                        'player_name': existing.name or '',
                        'message': _duplicate_contact_message(existing),
                        'count': 1,
                    }
                return {'duplicate': False, 'unique': True, 'count': 0}
            mobile = _normalize_registration_contact(mobile)
            count = request.env['auction.team.player'].sudo().search_count([
                ('tournament_id', '=', tournament.id),
                ('contact', 'in', _registration_contact_variants(mobile)),
                ('state', '=', 'draft'),
            ])
            return {'duplicate': count > 0, 'unique': False, 'count': count}

    @http.route('/<string:db_name>/<string:tournament_slug>/player/lookup_profile',
                type='json', auth='none', website=False, csrf=False, methods=['POST'])
    def player_lookup_profile(self, db_name, tournament_slug, mobile=None, **kw):
        """Find a prior Auction Champ registration by mobile (any tournament).

        Returns non-payment profile fields for form prefill. Payment must still
        be completed for the current tournament.
        """
        empty = {'found': False, 'duplicate_this_tournament': False, 'count': 0}
        with self._with_db(db_name) as ok:
            if not ok or not mobile:
                return empty
            tournament = request.env['auction.tournament'].sudo().search(
                [('slug', '=', tournament_slug)], limit=1
            )
            if not tournament:
                return empty

            mobile = _normalize_registration_contact(mobile)
            variants = _registration_contact_variants(mobile)
            if not variants:
                return empty

            Player = request.env['auction.team.player'].sudo()
            if tournament.player_contact_unique:
                existing = _find_tournament_contact_player(request.env, tournament, mobile)
                if existing:
                    return {
                        'found': False,
                        'duplicate_this_tournament': True,
                        'unique': True,
                        'player_name': existing.name or '',
                        'message': _duplicate_contact_message(existing),
                        'count': 1,
                    }

            candidates = Player.search(
                [('contact', 'in', variants)],
                order='write_date desc, id desc',
                limit=40,
            )

            same_tournament_drafts = candidates.filtered(
                lambda p: p.tournament_id.id == tournament.id and p.state == 'draft'
            )
            same_count = len(same_tournament_drafts)
            other = candidates.filtered(
                lambda p: p.tournament_id.id != tournament.id
            )

            pick = Player.browse()
            if other:
                typed = other.filtered(
                    lambda p: p.tournament_id.tournament_type == tournament.tournament_type
                )
                pool = typed or other
                with_photo = pool.filtered(lambda p: bool(p.photo))
                pick = (with_photo[:1] or pool[:1])

            if not pick:
                return {
                    'found': False,
                    'duplicate_this_tournament': bool(same_count),
                    'count': same_count,
                }

            profile = _registration_profile_payload(pick, tournament, db_name)
            return {
                'found': True,
                'duplicate_this_tournament': bool(same_count),
                'count': same_count,
                'profile': profile,
            }

    @http.route('/<string:db_name>/<string:tournament_slug>/player/register/players',
                type='http', auth='none', website=False, methods=['GET'], csrf=False)
    def player_register_list(self, db_name, tournament_slug, **kw):
        """Public JSON list of registered players (Redis HIT → ORM rebuild)."""
        empty = json.dumps({'count': 0, 'sport': 'cricket', 'players': [], 'filters': []})
        headers = [
            ('Content-Type', 'application/json; charset=utf-8'),
            ('Cache-Control', 'no-store'),
        ]
        with self._with_db(db_name) as ok:
            if not ok:
                return request.make_response(empty, headers=headers)
            tournament = request.env['auction.tournament'].sudo().search(
                [('slug', '=', tournament_slug)], limit=1
            )
            if not tournament:
                return request.make_response(empty, headers=headers)
            if not tournament.show_registered_players:
                return request.make_response(empty, headers=headers)
            from odoo.addons.auction_module.services.auction_live_snapshot_service import (
                get_or_rebuild_snapshot,
            )
            payload = get_or_rebuild_snapshot(request.env, tournament, 'reg') or {
                'count': 0, 'sport': 'cricket', 'players': [], 'filters': [],
            }
            return request.make_response(json.dumps(payload), headers=headers)

    @http.route('/player/card/<int:player_id>', type='http', auth='none', website=False, sitemap=False)
    def player_card_download_legacy(self, player_id, **kw):
        """Redirect legacy /player/card/<id> to db-prefixed URL."""
        from odoo.http import db_monodb, db_list
        db_name = db_monodb(request.httprequest)
        if not db_name:
            # If multiple DBs exist, pick the first one
            dbs = db_list(force=True, httprequest=request.httprequest)
            if dbs:
                db_name = dbs[0]
            else:
                return self._not_found()
        return werkzeug.utils.redirect('/{}/player/card/{}'.format(db_name, player_id), 301)

    @http.route('/<string:db_name>/player/card_preview/<int:player_id>',
                type='http', auth='none', website=False, sitemap=False)
    def player_card_preview(self, db_name, player_id, **kw):
        """Render the 9:16 Instagram Story / registration status card as inline HTML.

        Uses the same template as the JPG download so the success-page
        iframe matches what players share. Pass ``?print=1`` to preview the
        legacy themed PDF print card instead.
        """
        with self._with_db(db_name) as ok:
            if not ok:
                return self._not_found()

            player = request.env['auction.team.player'].sudo().browse(player_id)
            if not player.exists():
                return self._not_found()

            want_print = str(kw.get('print') or '').strip().lower() in ('1', 'true', 'yes')

            if not want_print:
                # Preferred: show the exact premium JPG that players download,
                # so preview and share image can never drift apart.
                try:
                    jpg = player.render_instagram_status_jpg()
                    if jpg:
                        page = (
                            '<!DOCTYPE html><html><head><meta charset="utf-8">'
                            '<style>html,body{margin:0;padding:0;overflow:hidden;'
                            'background:transparent}img{display:block;width:1080px;'
                            'height:1920px}</style></head><body>'
                            '<img alt="Player card" src="data:image/jpeg;base64,%s"/>'
                            '</body></html>' % base64.b64encode(jpg).decode('ascii')
                        )
                        return request.make_response(
                            page.encode('utf-8'),
                            headers=[
                                ('Content-Type', 'text/html; charset=utf-8'),
                                ('Cache-Control', 'no-store'),
                                ('X-Frame-Options', 'SAMEORIGIN'),
                            ]
                        )
                except Exception:
                    _logger.exception(
                        "Player card preview JPG render failed player_id=%s", player_id)
                try:
                    # Fallback: standalone <html> document — same markup as download JPG.
                    # Bust portrait CSS/asset caches so chrome rebuilds pick up.
                    type(player)._PORTRAIT_CSS = None
                    type(player)._BEAMS_URI = None
                    type(player)._BRAND_LOGO = None
                    type(player)._CARD_ASSET_URI = {}
                    type(player)._STADIUM_CACHE = {}
                    html_content = player._render_card_html(player)
                except Exception:
                    _logger.exception(
                        "Player card preview HTML render failed player_id=%s",
                        player_id)
                    return self._not_found()

                if isinstance(html_content, str):
                    html_content = html_content.encode('utf-8')

                cleanup = (
                    b'<style>'
                    b'html,body{'
                    b'margin:0!important;padding:0!important;'
                    b'overflow:hidden!important;'
                    b'}'
                    b'</style>'
                )
                if b'</head>' in html_content:
                    html_content = html_content.replace(b'</head>', cleanup + b'</head>', 1)
                else:
                    html_content = cleanup + html_content

                return request.make_response(
                    html_content,
                    headers=[
                        ('Content-Type', 'text/html; charset=utf-8'),
                        ('Cache-Control', 'no-store'),
                        ('X-Frame-Options', 'SAMEORIGIN'),
                    ]
                )

            tournament = player.tournament_id
            theme = (tournament.player_display_template or 'vanilla') if tournament else 'vanilla'

            if tournament and tournament.tournament_type in ('football', 'badminton', 'kabaddi'):
                report_ref = 'auction_module.action_report_player_card_football'
            else:
                report_map = {
                    'vanilla':      'auction_module.action_report_player_card',
                    'butterscotch': 'auction_module.action_report_player_card_butterscotch',
                    'strawberry':   'auction_module.action_report_player_card_strawberry',
                    'cherry':       'auction_module.action_report_player_card_cherry',
                    'pistah':       'auction_module.action_report_player_card_pistah',
                    'lemon':        'auction_module.action_report_player_card_lemon',
                    'standard':     'auction_module.action_report_player_card_standard',
                    'blackberry':   'auction_module.action_report_player_card_blackberry_matte',
                    'blueberry':    'auction_module.action_report_player_card_blackberry',
                }
                report_ref = report_map.get(theme, 'auction_module.action_report_player_card')

            try:
                report = request.env.ref(report_ref).sudo()
                html_content, _mime = report._render_qweb_html([player_id])
            except Exception:
                _logger.exception("Card preview HTML render failed player_id=%s", player_id)
                return self._not_found()

            if isinstance(html_content, str):
                html_content = html_content.encode('utf-8')

            # Report HTML wraps the standalone card document inside web.basic_layout
            # (body.container / #wrapwrap). Prefer the inner card <html> so the iframe
            # is not a white Bootstrap shell with empty space beside the card.
            inner = re.search(
                br'<html[^>]*\blang=(["\'])en\1[^>]*>.*?</html>',
                html_content,
                flags=re.I | re.S,
            )
            if inner:
                html_content = inner.group(0)
                # Drop print padding so the card shell fills the iframe edge-to-edge.
                html_content = re.sub(
                    br'(<body\b[^>]*\spadding:)10px',
                    br'\g<1>0',
                    html_content,
                    count=1,
                    flags=re.I,
                )

            # Fill the iframe: no page chrome, no forced white background, card edge-to-edge.
            cleanup = (
                b'<style>'
                b'html,body{'
                b'margin:0!important;padding:0!important;'
                b'overflow:hidden!important;height:auto!important;'
                b'background:transparent!important;'
                b'}'
                b'body.container,#wrapwrap,main,.article,.page{'
                b'margin:0!important;padding:0!important;'
                b'max-width:none!important;width:100%!important;'
                b'background:transparent!important;'
                b'min-height:0!important;'
                b'}'
                b'body>div{'
                b'max-width:none!important;width:100%!important;'
                b'margin:0!important;'
                b'}'
                b'</style>'
            )
            if b'</head>' in html_content:
                html_content = html_content.replace(b'</head>', cleanup + b'</head>', 1)
            else:
                html_content = cleanup + html_content

        return request.make_response(
            html_content,
            headers=[
                ('Content-Type', 'text/html; charset=utf-8'),
                ('Cache-Control', 'no-store'),
                ('X-Frame-Options', 'SAMEORIGIN'),
            ]
        )

    @http.route('/<string:db_name>/player/card/<int:player_id>', type='http', auth='none', website=False, sitemap=False)
    def player_card_download(self, db_name, player_id, **kw):
        """Stream the themed player-card PDF for the given player (public, read-only)."""
        import time
        t0 = time.monotonic()
        with self._with_db(db_name) as ok:
            if not ok:
                return self._not_found()

            player = request.env['auction.team.player'].sudo().browse(player_id)
            if not player.exists():
                return self._not_found()

            # Ensure print-sized photo/logo so wkhtmltopdf does not embed huge uploads.
            if player.photo and not player.photo_card:
                player._compute_photo_card()
                player.flush(['photo_card'])
            tournament = player.tournament_id
            if tournament and tournament.logo and not tournament.logo_card:
                tournament._compute_logo_card()
                tournament.flush(['logo_card'])

            theme = (tournament.player_display_template or 'vanilla') if tournament else 'vanilla'

            if tournament and tournament.tournament_type in ('football', 'badminton', 'kabaddi'):
                report_ref = 'auction_module.action_report_player_card_football'
            else:
                report_map = {
                    'vanilla':      'auction_module.action_report_player_card',
                    'butterscotch': 'auction_module.action_report_player_card_butterscotch',
                    'strawberry':   'auction_module.action_report_player_card_strawberry',
                    'cherry':       'auction_module.action_report_player_card_cherry',
                    'pistah':       'auction_module.action_report_player_card_pistah',
                    'lemon':        'auction_module.action_report_player_card_lemon',
                    'standard':     'auction_module.action_report_player_card_standard',
                    'blackberry':   'auction_module.action_report_player_card_blackberry_matte',
                    'blueberry':    'auction_module.action_report_player_card_blackberry',
                }
                report_ref = report_map.get(theme, 'auction_module.action_report_player_card')

            try:
                report = request.env.ref(report_ref).sudo().with_context(
                    skip_player_card_compress=True,
                )
                pdf_content, _mime = report._render_qweb_pdf([player_id])
            except Exception:
                _logger.exception(
                    "Player card PDF generation failed for player_id=%s theme=%s",
                    player_id, theme
                )
                # Return a readable HTML error page instead of a raw 500
                body = u"""
                    <html><head><meta charset="UTF-8"/>
                    <style>
                        body{{font-family:sans-serif;display:flex;align-items:center;
                              justify-content:center;min-height:100vh;margin:0;
                              background:#f8f8f8;}}
                        .box{{text-align:center;padding:2rem;max-width:480px;}}
                        h2{{color:#c0392b;}} p{{color:#555;line-height:1.6;}}
                        a{{color:#2980b9;}}
                    </style></head>
                    <body><div class="box">
                        <h2>&#9888; Player Card Unavailable</h2>
                        <p>We could not generate your player card right now.<br/>
                        This is usually caused by a large or unsupported photo format
                        uploaded from a mobile device.</p>
                        <p>Please try again in a moment, or contact the organiser
                        if the problem persists.</p>
                        <p><a href="javascript:history.back()">&#8592; Go Back</a></p>
                    </div></body></html>
                """.format()
                return _http_response(
                    body.encode('utf-8'),
                    headers=[
                        ('Content-Type', 'text/html; charset=utf-8'),
                        ('Cache-Control', 'no-store'),
                    ],
                    status=503,
                )

            # Same basename convention as cricket Print: Tournament [desc] Player.pdf
            try:
                filename = report.get_download_filename([player.id], 'pdf')
            except Exception:
                filename = 'Player Card.pdf'
            if not filename.lower().endswith('.pdf'):
                filename = '%s.pdf' % filename
            _logger.info(
                'Player card PDF ready player_id=%s size=%.0fKB in %.2fs',
                player_id,
                len(pdf_content) / 1024.0,
                time.monotonic() - t0,
            )
        return request.make_response(
            pdf_content,
            headers=[
                ('Content-Type', 'application/pdf'),
                ('Content-Length', len(pdf_content)),
                ('Content-Disposition', 'attachment; filename="%s"' % filename),
            ]
        )

    @http.route('/<string:db_name>/player/card_status/<int:player_id>',
                type='http', auth='none', website=False, sitemap=False)
    def player_card_status_jpg(self, db_name, player_id, **kw):
        """Stream a vertical Instagram Status (9:16) player card as JPG.

        Uses the same portrait template as *Download Player Cards (ZIP)*.
        Public so newly registered players can download from the success page.
        """
        with self._with_db(db_name) as ok:
            if not ok:
                return self._not_found()

            player = request.env['auction.team.player'].sudo().browse(player_id)
            if not player.exists():
                return self._not_found()

            try:
                jpg = player.render_instagram_status_jpg()
            except Exception:
                _logger.exception(
                    'Instagram status JPG failed for player_id=%s', player_id)
                jpg = None

            if not jpg:
                body = (
                    '<html><head><meta charset="UTF-8"/>'
                    '<style>body{font-family:sans-serif;display:flex;align-items:center;'
                    'justify-content:center;min-height:100vh;margin:0;background:#f8f8f8}'
                    '.box{text-align:center;padding:2rem;max-width:480px}'
                    'h2{color:#c0392b}p{color:#555;line-height:1.6}</style></head>'
                    '<body><div class="box">'
                    '<h2>&#9888; Status Card Unavailable</h2>'
                    '<p>We could not generate your Instagram status card right now.<br/>'
                    'Please try again in a moment, or use the PDF player card download.</p>'
                    '<p><a href="javascript:history.back()">&#8592; Go Back</a></p>'
                    '</div></body></html>'
                )
                return _http_response(
                    body.encode('utf-8'),
                    headers=[
                        ('Content-Type', 'text/html; charset=utf-8'),
                        ('Cache-Control', 'no-store'),
                    ],
                    status=503,
                )

            safe = re.sub(
                r'[^A-Za-z0-9]+', '_',
                (player.name or ('Player_%s' % player_id)).strip()
            ).strip('_') or 'Player'
            filename = 'Instagram_Status_%s.jpg' % safe

        return request.make_response(
            jpg,
            headers=[
                ('Content-Type', 'image/jpeg'),
                ('Content-Length', len(jpg)),
                ('Content-Disposition', 'attachment; filename="%s"' % filename),
                ('Cache-Control', 'private, max-age=60'),
            ],
        )


    # ── Tournament Registration (public) ───────────────────────────────────────

    @http.route('/tournament/register', type='http', auth='none', website=False, sitemap=False,
                methods=['GET', 'POST'], csrf=False)
    def tournament_register(self, **kw):
        """Public organiser tournament registration page."""
        from odoo.http import db_monodb, db_list
        db_name = db_monodb(request.httprequest)
        if not db_name:
            dbs = db_list(force=True, httprequest=request.httprequest)
            db_name = dbs[0] if dbs else None
        if not db_name:
            return self._not_found()

        with self._with_db(db_name) as ok:
            if not ok:
                return self._not_found()

            # Find a sample player to show for card preview (any player with a photo)
            sample_player = request.env['auction.team.player'].sudo().search(
                [('photo', '!=', False)], limit=1
            )
            sample_player_id = sample_player.id if sample_player else 0
            res_company = request.env['res.company'].sudo().search([], limit=1)

            if request.httprequest.method == 'POST':
                return self._tournament_register_post(db_name, sample_player_id, res_company, **kw)

            # PRG: render success view when redirected back after a successful POST
            success = kw.get('success') == '1'
            return request.render(
                'auction_module.tournament_registration_form',
                {
                    'db_name': db_name,
                    'success': success,
                    'error': None,
                    'tournament_name': kw.get('name', '') if success else '',
                    'tournament_code': kw.get('code', '—') if success else '—',
                    'sample_player_id': sample_player_id,
                    'res_company': res_company,
                }
            )

    def _tournament_register_post(self, db_name, sample_player_id, res_company, **kw):
        """Handle POST from the tournament registration form."""
        import base64

        post = request.httprequest.form
        files = request.httprequest.files

        def _read_file(field_name):
            f = files.get(field_name)
            if f and f.filename:
                return base64.b64encode(f.read())
            return False

        def _str(key, default=''):
            val = post.get(key, default)
            return val.strip() if isinstance(val, str) else default

        try:
            vals = {
                'name': _str('name') or 'New Tournament',
                'description': _str('description') or 'Season 1',
                'tournament_type': _str('tournament_type') or 'cricket',
                'player_display_template': _str('player_display_template') or 'vanilla',
                'venue': False,
                'organizer_name': _str('organizer_name'),
                'organizer_contact': _str('organizer_contact'),
                'whatsapp_group_link': _str('whatsapp_group_link'),
                'rules_regulations': _str('rules_regulations'),
                'payment_instruction': _str('payment_instruction'),
                'enable_jersey_section': bool(post.get('enable_jersey_section')),
                'enable_track_section': bool(post.get('enable_track_section')),
                'player_address_required': bool(post.get('player_address_required')),
                'player_contact_unique': bool(post.get('player_contact_unique')),
                # Contact unmask requires privacy agreement in Tournament Master — never enable from public form.
                'expose_player_contact': False,
            }
            venue_name = _str('venue')
            if venue_name:
                loc = request.env['auction.location'].sudo().search([
                    '|',
                    ('name', '=ilike', venue_name),
                    ('complete_name', '=ilike', venue_name),
                ], limit=1)
                if loc:
                    vals['venue'] = loc.id

            # Dates — support multiple days for multi-day tournaments
            from odoo.fields import Date
            date_strs = []
            raw_dates = post.getlist('tournament_date') if hasattr(post, 'getlist') else [post.get('tournament_date')]
            for date_str in raw_dates:
                if isinstance(date_str, str):
                    date_str = date_str.strip()
                if date_str:
                    date_strs.append(date_str)
            # Deduplicate while preserving order
            seen = set()
            unique_dates = []
            for date_str in date_strs:
                if date_str in seen:
                    continue
                seen.add(date_str)
                try:
                    unique_dates.append(Date.to_date(date_str))
                except Exception:
                    pass
            if unique_dates:
                unique_dates = sorted(unique_dates)
                vals['tournament_date'] = unique_dates[0]
                vals['tournament_dates'] = ','.join(
                    Date.to_string(d) for d in unique_dates
                )

            # Numeric
            try:
                vals['max_registrations'] = int(post.get('max_registrations', 0))
            except (ValueError, TypeError):
                vals['max_registrations'] = 0

            # Images
            logo = _read_file('logo')
            if logo:
                vals['logo'] = logo
            poster = _read_file('poster_image')
            if poster:
                vals['poster_image'] = poster
            qr = _read_file('payment_qr_image')
            if qr:
                vals['payment_qr_image'] = qr

            tournament = request.env['auction.tournament'].sudo().create(vals)

            # Create teams if organizer specified a team count
            try:
                team_count = int(post.get('team_count', 0) or 0)
            except (ValueError, TypeError):
                team_count = 0

            for i in range(1, team_count + 1):
                team_name = (post.get('team_name_%d' % i) or '').strip()
                if not team_name:
                    continue  # skip blank rows
                team_vals = {
                    'name': team_name,
                    'tournament_id': tournament.id,
                    'manager': (post.get('team_owner_%d' % i) or '').strip() or False,
                }
                team_logo = _read_file('team_logo_%d' % i)
                if team_logo:
                    team_vals['logo'] = team_logo
                request.env['auction.team'].sudo().create(team_vals)

            # PRG: redirect to GET so that page refreshes don't re-submit the form
            from urllib.parse import urlencode
            qs = urlencode({
                'success': '1',
                'name': tournament.name,
                'code': tournament.tournament_code or '—',
            })
            return werkzeug.utils.redirect('/tournament/register?' + qs, 303)

        except Exception as e:
            _logger.exception("Tournament registration failed")
            return request.render(
                'auction_module.tournament_registration_form',
                {
                    'db_name': db_name,
                    'success': False,
                    'error': str(e),
                    'sample_player_id': sample_player_id,
                    'res_company': res_company,
                }
            )

    # ── Jersey Collection Survey (auction_champ_jersy) ───────────────────────
    # Routes live here (not in auction_champ_jersy) so they are on the same
    # server-wide Auction controller as /player/register. Without a session
    # cookie, Odoo only matches auth='none' routes from server_wide_modules.

    _JERSEY_SLEEVES = {'F', 'H'}

    @staticmethod
    def _jersey_size_selection(env):
        if 'auction.champ.jersey.player' not in env:
            return []
        return env['auction.champ.jersey.player']._fields['size'].selection

    @classmethod
    def _jersey_size_codes(cls, env):
        return {code for code, _ in cls._jersey_size_selection(env)}

    @classmethod
    def _jersey_size_list(cls, env):
        return [code for code, _ in cls._jersey_size_selection(env)]

    def _resolve_db_for_jersey_slug(self, slug):
        """Return the database that has an active jersey team with *slug*."""
        from odoo.http import db_monodb, db_list
        mono = db_monodb(request.httprequest)
        candidates = []
        if mono:
            candidates.append(mono)
        try:
            for db in db_list(force=True, httprequest=request.httprequest):
                if db not in candidates:
                    candidates.append(db)
        except Exception:
            pass
        for db in candidates:
            try:
                registry = odoo.registry(db)
            except Exception:
                continue
            try:
                with registry.cursor() as cr:
                    env = api.Environment(cr, SUPERUSER_ID, {})
                    if 'auction.champ.jersey.team' not in env:
                        continue
                    match = env['auction.champ.jersey.team'].sudo().search([
                        ('slug', '=', slug),
                        ('active', '=', True),
                    ], limit=1)
                    if match:
                        return db
            except Exception:
                continue
        return mono or (candidates[0] if candidates else None)

    def _jersey_img_url(self, db_name, team, field):
        rec = team.with_context(bin_size=False).sudo()
        if not rec[field]:
            return ''
        return '/%s/auction/public/image/auction.champ.jersey.team/%d/%s' % (
            db_name, team.id, field,
        )

    def _jersey_survey_values(self, db_name, team, **extra):
        players = team.player_ids.sorted(lambda p: p.id)
        size_selection = self._jersey_size_selection(team.env)
        return {
            'db_name': db_name,
            'team': team,
            'players': players,
            'player_count': len(players),
            'team_logo_uri': self._jersey_img_url(db_name, team, 'team_logo'),
            'sponsor_logo_uri': self._jersey_img_url(db_name, team, 'sponsor_logo'),
            'jersey_design_uri': self._jersey_img_url(db_name, team, 'jersey_design'),
            'size_options': size_selection,
            'size_labels': dict(size_selection),
            'error': extra.get('error'),
            'form': extra.get('form') or {},
            'success': extra.get('success', False),
            'ack_player': extra.get('ack_player'),
        }

    def _render_jersey_survey(self, db_name, team, **extra):
        html = request.render(
            'auction_champ_jersy.jersey_survey_template',
            self._jersey_survey_values(db_name, team, **extra),
            lazy=False,
        )
        return request.make_response(html, [('Content-Type', 'text/html; charset=utf-8')])

    @http.route('/auction/jersey/<string:slug>', type='http', auth='none',
                website=False, methods=['GET', 'POST'], csrf=False)
    def jersey_survey_legacy(self, slug, **kw):
        """Redirect /auction/jersey/<slug> → /<db>/auction/jersey/<slug>."""
        db_name = self._resolve_db_for_jersey_slug(slug)
        if not db_name:
            return self._not_found()
        target = '/%s/auction/jersey/%s' % (db_name, slug)
        qs = request.httprequest.query_string
        if qs:
            target = '%s?%s' % (
                target, qs.decode('utf-8') if isinstance(qs, bytes) else qs,
            )
        return werkzeug.utils.redirect(target, 301)

    @http.route(
        '/<string:db_name>/auction/jersey/<string:slug>',
        type='http', auth='none', website=False,
        methods=['GET', 'POST'], csrf=False,
    )
    def jersey_survey(self, db_name, slug, **kw):
        """Public jersey collection form — same multi-db pattern as player register."""
        with self._with_db(db_name) as ok:
            if not ok:
                return self._not_found()
            if 'auction.champ.jersey.team' not in request.env:
                return self._not_found()

            team = request.env['auction.champ.jersey.team'].sudo().search([
                ('slug', '=', slug),
                ('active', '=', True),
            ], limit=1)
            if not team:
                return self._not_found()

            if request.httprequest.method == 'POST':
                return self._jersey_handle_submit(db_name, team, **kw)

            ack_player = None
            success = False
            if kw.get('submitted') == '1' and kw.get('entry'):
                try:
                    entry_id = int(kw.get('entry'))
                except (TypeError, ValueError):
                    entry_id = 0
                if entry_id:
                    player = request.env['auction.champ.jersey.player'].sudo().browse(entry_id)
                    if player.exists() and player.team_id.id == team.id:
                        ack_player = player
                        success = True

            return self._render_jersey_survey(
                db_name, team, success=success, ack_player=ack_player,
            )

    def _jersey_handle_submit(self, db_name, team, **kw):
        player_name = (kw.get('player_name') or '').strip()
        number = (kw.get('number') or '').strip()
        size = (kw.get('size') or '').strip().upper()
        sleeve = (kw.get('sleeve') or '').strip().upper()
        form = {
            'player_name': player_name,
            'number': number,
            'size': size,
            'sleeve': sleeve,
        }
        error = None
        if not player_name:
            error = 'Please enter the name to print on the jersey.'
        elif size not in self._jersey_size_codes(request.env):
            error = 'Please select a valid size.'
        elif sleeve not in self._JERSEY_SLEEVES:
            error = 'Please select sleeve type (Full or Half).'
        if error:
            return self._render_jersey_survey(db_name, team, error=error, form=form)

        player = request.env['auction.champ.jersey.player'].sudo().create({
            'team_id': team.id,
            'player_name': player_name,
            'number': number or False,
            'size': size,
            'sleeve': sleeve,
        })
        return werkzeug.utils.redirect(
            '/%s/auction/jersey/%s?submitted=1&entry=%d' % (
                db_name, team.slug, player.id,
            ),
            303,
        )


def _live_state_fingerprint(env, tournament):
    """One cheap SQL row that changes iff the live screens must rebuild."""
    if not tournament:
        return 'none'
    cr = env.cr
    bid_sql = ''
    if sql.column_exists(cr, 'auction_team_player', 'current_bid'):
        bid_sql = ', p.current_bid, p.current_bid_team_id'
    cr.execute("""
        SELECT
            t.dice_state,
            t.dice_result,
            COALESCE(t.break_time_active, FALSE),
            t.stamp_state,
            t.stamp_player_id,
            t.stamp_expires_at,
            COALESCE(t.projector_board_mode, 'idle'),
            COALESCE(t.auction_declared_complete, FALSE),
            t.write_date,
            p.id,
            p.state,
            COALESCE(p.mystery_revealed, FALSE)
            %s,
            (SELECT MAX(write_date) FROM auction_auction WHERE tournament_id = t.id),
            (SELECT MAX(id) FROM auction_history WHERE tournament_id = t.id)
        FROM auction_tournament t
        LEFT JOIN auction_team_player p
            ON p.tournament_id = t.id AND p.is_on_stage IS TRUE
        WHERE t.id = %%s
        LIMIT 1
    """ % bid_sql, [tournament.id])
    row = cr.fetchone()
    return tuple(row) if row else 'empty'


def _live_payload_get(kind, tournament):
    if not tournament:
        return None
    try:
        dbname = request.env.cr.dbname
        fp = _live_state_fingerprint(request.env, tournament)
    except Exception:
        _logger.debug('live fingerprint failed', exc_info=True)
        return None
    key = (dbname, kind, tournament.id, fp)
    with _LIVE_PAYLOAD_LOCK:
        return _LIVE_PAYLOAD_CACHE.get(key)


def _live_payload_put(kind, tournament, payload):
    if not tournament or payload is None:
        return payload
    try:
        dbname = request.env.cr.dbname
        fp = _live_state_fingerprint(request.env, tournament)
    except Exception:
        return payload
    key = (dbname, kind, tournament.id, fp)
    with _LIVE_PAYLOAD_LOCK:
        stale = [
            k for k in _LIVE_PAYLOAD_CACHE
            if k[0] == dbname and k[1] == kind and k[2] == tournament.id and k != key
        ]
        for k in stale:
            _LIVE_PAYLOAD_CACHE.pop(k, None)
        if len(_LIVE_PAYLOAD_CACHE) > _LIVE_PAYLOAD_MAX:
            _LIVE_PAYLOAD_CACHE.clear()
        _LIVE_PAYLOAD_CACHE[key] = payload
    return payload


def _pj_player_state_counts(tournament, env=None):
    """One read_group for draft/auction/sold/unsold (memoized per cursor)."""
    env = env or request.env
    memo = getattr(env.cr, '_ac_live_memo', None)
    if memo is None:
        env.cr._ac_live_memo = memo = {}
    tid = tournament.id if tournament else 0
    key = 'state_counts_%s' % tid
    if key in memo:
        return memo[key]
    counts = {'draft': 0, 'auction': 0, 'sold': 0, 'unsold': 0}
    if tournament:
        Player = env['auction.team.player'].sudo()
        groups = Player.read_group(
            [('tournament_id', '=', tournament.id)] + Player._auction_candidate_domain(),
            ['state'],
            ['state'],
        )
        for g in groups:
            state = g.get('state')
            if state in counts:
                counts[state] = g.get('state_count') or 0
    memo[key] = counts
    return counts


def _pj_has_binary(record, field_name):
    """True if a Binary field has data — without loading the attachment payload.

    Truth-checking ``record.photo`` / ``.logo`` / snapshots pulls full bytes from
    ``ir.attachment`` and makes projector + post-action rebuilds feel stuck.
    ``bin_size`` returns a size placeholder (or False) instead.
    """
    if not record:
        return False
    try:
        return bool(record.with_context(bin_size=True)[field_name])
    except Exception:
        return False


def _pj_player_photo_url(db_name, player, projector_size=False, env=None):
    """Public photo URL. Version is the file checksum, not ``write_date``.

    Putting a player on stage rewrites the row and used to change ``v=``, so
    the overlay threw away the photo it had already prefetched and encoded a
    new hero JPEG while the card showed the name initial.

    Stage photos use ``sz=hero``: a cached JPEG capped at 1200×1650 (same as
    the stored player photo cap). ``sz=pj`` is the small print card, which
    looks soft on a projector.

    ``projector_size=True`` is only for remaining-player thumbs (``sz=pj``).
    """
    if not player or not _pj_has_binary(player, 'photo'):
        return ''
    env = env or getattr(request, 'env', None)
    ver = _attachment_checksum(env, 'auction.team.player', player.id, 'photo') if env else ''
    if not ver:
        if player.write_date:
            try:
                ver = str(int(fields.Datetime.from_string(player.write_date).timestamp()))
            except Exception:
                ver = str(player.write_date).replace(' ', 'T')
        else:
            ver = str(player.id)
    url = '/%s/auction/public/image/auction.team.player/%d/photo?v=%s' % (
        db_name, player.id, ver,
    )
    url += '&sz=pj' if projector_size else '&sz=hero'
    return url


def _pj_next_photo_urls(tournament, db_name, current_player=None, env=None):
    """Next 1–2 In-Auction stage photo URLs for a quiet browser prefetch."""
    env = env or request.env
    if not tournament:
        return []
    Player = env['auction.team.player'].sudo()
    domain = [
        ('tournament_id', '=', tournament.id),
        ('state', '=', 'auction'),
    ] + Player._auction_candidate_domain()
    if current_player:
        domain.append(('id', '!=', current_player.id))
    limit = 4 if getattr(tournament, 'player_appearance_algorithm', '') == 'random' else 2
    nxt = Player.search(
        domain, order='sl_no asc, name asc', limit=limit,
    )
    urls = []
    for player in nxt:
        url = _pj_player_photo_url(db_name, player, projector_size=False, env=env)
        if url:
            urls.append(url)
    return urls


def _pj_progress(tournament, current_player=None, env=None):
    """Audience progress strip: Player X of Y (read-only, no state changes)."""
    if not tournament:
        return {'current': 0, 'total': 0, 'label': ''}
    counts = _pj_player_state_counts(tournament, env=env)
    total = sum(counts.values())
    done = counts['sold'] + counts['unsold']
    current = done
    if current_player:
        if current_player.state in ('sold', 'unsold'):
            current = max(done, 1)
        else:
            current = min(done + 1, total) if total else 0
    label = ('%s of %s' % (current, total)) if total else ''
    sold = counts['sold']
    return {
        'current': current,
        'total': total,
        'label': label,
        'sold': sold,
        'unsold': counts['unsold'],
        'in_auction': counts['auction'],
        'remaining': max(total - sold, 0),
    }


def _pj_wait_phase(tournament, audience='projector', env=None):
    """Idle projector / live-board screen phase when no player is on stage.

    Matches projector queue-empty routing:
    - completed: operator clicked Declare Auction Complete, **or**
      In-Auction / Draft / Unsold are all empty and at least one player is Sold
    - loading_unsold: In Auction empty, Unsold remaining (Draft may exist)
    - draft_soon: In Auction and Unsold empty, Draft remaining
    - waiting: at least one player still In Auction, none on stage
    - about_to_begin: no sold/unsold/auction/draft yet

    ``audience``:
    - projector → owners / floor ceremony copy
    - viewers   → public live-board copy
    """
    name = (tournament.name or 'the tournament') if tournament else 'the tournament'

    def _idle_payload(phase, viewer_headline, projector_message):
        if audience == 'viewers':
            return {
                'phase': phase,
                'tournament_name': name,
                'thanks_title': 'Thank You Viewers',
                'message': viewer_headline,
                'idle_headline': viewer_headline,
            }
        return {
            'phase': phase,
            'tournament_name': name,
            'thanks_title': 'Thank You',
            'message': projector_message,
            'idle_headline': viewer_headline,
        }

    if not tournament:
        return _idle_payload(
            'about_to_begin',
            'The battle for talent begins soon',
            'THE BATTLE FOR TALENT BEGINS SOON',
        )

    def _completed_payload():
        if audience == 'viewers':
            return {
                'phase': 'completed',
                'tournament_name': name,
                'thanks_title': 'Thank You Viewers',
                'message': (
                    'THANKS FOR STAYING TUNED TO THE AUCTION. '
                    'THE ROAD TO GLORY BEGINS.'
                ),
            }
        return {
            'phase': 'completed',
            'tournament_name': name,
            'thanks_title': 'Thank You',
            'message': 'THE AUCTION FLOOR CLOSES, AND THE ROAD TO GLORY BEGINS.',
        }

    counts = _pj_player_state_counts(tournament, env=env)
    # Declare Complete is explicit. Open / reopen clears the flag before
    # players go back In Auction, so leftover queue must not hide Thank You.
    if tournament.auction_declared_complete:
        return _completed_payload()
    draft = counts['draft']
    auction = counts['auction']
    sold = counts['sold']
    unsold = counts['unsold']

    # Auto Thank You only when nothing is left to call (same as projector).
    if draft == 0 and auction == 0 and unsold == 0:
        if sold > 0:
            return _completed_payload()
        return _idle_payload(
            'about_to_begin',
            'The battle for talent begins soon',
            'THE BATTLE FOR TALENT BEGINS SOON',
        )
    if auction == 0 and unsold > 0:
        return _idle_payload(
            'loading_unsold',
            'Loading from Unsold',
            'LOADING FROM UNSOLD',
        )
    if auction == 0 and unsold == 0 and draft > 0:
        return _idle_payload(
            'draft_soon',
            'Players will enter the auction soon',
            'PLAYERS WILL ENTER THE AUCTION SOON',
        )
    return _idle_payload(
        'waiting',
        'Waiting for next player',
        'THE SPOTLIGHT MOVES TO THE NEXT PLAYER',
    )


def _pj_boards(tournament, db_name, env=None):
    """Live pool/fixture board payload for the projector (+ snapshot URLs)."""
    empty = {
        'mode': 'idle',
        'revealing': False,
        'reveal_kind': '',
        'tournament_name': '',
        'pools': [],
        'row_count': 1,
        'fixture': False,
        'sig': '',
        'pool_draw_url': '',
        'fixture_url': '',
        'has_pools': False,
        'has_fixture': False,
    }
    if not tournament:
        return empty

    try:
        from datetime import datetime
        import pytz
        env = env or request.env
        now_dt = datetime.now(pytz.utc).replace(tzinfo=None)

        # Defensive: module may not be upgraded yet
        mode = getattr(tournament, 'projector_board_mode', None) or 'idle'
        reveal_until = getattr(tournament, 'projector_board_reveal_until', None)
        # Thank You / auction-complete always overrides live pool & fixture boards
        try:
            if getattr(tournament, 'auction_declared_complete', False):
                mode = 'idle'
                reveal_until = None
            elif _pj_wait_phase(tournament, env=env).get('phase') == 'completed':
                mode = 'idle'
                reveal_until = None
        except Exception:
            pass
        pool_draw_json = getattr(tournament, 'pool_draw_json', None)
        fixture_schedule_json = getattr(tournament, 'fixture_schedule_json', None)
        # Snapshots are multi-MB PNGs — never truth-check without bin_size.
        pool_snap = _pj_has_binary(tournament, 'pool_draw_snapshot')
        fix_snap = _pj_has_binary(tournament, 'fixture_schedule_snapshot')

        ver = ''
        if tournament.write_date:
            try:
                from odoo import fields as odoo_fields
                ver = str(int(odoo_fields.Datetime.from_string(tournament.write_date).timestamp()))
            except Exception:
                ver = str(tournament.write_date).replace(' ', 'T')
        base = '/%s/auction/public/image/auction.tournament/%d' % (db_name, tournament.id)
        qs = ('?v=' + ver) if ver else ''
        pool_url = ('%s/pool_draw_snapshot%s' % (base, qs)) if pool_snap else ''
        fix_url = ('%s/fixture_schedule_snapshot%s' % (base, qs)) if fix_snap else ''

        revealing = bool(
            reveal_until and reveal_until > now_dt and mode in ('pools', 'fixtures')
        )

        pools = []
        tournament_name = tournament.name or ''
        fixture = False
        Wizard = env['auction.team.pool.wizard'].sudo()

        if pool_draw_json:
            try:
                raw = json.loads(pool_draw_json)
                structure = raw.get('structure') or []
                pool_names = raw.get('pool_names') or []
                pools, tname = Wizard._client_build_pools(structure, pool_names)
                if tname:
                    tournament_name = tname
            except Exception:
                pools = []

        if fixture_schedule_json:
            try:
                fixture = Wizard._client_refresh_fixture(json.loads(fixture_schedule_json))
                if fixture and not fixture.get('matches'):
                    fixture = False
            except Exception:
                fixture = False

        def _public_team(team_payload):
            """Rewrite auth-only /web/image logos to public projector URLs."""
            if not team_payload:
                return team_payload
            tid = team_payload.get('id')
            if tid and team_payload.get('logo_url'):
                team_payload = dict(team_payload)
                team_payload['logo_url'] = (
                    '/%s/auction/public/image/auction.team/%d/logo' % (db_name, int(tid))
                )
            return team_payload

        def _public_pools(pool_list):
            out = []
            for pool in pool_list or []:
                out.append({
                    'index': pool.get('index'),
                    'name': pool.get('name'),
                    'teams': [_public_team(dict(t)) for t in (pool.get('teams') or [])],
                })
            return out

        def _public_fixture(fx):
            if not fx:
                return False
            matches = []
            for m in fx.get('matches') or []:
                matches.append({
                    'group': m.get('group') or '',
                    'section': m.get('section') or '',
                    'team_a': _public_team(dict(m.get('team_a') or {})),
                    'team_b': _public_team(dict(m.get('team_b') or {})),
                })
            return {
                'tournament': fx.get('tournament') or '',
                'subtitle': fx.get('subtitle') or '',
                'fixture_type': fx.get('fixture_type') or '',
                'outside_n': fx.get('outside_n') or 1,
                'matches': matches,
            }

        live_pools = _public_pools(pools) if mode == 'pools' else []
        live_fixture = _public_fixture(fixture) if mode == 'fixtures' else False
        row_count = max(1, (len(live_pools) + 1) // 2) if live_pools else 1

        sig_parts = [
            mode,
            '1' if revealing else '0',
            str(reveal_until or ''),
            str(len(live_pools)),
            str(len((live_fixture or {}).get('matches') or []) if live_fixture else 0),
            ver,
            str(len(pools)),
            str(len((fixture or {}).get('matches') or []) if fixture else 0),
        ]
        return {
            'mode': mode if mode in ('pools', 'fixtures') else 'idle',
            'revealing': revealing,
            'reveal_kind': mode if revealing else '',
            'tournament_name': tournament_name,
            'pools': live_pools,
            'row_count': row_count,
            'fixture': live_fixture,
            'sig': '|'.join(sig_parts),
            'pool_draw_url': pool_url,
            'fixture_url': fix_url,
            'has_pools': bool(pools),
            'has_fixture': bool(fixture),
        }
    except Exception:
        # Never break the main projector poll
        return empty


def _pj_auction_meta(tournament):
    """Auction date/venue for the projector header (live-polled)."""
    if not tournament:
        return {'auction_date': '', 'auction_venue': ''}
    date_label = ''
    if tournament.auction_date:
        try:
            date_label = tournament.auction_date.strftime('%d %b %Y')
        except Exception:
            date_label = str(tournament.auction_date)
    return {
        'auction_date': date_label,
        'auction_venue': (tournament.auction_venue or '').strip(),
        'sold_display_seconds': int(tournament.sold_display_seconds or 5),
    }


def _pj_tournament_auctions(tournament, env=None):
    env = env or request.env
    memo = getattr(env.cr, '_ac_live_memo', None)
    if memo is None:
        env.cr._ac_live_memo = memo = {}
    key = 'auctions_%s' % (tournament.id if tournament else 0)
    if key not in memo:
        memo[key] = env['auction.auction'].sudo().search(
            [('tournament_id', '=', tournament.id)] if tournament else [('id', '=', False)]
        )
    return memo[key]


def _pj_teams(tournament, db_name, leading_team_id=None, env=None, player_on_stage=None):
    """Team strip + purse / max bid / slots for projector and broadcast overlay."""
    if not tournament:
        return []
    auc_by_team = {}
    for auc in _pj_tournament_auctions(tournament, env=env):
        if auc.team_id:
            auc_by_team[auc.team_id.id] = auc
    out = []
    for team in tournament.team_ids:
        auc = auc_by_team.get(team.id)
        remaining = int(auc.remaining_points or 0) if auc else 0
        total = int(auc.total_point or 0) if auc else 0
        max_players = int(auc.max_players or 0) if auc else 0
        slots = int(auc.remaining_players_count or 0) if auc else 0
        max_call = 0
        if auc:
            try:
                max_call = int(auc.get_max_bid_for_team(auc, player_on_stage) or 0)
            except Exception:
                max_call = 0
        logo_url = ''
        if _pj_has_binary(team, 'logo'):
            logo_url = '/%s/auction/public/image/auction.team/%d/logo' % (db_name, team.id)
        out.append({
            'id': team.id,
            'name': team.name or '',
            'logo_url': logo_url,
            'leading': bool(leading_team_id and team.id == leading_team_id),
            'remaining_points': remaining,
            'total_point': total,
            'max_players': max_players,
            'remaining_players_count': slots,
            'max_call': max_call,
        })
    return out


def _pj_squad(tournament, db_name, env=None):
    """Full squad board: every team + sold/icon players (projector overlay)."""
    env = env or request.env
    sport = (tournament.tournament_type or 'cricket') if tournament else 'cricket'
    if not tournament:
        return {'sport': sport, 'teams': []}

    Player = env['auction.team.player'].sudo()
    Auction = env['auction.auction'].sudo()
    AuctionPlayer = env['auction.auction.player'].sudo()
    sold_lines = AuctionPlayer.search(
        [('auction_id.tournament_id', '=', tournament.id)],
        order='create_date desc, id desc',
    )
    sold_rank = {}
    points_by_player = {}
    for idx, line in enumerate(sold_lines):
        if not line.player_id:
            continue
        pid = line.player_id.id
        if pid not in sold_rank:
            sold_rank[pid] = idx
        if pid not in points_by_player:
            points_by_player[pid] = int(line.points or 0)

    auctions_by_team = {}
    for auc in Auction.search([('tournament_id', '=', tournament.id)]):
        if auc.team_id:
            auctions_by_team[auc.team_id.id] = auc

    # Same as Bid Summary: max bid honours tier caps for the player currently on stage.
    on_stage_player = Player.search(
        [('is_on_stage', '=', True), ('tournament_id', '=', tournament.id)], limit=1) or None

    teams_out = []
    for team in tournament.team_ids.sorted('name'):
        logo_url = ''
        if _pj_has_binary(team, 'logo'):
            logo_url = '/%s/auction/public/image/auction.team/%d/logo' % (db_name, team.id)

        auction = auctions_by_team.get(team.id)
        max_players = int(auction.max_players or 0) if auction else 0
        total_purse = int(auction.total_point or 0) if auction else 0
        remaining_purse = int(auction.remaining_points or 0) if auction else 0
        # Recruited slots = auction squad lines (what max_players caps)
        recruited = len(auction.player_ids) if auction else 0
        spent_purse = max(total_purse - remaining_purse, 0)
        max_call = 0
        if auction:
            try:
                max_call = int(auction.get_max_bid_for_team(auction, on_stage_player) or 0)
            except Exception:
                max_call = 0

        icon_ids = set(team.key_player_ids.ids) if team.key_player_ids else set()

        players = Player.search([
            ('tournament_id', '=', tournament.id),
            ('assigned_team_id', '=', team.id),
            '|', ('state', '=', 'sold'), ('icon_player', '=', True),
        ], order='sl_no asc, name asc')
        players = players.sorted(
            key=lambda p: (
                0 if p.state == 'sold' else 1,
                sold_rank.get(p.id, 10 ** 9) if p.state == 'sold' else int(p.sl_no or 10 ** 9),
                (p.name or '').lower(),
            )
        )

        players_out = []
        seen = set()
        for p in players:
            if p.id in seen:
                continue
            seen.add(p.id)
            mystery_hidden = bool(
                p.tier_id and p.tier_id.mystery and not p.mystery_revealed)
            if mystery_hidden:
                name = '???'
                photo_url = ''
            else:
                name = p.name or ''
                # Full-resolution photos for Team Showcase / squad overlays
                photo_url = _pj_player_photo_url(db_name, p, projector_size=False)
            if sport == 'football':
                role = (p.dominant_position_id.name if p.dominant_position_id else '') or ''
            else:
                role = p.role or ''
            jersey = ''
            if not mystery_hidden:
                jersey_raw = (getattr(p, 'jersy_number', None) or '').strip()
                if jersey_raw:
                    try:
                        jersey = '%02d' % int(jersey_raw)
                    except (TypeError, ValueError):
                        jersey = jersey_raw[:4]
            is_icon = bool(p.icon_player) or (p.id in icon_ids)
            players_out.append({
                'id': p.id,
                'name': name,
                'photo_url': photo_url,
                'role': role,
                'jersey': jersey,
                'sl_no': 0 if mystery_hidden else int(p.sl_no or 0),
                'tier_name': (p.tier_id.name if p.tier_id and not mystery_hidden else '') or '',
                'tier_color': (p.tier_id.color if p.tier_id else '') or '#888',
                'is_icon': is_icon,
                'points': 0 if is_icon else int(points_by_player.get(p.id, 0) or 0),
            })

        # Icons first for stable showcase ordering
        players_out.sort(key=lambda pl: (0 if pl.get('is_icon') else 1, (pl.get('name') or '').lower()))

        teams_out.append({
            'id': team.id,
            'auction_id': auction.id if auction else False,
            'name': team.name or '',
            'logo_url': logo_url,
            'count': recruited,
            'max_players': max_players,
            'total_purse': total_purse,
            'remaining_purse': remaining_purse,
            'spent_purse': spent_purse,
            'max_call': max_call,
            'players': players_out,
        })
    return {'sport': sport, 'tournament_name': tournament.name or '', 'teams': teams_out}


def _pj_remaining_players(tournament, db_name, env=None):
    """Remaining ``auction``-state players for the projector (kanban-style cards).

    Mirrors ``auction.team.player`` kanban fields/logic:
    photo, name, #, tier, role/position, category, and sport-specific stats.
    """
    env = env or request.env
    sport = (tournament.tournament_type or 'cricket') if tournament else 'cricket'
    if not tournament:
        return {'sport': sport, 'count': 0, 'players': []}

    Player = env['auction.team.player'].sudo()
    players = Player.search(
        [
            ('tournament_id', '=', tournament.id),
            ('state', '=', 'auction'),
        ] + Player._auction_candidate_domain(),
        order='sl_no asc, name asc',
    )

    out = []
    for p in players:
        mystery_hidden = bool(
            (getattr(p, 'is_mystery', False) or (p.tier_id and p.tier_id.mystery))
            and not p.mystery_revealed
        )
        fb = _football_display_payload(p)
        if mystery_hidden:
            photo_url = ''
            name = 'Mystery Player'
            sl_no = 0
            tier_name = 'Mystery'
            role = '???'
            batting = ''
            bowling = ''
            dominant_position = '???'
            preferred_foot = ''
            age = ''
            blood_group = ''
            location = ''
            other_attributes = []
            use_other_attributes = False
        else:
            # sz=pj thumbs — remaining cards are small; full originals stall the worker
            photo_url = _pj_player_photo_url(db_name, p, projector_size=True)
            name = p.name or ''
            sl_no = int(p.sl_no or 0)
            tier_name = (p.tier_id.name if p.tier_id else '') or ''
            role = p.role or ''
            batting = p.batting_style or ''
            bowling = p.bowling_style or ''
            dominant_position = fb.get('dominant_position') or ''
            preferred_foot = fb.get('preferred_foot') or ''
            age = fb.get('age') or ''
            blood_group = p.blood_group or fb.get('blood_group') or ''
            location = fb.get('location') or p.address or ''
            other_attributes = fb.get('other_attributes') or []
            use_other_attributes = bool(fb.get('use_other_attributes'))

        out.append({
            'id': p.id,
            'name': name,
            'sl_no': sl_no,
            'photo_url': photo_url,
            'tier_name': tier_name,
            'tier_color': (p.tier_id.color if p.tier_id else '') or '#888',
            'role': role,
            'batting_style': '' if sport == 'kabaddi' else batting,
            'bowling_style': '' if sport == 'kabaddi' else bowling,
            'kabaddi_role': '' if mystery_hidden else (fb.get('kabaddi_role') or ''),
            'previous_club': '' if mystery_hidden else (fb.get('previous_club') or ''),
            'dominant_position': dominant_position,
            'preferred_foot': preferred_foot,
            'age': age,
            'blood_group': blood_group,
            'location': location,
            'other_attributes': other_attributes,
            'use_other_attributes': use_other_attributes,
            'is_mystery': mystery_hidden,
        })

    return {'sport': sport, 'count': len(out), 'players': out}


def _pj_advertisers(tournament, db_name):
    """Sponsor logos for projector break-time slider."""
    if not tournament:
        return []
    out = []
    for ad in tournament.advertiser_ids:
        if not _pj_has_binary(ad, 'image'):
            continue
        out.append({
            'id': ad.id,
            'name': ad.name or '',
            'image_url': '/%s/auction/public/image/auction.advertiser/%d/image' % (db_name, ad.id),
        })
    return out


def _pj_top_purse(tournament, env=None):
    """Highest remaining purse among teams (audience 'balance' readout)."""
    env = env or request.env
    if not tournament:
        return {'amount': 0, 'team_name': '', 'team_logo_url': ''}
    best = None
    for auc in _pj_tournament_auctions(tournament, env=env):
        if not auc.team_id:
            continue
        pts = int(auc.remaining_points or 0)
        if best is None or pts > best[0]:
            best = (pts, auc.team_id)
    if not best:
        return {'amount': 0, 'team_name': '', 'team_logo_url': ''}
    team = best[1]
    db_name = env.cr.dbname
    logo_url = ''
    if _pj_has_binary(team, 'logo'):
        logo_url = '/%s/auction/public/image/auction.team/%d/logo' % (db_name, team.id)
    return {
        'amount': best[0],
        'team_name': team.name or '',
        'team_logo_url': logo_url,
    }


def _pj_recent_bids(tournament, db_name, player=None, env=None):
    """Last 5 completed sales for the projector Recent Bidding rail.

    Each row: player photo + name, sold-to team logo + name, points.
    Mystery players stay masked until revealed.
    """
    env = env or request.env
    out = []
    if not tournament:
        return out

    def _team_logo(team):
        if team and _pj_has_binary(team, 'logo'):
            return '/%s/auction/public/image/auction.team/%d/logo' % (db_name, team.id)
        return ''

    def _player_photo(p):
        # The rail is a small circle. sz=pj keeps this off the original file,
        # which used to download beside the sold stamp.
        if not p:
            return ''
        return _pj_player_photo_url(db_name, p, projector_size=True, env=env)

    # Prefer structured sale lines (player + team + points)
    sales = env['auction.auction.player'].sudo().search(
        [('auction_id.tournament_id', '=', tournament.id)],
        order='id desc',
        limit=5,
    )
    for line in sales:
        p = line.player_id
        team = line.auction_id.team_id if line.auction_id else False
        name = (p.name or '') if p else ''
        photo = _player_photo(p)
        if p and p.tier_id and p.tier_id.mystery and not p.mystery_revealed:
            name = '???'
            photo = '/auction_module/static/img/default_icon.png'
        out.append({
            'player_name': name or '—',
            'player_photo_url': photo,
            'team_name': (team.name if team else '') or '—',
            'team_logo_url': _team_logo(team),
            'points': int(line.points or 0),
            'kind': 'sold',
        })
    if out:
        return out

    # Fallback: parse recent history rows that look like sales
    import re
    history = env['auction.history'].sudo().search(
        [('tournament_id', '=', tournament.id)], order='id desc', limit=12
    )
    for rec in history:
        if len(out) >= 5:
            break
        msg = (rec.message or '').lower()
        if 'sold' not in msg and 'unsold' not in msg:
            continue
        pts = 0
        m = re.search(r'for\s+(\d+)\s+points?', rec.message or '', re.I)
        if m:
            pts = int(m.group(1))
        p = rec.player_id
        team = rec.team_id
        name = (p.name or '') if p else ''
        photo = _player_photo(p)
        if not photo and _pj_has_binary(rec, 'player_photo'):
            photo = '/%s/auction/public/image/auction.history/%d/player_photo' % (db_name, rec.id)
        if p and p.tier_id and p.tier_id.mystery and not p.mystery_revealed:
            name = '???'
            photo = '/auction_module/static/img/default_icon.png'
        team_name = team.name if team else ''
        if not team_name and 'unsold' in msg:
            team_name = 'Unsold'
        out.append({
            'player_name': name or '—',
            'player_photo_url': photo,
            'team_name': team_name or '—',
            'team_logo_url': _team_logo(team),
            'points': pts,
            'kind': 'unsold' if 'unsold' in msg else 'sold',
        })
    return out


def _pj_recent_results(tournament, db_name, env=None, limit=10):
    """Last sold and unsold results for the overlay footer scroller.

    History order, so an unsold call sits between sales. Squad edits and
    point corrections are left out. The projector rail still uses
    ``_pj_recent_bids``.
    """
    env = env or request.env
    limit = max(1, int(limit or 10))
    if not tournament:
        return []
    History = env['auction.history'].sudo()
    rows = History.search(
        [('tournament_id', '=', tournament.id)],
        order='create_date desc, id desc',
        limit=max(limit * 4, 40),
    )
    picked = []
    for rec in rows:
        kind = History._classify_history_event(rec.team_id, rec.message or '')
        if kind not in ('sold', 'unsold'):
            continue
        picked.append((rec, kind))
        if len(picked) >= limit:
            break
    points_map = {}
    player_ids = [
        rec.player_id.id for rec, kind in picked
        if kind == 'sold' and rec.player_id
    ]
    if player_ids:
        for line in env['auction.auction.player'].sudo().search(
            [('player_id', 'in', player_ids)], order='id desc',
        ):
            pid = line.player_id.id
            if pid not in points_map:
                points_map[pid] = int(line.points or 0)

    def _photo(record, player, masked):
        if masked:
            return '/auction_module/static/img/default_icon.png'
        if player and _pj_has_binary(player, 'photo'):
            return '/%s/auction/public/image/auction.team.player/%d/photo?sz=bs' % (
                db_name, player.id,
            )
        if _pj_has_binary(record, 'player_photo'):
            return '/%s/auction/public/image/auction.history/%d/player_photo?sz=bs' % (
                db_name, record.id,
            )
        return ''

    out = []
    for rec, kind in picked:
        player = rec.player_id
        team = rec.team_id if kind == 'sold' else False
        masked = bool(
            player and player.tier_id and player.tier_id.mystery
            and not player.mystery_revealed
        )
        name = (player.name or '') if player else History._name_from_message(rec.message)
        if masked:
            name = '???'
        logo = ''
        if team and _pj_has_binary(team, 'logo'):
            logo = '/%s/auction/public/image/auction.team/%d/logo' % (db_name, team.id)
        out.append({
            'id': rec.id,
            'player_name': name or '—',
            'player_photo_url': _photo(rec, player, masked),
            'team_name': (team.name if team else '') or '',
            'team_logo_url': logo,
            'points': points_map.get(player.id, 0) if player and kind == 'sold' else 0,
            'kind': kind,
        })
    return out


def _pj_highest_sale(tournament, db_name, env=None):
    """Overlay card for the top sale on the existing top-bid sheet.

    Ranking comes from ``auction.tournament._top_bid_lines``: sold players,
    highest points first, icon tier left out. This only turns that first
    row into photo, points, and sold-to team for the footer.
    """
    empty = {
        'player_name': '',
        'player_photo_url': '',
        'team_name': '',
        'team_logo_url': '',
        'points': 0,
    }
    if not tournament:
        return empty
    env = env or request.env
    line = tournament.with_env(env).sudo()._top_bid_lines()[:1]
    if not line:
        return empty
    player = line.player_id
    if not player:
        return empty
    team = line.auction_id.team_id or player.assigned_team_id
    masked = bool(
        player.tier_id and player.tier_id.mystery and not player.mystery_revealed
    )
    if masked:
        name = '???'
        photo = '/auction_module/static/img/default_icon.png'
    else:
        name = player.name or ''
        photo = ''
        if _pj_has_binary(player, 'photo'):
            photo = '/%s/auction/public/image/auction.team.player/%d/photo?sz=bs' % (
                db_name, player.id,
            )
    logo = ''
    if team and _pj_has_binary(team, 'logo'):
        logo = '/%s/auction/public/image/auction.team/%d/logo' % (db_name, team.id)
    return {
        'player_name': name or '—',
        'player_photo_url': photo,
        'team_name': (team.name if team else '') or '',
        'team_logo_url': logo,
        'points': int(line.points or 0),
    }


def _football_display_payload(player):
    """Return JSON-serializable sport attributes for projector / selector JS.

    Always returns a stable key set so clients can branch on ``tournament_type``
    without KeyErrors. Football-only / badminton-only fields are empty for cricket.
    Cricket and football return shapes are unchanged; badminton and kabaddi add keys.
    """
    sport = (
        player.tournament_id.tournament_type if player.tournament_id else 'cricket'
    ) or 'cricket'
    is_football = sport == 'football'
    is_badminton = sport == 'badminton'
    is_kabaddi = sport == 'kabaddi'
    foot_map = {'left': 'Left', 'right': 'Right', 'both': 'Both'}
    rate_map = {'low': 'Low', 'medium': 'Medium', 'high': 'High'}
    cat_map = dict(player._fields['badminton_category'].selection or [])
    style_map = dict(player._fields['badminton_style'].selection or [])
    level_map = dict(player._fields['skill_level'].selection or [])
    shared = {
        'tournament_type': sport,
        'blood_group': player.blood_group or '',
        'mobile': player.masked_contact or '',
        'location': player.address or '',
        'age': player.age or '',
        'height': player.height or '',
        'weight': player.weight or '',
        # Badminton keys always present (empty for other sports)
        'badminton_category': '',
        'badminton_style': '',
        'skill_level': '',
        'preferred_hand': '',
        # Kabaddi keys always present (empty for other sports)
        'kabaddi_role': '',
        'previous_club': '',
    }
    if is_kabaddi:
        return {
            **shared,
            'tournament_type': 'kabaddi',
            'dominant_position': '',
            'dominant_position_code': '',
            'secondary_positions': [],
            'preferred_foot': '',
            'work_rate': '',
            'playing_styles': [],
            'strengths': [],
            'other_attributes': player.extra_attributes_payload(),
            'extra_attributes': player.extra_attributes_payload(),
            'use_other_attributes': False,
            'age': '',
            'height': '',
            'weight': '',
            'kabaddi_role': player.kabaddi_role_label(),
            'previous_club': player.current_team or '',
        }
    if is_badminton:
        hand = foot_map.get(player.preferred_foot, '') if player.preferred_foot in ('left', 'right') else foot_map.get(player.preferred_foot, '')
        return {
            **shared,
            'tournament_type': 'badminton',
            'dominant_position': '',
            'dominant_position_code': '',
            'secondary_positions': [],
            'preferred_foot': hand,  # reused field; UIs label as Hand for badminton
            'preferred_hand': hand,
            'work_rate': '',
            'playing_styles': [],
            'strengths': [{'name': s.name, 'icon': s.icon or ''} for s in player.strength_ids],
            'other_attributes': player.extra_attributes_payload(),
            'extra_attributes': player.extra_attributes_payload(),
            'use_other_attributes': False,
            'badminton_category': cat_map.get(player.badminton_category, ''),
            'badminton_style': style_map.get(player.badminton_style, ''),
            'skill_level': level_map.get(player.skill_level, ''),
            'age': player.age or '',
        }
    if not is_football:
        return {
            **shared,
            'dominant_position': '',
            'dominant_position_code': '',
            'secondary_positions': [],
            'preferred_foot': '',
            'work_rate': '',
            'playing_styles': [],
            'strengths': [],
            'other_attributes': player.extra_attributes_payload(),
            'extra_attributes': player.extra_attributes_payload(),
            'use_other_attributes': False,
        }
    extras = player.extra_attributes_payload()
    tour = player.tournament_id

    def _shown(flag):
        return getattr(tour, flag, False) is True

    return {
        **shared,
        'tournament_type': 'football',
        'dominant_position': player.dominant_position_id.name if player.dominant_position_id else '',
        'dominant_position_code': player.dominant_position_id.code if player.dominant_position_id else '',
        'secondary_positions': [p.code or p.name for p in player.secondary_position_ids],
        'preferred_foot': foot_map.get(player.preferred_foot, ''),
        'age': (player.age or '') if _shown('show_football_age') else '',
        'height': (player.height or '') if _shown('show_football_height') else '',
        'weight': (player.weight or '') if _shown('show_football_weight') else '',
        'work_rate': rate_map.get(player.work_rate, '') if _shown('show_football_work_rate') else '',
        'playing_styles': (
            [{'name': s.name, 'icon': s.icon or ''} for s in player.playing_style_ids]
            if _shown('show_football_playing_style') else []
        ),
        'strengths': (
            [{'name': s.name, 'icon': s.icon or ''} for s in player.strength_ids]
            if _shown('show_football_strength') else []
        ),
        'other_attributes': extras,
        'extra_attributes': extras,
        'use_other_attributes': False,
    }


def _normalize_registration_contact(mobile):
    """Normalize submitted mobile to a compact E.164-ish string."""
    raw = (mobile or '').strip().replace(' ', '').replace('-', '').replace('(', '').replace(')', '')
    if not raw:
        return ''
    if raw.startswith('00'):
        raw = '+' + raw[2:]
    if not raw.startswith('+') and raw.isdigit():
        raw = '+' + raw
    return raw


def _registration_contact_variants(mobile):
    """Return plausible stored contact variants for lookup."""
    mobile = _normalize_registration_contact(mobile)
    variants = set()
    if not mobile:
        return []
    variants.add(mobile)
    digits = ''.join(c for c in mobile if c.isdigit())
    if digits:
        variants.add('+' + digits)
        variants.add(digits)
    return list(variants)


def _find_tournament_contact_player(env, tournament, mobile):
    """Return the first player in this tournament matching the mobile number."""
    variants = _registration_contact_variants(mobile)
    if not tournament or not variants:
        return env['auction.team.player'].browse()
    return env['auction.team.player'].sudo().search([
        ('tournament_id', '=', tournament.id),
        ('contact', 'in', variants),
    ], order='id asc', limit=1)


def _duplicate_contact_message(player):
    name = (player.name or '').strip() or 'another player'
    return (
        'This phone number has been registered already in the name of "%s". '
        'Please contact the tournament organizer for more details.'
    ) % name


def _split_registration_contact(contact):
    """Split stored contact into (country_code, national_number)."""
    contact = _normalize_registration_contact(contact)
    codes = (
        '+880', '+971', '+966', '+974', '+968', '+965', '+973',
        '+91', '+92', '+94', '+61', '+44', '+1',
    )
    for code in codes:
        if contact.startswith(code):
            return code, contact[len(code):]
    if contact.startswith('+') and len(contact) > 3:
        return contact[:3], contact[3:]
    return '+91', ''.join(c for c in contact if c.isdigit())


def _registration_profile_payload(player, tournament, db_name):
    """Safe public profile for registration prefill (no payment fields)."""
    contact = player.contact or ''
    country_code, national = _split_registration_contact(contact)
    photo_url = ''
    if player.photo and db_name:
        photo_url = '/%s/auction/public/image/auction.team.player/%d/photo?sz=reg&v=%s' % (
            db_name, player.id, int(player.write_date.timestamp()) if player.write_date else player.id,
        )

    tier_id = False
    tier_name = player.tier_id.name if player.tier_id else ''
    if tier_name and tournament:
        match = tournament.tier_ids.filtered(
            lambda t: (t.name or '').strip().lower() == tier_name.strip().lower()
        )[:1]
        if match:
            tier_id = match.id

    profile = {
        'source_player_id': player.id,
        'source_tournament': player.tournament_id.name or '',
        'has_photo': bool(player.photo),
        'photo_url': photo_url,
        'name': player.name or '',
        'contact': contact,
        'country_code': country_code,
        'national_number': national,
        'blood_group': player.blood_group or '',
        'org_id': player.org_id or '',
        'address': player.address or '',
        'current_team': player.current_team or '',
        'tier_id': tier_id or False,
        'tier_name': tier_name,
        'role': player.role or '',
        'kabaddi_role': player.kabaddi_role or '',
        'batting_style': player.batting_style or '',
        'bowling_style': player.bowling_style or '',
        'dominant_position_id': player.dominant_position_id.id if player.dominant_position_id else False,
        'preferred_foot': player.preferred_foot or '',
        'age': player.age or False,
        'height': player.height or '',
        'weight': player.weight or '',
        'work_rate': player.work_rate or '',
        'secondary_position_ids': player.secondary_position_ids.ids,
        'playing_style_ids': player.playing_style_ids.ids,
        'strength_ids': player.strength_ids.ids,
        'jersy_name': player.jersy_name or '',
        'jersy_number': player.jersy_number or '',
        'jersy_size': player.jersy_size or '',
        'jersy_sleeve': player.jersy_sleeve or '',
        'track_size': player.track_size or '',
        'extra_attributes': {
            str(attr.definition_id.id): attr.value or ''
            for attr in player.other_attribute_ids
            if attr.definition_id
        },
    }
    if 'email' in player._fields:
        profile['email'] = player.email or ''
    return profile


def _registration_submit_token(post):
    """Stable id for one browser form. Rejects anything that is not a short token."""
    raw = (post.get('reg_token') or '').strip()
    if raw and re.fullmatch(r'[A-Za-z0-9_-]{12,64}', raw):
        return raw
    return False


def _registration_advisory_lock(cr, tournament_id, token, name, contact):
    """Serialize identical submissions until the first one commits."""
    keys = []
    if token:
        keys.append('tok:%s:%s' % (tournament_id, token))
    norm_name = (name or '').strip().lower()
    norm_contact = contact or ''
    if norm_name and norm_contact:
        keys.append('who:%s:%s:%s' % (tournament_id, norm_name, norm_contact))
    for key in sorted(keys):
        digest = hashlib.sha256(key.encode('utf-8')).digest()
        k1 = int.from_bytes(digest[:4], 'big') & 0x7fffffff
        k2 = int.from_bytes(digest[4:8], 'big') & 0x7fffffff
        cr.execute('SELECT pg_advisory_xact_lock(%s, %s)', (k1, k2))


def _registration_same_person(player, name, contact):
    """True when this submit is the same player as an existing registration."""
    if not player or not player.exists():
        return False
    posted_name = (name or '').strip().lower()
    if not posted_name or posted_name != (player.name or '').strip().lower():
        return False
    posted_contact = _normalize_registration_contact(contact or '')
    if not posted_contact:
        return False
    return bool(
        set(_registration_contact_variants(player.contact or ''))
        & set(_registration_contact_variants(posted_contact))
    )


def _find_recent_registration(env, tournament, token, name, contact):
    """Player already stored for this same submit, or the same person moments ago.

    A token is only reused when the posted name and mobile match that player.
    Register Another Player used to keep the previous token, so a different
    person was redirected back to the first card and never created.
    """
    Player = env['auction.team.player'].sudo()
    if token and 'registration_token' in Player._fields:
        found = Player.search([
            ('tournament_id', '=', tournament.id),
            ('registration_token', '=', token),
        ], limit=1)
        if found and _registration_same_person(found, name, contact):
            return found
    norm_name = (name or '').strip()
    norm_contact = _normalize_registration_contact(contact or '')
    if not norm_name or not norm_contact:
        return Player.browse()
    cutoff = fields.Datetime.now() - timedelta(seconds=120)
    return Player.search([
        ('tournament_id', '=', tournament.id),
        ('contact', 'in', _registration_contact_variants(norm_contact)),
        ('name', '=ilike', norm_name),
        ('create_date', '>=', fields.Datetime.to_string(cutoff)),
    ], order='id desc', limit=1)


def _create_registration_player(env, tournament, vals):
    """Create the player once. A repeated submit returns the first record."""
    token = vals.get('registration_token') or False
    name = vals.get('name') or ''
    contact = vals.get('contact') or ''
    Player = env['auction.team.player'].sudo()
    if token and 'registration_token' in Player._fields:
        owner = Player.search([
            ('tournament_id', '=', tournament.id),
            ('registration_token', '=', token),
        ], limit=1)
        if owner and not _registration_same_person(owner, name, contact):
            vals = dict(vals)
            vals.pop('registration_token', None)
            token = False
    _registration_advisory_lock(env.cr, tournament.id, token, name, contact)
    existing = _find_recent_registration(env, tournament, token, name, contact)
    if existing:
        _logger.info(
            'player_register: duplicate submit reused player %s (tournament %s)',
            existing.id, tournament.id,
        )
        return existing, False
    try:
        with env.cr.savepoint():
            player = env['auction.team.player'].sudo().create(vals)
            return player, True
    except Exception:
        existing = _find_recent_registration(env, tournament, token, name, contact)
        if existing:
            _logger.info(
                'player_register: duplicate submit reused player %s after conflict (tournament %s)',
                existing.id, tournament.id,
            )
            return existing, False
        raise


def _build_player_vals_from_post(request, tournament, locked_tier=None):
    """Extract and validate POST form data into a dict for auction.team.player.create().

    When *locked_tier* is set (tier-specific registration URL), the player is
    always assigned to that tier regardless of any posted tier_id.
    """
    post = request.httprequest.form
    files = request.httprequest.files

    name = (post.get('name') or '').strip()
    if not name:
        raise ValueError("Player name is required.")

    # Determine next sl_no scoped to this tournament so numbering restarts per event
    last = request.env['auction.team.player'].sudo().search(
        [('tournament_id', '=', tournament.id)] if tournament else [],
        limit=1, order='sl_no desc'
    )
    sl_no = (last.sl_no + 1) if last else 1

    if locked_tier:
        tier_id = locked_tier.id
    else:
        tier_id = False
        raw_tier = post.get('tier_id')
        if raw_tier and raw_tier.isdigit():
            tier_id = int(raw_tier)

    contact = _normalize_registration_contact(post.get('contact') or '')
    if tournament and tournament.player_contact_unique and contact:
        existing = _find_tournament_contact_player(request.env, tournament, contact)
        if existing:
            raise ValueError(_duplicate_contact_message(existing))

    # Photo upload — mandatory unless reusing a verified prior registration photo
    photo_data = False
    photo_file = files.get('photo')
    if photo_file and photo_file.filename:
        photo_data = base64.b64encode(photo_file.read())

    source_player = False
    raw_source = (post.get('source_player_id') or '').strip()
    if raw_source.isdigit():
        source_player = request.env['auction.team.player'].sudo().browse(int(raw_source)).exists()
        if source_player:
            source_ok = (
                contact
                and _normalize_registration_contact(source_player.contact or '') in
                set(_registration_contact_variants(contact))
            )
            if not source_ok:
                source_player = False

    if not photo_data and source_player and source_player.photo:
        reuse = (post.get('reuse_source_photo') or '').strip() == '1'
        if reuse:
            photo_data = source_player.photo
    if not photo_data:
        raise ValueError("Player photo is required. Please upload a photo.")

    # Payment proof upload (never copied from a prior registration)
    payment_proof_data = False
    proof_file = files.get('payment_proof')
    if proof_file and proof_file.filename:
        payment_proof_data = base64.b64encode(proof_file.read())
    if tournament and tournament.payment_proof_required and not payment_proof_data:
        raise ValueError(
            "Payment proof is required. Please upload a receipt or payment screenshot."
        )

    def _id_card_upload(field_name):
        uploaded = files.get(field_name)
        if not uploaded or not uploaded.filename:
            return False
        content_type = (getattr(uploaded, 'content_type', '') or '').lower()
        if content_type and not content_type.startswith('image/'):
            raise ValueError("ID card must be an image (JPG, PNG, or WEBP).")
        raw = uploaded.read()
        if len(raw) > 5 * 1024 * 1024:
            raise ValueError("ID card image must be 5 MB or smaller.")
        return base64.b64encode(raw)

    id_card_front_data = False
    id_card_back_data = False
    if tournament and tournament.need_id_card:
        if tournament.id_card_front_required:
            id_card_front_data = _id_card_upload('id_card_front')
            if not id_card_front_data:
                raise ValueError("ID card front is required.")
        if tournament.id_card_back_required:
            id_card_back_data = _id_card_upload('id_card_back')
            if not id_card_back_data:
                raise ValueError("ID card back is required.")

    address = (post.get('address') or '').strip()
    if tournament and tournament.player_address_required and not address:
        raise ValueError("Location / Address is required.")

    sport = (tournament.tournament_type if tournament else 'cricket') or 'cricket'
    is_football = sport == 'football'
    is_badminton = sport == 'badminton'
    is_kabaddi = sport == 'kabaddi'

    vals = {
        'sl_no':         sl_no,
        'name':          name,
        'contact':       contact,
        'org_id':        (
            (post.get('org_id') or '').strip()
            if tournament and tournament.enable_org_id_registration
            else False
        ),
        'address':       address,
        'blood_group':   (post.get('blood_group') or '').strip(),
        'current_team':  (post.get('current_team') or '').strip(),
        'state':         'draft',
        'photo':         photo_data,
        'payment_proof': payment_proof_data,
        'id_card_front': id_card_front_data,
        'id_card_back':  id_card_back_data,
        'amount_paid':   bool(payment_proof_data),
    }

    # Optional email (added by overlay modules such as ac_whatsapp)
    email = (post.get('email') or '').strip()
    Player = request.env['auction.team.player']
    if email and 'email' in Player._fields:
        vals['email'] = email

    if is_football:
        # ── Football profile ────────────────────────────────────────────────
        raw_dom = post.get('dominant_position_id')
        if raw_dom and raw_dom.isdigit():
            vals['dominant_position_id'] = int(raw_dom)

        sec_ids = [int(v) for v in post.getlist('secondary_position_ids') if v.isdigit()]
        if sec_ids:
            vals['secondary_position_ids'] = [(6, 0, sec_ids)]

        if tournament.show_football_playing_style:
            style_ids = [int(v) for v in post.getlist('playing_style_ids') if v.isdigit()]
            if style_ids:
                vals['playing_style_ids'] = [(6, 0, style_ids)]

        if tournament.show_football_strength:
            strength_ids = [int(v) for v in post.getlist('strength_ids') if v.isdigit()]
            if strength_ids:
                vals['strength_ids'] = [(6, 0, strength_ids)]

        if post.get('preferred_foot'):
            vals['preferred_foot'] = post.get('preferred_foot')
        if tournament.show_football_work_rate and post.get('work_rate'):
            vals['work_rate'] = post.get('work_rate')

        if tournament.show_football_age:
            raw_age = post.get('age')
            if raw_age and raw_age.isdigit():
                vals['age'] = int(raw_age)
        if tournament.show_football_height:
            vals['height'] = (post.get('height') or '').strip()
        if tournament.show_football_weight:
            vals['weight'] = (post.get('weight') or '').strip()
    elif is_badminton:
        # ── Badminton profile (isolated from cricket / football) ────────────
        cat = (post.get('badminton_category') or '').strip()
        if not cat:
            raise ValueError('Category is required.')
        vals['badminton_category'] = cat
        # Keep role in sync so generic UIs that only show role still work
        cat_labels = dict(Player._fields['badminton_category'].selection or [])
        vals['role'] = cat_labels.get(cat, cat)

        hand = (post.get('preferred_foot') or post.get('preferred_hand') or '').strip()
        if hand not in ('left', 'right'):
            raise ValueError('Hand (Left/Right) is required.')
        vals['preferred_foot'] = hand

        style = (post.get('badminton_style') or '').strip()
        if not style:
            raise ValueError('Style is required.')
        vals['badminton_style'] = style

        level = (post.get('skill_level') or '').strip()
        if not level:
            raise ValueError('Level is required.')
        vals['skill_level'] = level

        raw_age = post.get('age')
        if raw_age and raw_age.isdigit():
            vals['age'] = int(raw_age)

        strength_ids = [int(v) for v in post.getlist('strength_ids') if v.isdigit()]
        if strength_ids:
            # Only allow badminton-scoped strength masters
            Strength = request.env['auction.player.strength'].sudo()
            valid = Strength.search([
                ('id', 'in', strength_ids),
                ('sport', '=', 'badminton'),
                ('active', '=', True),
            ]).ids
            if valid:
                vals['strength_ids'] = [(6, 0, valid)]
    elif is_kabaddi:
        role_key = (post.get('kabaddi_role') or '').strip()
        role_labels = dict(Player._fields['kabaddi_role'].selection or [])
        if role_key not in role_labels:
            raise ValueError('Role is required.')
        vals['kabaddi_role'] = role_key
        vals['role'] = role_labels[role_key]
    else:
        # ── Cricket / other non-football sports ─────────────────────────────
        vals['role'] = post.get('role') or ''
        vals['batting_style'] = post.get('batting_style') or 'Right Handed'
        vals['bowling_style'] = post.get('bowling_style') or 'Right Arm'

    if tier_id:
        vals['tier_id'] = tier_id
    if tournament:
        vals['tournament_id'] = tournament.id

    reg_token = _registration_submit_token(post)
    if reg_token and 'registration_token' in Player._fields:
        owner = Player.sudo().search([
            ('tournament_id', '=', tournament.id),
            ('registration_token', '=', reg_token),
        ], limit=1) if tournament else Player.browse()
        # Stale token from the previous success page must not collide with
        # the unique (tournament, token) index or attach this player to them.
        if owner and not _registration_same_person(owner, name, contact):
            reg_token = False
        if reg_token:
            vals['registration_token'] = reg_token

    # Jersey section (only if enabled for this tournament)
    if tournament and tournament.enable_jersey_section:
        vals['jersy_name']   = (post.get('jersy_name') or '').strip()
        vals['jersy_number'] = (post.get('jersy_number') or '').strip()
        vals['jersy_size']   = (post.get('jersy_size') or '').strip()
        if not vals['jersy_size']:
            raise ValueError("Jersey size is required. Please select a jersey size.")
        sleeve = (post.get('jersy_sleeve') or 'HS').strip().upper()
        vals['jersy_sleeve'] = sleeve if sleeve in ('HS', 'FS') else 'HS'

    # Track size is independent of jersey and required only when Track Included is on.
    if tournament and tournament.enable_track_section:
        track_size = (post.get('track_size') or '').strip().upper()
        allowed_track = {'S', 'M', 'L', 'XL', 'XXL', 'XXXL', '4XL'}
        if track_size not in allowed_track:
            raise ValueError("Track size is required. Please select a track size.")
        vals['track_size'] = track_size

    if tournament and tournament.other_attribute_label_ids:
        commands = []
        for question in tournament.other_attribute_label_ids.sorted('sequence'):
            value = question.posted_value(post)
            error = question.validate_posted_value(value)
            if error:
                raise ValueError(error)
            commands.append((0, 0, {
                'definition_id': question.id,
                'label': question.label,
                'value': value,
                'sequence': question.sequence,
            }))
        if commands:
            vals['other_attribute_ids'] = commands

    return vals
