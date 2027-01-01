# -*- coding: utf-8 -*-
"""Declare Complete stops Live; opening players starts Live again."""
from odoo.tests.common import TransactionCase, tagged


@tagged('post_install', '-at_install', 'auction_declare_complete_live')
class TestDeclareCompleteLiveBoard(TransactionCase):

    def _tournament(self):
        return self.env['auction.tournament'].create({
            'name': 'Complete Live Cup',
            'description': 'declare complete live board',
            'tournament_type': 'cricket',
            'live_board_active': True,
        })

    def test_declare_complete_turns_live_off(self):
        tournament = self._tournament()
        self.assertTrue(tournament.live_board_active)
        tournament.write({'auction_declared_complete': True})
        self.assertTrue(tournament.auction_declared_complete)
        self.assertFalse(tournament.live_board_active)

    def test_open_players_after_complete_turns_live_on(self):
        tournament = self._tournament()
        player = self.env['auction.team.player'].create({
            'name': 'Open Me',
            'tournament_id': tournament.id,
            'state': 'draft',
        })
        tournament.write({'auction_declared_complete': True})
        self.assertFalse(tournament.live_board_active)
        player.action_auction()
        self.assertFalse(tournament.auction_declared_complete)
        self.assertTrue(tournament.live_board_active)
        self.assertEqual(player.state, 'auction')
