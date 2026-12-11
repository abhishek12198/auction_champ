# -*- coding: utf-8 -*-
from odoo import api, fields, models


class AuctionTournamentCommandCenter(models.Model):
    _inherit = 'auction.tournament'

    @api.model
    def get_command_center_data(self):
        """Light Tournament Command Center payload (user-scoped via record rules).

        Single aggregated read — no live-auction / Redis / projector side effects.
        """
        Tournament = self.env['auction.tournament']
        Player = self.env['auction.team.player']
        Team = self.env['auction.team']

        tournaments = Tournament.search([])
        active_tournaments = tournaments.filtered(lambda t: t.active)

        # Live auctions: active tournaments with live board on, or any player in auction
        live_ids = set()
        for t in active_tournaments:
            if getattr(t, 'live_board_active', False):
                live_ids.add(t.id)
        auction_players = Player.read_group(
            [
                ('state', '=', 'auction'),
                ('tournament_id', 'in', active_tournaments.ids),
            ],
            ['tournament_id'],
            ['tournament_id'],
        ) if active_tournaments else []
        for g in auction_players:
            tid = g.get('tournament_id') and g['tournament_id'][0]
            if tid:
                live_ids.add(tid)

        player_total = Player.search_count([])
        team_total = Team.search_count([])

        funnel = {'draft': 0, 'auction': 0, 'sold': 0, 'unsold': 0}
        groups = Player.read_group(
            [('state', 'in', list(funnel.keys()))],
            ['state'],
            ['state'],
        )
        for g in groups:
            state = g.get('state')
            if state in funnel:
                funnel[state] = g.get('state_count', 0) or 0

        sport_mix = []
        sport_groups = Tournament.read_group(
            [('active', '=', True)],
            ['tournament_type'],
            ['tournament_type'],
        )
        labels = dict(Tournament._fields['tournament_type'].selection or [])
        for g in sport_groups:
            key = g.get('tournament_type')
            if not key:
                continue
            sport_mix.append({
                'key': key,
                'label': labels.get(key, key),
                'count': g.get('tournament_type_count', 0) or 0,
            })

        recent = []
        for t in Tournament.search([], order='write_date desc', limit=8):
            recent.append({
                'id': t.id,
                'name': t.name or '',
                'sport': t.tournament_type or '',
                'active': bool(t.active),
                'write_date': fields.Datetime.to_string(t.write_date) if t.write_date else '',
                'live': t.id in live_ids or bool(getattr(t, 'live_board_active', False)),
            })

        fixtures = []
        with_fixtures = active_tournaments.filtered(lambda t: bool(t.fixture_schedule_json))
        for t in with_fixtures.sorted(
            key=lambda r: r.fixture_schedule_datetime or '1970-01-01 00:00:00',
            reverse=True,
        )[:6]:
            fixtures.append({
                'id': t.id,
                'name': t.name or '',
                'sport': t.tournament_type or '',
                'updated': fields.Datetime.to_string(t.fixture_schedule_datetime)
                if t.fixture_schedule_datetime else '',
            })

        return {
            'kpis': {
                'active_tournaments': len(active_tournaments),
                'registered_players': player_total,
                'total_teams': team_total,
                'live_auctions': len(live_ids),
            },
            'funnel': funnel,
            'sport_mix': sport_mix,
            'recent': recent,
            'fixtures': fixtures,
            'actions': {
                'tournament_action': 'auction_module.action_auction_tournament',
                'showcase_url': '/auction/showcase',
                'pool_action': 'auction_module.action_team_pool_generator',
                'payment_action': 'auction_module.action_payment_marker',
                'player_dashboard': 'auction_module.action_player_dashboard_client',
            },
        }
