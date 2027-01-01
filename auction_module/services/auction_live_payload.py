# -*- coding: utf-8 -*-
##############################################################################
#
#  AuctionChamp - Professional Sports Auction Management Platform
#
#  Copyright (c) 2026 AuctionChamp.
#  All Rights Reserved.
#
##############################################################################
"""Env-parameterized builders for the public live poll payloads.

Reuses projector/live-board/balance/registration-roster logic from the HTTP
controllers without binding to ``request.env``, so postcommit rebuilds can
run on a fresh cursor.
"""
import json
import logging
import time
from datetime import datetime

import pytz

from odoo import fields

_logger = logging.getLogger(__name__)


def _stamp_iso(tournament):
    return _dt_iso(tournament.stamp_expires_at if tournament else None)


def _celebration_iso(tournament):
    return _dt_iso(tournament.celebration_until if tournament else None)


def _dt_iso(value):
    if not value:
        return None
    try:
        return fields.Datetime.to_string(value)
    except Exception:
        return str(value)


def _helpers():
    from odoo.addons.auction_module.controllers import main as ctrl
    return ctrl


def _write_date_ver(write_date):
    if not write_date:
        return ''
    if hasattr(write_date, 'timestamp'):
        try:
            return str(int(write_date.timestamp()))
        except Exception:
            pass
    try:
        return str(int(fields.Datetime.from_string(write_date).timestamp()))
    except Exception:
        return str(write_date).replace(' ', 'T')


def _has_binary(record, field_name):
    """True if Binary field is set, without loading attachment bytes."""
    if not record:
        return False
    try:
        return bool(record.with_context(bin_size=True)[field_name])
    except Exception:
        return False


def _public_img_url(db_name, model, record_id, field, write_date=None, sz=''):
    url = '/%s/auction/public/image/%s/%d/%s' % (db_name, model, record_id, field)
    qs = []
    ver = _write_date_ver(write_date)
    if ver:
        qs.append('v=%s' % ver)
    if sz:
        qs.append('sz=%s' % sz)
    if qs:
        url += '?' + '&'.join(qs)
    return url


def build_live_board_payload(env, tournament, db_name):
    """Public live-board JSON dict. Extra ``seq`` / ``stamp_expires_at`` are additive."""
    ctrl = _helpers()
    def pub_img(model, record_id, field, write_date=None, sz=''):
        return _public_img_url(db_name, model, record_id, field, write_date, sz=sz)
    result = {
        'tournament': {},
        'current_player': None,
        'sold_info': None,
        'recent_history': [],
        'top_players': [],
        'teams': [],
        'theme': 'vanilla',
        'no_auction': True,
        'break_time': False,
        'break_ends_at': 0,
        'advertisers': [],
        'stats': {},
        'wait_phase': {},
    }
    if tournament:
        result['theme'] = tournament.player_display_template or 'vanilla'
        result['break_time'] = tournament.break_time_active
        result['break_ends_at'] = tournament._break_ends_at_ms()
        result['advertisers'] = [
            {
                'id': ad.id,
                'name': ad.name or '',
                'image_url': pub_img('auction.advertiser', ad.id, 'image', ad.write_date),
            }
            for ad in tournament.advertiser_ids if _has_binary(ad, 'image')
        ]
        result['tournament'] = {
            'name': tournament.name or '',
            'description': tournament.description or '',
            'logo_url': pub_img('auction.tournament', tournament.id, 'logo', tournament.write_date) if _has_binary(tournament, 'logo') else '',
            'tournament_type': tournament.tournament_type or 'cricket',
            'live_bid_sound': bool(tournament.live_bid_sound),
            'sold_coin_sound': bool(tournament.sold_coin_sound),
        }
        result['live_bid_sound'] = bool(tournament.live_bid_sound)
        result['sold_coin_sound'] = bool(tournament.sold_coin_sound)
        result['tournament_type'] = tournament.tournament_type or 'cricket'

    stamp_player = None
    now_dt = fields.Datetime.now()
    if tournament.stamp_expires_at and tournament.stamp_expires_at > now_dt and tournament.stamp_player_id:
        stamp_player = tournament.stamp_player_id

    on_stage = env['auction.team.player'].sudo().search([
        ('is_on_stage', '=', True),
        ('tournament_id', '=', tournament.id),
    ], limit=1)
    if on_stage and on_stage._kept_out_of_auction():
        on_stage = on_stage.browse()
    # Match projector: a new auction player on stage wins over a stale SOLD/UNSOLD
    # stamp from the previous player. Otherwise the live board stays on the sold
    # face until the next sale even after the operator calls the next player.
    current_player = None
    # A player in auction is being bid on. A previous SOLD/UNSOLD stamp must
    # not replace them or mark them sold.
    if on_stage and on_stage.state == 'auction':
        current_player = on_stage
    elif stamp_player:
        current_player = stamp_player
    elif on_stage:
        current_player = on_stage

    if current_player:
        result['no_auction'] = False
        base_price = 0
        auctions_all = env['auction.auction'].sudo().search(
            [('tournament_id', '=', tournament.id)]
        )
        for auc in auctions_all:
            base = auc.base_point or 0
            if current_player.tier_id and auc.tier_limit_ids:
                tl = auc.tier_limit_ids.filtered(
                    lambda l: l.tier_id.id == current_player.tier_id.id
                )
                if tl and tl[0].base_point > 0:
                    base = tl[0].base_point
            if base > base_price:
                base_price = base
        # bin_size: do not pull the full binary into the snapshot rebuild.
        # Full photo (no sz=pj): the resized stage URL was hanging on live board.
        has_photo = _has_binary(current_player, 'photo')
        result['current_player'] = {
            'id': current_player.id,
            'name': current_player.name or '',
            'photo_url': pub_img('auction.team.player', current_player.id, 'photo', current_player.write_date) if has_photo else '',
            'role': current_player.role or '',
            'current_team': current_player.current_team or '',
            'tier_name': current_player.tier_id.name if current_player.tier_id else '',
            'tier_color': current_player.tier_color or '#2252b5',
            'state': current_player.state,
            'sl_no': current_player.sl_no or 0,
            'icon_player': current_player.icon_player,
            'base_price': base_price,
            'batting_style': current_player.batting_style or '',
            'bowling_style': current_player.bowling_style or '',
            'is_mystery': bool(current_player.tier_id and current_player.tier_id.mystery),
            'mystery_revealed': bool(current_player.mystery_revealed),
            'current_bid': 0,
            'current_bid_team': None,
        }
        result['current_player'].update(ctrl._football_display_payload(current_player))
        # Embed live bid in :lb so Redis HIT / SSE do not depend on auctioneer
        # Odoo route injection.
        if (
            current_player.state == 'auction'
            and hasattr(current_player, 'current_bid')
            and current_player.current_bid
        ):
            result['current_player']['current_bid'] = int(current_player.current_bid or 0)
            cteam = getattr(current_player, 'current_bid_team_id', False)
            if cteam:
                result['current_player']['current_bid_team'] = {
                    'id': cteam.id,
                    'name': cteam.name or '',
                    'logo_url': pub_img('auction.team', cteam.id, 'logo', cteam.write_date) if _has_binary(cteam, 'logo') else '',
                }
        if (result['current_player']['is_mystery']
                and not result['current_player']['mystery_revealed']):
            result['current_player'].update({
                'name': 'Mystery Player?',
                'photo_url': '/auction_module/static/img/default_icon.png',
                'role': '',
                'tier_name': '',
                'sl_no': 0,
                'icon_player': False,
                'batting_style': '',
                'bowling_style': '',
                'dominant_position': '',
                'preferred_foot': '',
                'secondary_positions': '',
                'age': '',
                'use_other_attributes': False,
                'other_attributes': [],
                'playing_styles': [],
                'strengths': [],
                'kabaddi_role': '',
                'previous_club': '',
                'current_team': '',
                'current_bid': 0,
                'current_bid_team': None,
            })
        if current_player.state in ('sold', 'unsold'):
            if tournament and tournament.stamp_state in ('sold', 'unsold'):
                result['current_player']['state'] = tournament.stamp_state
            if current_player.state == 'sold' and current_player.assigned_team_id:
                auc_line = env['auction.auction.player'].sudo().search(
                    [('player_id', '=', current_player.id)], limit=1
                )
                team = current_player.assigned_team_id
                sold_points = auc_line.points if auc_line else 0
                team_logo = pub_img('auction.team', team.id, 'logo', team.write_date) if _has_binary(team, 'logo') else ''
                result['sold_info'] = {
                    'team_name': team.name or '',
                    'team_logo_url': team_logo,
                    'amount': sold_points,
                }
                result['current_player']['sold_points'] = sold_points
                result['current_player']['current_bid_team'] = {
                    'id': team.id,
                    'name': team.name or '',
                    'logo_url': team_logo,
                }

    history = env['auction.history'].sudo().search(
        [('tournament_id', '=', tournament.id)], order='create_date desc', limit=5
    )
    hidden_mystery = env['auction.team.player'].sudo().search([
        ('tournament_id', '=', tournament.id),
        ('tier_id.mystery', '=', True),
        ('mystery_revealed', '=', False),
        ('state', '=', 'sold'),
    ])
    hidden_names = {p.name for p in hidden_mystery if p.name}
    recent_history = []
    for rec in history:
        msg = rec.message or ''
        photo_url = pub_img('auction.history', rec.id, 'player_photo', rec.write_date, 'bs') if _has_binary(rec, 'player_photo') else ''
        p = rec.player_id
        must_hide = (
            (p and p.tier_id and p.tier_id.mystery and not p.mystery_revealed)
            or any(n in msg for n in hidden_names)
        )
        if must_hide:
            for n in hidden_names:
                if n and n in msg:
                    msg = msg.replace(n, '???', 1)
            if p and p.name and p.name in msg:
                msg = msg.replace(p.name, '???', 1)
            photo_url = '/auction_module/static/img/default_icon.png'
        recent_history.append({
            'message': msg,
            'team_logo_url': pub_img('auction.team', rec.team_id.id, 'logo', rec.team_id.write_date) if rec.team_id and _has_binary(rec.team_id, 'logo') else '',
            'player_photo_url': photo_url,
            'timestamp': rec.create_date.replace(tzinfo=pytz.utc).astimezone(pytz.timezone('Asia/Kolkata')).strftime('%I:%M %p') if rec.create_date else '',
        })
    result['recent_history'] = recent_history

    top_sold = env['auction.auction.player'].sudo().search(
        [('auction_id.tournament_id', '=', tournament.id)], order='points desc', limit=5
    )
    top_players = []
    for idx, rec in enumerate(top_sold):
        p = rec.player_id
        name = p.name or '' if p else ''
        photo = pub_img('auction.team.player', p.id, 'photo', p.write_date, 'bs') if p and _has_binary(p, 'photo') else ''
        role = p.role or '' if p else ''
        if p and p.tier_id and p.tier_id.mystery and not p.mystery_revealed:
            name = '???'
            photo = '/auction_module/static/img/default_icon.png'
            role = '???'
        top_players.append({
            'rank': idx + 1,
            'player_name': name,
            'player_photo_url': photo,
            'role': role,
            'team_name': rec.auction_id.team_id.name if rec.auction_id and rec.auction_id.team_id else '',
            'team_logo_url': pub_img('auction.team', rec.auction_id.team_id.id, 'logo', rec.auction_id.team_id.write_date) if rec.auction_id and rec.auction_id.team_id and _has_binary(rec.auction_id.team_id, 'logo') else '',
            'points': rec.points,
        })
    result['top_players'] = top_players

    is_football = (tournament.tournament_type == 'football')
    auctions = env['auction.auction'].sudo().search(
        [('tournament_id', '=', tournament.id)]
    )
    auctions.mapped('player_ids.player_id.tier_id')
    auctions.mapped('player_ids.player_id.dominant_position_id')
    for auc in auctions:
        team = auc.team_id
        if team:
            players_payload = []
            for line in auc.player_ids:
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
                    'photo_url': pub_img('auction.team.player', p.id, 'photo', p.write_date, 'bs') if _has_binary(p, 'photo') else '',
                    'role': p.role or '',
                    'position_code': pos_code,
                    'position_name': pos_name,
                    'points': line.points,
                }
                if (p.tier_id and p.tier_id.mystery and not p.mystery_revealed):
                    entry.update({
                        'name': '???',
                        'photo_url': '/auction_module/static/img/default_icon.png',
                        'role': '???',
                        'position_code': '?',
                        'position_name': '???',
                    })
                players_payload.append(entry)
            result['teams'].append({
                'id': team.id,
                'name': team.name or '',
                'logo_url': pub_img('auction.team', team.id, 'logo', team.write_date) if _has_binary(team, 'logo') else '',
                'remaining_points': auc.remaining_points,
                'manager': team.manager or '',
                'players': players_payload,
            })

    counts = ctrl._pj_player_state_counts(tournament, env=env)
    result['stats'] = {
        'in_auction': counts['auction'],
        'sold': counts['sold'],
        'unsold': counts['unsold'],
        'total': sum(counts.values()),
    }
    result['wait_phase'] = ctrl._pj_wait_phase(tournament, audience='viewers', env=env)
    result['stamp_expires_at'] = _stamp_iso(tournament)
    shown = (result.get('current_player') or {}).get('state')
    # Keep the stamp only while that sold/unsold player is the one on screen.
    if shown in ('sold', 'unsold'):
        result['stamp_state'] = (tournament.stamp_state if tournament else None) or shown
    else:
        result['stamp_state'] = None
    result['live_board_active'] = bool(tournament.live_board_active) if tournament else False
    return result


# The highest-bid crown starts once five players have been called.
_HIGHEST_BID_MIN_PLAYERS = 5


def _projector_highest_bid(env, tournament, player, sold_points, shown_state):
    """True when this sold player holds the top price so far.

    Players marked sold or unsold count as called. The crown stays off
    until the fifth call, then appears when this sale is at least as
    high as every other sale in the tournament.
    """
    if not tournament or not player or shown_state != 'sold':
        return False
    try:
        amount = int(sold_points or 0)
    except (TypeError, ValueError):
        amount = 0
    if amount <= 0:
        return False
    called = env['auction.team.player'].sudo().search_count([
        ('tournament_id', '=', tournament.id),
        ('state', 'in', ('sold', 'unsold')),
    ])
    if called < _HIGHEST_BID_MIN_PLAYERS:
        return False
    top = env['auction.auction.player'].sudo().search([
        ('auction_id.tournament_id', '=', tournament.id),
        ('player_id', '!=', player.id),
    ], order='points desc', limit=1)
    other_max = int(top.points or 0) if top else 0
    return amount >= other_max


def build_projector_payload(env, tournament, db_name):
    """Projector JSON dict (type='json' route). Additive seq/stamp keys only."""
    ctrl = _helpers()
    now_dt = datetime.now(pytz.utc).replace(tzinfo=None)
    boards = ctrl._pj_boards(tournament, db_name, env=env)
    player = None
    state_override = None
    stamp_player = None
    if (tournament and tournament.stamp_expires_at
            and tournament.stamp_expires_at > now_dt
            and tournament.stamp_player_id):
        stamp_player = tournament.stamp_player_id

    domain = [('is_on_stage', '=', True)]
    if tournament:
        domain.append(('tournament_id', '=', tournament.id))
    on_stage = env['auction.team.player'].sudo().search(domain, limit=1)

    dice_state = tournament.dice_state if tournament else 'idle'
    raw_dice = int(tournament.dice_result or 0) if tournament else 0
    dice_mystery = raw_dice < 0
    lookup_sl = abs(raw_dice) if raw_dice else 0
    dice_result = 0 if dice_mystery else lookup_sl
    if tournament and lookup_sl and not dice_mystery:
        dice_player = env['auction.team.player'].sudo().search([
            ('tournament_id', '=', tournament.id),
            ('sl_no', '=', lookup_sl),
        ], limit=1)
        if (dice_player and dice_player.tier_id and dice_player.tier_id.mystery
                and not dice_player.mystery_revealed):
            dice_mystery = True
            dice_result = 0
    dice_payload = {
        'state': dice_state or 'idle',
        'result': dice_result,
        'is_mystery': dice_mystery,
    }

    def _idle():
        return {
            'player': None,
            'dice': dice_payload,
            'progress': ctrl._pj_progress(tournament, env=env),
            'wait_phase': ctrl._pj_wait_phase(tournament, env=env),
            'teams': ctrl._pj_teams(tournament, db_name, env=env, player_on_stage=on_stage),
            'recent_bids': ctrl._pj_recent_bids(tournament, db_name, env=env),
            'recent_results': ctrl._pj_recent_results(tournament, db_name, env=env),
            'highest_sale': ctrl._pj_highest_sale(tournament, db_name, env=env),
            'top_purse': ctrl._pj_top_purse(tournament, env=env),
            'auction_meta': ctrl._pj_auction_meta(tournament),
            'break_time': bool(tournament and tournament.break_time_active),
            'live_bid_sound': bool(tournament and tournament.live_bid_sound),
            'sold_coin_sound': bool(tournament and tournament.sold_coin_sound),
            'advertisers': ctrl._pj_advertisers(tournament, db_name),
            'boards': boards,
            'stamp_expires_at': _stamp_iso(tournament),
            'celebration_until': _celebration_iso(tournament),
            'stamp_state': (tournament.stamp_state if tournament else None) or None,
            'next_photo_urls': ctrl._pj_next_photo_urls(
                tournament, db_name, on_stage, env=env,
            ),
        }

    if dice_state == 'rolling':
        return _idle()

    if on_stage and on_stage.state == 'auction':
        player = on_stage
        state_override = None
    elif stamp_player:
        player = stamp_player
        state_override = tournament.stamp_state
    elif on_stage:
        player = on_stage
    if not player:
        return _idle()

    photo = ''
    photo_url = ''
    if _has_binary(player, 'photo'):
        photo_url = ctrl._pj_player_photo_url(db_name, player, env=env)
        photo = ''
    team_logo = ''
    team_logo_url = ''
    team_name = ''
    if player.assigned_team_id:
        team_name = player.assigned_team_id.name or ''
        if _has_binary(player.assigned_team_id, 'logo'):
            team_logo_url = '/%s/auction/public/image/auction.team/%d/logo' % (
                db_name, player.assigned_team_id.id)
    sold_points = 0
    if player.state == 'sold':
        auction_line = env['auction.auction.player'].sudo().search(
            [('player_id', '=', player.id)], limit=1)
        sold_points = auction_line.points if auction_line else 0
    is_mystery = bool(player.tier_id and player.tier_id.mystery)
    mystery_revealed = bool(player.mystery_revealed)
    player_payload = {
        'id': player.id,
        'sl_no': player.sl_no or '',
        'name': player.name or '',
        'role': player.role or '',
        'current_team': player.current_team or '',
        'batting_style': player.batting_style or '',
        'bowling_style': player.bowling_style or '',
        'photo': photo,
        'photo_url': photo_url,
        'tier_name': player.tier_id.name if player.tier_id else '',
        'tier_color': player.tier_color or '#3498db',
        'base_price': player.effective_base_price or player.base_price or 0,
        'sold_points': sold_points,
        'state': state_override or player.state,
        'team_name': team_name,
        'team_logo': team_logo,
        'team_logo_url': team_logo_url,
        'is_mystery': is_mystery,
        'mystery_revealed': mystery_revealed,
    }
    player_payload['highest_bid'] = _projector_highest_bid(
        env, tournament, player, sold_points, state_override or player.state,
    )
    player_payload.update(ctrl._football_display_payload(player))
    if is_mystery and not mystery_revealed:
        player_payload.update({
            'name': 'Mystery Player',
            'role': '???',
            'sl_no': '?',
            'photo': '',
            'photo_url': '/auction_module/static/img/default_icon.png',
            'tier_name': '',
            'tier_color': '',
            'batting_style': '',
            'bowling_style': '',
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
            'kabaddi_role': '',
            'previous_club': '',
            'current_team': '',
        })
    leading_team_id = None
    if player.assigned_team_id and (state_override or player.state) == 'sold':
        leading_team_id = player.assigned_team_id.id
        if not player_payload.get('current_bid_team'):
            player_payload['current_bid_team'] = {
                'id': player.assigned_team_id.id,
                'name': team_name,
                'logo_url': team_logo_url,
            }
    masked = is_mystery and not mystery_revealed
    player_payload['icon_player'] = False if masked else bool(getattr(player, 'icon_player', False))
    jersey = '' if masked else str(getattr(player, 'jersy_number', '') or '').strip()
    player_payload['jersey'] = jersey
    if hasattr(player, 'current_bid') and player.current_bid:
        player_payload['current_bid'] = int(player.current_bid or 0)
        cteam = getattr(player, 'current_bid_team_id', False)
        if cteam:
            player_payload['current_bid_team'] = {
                'id': cteam.id,
                'name': cteam.name or '',
                'logo_url': (
                    '/%s/auction/public/image/auction.team/%d/logo' % (db_name, cteam.id)
                    if _has_binary(cteam, 'logo') else ''
                ),
            }
    return {
        'player': player_payload,
        'dice': dice_payload,
        'progress': ctrl._pj_progress(tournament, current_player=player, env=env),
        'wait_phase': ctrl._pj_wait_phase(tournament, env=env),
        'teams': ctrl._pj_teams(tournament, db_name, leading_team_id=leading_team_id, env=env, player_on_stage=on_stage),
        'recent_bids': ctrl._pj_recent_bids(tournament, db_name, player=player, env=env),
        'recent_results': ctrl._pj_recent_results(tournament, db_name, env=env),
        'highest_sale': ctrl._pj_highest_sale(tournament, db_name, env=env),
        'top_purse': ctrl._pj_top_purse(tournament, env=env),
        'auction_meta': ctrl._pj_auction_meta(tournament),
        'break_time': bool(tournament and tournament.break_time_active),
        'live_bid_sound': bool(tournament and tournament.live_bid_sound),
        'sold_coin_sound': bool(tournament and tournament.sold_coin_sound),
        'advertisers': ctrl._pj_advertisers(tournament, db_name),
        'boards': boards,
        'stamp_expires_at': _stamp_iso(tournament),
        'celebration_until': _celebration_iso(tournament),
        'stamp_state': (
            (state_override or player.state)
            if (state_override or player.state) in ('sold', 'unsold')
            else None
        ),
        'next_photo_urls': ctrl._pj_next_photo_urls(
            tournament, db_name, player, env=env,
        ),
    }


def build_balance_live_player(env, tournament, on_stage, db_name):
    """Player for the Bid Summary "Now bidding" strip.

    Matches live-board priority: an in-auction player on stage wins; otherwise
    a still-valid SOLD/UNSOLD stamp is shown. Mystery players stay masked until
    revealed. Returns ``None`` when nothing should be displayed.
    """
    stamp_player = None
    stamp_state = None
    now_dt = fields.Datetime.now()
    if (
        tournament
        and tournament.stamp_expires_at
        and tournament.stamp_expires_at > now_dt
        and tournament.stamp_player_id
        and tournament.stamp_state in ('sold', 'unsold')
    ):
        stamp_player = tournament.stamp_player_id
        stamp_state = tournament.stamp_state

    player = None
    state = None
    if on_stage and on_stage.state == 'auction' and not on_stage._kept_out_of_auction():
        player = on_stage
        state = 'auction'
    elif stamp_player:
        player = stamp_player
        state = stamp_state
    elif on_stage and not on_stage._kept_out_of_auction():
        player = on_stage
        state = on_stage.state if on_stage.state in ('sold', 'unsold', 'auction') else None

    if not player or not state:
        return None

    mystery = bool(
        player.tier_id and player.tier_id.mystery and not player.mystery_revealed
    )
    base_price = player.effective_base_price or player.base_price or 0
    # current_bid* come from the auctioneer add-on; tolerate it being absent.
    bid = int(getattr(player, 'current_bid', 0) or 0)
    bid_team = getattr(player, 'current_bid_team_id', False) if bid else False
    sold_points = 0
    sold_team = None

    if state == 'sold':
        auc_line = env['auction.auction.player'].sudo().search(
            [('player_id', '=', player.id)], limit=1
        )
        sold_points = int(auc_line.points or 0) if auc_line else bid
        team = player.assigned_team_id or (bid_team if bid_team else False)
        if team:
            sold_team = {
                'id': team.id,
                'name': team.name or '',
                'logo_url': (
                    _public_img_url(
                        db_name, 'auction.team', team.id, 'logo',
                        team.write_date,
                    ) if _has_binary(team, 'logo') else ''
                ),
            }
        bid = sold_points or bid
        bid_team = False

    return {
        'id': player.id,
        'state': state,
        'sl_no': 0 if mystery else (player.sl_no or 0),
        'name': 'Mystery Player?' if mystery else (player.name or ''),
        'role': '' if mystery else (player.role or ''),
        'tier_name': '' if mystery else (
            player.tier_id.name if player.tier_id else ''
        ),
        'photo_url': (
            '/auction_module/static/img/default_icon.png' if mystery
            else (
                _public_img_url(
                    db_name, 'auction.team.player', player.id, 'photo',
                    player.write_date, sz='sq',
                ) if _has_binary(player, 'photo') else ''
            )
        ),
        'base_price': base_price,
        'current_bid': bid if state == 'auction' else sold_points or bid,
        'bid_team': {
            'id': bid_team.id,
            'name': bid_team.name or '',
            'logo_url': (
                _public_img_url(
                    db_name, 'auction.team', bid_team.id, 'logo',
                    bid_team.write_date,
                ) if _has_binary(bid_team, 'logo') else ''
            ),
        } if (state == 'auction' and bid_team) else None,
        'sold_points': sold_points if state == 'sold' else 0,
        'sold_team': sold_team if state == 'sold' else None,
        'stamp_expires_at': (
            _stamp_iso(tournament) if state in ('sold', 'unsold') else None
        ),
    }


def build_balance_payload(env, tournament):
    """Bid Summary JSON dict. ``max_call`` is computed here, not on every viewer poll
    when Redis serves the snapshot.
    """
    Auction = env['auction.auction'].sudo().with_context(
        auction_skip_tournament_security=True,
        active_test=True,
    )
    auctions = Auction.search([
        '|',
        ('tournament_id', '=', tournament.id),
        ('team_id.tournament_id', '=', tournament.id),
    ])
    auctions.mapped('team_id')
    auctions.mapped('player_ids.tier_id')
    auctions.mapped('tier_limit_ids.tier_id')
    auctions.mapped('auction_bid_slab_ids')
    Player = env['auction.team.player'].sudo().with_context(
        auction_skip_tournament_security=True,
    )
    on_stage = Player.search(
        [('tournament_id', '=', tournament.id), ('is_on_stage', '=', True)], limit=1
    )
    player_on_stage = on_stage if on_stage else None
    db_name = env.cr.dbname
    teams_data = []
    for auction in auctions:
        team = auction.team_id
        teams_data.append({
            'id': auction.id,
            'team_id': team.id if team else 0,
            'name': (team.name or '') if team else '',
            'logo_url': (
                _public_img_url(
                    db_name, 'auction.team', team.id, 'logo', team.write_date,
                ) if team else ''
            ),
            'total_point': auction.total_point or 0,
            'max_players': auction.max_players or 0,
            'remaining_players_count': auction.remaining_players_count,
            'remaining_points': auction.remaining_points,
            'max_call': auction.get_max_bid_for_team(auction, player_on_stage),
        })
    buckets, counts = build_balance_player_buckets(env, tournament)
    desc = ((tournament.description or '').strip() if tournament else '')
    return {
        'live': build_balance_live_player(env, tournament, on_stage, db_name),
        'teams': teams_data,
        'player_counts': counts,
        'players': buckets,
        'sport': (tournament.tournament_type or 'cricket') if tournament else 'cricket',
        # Squad View reads this same `bal` snapshot over the balance SSE socket.
        'squad_meta': {
            'name': (tournament.name or '') if tournament else '',
            'edition': desc if desc and len(desc) <= 32 else '',
            'sport': (tournament.tournament_type or 'cricket') if tournament else 'cricket',
            'logo_url': (
                _public_img_url(
                    db_name, 'auction.tournament', tournament.id, 'logo',
                    tournament.write_date,
                ) if tournament and _has_binary(tournament, 'logo') else ''
            ),
        },
    }


def player_bucket_counts(env, tournament):
    """Sold / unsold / in-auction counts for Bid Summary chips (excludes icons)."""
    counts = {'sold': 0, 'unsold': 0, 'auction': 0}
    if not tournament:
        return counts
    Player = env['auction.team.player'].sudo().with_context(
        auction_skip_tournament_security=True,
    )
    groups = Player.read_group(
        [
            ('tournament_id', '=', tournament.id),
            ('state', 'in', ['sold', 'unsold', 'auction']),
        ] + Player._auction_candidate_domain(),
        ['state'],
        ['state'],
    )
    for group in groups:
        state = group.get('state')
        if state in counts:
            counts[state] = group.get('state_count') or 0
    return counts


_FOOT_LABEL = {'left': 'Left', 'right': 'Right', 'both': 'Both'}
_RATE_LABEL = {'low': 'Low', 'medium': 'Medium', 'high': 'High'}


def _balance_player_profile(player, mystery, is_football):
    """Role + attribute rows matching the public player card (sport-aware)."""
    if mystery:
        return '???', []
    attrs = []
    if is_football:
        pos = player.dominant_position_id
        role = ((pos.name or pos.code) if pos else '') or (player.role or '')
        foot = _FOOT_LABEL.get(player.preferred_foot, '')
        if foot:
            attrs.append({'k': 'Foot', 'v': foot})
        secondary = [
            (sec.code or sec.name or '').strip()
            for sec in player.secondary_position_ids
            if (sec.code or sec.name)
        ]
        if secondary:
            attrs.append({'k': 'Secondary', 'v': ', '.join(secondary)})
        tour = getattr(player, 'tournament_id', None)

        def _shown(flag):
            return getattr(tour, flag, False) is True

        if player.age and _shown('show_football_age'):
            attrs.append({'k': 'Age', 'v': str(player.age)})
        rate = _RATE_LABEL.get(player.work_rate, '')
        if rate and _shown('show_football_work_rate'):
            attrs.append({'k': 'Work Rate', 'v': rate})
        tags = []
        if _shown('show_football_playing_style'):
            for style in player.playing_style_ids:
                label = ('%s %s' % (style.icon or '', style.name or '')).strip()
                if label:
                    tags.append(label)
        if _shown('show_football_strength'):
            for strength in player.strength_ids:
                label = ('%s %s' % (strength.icon or '', strength.name or '')).strip()
                if label:
                    tags.append(label)
        if tags:
            attrs.append({'k': 'Tags', 'v': ' · '.join(tags)})
        for extra in player.extra_attributes_payload():
            attrs.append({'k': extra['label'], 'v': extra['value']})
        return role, attrs
    role = player.role or ''
    if player.batting_style:
        attrs.append({'k': 'Batting', 'v': player.batting_style})
    if player.bowling_style:
        attrs.append({'k': 'Bowling', 'v': player.bowling_style})
    for extra in player.extra_attributes_payload():
        attrs.append({'k': extra['label'], 'v': extra['value']})
    return role, attrs


def build_balance_player_buckets(env, tournament, db_name=None):
    """Compact player lists for the Bid Summary Redis snapshot (URLs only)."""
    buckets = {'sold': [], 'unsold': [], 'auction': []}
    counts = {'sold': 0, 'unsold': 0, 'auction': 0}
    if not tournament:
        return buckets, counts
    db_name = db_name or env.cr.dbname
    is_football = (tournament.tournament_type or '') == 'football'
    Player = env['auction.team.player'].sudo().with_context(
        auction_skip_tournament_security=True,
    )
    players = Player.search(
        [
            ('tournament_id', '=', tournament.id),
            ('state', 'in', ['sold', 'unsold', 'auction']),
        ] + Player._auction_candidate_domain(),
        order='write_date desc, sl_no asc, id desc',
    )
    players.mapped('tier_id')
    players.mapped('assigned_team_id')
    players.mapped('dominant_position_id')
    players.mapped('secondary_position_ids')
    players.mapped('playing_style_ids')
    players.mapped('strength_ids')
    players.mapped('other_attribute_ids')
    sold_ids = [p.id for p in players if p.state == 'sold']
    points_by_pid = {}
    sold_seq_by_pid = {}
    if sold_ids:
        lines = env['auction.auction.player'].sudo().search([
            ('player_id', 'in', sold_ids),
            ('auction_id.tournament_id', '=', tournament.id),
        ], order='id asc')
        for line in lines:
            points_by_pid[line.player_id.id] = line.points or 0
            # Later auction line = later sale. Squad View queues newest on the left.
            sold_seq_by_pid[line.player_id.id] = line.id

    auction_rows = []
    for player in players:
        mystery = bool(
            player.tier_id and player.tier_id.mystery and not player.mystery_revealed
        )
        team = player.assigned_team_id if player.state == 'sold' else False
        role, attrs = _balance_player_profile(player, mystery, is_football)
        row = {
            'id': player.id,
            'sl_no': player.sl_no or 0,
            'name': '???' if mystery else (player.name or ''),
            'photo_url': (
                '/auction_module/static/img/default_icon.png' if mystery
                else (
                    _public_img_url(
                        db_name, 'auction.team.player', player.id, 'photo',
                        player.write_date, sz='bs',
                    ) if _has_binary(player, 'photo') else ''
                )
            ),
            'role': role,
            'attrs': attrs,
            'team_id': team.id if team else 0,
            'team_name': (team.name or '') if team else '',
            'team_logo_url': (
                _public_img_url(
                    db_name, 'auction.team', team.id, 'logo', team.write_date,
                ) if team and _has_binary(team, 'logo') else ''
            ),
            'points': points_by_pid.get(player.id, 0) if player.state == 'sold' else 0,
            'sold_seq': sold_seq_by_pid.get(player.id, 0) if player.state == 'sold' else 0,
            'base_price': player.base_price or 0,
            'on_stage': bool(player.is_on_stage) if player.state == 'auction' else False,
            'contact': '' if mystery else (player.contact or ''),
        }
        if player.state == 'auction':
            auction_rows.append((
                0 if player.is_on_stage else 1,
                player.sl_no or 0,
                player.id,
                row,
            ))
        elif player.state in buckets:
            buckets[player.state].append(row)
    auction_rows.sort()
    buckets['auction'] = [item[3] for item in auction_rows]
    counts = {key: len(buckets[key]) for key in counts}
    return buckets, counts


def _player_row_matches(row, term):
    term = (term or '').strip().lower()[:80]
    if not term:
        return True
    serial = term.lstrip('#').strip()
    digits = ''.join(ch for ch in term if ch.isdigit())
    hay = ' '.join([
        str(row.get('name') or ''),
        str(row.get('role') or ''),
        str(row.get('team_name') or ''),
        str(row.get('contact') or ''),
        str(row.get('sl_no') or ''),
        ' '.join(
            '%s %s' % (item.get('k') or '', item.get('v') or '')
            for item in (row.get('attrs') or [])
            if isinstance(item, dict)
        ),
    ]).lower()
    if term in hay:
        return True
    if serial.isdigit() and str(row.get('sl_no') or '') == serial:
        return True
    contact_digits = ''.join(ch for ch in str(row.get('contact') or '') if ch.isdigit())
    if len(digits) >= 3 and digits in contact_digits:
        return True
    return False


def slice_balance_players(snap, bucket='sold', offset=0, limit=100,
                          team_id=None, query=None):
    """Filter/page player rows already stored on the `bal` snapshot."""
    bucket = (bucket or 'sold').strip().lower()
    if bucket not in ('sold', 'unsold', 'auction'):
        bucket = 'sold'
    try:
        offset = max(0, int(offset or 0))
    except (TypeError, ValueError):
        offset = 0
    try:
        limit = int(limit or 100)
    except (TypeError, ValueError):
        limit = 100
    limit = max(1, min(limit, 250))
    try:
        team_id = int(team_id) if team_id else None
    except (TypeError, ValueError):
        team_id = None
    query = (query or '').strip()[:80]
    counts = (snap or {}).get('player_counts') or {
        'sold': 0, 'unsold': 0, 'auction': 0,
    }
    rows = list(((snap or {}).get('players') or {}).get(bucket) or [])
    if team_id and bucket == 'sold':
        rows = [row for row in rows if int(row.get('team_id') or 0) == team_id]
    if query:
        rows = [row for row in rows if _player_row_matches(row, query)]
    total = len(rows)
    return {
        'bucket': bucket,
        'total': total,
        'offset': offset,
        'limit': limit,
        'team_id': team_id or 0,
        'query': query,
        'players': rows[offset:offset + limit],
        'counts': counts,
        'from_snapshot': True,
    }


def attach_seq(payload, seq):
    if payload is None:
        return None
    payload = dict(payload)
    payload['seq'] = int(seq or 0)
    return payload


def registered_player_count(env, tournament):
    if not tournament:
        return 0
    return env['auction.team.player'].sudo().search_count([
        ('tournament_id', '=', tournament.id),
        ('active', '=', True),
    ])


def _serialize_registered_player(player, db_name, is_football, show_org, show_address):
    foot_labels = {'left': 'Left', 'right': 'Right', 'both': 'Both'}
    work_labels = {'low': 'Low', 'medium': 'Medium', 'high': 'High'}
    data = {
        'id': player.id,
        'sl_no': player.sl_no or 0,
        'name': player.name or '',
        'photo_url': _public_img_url(
            db_name, 'auction.team.player', player.id, 'photo',
            write_date=player.write_date, sz='rt',
        ),
        'current_team': (player.current_team or '').strip(),
        'tier': player.tier_id.name if player.tier_id else '',
    }
    if show_org:
        data['org_id'] = (player.org_id or '').strip()
    if show_address:
        data['address'] = (player.address or '').strip()
    if is_football:
        pos = player.dominant_position_id
        tour = player.tournament_id

        def _shown(flag):
            return getattr(tour, flag, False) is True

        data.update({
            'position': pos.name if pos else (player.role or ''),
            'position_code': pos.code if pos else '',
            'secondary_positions': [
                p.code or p.name for p in player.secondary_position_ids
            ],
            'preferred_foot': foot_labels.get(player.preferred_foot, '') or '',
            'age': (player.age or 0) if _shown('show_football_age') else 0,
            'height': (player.height or '').strip() if _shown('show_football_height') else '',
            'weight': (player.weight or '').strip() if _shown('show_football_weight') else '',
            'work_rate': (
                work_labels.get(player.work_rate, '') or ''
            ) if _shown('show_football_work_rate') else '',
            'styles': (
                [s.name for s in player.playing_style_ids if s.name]
                if _shown('show_football_playing_style') else []
            ),
            'strengths': (
                [s.name for s in player.strength_ids if s.name]
                if _shown('show_football_strength') else []
            ),
            'other_attributes': player.extra_attributes_payload(),
            'extra_attributes': player.extra_attributes_payload(),
            'use_other_attributes': False,
        })
    elif player.tournament_id and player.tournament_id.tournament_type == 'kabaddi':
        data.update({
            'role': (player.kabaddi_role_label() or player.role or '').strip(),
            'other_attributes': player.extra_attributes_payload(),
            'extra_attributes': player.extra_attributes_payload(),
            'use_other_attributes': False,
        })
    else:
        data.update({
            'role': (player.role or '').strip(),
            'batting_style': (player.batting_style or '').strip(),
            'bowling_style': (player.bowling_style or '').strip(),
            'other_attributes': player.extra_attributes_payload(),
            'extra_attributes': player.extra_attributes_payload(),
            'use_other_attributes': False,
        })
    return data


def build_register_roster_payload(env, tournament, db_name):
    """Public-safe registered-player list for /player/register (no PII)."""
    if not tournament:
        return {
            'count': 0, 'sport': 'cricket', 'show_org_id': False,
            'show_address': False, 'filters': [], 'players': [],
        }
    is_football = tournament.tournament_type == 'football'
    is_kabaddi = tournament.tournament_type == 'kabaddi'
    show_org = bool(
        tournament.enable_org_id_registration and tournament.expose_registered_org_id
    )
    show_address = bool(tournament.expose_registered_address)
    players = env['auction.team.player'].sudo().search([
        ('tournament_id', '=', tournament.id),
        ('active', '=', True),
    ], order='sl_no asc, id asc')
    if players:
        players.mapped('tier_id')
        players.mapped('dominant_position_id')
        players.mapped('secondary_position_ids')
        players.mapped('playing_style_ids')
        players.mapped('strength_ids')
        players.mapped('other_attribute_ids')
    items = [
        _serialize_registered_player(
            player, db_name, is_football, show_org, show_address
        )
        for player in players
    ]
    filters = []
    if is_football:
        seen = []
        for player in players:
            pos = player.dominant_position_id
            if pos and pos.name and pos.name not in seen:
                seen.append(pos.name)
                filters.append(pos.name)
    elif is_kabaddi:
        for role in ('Defender', 'Rider', 'AllRounder'):
            if any((p.role or '') == role for p in players):
                filters.append(role)
    else:
        for role in ('Batter', 'Bowler', 'Allrounder'):
            if any((p.role or '') == role for p in players):
                filters.append(role)
    return {
        'count': len(items),
        'sport': 'football' if is_football else ('kabaddi' if is_kabaddi else 'cricket'),
        'show_org_id': show_org,
        'show_address': show_address,
        'filters': filters,
        'players': items,
    }
