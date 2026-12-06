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

import base64
import json
import logging
import mimetypes
import os
import re
from collections import defaultdict
from datetime import date, timedelta
from urllib.parse import urlencode
from dateutil.relativedelta import relativedelta

from odoo import http, fields
from odoo.http import request
from odoo.addons.website.controllers.main import Website
from odoo.addons.web.controllers.main import ensure_db
from odoo.addons.auction_module.controllers.main import Auction
from odoo.addons.auction_champ_website.controllers.games_content import (
    game_by_slug,
    public_game_cards,
)
from odoo.addons.auction_login_theme.controllers.main import (
    AuctionLoginController,
    _safe_post_login_redirect,
    _session_user_is_logged_in,
)

_logger = logging.getLogger(__name__)


def sitemap_game_pages(env, rule, query_string):
    """One sitemap URL for each sport page."""
    for game in public_game_cards():
        loc = game['href']
        if not query_string or query_string.lower() in loc:
            yield {'loc': loc}


class AuctionChampHomepage(Website):
    """Override the website root to serve the AuctionChamp marketing page."""

    def _get_public_pricing_plans(self):
        """Build website pricing cards from SaaS plans."""
        config = request.env['auction.website.config'].sudo().get_singleton()
        contact_email = (config.contact_email or '').strip() or 'support@auctionchamp.in'
        plan_labels = {
            'standard': 'Starter',
            'classic': 'Classic',
            'pro': 'Pro',
            'pro_plus': 'Champion',
        }
        theme_labels = {
            'standard': 'Standard',
            'lemon': 'Lemon',
            'vanilla': 'Vanilla',
            'butterscotch': 'Butterscotch',
            'strawberry': 'Strawberry',
            'cherry': 'Cherry',
            'pistah': 'Pistah',
            'blueberry': 'Blueberry',
            'blackberry': 'Blackberry',
        }
        plans = request.env['ac.saas.plan'].sudo().search(
            [('active', '=', True)],
            order='sequence asc, id asc',
        )
        cards = []
        for plan in plans:
            themes = plan.get_allowed_templates() or []
            features = [
                'Up to %s tournaments' % (plan.max_tournaments or 0),
                'Up to %s teams per tournament' % (plan.max_teams_per_tournament or 0),
                'Up to %s players per tournament' % (plan.max_players_per_tournament or 0),
                'Random mode: %s' % ('Yes' if plan.allow_random_mode else 'No'),
                'Parallel tournaments (multi-device): %s' % (
                    'Yes' if plan.allow_parallel_sessions else 'No'
                ),
                'Themes: %s' % (
                    ', '.join(theme_labels.get(t, t.title()) for t in themes) if themes else '—'
                ),
            ]
            price_info = plan.get_website_price_display()
            cards.append({
                'name': '%s Plan' % plan_labels.get(plan.code, (plan.name or 'Plan')),
                'subtitle': plan.description or '',
                'badge': 'Recommended' if plan.recommended else '',
                'price_amount': price_info.get('amount') or '',
                'price_per_tournament': price_info.get('per_tournament') or '',
                'price_validity': price_info.get('validity') or '',
                'features': features,
                'plan_id': plan.id,
                'contact_url': 'mailto:%s?subject=%s%%20Plan%%20Enquiry' % (
                    contact_email,
                    (plan.name or 'AuctionChamp').replace(' ', '%20')
                ),
                'cta_label': 'Contact Us',
                'cta_buy': False,
                'is_highlighted': bool(plan.recommended),
            })
        return cards

    def _get_live_tournaments_data(self):
        """Return summarized data for all currently live tournaments (live_board_active=True).

        Each entry contains tournament info, the current player on stage,
        the latest auction history entry, and aggregate stats.  Used both
        for the initial server-render and by the polling JSON endpoint.
        """
        env = request.env
        db_name = env.cr.dbname

        live_tournaments = env['auction.tournament'].sudo().search([
            ('live_board_active', '=', True),
            ('active', '=', True),
        ])
        if not live_tournaments:
            return []

        def pub_img(model, record_id, field):
            return '/auction/public/image/%s/%d/%s' % (model, record_id, field)

        result = []
        for tournament in live_tournaments:
            # Homepage shows a player only while they are in the auction.
            Player = env['auction.team.player'].sudo()
            on_stage = Player.search([
                ('is_on_stage', '=', True),
                ('tournament_id', '=', tournament.id),
                ('state', '=', 'auction'),
                ('icon_player', '=', False),
            ], limit=1) or None

            # Latest auction history entry for this tournament
            latest_bid = env['auction.history'].sudo().search([
                ('tournament_id', '=', tournament.id),
            ], order='id desc', limit=1)

            # Auction / team stats
            auctions = env['auction.auction'].sudo().search([
                ('tournament_id', '=', tournament.id),
            ])
            teams_count = len(auctions)
            players_sold = sum(len(a.player_ids) for a in auctions)
            real_players = [
                ('tournament_id', '=', tournament.id),
                ('icon_player', '=', False),
            ]
            players_in_auction = Player.search_count(
                real_players + [('state', '=', 'auction')]
            )
            draft_count = Player.search_count(
                real_players + [('state', '=', 'draft')]
            )
            started_count = Player.search_count(
                real_players + [('state', 'in', ('sold', 'unsold'))]
            )
            if not on_stage and players_in_auction == 1:
                on_stage = Player.search(
                    real_players + [('state', '=', 'auction')], limit=1
                ) or None
            awaiting_air = (
                not on_stage
                and players_in_auction == 0
                and draft_count > 0
                and started_count == 0
            )
            # Off only while the squad is still entirely Draft.
            # One player left in Draft must not block a live auction.
            watch_live = (players_in_auction + started_count) > 0
            auction_date = ''
            if tournament.auction_date:
                auction_date = tournament.auction_date.strftime('%d %b %Y')

            # Current player detail
            current_player_data = None
            if on_stage:
                base_price = 0
                for auc in auctions:
                    base = auc.base_point or 0
                    if on_stage.tier_id and auc.tier_limit_ids:
                        tl = auc.tier_limit_ids.filtered(
                            lambda l, tid=on_stage.tier_id.id: l.tier_id.id == tid
                        )
                        if tl and tl[0].base_point > 0:
                            base = tl[0].base_point
                    if base > base_price:
                        base_price = base

                sold_team_name = ''
                sold_team_logo = ''
                sold_points = 0
                if on_stage.state == 'sold' and on_stage.assigned_team_id:
                    auc_line = env['auction.auction.player'].sudo().search(
                        [('player_id', '=', on_stage.id)], limit=1
                    )
                    team = on_stage.assigned_team_id
                    sold_team_name = team.name or ''
                    sold_team_logo = pub_img('auction.team', team.id, 'logo') if team.logo else ''
                    sold_points = auc_line.points if auc_line else 0

                current_player_data = {
                    'name': on_stage.name or '',
                    'role': on_stage.role or '',
                    'photo_url': pub_img('auction.team.player', on_stage.id, 'photo') if on_stage.photo else '',
                    'tier_name': on_stage.tier_id.name if on_stage.tier_id else '',
                    'tier_color': on_stage.tier_color or '#2252b5',
                    'state': on_stage.state,
                    'sl_no': on_stage.sl_no or 0,
                    'base_price': base_price,
                    'sold_team_name': sold_team_name,
                    'sold_team_logo': sold_team_logo,
                    'sold_points': sold_points,
                }

            # Latest bid/history info
            current_bid_data = None
            if latest_bid:
                current_bid_data = {
                    'message': latest_bid.message or '',
                    'team_name': latest_bid.team_id.name if latest_bid.team_id else '',
                    'team_logo_url': (
                        pub_img('auction.team', latest_bid.team_id.id, 'logo')
                        if latest_bid.team_id and latest_bid.team_id.logo else ''
                    ),
                }

            result.append({
                'tournament_id': tournament.id,
                'tournament_slug': tournament.slug or '',
                'name': tournament.name or '',
                'description': tournament.description or '',
                'logo_url': pub_img('auction.tournament', tournament.id, 'logo') if tournament.logo else '',
                'live_board_url': '/{}/{}/auction/live-board'.format(db_name, tournament.slug)
                                  if tournament.slug else '/auction/live-board',
                'is_break': tournament.break_time_active,
                'awaiting_air': awaiting_air,
                'watch_live': watch_live,
                'auction_date': auction_date,
                'current_player': current_player_data,
                'current_bid': current_bid_data,
                'teams_count': teams_count,
                'players_sold': players_sold,
                'players_in_auction': players_in_auction,
            })

        return result

    def _calendar_public_domain(self):
        """Tournaments with Show on Website Calendar, including archived.

        Naming ``active`` in the domain stops Odoo from injecting
        ``active=True`` if ``active_test=False`` is lost on the public env.
        """
        return [
            ('website_calendar_visible', '=', True),
            '|',
            ('active', '=', True),
            ('active', '=', False),
        ]

    def _calendar_tournament_env(self):
        return request.env['auction.tournament'].sudo().with_context(
            active_test=False,
            auction_skip_tournament_security=True,
        )

    def _parse_calendar_month(self, month_str, today):
        try:
            year, month = [int(p) for p in (month_str or '').split('-')[:2]]
            if 1 <= month <= 12 and 2000 <= year <= 2100:
                return year, month
        except (TypeError, ValueError):
            pass
        return today.year, today.month

    def _calendar_event_card(self, tournament, db_name, type_labels):
        def pub_img(model, record_id, field):
            return '/auction/public/image/%s/%d/%s' % (model, record_id, field)

        date_display = ''
        if hasattr(tournament, 'format_tournament_dates'):
            date_display = tournament.format_tournament_dates()
        if not date_display and tournament.tournament_date_display:
            date_display = tournament.tournament_date_display
        completed = self._calendar_tournament_is_completed(tournament)
        return {
            'id': tournament.id,
            'name': tournament.name or '',
            'sport': type_labels.get(tournament.tournament_type, tournament.tournament_type or ''),
            'date_display': date_display or 'Dates to be announced',
            'venue': tournament.get_venue_label() or 'Venue to be announced',
            'logo_url': (
                pub_img('auction.tournament', tournament.id, 'logo')
                if tournament.logo else ''
            ),
            'is_live': bool(tournament.live_board_active),
            'is_archived': not bool(tournament.active),
            'is_completed': completed,
            'live_url': (
                '/{}/{}/auction/live-board'.format(db_name, tournament.slug)
                if tournament.live_board_active and tournament.slug else ''
            ),
            'register_url': (
                tournament.registration_url
                if tournament.registration_open and tournament.registration_url
                else ''
            ),
            'profile_url': (
                '/calendar/squad/%s' % tournament.id
                if self._calendar_profile_visible(tournament) else ''
            ),
        }

    def _calendar_tournament_is_completed(self, tournament):
        """Badge only: archived, declared complete, or last tournament day passed."""
        if not tournament.active:
            return True
        if self._calendar_auction_is_complete(tournament):
            return True
        dates = self._tournament_calendar_dates(tournament)
        today = fields.Date.context_today(tournament)
        return bool(dates and dates[-1] < today)

    def _calendar_auction_is_complete(self, tournament):
        """True when the auction itself is finished. Archive status is ignored."""
        if not tournament:
            return False
        if getattr(tournament, 'auction_declared_complete', False):
            return True
        Player = request.env['auction.team.player'].sudo().with_context(
            active_test=False,
        )
        domain = [
            ('tournament_id', '=', tournament.id),
            ('icon_player', '=', False),
        ]
        leftover = Player.search_count(
            domain + [('state', 'in', ('draft', 'auction', 'unsold'))]
        )
        if leftover:
            return False
        return bool(Player.search_count(domain + [('state', '=', 'sold')]))

    def _calendar_squads_visible(self, tournament):
        """View Squads after the auction is finished, for the last 3 months.

        Archived and live (non-archived) tournaments both qualify. Calendar
        dates only gate the 3-month window, not whether the auction is done.
        """
        if not self._calendar_auction_is_complete(tournament):
            return False
        dates = self._tournament_calendar_dates(tournament)
        if not dates:
            return False
        today = fields.Date.context_today(tournament)
        cutoff = today - relativedelta(months=3)
        return dates[-1] >= cutoff

    def _calendar_profile_visible(self, tournament):
        """Calendar card opens a profile for incomplete or recently finished auctions.

        Incomplete tournaments get the preview profile (overview + optional
        registered/reserved tabs). Finished ones keep the 3-month squad window.
        """
        if not tournament:
            return False
        if self._calendar_auction_is_complete(tournament):
            return self._calendar_squads_visible(tournament)
        return True

    def _calendar_tournament_visible(self, tournament):
        if not tournament or not tournament.exists():
            return False
        return bool(tournament.website_calendar_visible)

    def _get_public_squad_data(self, tournament):
        env = request.env
        db_name = env.cr.dbname
        # Completed/archived tournaments deactivate teams and players.
        Team = env['auction.team'].sudo().with_context(active_test=False)
        Player = env['auction.team.player'].sudo().with_context(active_test=False)
        teams = Team.search(
            [('tournament_id', '=', tournament.id)],
            order='name asc',
        )
        # Every player still assigned to a team — not only sold/icon.
        players = Player.search([
            ('tournament_id', '=', tournament.id),
            ('assigned_team_id', '!=', False),
        ], order='icon_player desc, sl_no asc, name asc')
        by_team = {}
        extra_teams = Team.browse()
        for player in players:
            team = player.assigned_team_id
            team_id = team.id
            if not team_id:
                continue
            by_team.setdefault(team_id, []).append(player)
            if team_id not in teams.ids:
                extra_teams |= team
        if extra_teams:
            teams |= extra_teams

        def pub_img(model, record_id, field, sz=''):
            url = '/%s/auction/public/image/%s/%d/%s' % (
                db_name, model, record_id, field,
            )
            qs = ['v=3']
            if sz:
                qs.insert(0, 'sz=%s' % sz)
            return '%s?%s' % (url, '&'.join(qs))

        blocks = []
        for team in teams.sorted(lambda t: (t.name or '').lower()):
            owner_name = (team.manager or '').strip()
            team_players = []
            for player in by_team.get(team.id, []):
                team_players.append({
                    'id': player.id,
                    'name': (player.name or '').upper(),
                    'photo_url': pub_img('auction.team.player', player.id, 'photo'),
                    'is_icon': bool(player.icon_player),
                })
            blocks.append({
                'id': team.id,
                'name': team.name or 'Team',
                'logo_url': pub_img('auction.team', team.id, 'logo'),
                'owner_name': owner_name,
                'owner_photo_url': (
                    pub_img('auction.team', team.id, 'owner_photo')
                    if owner_name else ''
                ),
                'players': team_players,
            })
        return blocks

    def _tournament_calendar_dates(self, tournament):
        DateLine = request.env['auction.tournament.date'].sudo().with_context(
            active_test=False,
            auction_skip_tournament_security=True,
        )
        dates = sorted(
            d for d in DateLine.search([('tournament_id', '=', tournament.id)]).mapped('date')
            if d
        )
        if not dates and hasattr(tournament, '_parse_tournament_dates_char'):
            dates = tournament._parse_tournament_dates_char() or []
        if not dates and tournament.tournament_date:
            dates = [tournament.tournament_date]
        return dates

    def _calendar_query(self, month=None, district_id=None, extra=None):
        params = {}
        if month:
            params['month'] = month
        if district_id:
            params['district'] = district_id
        elif district_id == 0:
            params['district'] = 'all'
        if extra:
            params.update(extra)
        qs = urlencode(params)
        return '/calendar?%s' % qs if qs else '/calendar'

    def _calendar_client_ip(self):
        req = request.httprequest
        forwarded = (req.headers.get('X-Forwarded-For') or '').split(',')[0].strip()
        return forwarded or (req.remote_addr or '')

    def _calendar_ip_is_private(self, ip):
        if not ip:
            return True
        if ip in ('127.0.0.1', '::1', 'localhost'):
            return True
        if ip.startswith('10.') or ip.startswith('192.168.') or ip.startswith('127.'):
            return True
        if ip.startswith('172.'):
            try:
                second = int(ip.split('.')[1])
            except (IndexError, ValueError):
                return False
            return 16 <= second <= 31
        return False

    def _calendar_fetch_json(self, url, timeout=2.5, headers=None):
        try:
            import urllib.request
            req = urllib.request.Request(url, headers=headers or {})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode('utf-8', errors='replace')
            return json.loads(raw or '{}')
        except Exception:
            _logger.debug('calendar geo lookup failed for %s', url, exc_info=True)
            return {}

    def _calendar_geo_names_from_ip(self, ip):
        if self._calendar_ip_is_private(ip):
            return []
        data = self._calendar_fetch_json(
            'http://ip-api.com/json/%s?fields=status,city,district,regionName,country' % ip,
        )
        if data.get('status') == 'success':
            return [
                data.get('district') or '',
                data.get('city') or '',
                data.get('regionName') or '',
                data.get('country') or '',
            ]
        data = self._calendar_fetch_json('https://ipwho.is/%s' % ip)
        if data.get('success'):
            return [
                ((data.get('city') or '')),
                ((data.get('region') or '')),
                ((data.get('country') or '')),
            ]
        return []

    def _calendar_geo_names_from_latlng(self, lat, lng):
        url = (
            'https://nominatim.openstreetmap.org/reverse?lat=%s&lon=%s'
            '&format=json&addressdetails=1' % (lat, lng)
        )
        data = self._calendar_fetch_json(url, headers={
            'User-Agent': 'AuctionChampCalendar/1.0',
            'Accept': 'application/json',
        })
        addr = data.get('address') or {}
        return [
            addr.get('city') or '',
            addr.get('town') or '',
            addr.get('village') or '',
            addr.get('municipality') or '',
            addr.get('county') or '',
            addr.get('state_district') or '',
            addr.get('district') or '',
            addr.get('state') or '',
            addr.get('country') or '',
        ]

    def _calendar_match_district(self, names):
        Location = request.env['auction.location'].sudo()
        return Location.match_geo_to_district(names)

    def _calendar_district_from_ip(self):
        return self._calendar_match_district(
            self._calendar_geo_names_from_ip(self._calendar_client_ip())
        )

    def _calendar_district_choices(self, selected_id):
        Location = request.env['auction.location'].sudo()
        rows = []
        for loc in Location.calendar_districts():
            rows.append({
                'id': loc.id,
                'name': loc.name or loc.complete_name or ('Location #%s' % loc.id),
                'selected': bool(selected_id and loc.id == selected_id),
            })
        return rows

    def _get_calendar_month_data(self, month=None, district_id=None):
        """Month grid: each tournament date is a cell, not a stacked card list."""
        env = request.env
        db_name = env.cr.dbname
        today = fields.Date.context_today(env['auction.tournament'])
        year, month_n = self._parse_calendar_month(month, today)
        first = date(year, month_n, 1)
        if month_n == 12:
            nxt = date(year + 1, 1, 1)
        else:
            nxt = date(year, month_n + 1, 1)
        prev = first - timedelta(days=1)
        prev_key = prev.strftime('%Y-%m')
        next_key = nxt.strftime('%Y-%m')

        start = first - timedelta(days=first.weekday())  # Monday
        type_labels = dict(
            env['auction.tournament']._fields['tournament_type'].selection or []
        )
        tournaments = self._calendar_tournament_env().search(
            self._calendar_public_domain(),
            order='tournament_date asc, name asc',
        )
        if district_id:
            district = env['auction.location'].sudo().browse(int(district_id)).exists()
            if district:
                loc_ids = district.calendar_location_ids()
                tournaments = tournaments.filtered(
                    lambda t: t.venue and t.venue.id in loc_ids
                )

        by_day = defaultdict(list)
        tbd = []
        seen_tbd = set()
        for tournament in tournaments:
            card = self._calendar_event_card(tournament, db_name, type_labels)
            dates = self._tournament_calendar_dates(tournament)
            if not dates:
                if tournament.id not in seen_tbd:
                    seen_tbd.add(tournament.id)
                    tbd.append(card)
                continue
            for day in dates:
                by_day[fields.Date.to_string(day)].append(card)

        weeks = []
        cur = start
        for _week in range(6):
            week = []
            for _dow in range(7):
                iso = fields.Date.to_string(cur)
                events = by_day.get(iso, [])
                week.append({
                    'iso': iso,
                    'num': cur.day,
                    'label': cur.strftime('%d %B %Y'),
                    'in_month': cur.month == month_n,
                    'is_today': cur == today,
                    'events': events,
                    'extra': max(0, len(events) - 2),
                    'preview': events[:2],
                })
                cur += timedelta(days=1)
            weeks.append(week)

        selected_iso = fields.Date.to_string(today) if today.year == year and today.month == month_n else ''
        if not selected_iso:
            for week in weeks:
                for cell in week:
                    if cell['in_month'] and cell['events']:
                        selected_iso = cell['iso']
                        break
                if selected_iso:
                    break

        district_key = district_id or 0
        districts = self._calendar_district_choices(district_id)
        return {
            'month_label': first.strftime('%B %Y'),
            'prev_url': self._calendar_query(prev_key, district_key),
            'next_url': self._calendar_query(next_key, district_key),
            'today_url': self._calendar_query(today.strftime('%Y-%m'), district_key),
            'weeks': weeks,
            'selected_iso': selected_iso,
            'tbd': tbd,
            'month_event_count': sum(
                1 for days in by_day
                if days.startswith('%04d-%02d' % (year, month_n))
            ),
            'district_id': district_id or False,
            'districts': districts,
            'district_label': next(
                (row['name'] for row in districts if row.get('selected')),
                'All districts',
            ),
        }

    def _hero_video_span(self, size):
        """Byte range for the hero MP4. Phones will not start playback without it."""
        header = (request.httprequest.headers.get('Range') or '').strip()
        if not header:
            return 0, size - 1, 200
        if not header.lower().startswith('bytes=') or ',' in header:
            return 0, size - 1, 200
        spec = header.split('=', 1)[1].strip()
        if '-' not in spec:
            return 0, -1, 416
        start_s, end_s = spec.split('-', 1)
        try:
            if start_s == '':
                tail = int(end_s)
                if tail <= 0:
                    return 0, -1, 416
                start = max(size - tail, 0)
                end = size - 1
            else:
                start = int(start_s)
                end = int(end_s) if end_s else size - 1
        except ValueError:
            return 0, -1, 416
        if start < 0 or start >= size:
            return 0, -1, 416
        end = min(end, size - 1)
        if end < start:
            return 0, -1, 416
        return start, end, 206

    def _hero_video_response(self, payload, filename, size=None, mimetype='video/mp4'):
        """Send an MP4 with Content-Length and Accept-Ranges so phones can play it."""
        from werkzeug.wsgi import wrap_file

        if isinstance(payload, (bytes, bytearray)):
            data = bytes(payload)
            size = len(data)
            if size <= 0:
                return request.not_found()
            start, end, status = self._hero_video_span(size)
            if status == 416:
                return self._hero_video_unsatisfiable(size)
            body = data[start:end + 1]
            stream = None
        else:
            size = os.path.getsize(payload) if size is None else size
            if size <= 0:
                return request.not_found()
            start, end, status = self._hero_video_span(size)
            if status == 416:
                return self._hero_video_unsatisfiable(size)
            handle = open(payload, 'rb')
            handle.seek(start)
            length = end - start + 1

            class _Limited(object):
                def __init__(self, src, remaining):
                    self.src = src
                    self.remaining = remaining

                def read(self, amt=-1):
                    if self.remaining <= 0:
                        return b''
                    if amt is None or amt < 0 or amt > self.remaining:
                        amt = self.remaining
                    chunk = self.src.read(amt)
                    self.remaining -= len(chunk)
                    return chunk

                def close(self):
                    self.src.close()

            body = None
            stream = wrap_file(request.httprequest.environ, _Limited(handle, length))

        length = (end - start + 1)
        headers = [
            ('Content-Type', mimetype),
            ('Content-Length', str(length)),
            ('Accept-Ranges', 'bytes'),
            ('Cache-Control', 'public, max-age=604800'),
            ('Content-Disposition', http.content_disposition(filename).replace(
                'attachment;', 'inline;', 1
            )),
        ]
        if status == 206:
            headers.append(('Content-Range', 'bytes %d-%d/%d' % (start, end, size)))
        if stream is not None:
            return http.Response(
                stream, status=status, headers=headers, direct_passthrough=True,
            )
        response = request.make_response(body, headers=headers)
        response.status_code = status
        return response

    def _hero_video_unsatisfiable(self, size):
        response = request.make_response('', headers=[
            ('Content-Range', 'bytes */%d' % size),
            ('Accept-Ranges', 'bytes'),
        ])
        response.status_code = 416
        return response

    @http.route(
        '/auction/website/hero-video',
        type='http', auth='public', website=False, sitemap=False, methods=['GET', 'HEAD'],
    )
    def website_hero_video(self, **kwargs):
        """Stream the homepage hero MP4. Missing file falls back to the still image."""
        config = request.env['auction.website.config'].sudo().search([], limit=1)
        if not config:
            return request.not_found()
        attachment = request.env['ir.attachment'].sudo().search([
            ('res_model', '=', 'auction.website.config'),
            ('res_id', '=', config.id),
            ('res_field', '=', 'hero_video'),
        ], limit=1)
        filename = (config.hero_video_filename or 'hero.mp4')
        if attachment and attachment.store_fname:
            path = attachment._full_path(attachment.store_fname)
            if path and os.path.isfile(path):
                return self._hero_video_response(path, filename)
        raw = config.with_context(bin_size=False).hero_video
        if not raw:
            return request.not_found()
        return self._hero_video_response(base64.b64decode(raw), filename)

    @http.route(
        '/media/testimonials/<string:filename>',
        type='http', auth='public', website=False, sitemap=False, methods=['GET', 'HEAD'],
    )
    def testimonial_media(self, filename, **kwargs):
        """Serve one testimonial clip or photo. Nginx serves the disk copy when it exists."""
        match = re.fullmatch(r'([123])\.(mp4|jpg|png|webp)', filename or '')
        if not match:
            return request.not_found()
        slot, ext = match.group(1), match.group(2)
        safe_name = '%s.%s' % (slot, ext)
        config = request.env['auction.website.config'].sudo().search([], limit=1)
        if not config:
            return request.not_found()
        path = os.path.join(config._testimonial_media_dir(), safe_name)
        mimetype = {
            'mp4': 'video/mp4',
            'jpg': 'image/jpeg',
            'png': 'image/png',
            'webp': 'image/webp',
        }[ext]
        if os.path.isfile(path):
            return self._hero_video_response(path, safe_name, mimetype=mimetype)
        if ext == 'mp4':
            if not config.with_context(bin_size=True)['testimonial_%s_video' % slot]:
                return request.not_found()
            raw = config.with_context(bin_size=False)['testimonial_%s_video' % slot]
        else:
            if (config['testimonial_%s_poster_ext' % slot] or '') != ext:
                return request.not_found()
            raw = config.with_context(bin_size=False)['testimonial_%s_poster' % slot]
        if not raw:
            return request.not_found()
        return self._hero_video_response(
            base64.b64decode(raw), safe_name, mimetype=mimetype,
        )

    @http.route('/', type='http', auth='public', website=True, sitemap=True)
    def index(self, **kw):
        try:
            Config = request.env['auction.website.config'].sudo()
            config = Config.get_singleton()
            hero_stats = Config.get_hero_stats()
            faq_items = request.env['auction.website.faq'].sudo().search(
                [('active', '=', True)], order='sequence asc'
            )
            pricing_plans = self._get_public_pricing_plans()
            live_tournaments = self._get_live_tournaments_data()
            return request.render('auction_champ_website.homepage', {
                'config': config,
                'hero_stats': hero_stats,
                'faq_items': faq_items,
                'pricing_plans': pricing_plans,
                'current_year': date.today().year,
                'live_tournaments': live_tournaments,
                'games': public_game_cards(),
            })
        except Exception:
            _logger.exception("AuctionChamp homepage render error — falling back to default")
            return super().index(**kw)

    def _games_json_ld(self, game=None):
        """Breadcrumb, and a FAQ block on each sport page. Rendered in the HTML."""
        from odoo.addons.auction_module.services.social_preview import public_base_url
        base = public_base_url().rstrip('/')
        if game:
            crumbs = [
                ('Home', base + '/'),
                ('Games', base + '/games'),
                (game['name'], base + '/games/' + game['slug']),
            ]
            graph = [
                self._games_breadcrumb(crumbs),
                {
                    '@type': 'FAQPage',
                    'mainEntity': [
                        {
                            '@type': 'Question',
                            'name': faq['q'],
                            'acceptedAnswer': {
                                '@type': 'Answer',
                                'text': faq['a'],
                            },
                        }
                        for faq in game['faqs']
                    ],
                },
            ]
        else:
            cards = public_game_cards()
            graph = [
                self._games_breadcrumb([
                    ('Home', base + '/'),
                    ('Games', base + '/games'),
                ]),
                {
                    '@type': 'ItemList',
                    'name': 'Sports on Auction Champ',
                    'itemListElement': [
                        {
                            '@type': 'ListItem',
                            'position': index,
                            'name': item['name'],
                            'url': base + item['href'],
                        }
                        for index, item in enumerate(cards, 1)
                    ],
                },
            ]
        return json.dumps({'@context': 'https://schema.org', '@graph': graph})

    @staticmethod
    def _games_breadcrumb(crumbs):
        return {
            '@type': 'BreadcrumbList',
            'itemListElement': [
                {
                    '@type': 'ListItem',
                    'position': index,
                    'name': name,
                    'item': url,
                }
                for index, (name, url) in enumerate(crumbs, 1)
            ],
        }

    def _games_page_values(self, game=None):
        cards = public_game_cards()
        return {
            'current_year': date.today().year,
            'games': cards,
            'game': game,
            'page_key': game['page_key'] if game else 'website_games',
            'other_games': [item for item in cards if not game or item['slug'] != game['slug']],
            'games_json_ld': self._games_json_ld(game),
        }

    @http.route('/games', type='http', auth='public', website=True, sitemap=True)
    def games(self, **kw):
        """Hub page for the sports Auction Champ auctions."""
        return request.render(
            'auction_champ_website.games_page',
            self._games_page_values(),
        )

    @http.route(
        '/games/<string:sport>',
        type='http', auth='public', website=True, sitemap=sitemap_game_pages,
    )
    def games_sport(self, sport, **kw):
        """One indexable page per supported sport."""
        game = game_by_slug(sport)
        if not game:
            return request.not_found()
        return request.render(
            'auction_champ_website.games_page',
            self._games_page_values(game),
        )

    @http.route('/privacy-policy', type='http', auth='public', website=True, sitemap=True)
    def privacy_policy(self, **kw):
        """Render public privacy policy page for website visitors."""
        return request.render('auction_champ_website.privacy_policy_page', {
            'current_year': date.today().year,
        })

    @http.route('/terms-and-conditions', type='http', auth='public', website=True, sitemap=True)
    def terms_and_conditions(self, **kw):
        """Render public terms and conditions page for website visitors."""
        return request.render('auction_champ_website.terms_conditions_page', {
            'current_year': date.today().year,
        })

    @http.route('/user-manual', type='http', auth='user', website=True, sitemap=False)
    def user_manual(self, **kw):
        """User manual is available only after login."""
        return request.render('auction_champ_website.user_manual_page', {
            'current_year': date.today().year,
        })

    @http.route('/user-manual/document', type='http', auth='user', sitemap=False)
    def user_manual_document(self, **kw):
        """Serve the manual source only to an authenticated session."""
        module_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        path = os.path.join(module_dir, 'docs', 'AuctionChamp_User_Manual.md')
        try:
            with open(path, 'r', encoding='utf-8') as manual_file:
                content = manual_file.read()
        except OSError:
            return request.not_found()
        return request.make_response(content, headers=[
            ('Content-Type', 'text/plain; charset=utf-8'),
            ('Cache-Control', 'private, no-store'),
            ('X-Robots-Tag', 'noindex, nofollow'),
        ])

    @http.route(
        '/user-manual/screenshot/<string:filename>',
        type='http', auth='user', sitemap=False,
    )
    def user_manual_screenshot(self, filename, **kw):
        """Serve a manual figure only to an authenticated session."""
        safe_name = os.path.basename(filename)
        if not safe_name or safe_name != filename:
            return request.not_found()
        module_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        path = os.path.join(module_dir, 'docs', 'screenshots', safe_name)
        if not os.path.isfile(path):
            return request.not_found()
        mime = mimetypes.guess_type(safe_name)[0] or 'application/octet-stream'
        with open(path, 'rb') as image_file:
            data = image_file.read()
        return request.make_response(data, headers=[
            ('Content-Type', mime),
            ('Cache-Control', 'private, no-store'),
            ('X-Robots-Tag', 'noindex, nofollow'),
        ])

    @http.route(
        '/calendar/squad/<int:tournament_id>',
        type='http', auth='public', website=True, sitemap=False,
    )
    def calendar_squad(self, tournament_id, **kw):
        """Public tournament profile from the website calendar (preview or finished)."""
        tournament = self._calendar_tournament_env().browse(tournament_id)
        if (
            not self._calendar_tournament_visible(tournament)
            or not self._calendar_profile_visible(tournament)
        ):
            return request.not_found()
        auction_complete = self._calendar_auction_is_complete(tournament)
        html = Auction()._render_live_board_profile(
            tournament,
            request.env.cr.dbname,
            'website',
            profile_url='/calendar/squad/%s' % tournament.id,
            back_url='/calendar',
            auction_complete=auction_complete,
            website_profile=True,
        )
        return request.make_response(html, [('Content-Type', 'text/html; charset=utf-8')])

    @http.route('/calendar', type='http', auth='public', website=True, sitemap=True)
    def calendar(self, month=None, district=None, **kw):
        """Public month-grid calendar: tournaments sit on their dates."""
        if district is None:
            geo = self._calendar_district_from_ip()
            if geo:
                return request.redirect(
                    self._calendar_query(month, geo.id, extra={'geo': 'ip'}),
                    code=302,
                )
        district_id = False
        if district and str(district).lower() not in ('all', '0', ''):
            try:
                district_id = int(district)
            except (TypeError, ValueError):
                district_id = False
        data = self._get_calendar_month_data(month=month, district_id=district_id)
        return request.render('auction_champ_website.calendar_page', {
            'current_year': date.today().year,
            'month_label': data['month_label'],
            'prev_url': data['prev_url'],
            'next_url': data['next_url'],
            'today_url': data['today_url'],
            'weeks': data['weeks'],
            'selected_iso': data['selected_iso'],
            'tbd': data['tbd'],
            'month_event_count': data['month_event_count'],
            'districts': data['districts'],
            'district_id': data['district_id'],
            'district_label': data['district_label'],
            'calendar_month': month or '',
        })

    @http.route('/calendar/locate', type='http', auth='public', website=True, csrf=False)
    def calendar_locate(self, lat=None, lng=None, **kw):
        """Match browser GPS coordinates to a City / Location district."""
        district_id = False
        try:
            lat_f = float(lat)
            lng_f = float(lng)
        except (TypeError, ValueError):
            lat_f = lng_f = None
        if lat_f is not None and lng_f is not None:
            district = self._calendar_match_district(
                self._calendar_geo_names_from_latlng(lat_f, lng_f)
            )
            district_id = district.id if district else False
        return request.make_response(
            json.dumps({'district_id': district_id}),
            headers=[
                ('Content-Type', 'application/json'),
                ('Cache-Control', 'no-store'),
            ],
        )

    @http.route('/auction/live-tournaments/data', type='http', auth='public', website=True, csrf=False)
    def live_tournaments_data(self, **kw):
        """JSON endpoint returning summarized live tournament data for homepage auto-refresh."""
        try:
            data = self._get_live_tournaments_data()
            return request.make_response(
                json.dumps(data),
                headers=[('Content-Type', 'application/json'), ('Cache-Control', 'no-store')]
            )
        except Exception:
            _logger.exception("Error fetching live tournaments data")
            return request.make_response(
                json.dumps([]),
                headers=[('Content-Type', 'application/json')]
            )


class AuctionChampWebsiteLogin(AuctionLoginController):
    """Website layer: logged-in visitors hitting /web/login go straight to /web."""

    @http.route('/web/login', type='http', auth='none', sitemap=False)
    def web_login(self, redirect=None, **kw):
        ensure_db()
        if request.httprequest.method == 'GET' and _session_user_is_logged_in():
            return request.redirect(_safe_post_login_redirect(redirect))
        return super().web_login(redirect=redirect, **kw)

    @http.route(
        '/web/login/forgot', type='http', auth='none', sitemap=False,
        methods=['GET', 'POST'],
    )
    def web_login_forgot(self, **kw):
        """Ask for the SaaS signup email and mail a new temporary password."""
        ensure_db()
        if request.httprequest.method == 'GET' and _session_user_is_logged_in():
            return request.redirect('/web')
        email = (kw.get('email') or '').strip()
        error = ''
        sent = False
        if request.httprequest.method == 'POST':
            domain = email.rsplit('@', 1)[-1] if '@' in email else ''
            if not email or '@' not in email or '.' not in domain or ' ' in email:
                error = 'Enter the email address registered with Auction Champ.'
            else:
                try:
                    request.env['ac.saas.account'].sudo().request_password_reset(email)
                except Exception:
                    _logger.exception('SaaS password reset could not be completed')
                sent = True
        return request.render('auction_champ_website.login_forgot', {
            'email': '' if sent else email,
            'error': error,
            'sent': sent,
        })
