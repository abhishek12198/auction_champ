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

import json
import logging

from odoo import fields, http
from odoo.http import request
from odoo.addons.auction_module.controllers.main import _football_display_payload

_logger = logging.getLogger(__name__)


class AuctionAuctioneerController(http.Controller):
    """
    Auctioneer Console routes + live-board data endpoint extension.

    NOTE: This is intentionally a *separate* http.Controller subclass (not
    inheriting from auction_module's Auction controller).  Subclassing the
    parent controller in Odoo causes the routing system to treat the child as
    a full replacement, silently dropping every parent route that the child
    does not explicitly re-declare.  The safe pattern for Odoo addons is to
    register the same URL path in a new controller class; the last-loaded
    module's handler wins.
    """

    # ── Helpers ────────────────────────────────────────────────────────────

    @staticmethod
    def _is_auctioneer():
        user = request.env.user
        if not user or user._is_public():
            return False
        return user.has_group('auction_auctioneer.group_auctioneer')

    @staticmethod
    def _resolve_tournament():
        """Return the tournament scoped to the current logged-in user.

        Priority:
        1. Explicit ``tournament_id`` query/param (display-auction live bid pad).
        2. The user's ``tournament_id`` field on their res.users profile.
        3. The single tournament flagged ``active = True`` (admin fallback).
        """
        raw = request.httprequest.args.get('tournament_id') or request.params.get('tournament_id')
        if raw:
            try:
                rec = request.env['auction.tournament'].sudo().browse(int(raw))
                if rec.exists():
                    return rec
            except (TypeError, ValueError):
                pass
        try:
            user = request.env['res.users'].sudo().browse(request.uid)
            if user.tournament_id:
                return user.tournament_id
        except Exception:
            pass
        return request.env['auction.tournament'].sudo().search(
            [('active', '=', True)], limit=1
        )

    @staticmethod
    def _pub_img(model, record_id, field):
        return '/auction/public/image/%s/%d/%s' % (model, record_id, field)

    @staticmethod
    def _queue_empty_url(tournament):
        db = request.env.cr.dbname
        slug = tournament.slug if tournament else ''
        if slug:
            return '/%s/auction/display_auction/%s/' % (db, slug)
        return '/%s/auction/display_auction/' % db

    @staticmethod
    def _any_buyable_remaining(tournament):
        """True if at least one In-Auction player can still be bought."""
        if not tournament:
            return False
        Player = request.env['auction.team.player'].sudo()
        players = Player.search(
            [
                ('tournament_id', '=', tournament.id),
                ('state', '=', 'auction'),
            ] + Player._auction_candidate_domain()
        )
        return any(p.any_team_can_take() for p in players)

    @staticmethod
    def _has_callable_pool(tournament):
        """True when Draft or Unsold players remain to call onto the stage."""
        if not tournament:
            return False
        Player = request.env['auction.team.player'].sudo().with_context(active_test=False)
        t_domain = [('tournament_id', '=', tournament.id)]
        return bool(
            Player.search_count(t_domain + [('state', '=', 'draft')])
            or Player.search_count(t_domain + [('state', '=', 'unsold')])
        )

    @staticmethod
    def _all_squads_full(tournament):
        if not tournament:
            return False
        auctions = request.env['auction.auction'].sudo().search([
            ('tournament_id', '=', tournament.id),
        ])
        if not auctions:
            return False
        return all((auc.remaining_players_count or 0) <= 0 for auc in auctions)

    def _tier_lock_resume_flags(self, tournament):
        """Flags + URL when the In-Auction pool is stuck on tier min/max.

        Prefer Call Players when Draft/Unsold remain and squads still have room.
        """
        resume_url = self._queue_empty_url(tournament)
        call_players = (
            not self._all_squads_full(tournament)
            and self._has_callable_pool(tournament)
        )
        return {
            'force_queue_empty': not call_players,
            'force_call_players': call_players,
            'queue_empty_url': resume_url,
            'call_players_url': resume_url,
            'call_players': call_players,
        }

    @staticmethod
    def _get_effective_base(auction, player):
        """Return tier-specific base_point if configured, else global base_point."""
        if player and player.tier_id and auction.tier_limit_ids:
            tl = auction.tier_limit_ids.filtered(
                lambda l: l.tier_id.id == player.tier_id.id
            )
            if tl and tl[0].base_point > 0:
                return tl[0].base_point
        return auction.base_point

    @staticmethod
    def _next_bid(auction, current_bid, effective_base):
        """
        Return the next valid bid amount based on the auction's bid slabs.
        If no bid has been placed (current_bid == 0) the starting bid is the
        effective base price.
        """
        if current_bid == 0:
            return effective_base

        slabs = auction.auction_bid_slab_ids.sorted('from_amount', reverse=True)
        for slab in slabs:
            if current_bid >= slab.from_amount:
                return current_bid + slab.increment

        # Below all slab thresholds — increment by 1 as a safe fallback
        return current_bid + 1

    # ── Live-board data override ───────────────────────────────────────────
    # Same URL as auction_module's route; last-loaded module wins, so this
    # handler runs instead and injects current_bid / current_bid_team into the
    # payload before returning it to the live board JS.

    @http.route(
        '/<string:db_name>/<string:tournament_slug>/auction/live-board/data',
        type='http', auth='none', website=False, csrf=False
    )
    def auction_live_board_data_ext(self, db_name, tournament_slug, **kw):
        """
        Override the base live-board data endpoint to inject live bid info
        (current_bid / current_bid_team) so the extended live-board template
        can display the auctioneer's last call.
        """
        from odoo.addons.auction_module.controllers.main import Auction as _Base
        base_response = _Base().auction_live_board_data(db_name, tournament_slug, **kw)

        try:
            data = json.loads(base_response.data)
        except Exception:
            return base_response

        if data.get('current_player') is not None:
            from odoo.addons.auction_module.controllers.main import Auction as _BaseCtrl
            with _BaseCtrl()._with_db(db_name) as ok:
                if ok:
                    env = request.env
                    tournament = env['auction.tournament'].sudo().search(
                        [('slug', '=', tournament_slug)], limit=1
                    )
                    t_id = tournament.id if tournament else False
                    player = env['auction.team.player'].sudo().search(
                        [('is_on_stage', '=', True), ('tournament_id', '=', t_id)], limit=1
                    )
                    if player:
                        data['current_player']['current_bid'] = player.current_bid or 0
                        if player.current_bid_team_id:
                            t = player.current_bid_team_id
                            data['current_player']['current_bid_team'] = {
                                'id': t.id,
                                'name': t.name or '',
                                'logo_url': self._pub_img('auction.team', t.id, 'logo') if t.logo else '',
                            }
                        else:
                            data['current_player']['current_bid_team'] = None

        return request.make_response(
            json.dumps(data),
            headers=[
                ('Content-Type', 'application/json'),
                ('Cache-Control', 'no-store'),
            ],
        )

    # ── Auctioneer Console page ────────────────────────────────────────────

    @http.route('/auction/auctioneer/console', type='http', auth='user', website=False)
    def auctioneer_console_redirect(self, **kw):
        """Redirect to slug-based console URL."""
        tournament = self._resolve_tournament()
        if tournament and tournament.slug:
            return request.redirect('/auction/auctioneer/console/' + tournament.slug)
        return request.redirect('/web')

    @http.route('/auction/auctioneer/console/<string:tournament_slug>', type='http', auth='user', website=False)
    def auctioneer_console(self, tournament_slug, **kw):
        """Render the standalone Auctioneer Console page (no Odoo layout)."""
        tournament = request.env['auction.tournament'].sudo().search(
            [('slug', '=', tournament_slug)], limit=1
        )
        if not tournament:
            tournament = self._resolve_tournament()
        return request.render(
            'auction_auctioneer.auctioneer_console_template',
            {
                'tournament': tournament,
                'favicon_url': '/web/image/res.company/%d/favicon' % request.env.company.id,
            },
        )

    # ── Auctioneer Console data endpoint ──────────────────────────────────

    @http.route('/auction/auctioneer/data', type='http', auth='user', website=False, csrf=False)
    def auctioneer_data(self, **kw):
        """Return JSON payload consumed by the Auctioneer Console JS."""
        env = request.env
        if not self._is_auctioneer():
            resp = request.make_response(
                json.dumps({'ok': False, 'error': 'not_auctioneer'}),
                headers=[('Content-Type', 'application/json')],
            )
            resp.status_code = 403
            return resp
        tournament = self._resolve_tournament()

        result = {
            'tournament': {},
            'current_player': None,
            'teams': [],
            'slabs': [],
            'players': [],
            'remaining_count': 0,
        }

        if tournament:
            algo = tournament.player_appearance_algorithm or 'linear'
            result['tournament'] = {
                'id': tournament.id,
                'name': tournament.name or '',
                'logo_url': self._pub_img('auction.tournament', tournament.id, 'logo') if tournament.logo else '',
                'tournament_type': tournament.tournament_type or 'cricket',
                'player_appearance_algorithm': algo,
                'showcase_mode': 'manual' if algo == 'linear' else 'random',
                'dice_state': tournament.dice_state or 'idle',
                'dice_result': int(tournament.dice_result or 0),
            }

        # ── Current player on stage for THIS tournament ────────────────────
        # Same as Redis projector/live snapshots: an on-stage auction player
        # wins, otherwise keep the SOLD/UNSOLD stamp player until Next Player.
        t_id = tournament.id if tournament else False
        now_dt = fields.Datetime.now()
        stamp_player = None
        if (tournament and tournament.stamp_expires_at
                and tournament.stamp_expires_at > now_dt
                and tournament.stamp_player_id):
            stamp_player = tournament.stamp_player_id
        on_stage = env['auction.team.player'].sudo().search(
            [
                ('is_on_stage', '=', True),
                ('tournament_id', '=', t_id),
            ],
            limit=1,
        )
        current_player = None
        if (on_stage and on_stage.state == 'auction'
                and (not stamp_player or stamp_player.id != on_stage.id)):
            current_player = on_stage
        elif stamp_player:
            current_player = stamp_player
        elif on_stage:
            current_player = on_stage

        if current_player:
            is_mystery = bool(current_player.tier_id and current_player.tier_id.mystery)
            mystery_revealed = bool(current_player.mystery_revealed)
            mystery_hidden = is_mystery and not mystery_revealed
            player_state = current_player.state
            if (stamp_player and stamp_player.id == current_player.id
                    and tournament.stamp_state in ('sold', 'unsold')):
                player_state = tournament.stamp_state
            awaiting_reveal = (
                player_state == 'sold' and is_mystery and not mystery_revealed
            )

            base_price = 0
            auctions_all = env['auction.auction'].sudo().search(
                [('tournament_id', '=', tournament.id)] if tournament else []
            )
            for auc in auctions_all:
                base = self._get_effective_base(auc, current_player)
                if base > base_price:
                    base_price = base

            current_bid_team = None
            if current_player.current_bid_team_id and not awaiting_reveal:
                t = current_player.current_bid_team_id
                current_bid_team = {
                    'id': t.id,
                    'name': t.name or '',
                    'logo_url': self._pub_img('auction.team', t.id, 'logo') if t.logo else '',
                }
            # After sold (awaiting reveal), still show winning team
            if player_state == 'sold' and current_player.assigned_team_id and not current_bid_team:
                t = current_player.assigned_team_id
                current_bid_team = {
                    'id': t.id,
                    'name': t.name or '',
                    'logo_url': self._pub_img('auction.team', t.id, 'logo') if t.logo else '',
                }
            if awaiting_reveal and current_player.assigned_team_id:
                t = current_player.assigned_team_id
                current_bid_team = {
                    'id': t.id,
                    'name': t.name or '',
                    'logo_url': self._pub_img('auction.team', t.id, 'logo') if t.logo else '',
                }

            sold_points = 0
            if player_state == 'sold':
                auction_line = env['auction.auction.player'].sudo().search(
                    [('player_id', '=', current_player.id)], limit=1)
                sold_points = auction_line.points if auction_line else 0

            fb = _football_display_payload(current_player)
            default_photo = '/auction_module/static/img/default_icon.png'
            result['current_player'] = {
                'id': current_player.id,
                'name': 'Mystery Player' if mystery_hidden else (current_player.name or ''),
                'photo_url': (
                    default_photo if mystery_hidden
                    else (self._pub_img('auction.team.player', current_player.id, 'photo')
                          if current_player.photo else '')
                ),
                'role': '' if mystery_hidden else (current_player.role or ''),
                'tier_name': '' if mystery_hidden else (
                    current_player.tier_id.name if current_player.tier_id else ''
                ),
                'tier_color': current_player.tier_color or '#e0b84a',
                'state': player_state,
                'sl_no': '?' if mystery_hidden else (current_player.sl_no or 0),
                'base_price': base_price,
                'current_bid': 0 if awaiting_reveal else (current_player.current_bid or 0),
                'sold_points': sold_points,
                'current_bid_team': current_bid_team,
                'batting_style': '' if mystery_hidden else (current_player.batting_style or ''),
                'bowling_style': '' if mystery_hidden else (current_player.bowling_style or ''),
                'tournament_type': fb.get('tournament_type') or (
                    tournament.tournament_type if tournament else 'cricket'
                ),
                'dominant_position': '' if mystery_hidden else (fb.get('dominant_position') or ''),
                'dominant_position_code': '' if mystery_hidden else (
                    fb.get('dominant_position_code') or ''
                ),
                'secondary_positions': [] if mystery_hidden else (fb.get('secondary_positions') or []),
                'preferred_foot': '' if mystery_hidden else (fb.get('preferred_foot') or ''),
                'preferred_hand': '' if mystery_hidden else (fb.get('preferred_hand') or ''),
                'age': '' if mystery_hidden else (fb.get('age') or ''),
                'kabaddi_role': '' if mystery_hidden else (fb.get('kabaddi_role') or ''),
                'previous_club': '' if mystery_hidden else (fb.get('previous_club') or ''),
                'badminton_category': '' if mystery_hidden else (fb.get('badminton_category') or ''),
                'badminton_style': '' if mystery_hidden else (fb.get('badminton_style') or ''),
                'skill_level': '' if mystery_hidden else (fb.get('skill_level') or ''),
                'strengths': [] if mystery_hidden else (fb.get('strengths') or []),
                'playing_styles': [] if mystery_hidden else (fb.get('playing_styles') or []),
                'other_attributes': [] if mystery_hidden else (fb.get('other_attributes') or []),
                'use_other_attributes': (
                    False if mystery_hidden else bool(fb.get('use_other_attributes'))
                ),
                'is_mystery': is_mystery,
                'mystery_revealed': mystery_revealed,
                'awaiting_reveal': awaiting_reveal,
                'bid_timer': (
                    current_player.get_owner_bid_timer_state(try_automatic=True)
                    if hasattr(current_player, 'get_owner_bid_timer_state')
                    else {'enabled': False, 'seconds': 0, 'remaining': 0, 'frozen': False, 'running': False}
                ),
            }

        # ── Teams (strictly scoped to this tournament) ────────────────────
        auctions = env['auction.auction'].sudo().search(
            [('tournament_id', '=', tournament.id)] if tournament else [('id', '=', False)]
        )

        player = current_player if current_player else None

        tier_sold_by_auction = {}
        if player and player.tier_id and auctions:
            for g in env['auction.auction.player'].sudo().read_group(
                [
                    ('auction_id', 'in', auctions.ids),
                    ('player_id.tier_id', '=', player.tier_id.id),
                    ('player_id', '!=', player.id),
                ],
                ['auction_id'],
                ['auction_id'],
            ):
                if g.get('auction_id'):
                    tier_sold_by_auction[g['auction_id'][0]] = g.get('auction_id_count') or 0

        for auc in auctions:
            team = auc.team_id
            if not team:
                continue

            effective_base = self._get_effective_base(auc, player)
            current_bid_val = (player.current_bid or 0) if player else 0
            next_bid_val = self._next_bid(auc, current_bid_val, effective_base)

            # Recompute max_call live using the current player's tier cap so we
            # never rely on a potentially-stale stored value when the auction is
            # in progress.
            live_max_call = auc.get_max_bid_for_team(auc, player)

            # Determine can_bid with a specific reason for the UI.
            can_bid = True
            can_bid_reason = ''

            # Resolve tier minimum bid for the current player
            _tier_base = 0
            _tier_name = ''
            if player and player.tier_id:
                _tier_name = player.tier_id.name or ''
                if auc.tier_limit_ids:
                    _tl_b = auc.tier_limit_ids.filtered(lambda l: l.tier_id.id == player.tier_id.id)
                    _tier_base = (_tl_b[0].base_point if _tl_b and _tl_b[0].base_point > 0
                                  else (auc.base_point or 0))
                else:
                    _tier_base = auc.base_point or 0

            if not player:
                can_bid = False
                can_bid_reason = 'No player on stage'
            elif player.state != 'auction':
                can_bid = False
                can_bid_reason = (
                    'Reveal mystery player first'
                    if (player.tier_id and player.tier_id.mystery and not player.mystery_revealed)
                    else ('Player unsold' if player.state == 'unsold' else 'Player already sold')
                )
            elif auc.remaining_players_count <= 0:
                can_bid = False
                can_bid_reason = 'Squad full'
            elif auc.remaining_points <= 0:
                can_bid = False
                can_bid_reason = 'No budget left'
            elif _tier_base > 0 and auc.remaining_points < _tier_base:
                can_bid = False
                can_bid_reason = 'Purse below %s minimum (%d pts)' % (_tier_name, _tier_base)
            elif live_max_call <= 0:
                can_bid = False
                can_bid_reason = 'Budget reserved for other players'
            elif next_bid_val > live_max_call:
                can_bid = False
                can_bid_reason = 'Max call: %d pts' % live_max_call

            if can_bid and player and player.tier_id:
                block = auc.tier_add_block_reason(
                    player.tier_id.id,
                    exclude_player_ids=[player.id],
                )
                if block:
                    can_bid = False
                    can_bid_reason = block

            result['teams'].append({
                'id': team.id,
                'auction_id': auc.id,
                'name': team.name or '',
                'logo_url': self._pub_img('auction.team', team.id, 'logo') if team.logo else '',
                'remaining_points': auc.remaining_points,
                'total_points': auc.total_point,
                'max_call': live_max_call,
                'next_bid': next_bid_val,
                'effective_base': effective_base,
                'can_bid': can_bid,
                'can_bid_reason': can_bid_reason,
                'remaining_players': auc.remaining_players_count,
                'max_players': auc.max_players or 0,
                'manager': team.manager or '',
                'slabs': [
                    {'from_amount': s.from_amount, 'increment': s.increment}
                    for s in auc.auction_bid_slab_ids.sorted('from_amount', reverse=True)
                ],
            })
            # Top-level slabs — use first auction's slabs (same tournament, same config)
            if not result['slabs'] and auc.auction_bid_slab_ids:
                result['slabs'] = [
                    {'from_amount': s.from_amount, 'increment': s.increment}
                    for s in auc.auction_bid_slab_ids.sorted('from_amount', reverse=True)
                ]

        result['teams'].sort(key=lambda t: ((t.get('name') or '').lower(), t.get('id') or 0))

        # Stuck console: every active team fails tier min/max for this player.
        # Leave for Call Players when Draft/Unsold remain; else Queue Empty.
        if player and player.exists() and player.all_active_teams_tier_blocked():
            player.clear_on_stage()
            result['current_player'] = None
            if not self._any_buyable_remaining(tournament):
                flags = self._tier_lock_resume_flags(tournament)
                result['force_queue_empty'] = flags['force_queue_empty']
                result['queue_empty_url'] = flags['queue_empty_url']
                result['force_call_players'] = flags['force_call_players']
                result['call_players_url'] = flags['call_players_url']
            else:
                result['force_queue_empty'] = False
                result['queue_empty_url'] = ''
                result['force_call_players'] = False
                result['call_players_url'] = ''
        else:
            result['force_queue_empty'] = False
            result['queue_empty_url'] = ''
            result['force_call_players'] = False
            result['call_players_url'] = ''

        # ── Showcase pool (manual number pad / random remaining count) ─────
        pool = []
        if tournament:
            players = env['auction.team.player'].sudo().search(
                [
                    ('tournament_id', '=', tournament.id),
                    ('icon_player', '=', False),
                    ('state', 'in', ('auction', 'sold', 'unsold')),
                ],
                order='sl_no asc, id asc',
            )
            for pl in players:
                is_mys = bool(pl.tier_id and pl.tier_id.mystery)
                # Hide identity for any unrevealed mystery (auction or sold-awaiting)
                hidden = is_mys and not pl.mystery_revealed
                pool.append({
                    'id': pl.id,
                    # Never leak serial for unrevealed mystery (pad / network)
                    'sl_no': 0 if hidden else int(pl.sl_no or 0),
                    'name': '' if hidden else (pl.name or ''),
                    'state': pl.state or 'auction',
                    'is_mystery': is_mys,
                    'mystery_revealed': bool(pl.mystery_revealed),
                })
        result['players'] = pool
        result['remaining_count'] = sum(1 for p in pool if p['state'] == 'auction')
        cp = result.get('current_player') or {}
        result['awaiting_reveal'] = bool(cp.get('awaiting_reveal'))
        if tournament:
            result['stamp_state'] = tournament.stamp_state or None
            result['stamp_expires_at'] = (
                fields.Datetime.to_string(tournament.stamp_expires_at)
                if tournament.stamp_expires_at else None
            )

        return request.make_response(
            json.dumps(result),
            headers=[
                ('Content-Type', 'application/json'),
                ('Cache-Control', 'no-store'),
            ],
        )

    def _block_if_awaiting_mystery_reveal(self, tournament):
        """Block dice / next / call while a sold mystery player awaits Reveal."""
        if not tournament:
            return None
        pending = request.env['auction.team.player'].sudo().search([
            ('is_on_stage', '=', True),
            ('tournament_id', '=', tournament.id),
            ('state', '=', 'sold'),
            ('tier_id.mystery', '=', True),
            ('mystery_revealed', '=', False),
        ], limit=1)
        if pending:
            return {
                'success': False,
                'error': 'Reveal the mystery player before calling the next one',
                'awaiting_reveal': True,
                'player_id': pending.id,
            }
        return None

    # ── Showcase: dice / call player / next player ─────────────────────────

    @http.route('/auction/auctioneer/dice', type='json', auth='user', website=False, csrf=False)
    def auctioneer_dice(self, state='idle', number=0, player_id=None, **kw):
        """Broadcast dice state to projector (idle / rolling / result).

        Mystery results are stored as a **negative** serial so the projector
        shows ``?`` and never leaks the real number in the public dice payload.
        Prefer ``player_id`` on result so the server resolves mystery safely.
        """
        tournament = self._resolve_tournament()
        if not tournament:
            return {'success': False, 'error': 'No tournament found'}
        blocked = self._block_if_awaiting_mystery_reveal(tournament)
        if blocked and (state or '').strip().lower() in ('rolling', 'result'):
            return blocked
        try:
            number = int(number or 0)
        except (TypeError, ValueError):
            number = 0
        state = (state or 'idle').strip().lower()
        if state not in ('idle', 'rolling', 'result'):
            state = 'idle'

        is_mystery = False
        if state == 'result' and player_id:
            try:
                pl = request.env['auction.team.player'].sudo().browse(int(player_id))
            except (TypeError, ValueError):
                pl = None
            if pl and pl.exists() and pl.tournament_id.id == tournament.id:
                number = int(pl.sl_no or 0)
                if pl.tier_id and pl.tier_id.mystery and not pl.mystery_revealed:
                    is_mystery = True
                    number = -number if number else -1

        tournament.sudo().set_dice_state(state, number)
        return {
            'success': True,
            'dice_state': state,
            # Never echo the real serial for mystery rolls
            'dice_result': 0 if is_mystery else abs(number),
            'is_mystery': is_mystery,
        }

    @http.route('/auction/auctioneer/call-player', type='json', auth='user', website=False, csrf=False)
    def auctioneer_call_player(self, player_id, **kw):
        """Bring a player onto stage (manual number pick). Projector follows is_on_stage."""
        tournament = self._resolve_tournament()
        if not tournament:
            return {'success': False, 'error': 'No tournament found'}
        blocked = self._block_if_awaiting_mystery_reveal(tournament)
        if blocked:
            return blocked
        try:
            player_id = int(player_id)
        except (TypeError, ValueError):
            return {'success': False, 'error': 'Invalid player'}

        player = request.env['auction.team.player'].sudo().browse(player_id)
        if not player.exists():
            return {'success': False, 'error': 'Player not found'}
        if player.tournament_id.id != tournament.id:
            return {'success': False, 'error': 'Player is not in this tournament'}
        if player.state not in ('auction',):
            return {
                'success': False,
                'error': 'Player is already %s' % (player.state or 'unavailable'),
            }

        # Clear leftover live bid on whoever was previously on stage
        prev = request.env['auction.team.player'].sudo().search([
            ('is_on_stage', '=', True),
            ('tournament_id', '=', tournament.id),
            ('id', '!=', player.id),
        ])
        if prev:
            prev.write({
                'current_bid': 0,
                'current_bid_team_id': False,
                'is_on_stage': False,
            })

        if player.all_active_teams_tier_blocked():
            player.clear_on_stage()
            if not self._any_buyable_remaining(tournament):
                flags = self._tier_lock_resume_flags(tournament)
                return {
                    'success': False,
                    'error': (
                        'No team can bid on this player under current tier min/max rules. '
                        + (
                            'Opening Call Players so you can load the next tier…'
                            if flags['call_players'] else
                            'Opening Auction Queue Empty…'
                        )
                    ),
                    'force_queue_empty': flags['force_queue_empty'],
                    'queue_empty_url': flags['queue_empty_url'],
                    'force_call_players': flags['force_call_players'],
                    'call_players_url': flags['call_players_url'],
                }
            return {
                'success': False,
                'error': (
                    'No team can bid on this player under current tier min/max rules. '
                    'Pick another player.'
                ),
            }

        player.action_set_on_stage()
        # Hide dice overlay on projector once a player is called
        tournament.sudo().set_dice_state('idle', 0)

        is_mystery = bool(player.tier_id and player.tier_id.mystery)
        return {
            'success': True,
            'player_id': player.id,
            'sl_no': '?' if is_mystery else int(player.sl_no or 0),
            'name': 'Mystery Player' if is_mystery else (player.name or ''),
            'is_mystery': is_mystery,
        }

    @http.route('/auction/auctioneer/next-player', type='json', auth='user', website=False, csrf=False)
    def auctioneer_next_player(self, **kw):
        """Random/linear next player onto stage — projector picks up via is_on_stage."""
        tournament = self._resolve_tournament()
        if not tournament:
            return {'success': False, 'error': 'No tournament found'}
        blocked = self._block_if_awaiting_mystery_reveal(tournament)
        if blocked:
            return blocked

        Player = request.env['auction.team.player'].sudo()
        current = Player.search([
            ('is_on_stage', '=', True),
            ('tournament_id', '=', tournament.id),
        ], limit=1)
        exclude_id = current.id if current else 0

        if current:
            current.write({
                'current_bid': 0,
                'current_bid_team_id': False,
                'is_on_stage': False,
            })

        nxt = Player.get_random_player(
            exclude_id=exclude_id,
            tournament_id=tournament,
            commit_stage=True,
        )
        if not nxt:
            remaining = Player.search_count([
                ('tournament_id', '=', tournament.id),
                ('state', '=', 'auction'),
            ] + Player._auction_candidate_domain())
            flags = self._tier_lock_resume_flags(tournament)
            # Stuck In-Auction players, or Draft/Unsold still available to call.
            if remaining or flags['call_players']:
                return {
                    'success': False,
                    'error': (
                        'No remaining In-Auction players can be bought under current '
                        'tier min/max rules. '
                        + (
                            'Opening Call Players so you can load the next tier…'
                            if flags['call_players'] else
                            'Opening Auction Queue Empty…'
                        )
                    ),
                    'force_queue_empty': flags['force_queue_empty'],
                    'queue_empty_url': flags['queue_empty_url'],
                    'force_call_players': flags['force_call_players'],
                    'call_players_url': flags['call_players_url'],
                }
            return {'success': False, 'error': 'No players left in the auction pool'}

        tournament.sudo().set_dice_state('idle', 0)
        is_mystery = bool(nxt.tier_id and nxt.tier_id.mystery)
        return {
            'success': True,
            'player_id': nxt.id,
            'sl_no': '?' if is_mystery else int(nxt.sl_no or 0),
            'name': 'Mystery Player' if is_mystery else (nxt.name or ''),
            'is_mystery': is_mystery,
        }

    @http.route('/auction/auctioneer/reveal-mystery', type='json', auth='user', website=False, csrf=False)
    def auctioneer_reveal_mystery(self, player_id=None, **kw):
        """Reveal a sold mystery player's identity on console + projector."""
        tournament = self._resolve_tournament()
        if not tournament:
            return {'success': False, 'error': 'No tournament found'}

        Player = request.env['auction.team.player'].sudo()
        player = None
        if player_id:
            try:
                player = Player.browse(int(player_id))
            except (TypeError, ValueError):
                player = None
        if not player or not player.exists():
            player = Player.search([
                ('is_on_stage', '=', True),
                ('tournament_id', '=', tournament.id),
                ('state', '=', 'sold'),
                ('tier_id.mystery', '=', True),
                ('mystery_revealed', '=', False),
            ], limit=1)
        if not player or not player.exists():
            return {'success': False, 'error': 'No mystery player awaiting reveal'}
        if player.tournament_id.id != tournament.id:
            return {'success': False, 'error': 'Player is not in this tournament'}

        result = Player.action_reveal_mystery(player.id)
        if result.get('success'):
            result['photo_url'] = (
                self._pub_img('auction.team.player', player.id, 'photo')
                if player.photo else ''
            )
            result['sl_no'] = int(player.sl_no or 0)
            result['awaiting_reveal'] = False
        return result

    # ── Place bid ──────────────────────────────────────────────────────────

    @http.route('/auction/auctioneer/place-bid', type='json', auth='user', website=False, csrf=False)
    def place_bid(self, player_id, team_id, bid_amount, **kw):
        """Record a live bid for the current player."""
        if not self._is_auctioneer():
            return {'success': False, 'error': 'Only auctioneers can place live bids'}
        env = request.env
        player = env['auction.team.player'].sudo().browse(int(player_id))
        if not player.exists() or not player.is_on_stage or player.state != 'auction':
            return {'success': False, 'error': 'Player is not currently available for bidding'}

        auction = env['auction.auction'].sudo().search(
            [('team_id', '=', int(team_id))], limit=1
        )
        if not auction:
            return {'success': False, 'error': 'Team not found in auction'}

        bid_amount = int(bid_amount)
        effective_base = self._get_effective_base(auction, player)

        if bid_amount < effective_base:
            return {'success': False, 'error': 'Bid is below the minimum base price of %d' % effective_base}

        # Guard: purse must cover the tier's minimum before going further
        if player.tier_id and auction.tier_limit_ids:
            _tl_base = auction.tier_limit_ids.filtered(lambda l: l.tier_id.id == player.tier_id.id)
            _tier_min = (_tl_base[0].base_point if _tl_base and _tl_base[0].base_point > 0
                         else (auction.base_point or 0))
            if _tier_min > 0 and auction.remaining_points < _tier_min:
                return {
                    'success': False,
                    'error': 'Insufficient purse for "%s" tier (requires %d pts, team has %d pts).' % (
                        player.tier_id.name, _tier_min, auction.remaining_points
                    ),
                }

        effective_max_call = auction.get_max_bid_for_team(auction, player)
        if bid_amount > effective_max_call:
            return {
                'success': False,
                'error': 'Bid of %d exceeds max call of %d for this team' % (bid_amount, effective_max_call),
            }

        if player.tier_id:
            block = auction.tier_add_block_reason(
                player.tier_id.id,
                exclude_player_ids=[player.id],
            )
            if block:
                return {
                    'success': False,
                    'error': '%s cannot bid on "%s": %s' % (
                        auction.team_id.name, player.tier_id.name, block
                    ),
                }

        player.sudo().write({
            'current_bid': bid_amount,
            'current_bid_team_id': int(team_id),
        })
        # Display auction and Roll Call both post here. Restart the owner window
        # back to the full tournament seconds; do not add onto the time left.
        if hasattr(player, '_restart_owner_bid_window'):
            player._restart_owner_bid_window()

        return {
            'success': True,
            'current_bid': bid_amount,
            'team_name': auction.team_id.name,
        }

    # ── Locked bid info (for sell modal auto-fill) ────────────────────────

    @http.route('/auction/auctioneer/locked-bid', type='http', auth='user', website=False, csrf=False)
    def locked_bid_info(self, **kw):
        """Return current_bid + current_bid_team_id for the player currently on stage."""
        tournament = self._resolve_tournament()
        t_id = tournament.id if tournament else False
        player = request.env['auction.team.player'].sudo().search(
            [('is_on_stage', '=', True), ('tournament_id', '=', t_id)], limit=1
        )
        if not player or not player.current_bid or not player.current_bid_team_id:
            return request.make_response(
                json.dumps({'current_bid': 0, 'current_bid_team_id': None}),
                headers=[('Content-Type', 'application/json')]
            )
        return request.make_response(
            json.dumps({
                'current_bid': player.current_bid,
                'current_bid_team_id': player.current_bid_team_id.id,
            }),
            headers=[('Content-Type', 'application/json')]
        )

    # ── Reset bid ──────────────────────────────────────────────────────────

    @http.route('/auction/auctioneer/reset-bid', type='json', auth='user', website=False, csrf=False)
    def reset_bid(self, player_id, **kw):
        """Reset the current live bid for the player."""
        player = request.env['auction.team.player'].sudo().browse(int(player_id))
        if not player.exists():
            return {'success': False, 'error': 'Player not found'}

        player.sudo().write({'current_bid': 0, 'current_bid_team_id': False})
        return {'success': True}

    # ── Mark unsold ────────────────────────────────────────────────────────

    @http.route('/auction/auctioneer/mark-unsold', type='json', auth='user', website=False, csrf=False)
    def mark_unsold(self, player_id, **kw):
        """Mark the staged player as unsold and clear any live bid."""
        env = request.env
        player = env['auction.team.player'].sudo().browse(int(player_id))
        if not player.exists():
            return {'success': False, 'error': 'Player not found'}
        if player.state != 'auction':
            return {'success': False, 'error': 'Player is not currently in auction'}

        result = player.action_unsold()
        if not result or not result.get('success'):
            return result or {'success': False, 'error': 'Failed to mark unsold'}

        # Clear live bid; keep on stage so projector can show UNSOLD stamp
        player.sudo().write({
            'current_bid': 0,
            'current_bid_team_id': False,
            'is_on_stage': True,
        })
        return {
            'success': True,
            'player_name': player.name,
            'display_seconds': result.get('display_seconds', 5),
        }

    # ── Finalize (sell) ────────────────────────────────────────────────────

    @http.route('/auction/auctioneer/finalize-bid', type='json', auth='user', website=False, csrf=False)
    def finalize_bid(self, player_id, **kw):
        """Sell the player, then clear stage so console/projector wait for next call."""
        env = request.env
        player = env['auction.team.player'].sudo().browse(int(player_id))

        if not player.exists():
            return {'success': False, 'error': 'Player not found'}
        if not player.current_bid or not player.current_bid_team_id:
            return {'success': False, 'error': 'No bid has been placed yet'}

        result = env['auction.team.player'].sudo().action_sell_from_web(
            player.id,
            player.current_bid_team_id.id,
            player.current_bid,
        )

        if result.get('success'):
            is_mystery = bool(player.tier_id and player.tier_id.mystery)
            # Clear live bid always. Keep mystery sold on stage until Reveal so
            # dice / next / numbers stay locked and the Reveal button can show.
            vals = {
                'current_bid': 0,
                'current_bid_team_id': False,
            }
            if is_mystery and not player.mystery_revealed:
                vals['is_on_stage'] = True
                result['awaiting_reveal'] = True
                result['is_mystery'] = True
                result['player_name'] = 'Mystery Player'
            else:
                vals['is_on_stage'] = False
                result['awaiting_reveal'] = False
            player.sudo().write(vals)
            result['cleared_stage'] = not vals.get('is_on_stage', False)

        return result

    # ── Correct live bid (auctioneer override) ────────────────────────────

    @http.route('/auction/auctioneer/correct-bid', type='json', auth='user', website=False, csrf=False)
    def correct_bid(self, new_bid, **kw):
        """Override the current live bid value without changing the leading team."""
        try:
            new_bid = int(new_bid)
        except (TypeError, ValueError):
            return {'success': False, 'error': 'Invalid bid value'}
        if new_bid <= 0:
            return {'success': False, 'error': 'Bid must be greater than 0'}

        tournament = self._resolve_tournament()
        t_id = tournament.id if tournament else False
        player = request.env['auction.team.player'].sudo().search(
            [('is_on_stage', '=', True), ('tournament_id', '=', t_id)], limit=1
        )
        if not player:
            return {'success': False, 'error': 'No player is currently on stage'}
        if not player.current_bid_team_id:
            return {'success': False, 'error': 'No bid has been placed yet — cannot correct'}

        player.sudo().write({'current_bid': new_bid})
        return {
            'success': True,
            'current_bid': new_bid,
            'team_name': player.current_bid_team_id.name,
        }
