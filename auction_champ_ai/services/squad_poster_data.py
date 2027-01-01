# -*- coding: utf-8 -*-
"""Collect what a squad poster shows, for one auction-rules record.

Plain values and raw image bytes only, so the Pillow renderer never touches
the ORM. Nothing here sells a player, places a bid, or changes a purse.
"""
from .squad_poster import (
    _by_points,
    display_role,
    poster_bytes,
)


def _raw(record, field):
    value = record.with_context(bin_size=False)[field]
    return poster_bytes(value)


def _clean_name(value):
    text = (value or '').strip()
    return '' if text.lower() in ('', 'nil', 'na', 'n/a', 'none', 'null', '-', '--', '—') else text


def build_data(auction, finder=None):
    auction = auction.with_context(bin_size=False)
    team = auction.team_id
    tournament = auction.tournament_id
    env = auction.env
    paint = tournament._top_bid_palette() if tournament else {}
    ink = paint.get('ink') or '#1058B0'
    bright = paint.get('bright') or '#F5A623'
    key = paint.get('key') or ''
    if key == 'vanilla':
        ink = '#5B7EB8'
    elif key == 'cherry':
        ink, bright = '#9A0F22', '#DC143C'
    sport = ((tournament.tournament_type or 'cricket') if tournament else 'cricket').lower()
    dates = tournament.format_tournament_dates('%d %b %Y', ' - ') if tournament else ''
    venue = ''
    if tournament:
        venue = (tournament.auction_venue or '').strip() or tournament.get_venue_label()

    icon_ids = set(team.key_player_ids.ids) if team else set()
    points_by_id = {}
    for line in auction.player_ids:
        if line.player_id:
            points_by_id[line.player_id.id] = max(points_by_id.get(line.player_id.id, 0), line.points or 0)
    seen, icons, regulars = set(), [], []
    candidates = list(team.key_player_ids) if team else []
    candidates.extend(line.player_id for line in auction.player_ids if line.player_id)
    for player in candidates:
        if player.id in seen:
            continue
        seen.add(player.id)
        reserved = bool(player.icon_player) or player.id in icon_ids or bool(
            player.tier_id and player.tier_id.is_an_icon_tier)
        (icons if reserved else regulars).append(player)

    def card(player):
        role, _kind = display_role(player, sport)
        return {
            'name': player.name or '',
            'role': role,
            'photo_raw': _raw(player, 'photo'),
        }

    sponsors = []
    if tournament:
        for sponsor in tournament.advertiser_ids:
            raw = _raw(sponsor, 'image')
            if raw:
                sponsors.append({'name': sponsor.name or '', 'logo_raw': raw})
            if len(sponsors) >= 10:
                break

    return {
        'sport': sport,
        'ink': ink,
        'bright': bright,
        'theme_key': key,
        'tournament': (tournament.name or '') if tournament else '',
        'blurb': ((tournament.description or '').strip() if tournament else ''),
        'dates': dates,
        'venue': venue,
        'tournament_logo': _raw(tournament, 'logo') if tournament else b'',
        'team': (team.name or '') if team else '',
        'team_logo': _raw(team, 'logo') if team else b'',
        'owner': _clean_name(team.manager) if team else '',
        'owner_photo_raw': _raw(team, 'owner_photo') if team else b'',
        'icons': [card(p) for p in _by_points(icons, points_by_id)],
        'players': [card(p) for p in _by_points(regulars, points_by_id)],
        'sponsors': sponsors,
        'finder': finder,
    }
