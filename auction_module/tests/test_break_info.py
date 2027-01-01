# -*- coding: utf-8 -*-
import json

from odoo.tests import tagged
from odoo.tests.common import HttpCase


@tagged('post_install', '-at_install')
class TestBreakInfo(HttpCase):

    def setUp(self):
        super().setUp()
        self.tournament = self.env['auction.tournament'].create({
            'name': 'Break Info Cup',
            'description': 'break info',
            'tournament_type': 'cricket',
            'live_board_active': True,
            'live_board_code_protected': False,
        })
        team = self.env['auction.team'].create({
            'name': 'Break Strikers',
            'tournament_id': self.tournament.id,
        })
        mystery = self.env['auction.player.tier'].create({
            'name': 'Break Mystery',
            'tournament_id': self.tournament.id,
            'mystery': True,
        })
        Player = self.env['auction.team.player']
        for name, tier in (('Open Buy', False), ('Secret Buy', mystery.id)):
            Player.create({
                'name': name,
                'tournament_id': self.tournament.id,
                'tier_id': tier,
                'assigned_team_id': team.id,
                'state': 'sold',
            })

    def _get(self):
        url = '/%s/%s/auction/live-board/break-info' % (
            self.env.cr.dbname, self.tournament.slug,
        )
        return self.url_open(url)

    def test_lists_sold_players_and_squads(self):
        response = self._get()
        self.assertEqual(response.status_code, 200)
        data = json.loads(response.text)
        self.assertEqual([t['name'] for t in data['teams']], ['Break Strikers'])
        self.assertIn('Open Buy', [p['name'] for p in data['sold']])
        self.assertIn('mvp', data)
        self.assertIn('transactions', data)

    def test_unrevealed_mystery_player_stays_hidden(self):
        response = self._get()
        self.assertNotIn('Secret Buy', response.text)
        self.assertIn('???', [p['name'] for p in json.loads(response.text)['sold']])

    def test_mvp_lists_the_ten_highest_buys(self):
        team = self.env['auction.team'].search(
            [('tournament_id', '=', self.tournament.id)])
        players = self.env['auction.team.player']
        for number in range(12):
            players |= self.env['auction.team.player'].create({
                'name': 'Buy %02d' % number,
                'tournament_id': self.tournament.id,
                'assigned_team_id': team.id,
                'state': 'sold',
            })
        self.env['auction.auction'].create({
            'team_id': team.id,
            'tournament_id': self.tournament.id,
            'player_ids': [(0, 0, {'player_id': p.id, 'points': 100 + index})
                           for index, p in enumerate(players)],
        })
        mvp = json.loads(self._get().text)['mvp']
        self.assertEqual(
            [p['name'] for p in mvp], ['Buy %02d' % n for n in range(11, 1, -1)])

    def test_last_ten_transactions(self):
        players = self.env['auction.team.player'].search(
            [('tournament_id', '=', self.tournament.id)])
        team = players[0].assigned_team_id
        open_buy = players.filtered(lambda p: p.name == 'Open Buy')
        secret = players - open_buy
        History = self.env['auction.history']
        for player in [secret] + [open_buy] * 10 + [secret]:
            History.create({
                'tournament_id': self.tournament.id,
                'player_id': player.id,
                'team_id': team.id,
                'message': '%s sold to %s for 100 PTS!' % (player.name, team.name),
            })
        response = self._get()
        rows = json.loads(response.text)['transactions']
        self.assertEqual(len(rows), 10)
        self.assertEqual(
            (rows[0]['player'], rows[0]['team'], rows[0]['sold']),
            ('???', 'Break Strikers', True))
        self.assertEqual(rows[1]['player'], 'Open Buy')
        self.assertNotIn('Secret Buy', response.text)

    def test_closed_board_gives_nothing(self):
        self.tournament.live_board_active = False
        self.assertEqual(self._get().status_code, 404)

    def test_tournament_code_is_required_when_locked(self):
        self.tournament.live_board_code_protected = True
        self.assertEqual(self._get().status_code, 403)
