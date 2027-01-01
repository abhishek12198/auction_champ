# -*- coding: utf-8 -*-
from odoo.tests.common import TransactionCase, tagged


@tagged('post_install', '-at_install', 'auction_tournament_kanban_dates')
class TestTournamentKanbanDates(TransactionCase):

    def _tournament(self, dates):
        tournament = self.env['auction.tournament'].create({
            'name': 'Kanban Date Cup',
            'description': 'kanban date range',
            'tournament_type': 'cricket',
            'tournament_dates': ','.join(dates),
        })
        tournament._sync_date_lines_from_dates_char()
        return tournament

    def test_kanban_shows_one_date(self):
        tournament = self._tournament(['2026-12-20'])
        self.assertEqual(tournament.format_tournament_date_range(), '20 Dec 2026')
        self.assertEqual(tournament.tournament_date_kanban, '20 Dec 2026')

    def test_kanban_shows_smallest_and_largest_dates(self):
        tournament = self._tournament(['2026-12-27', '2026-12-20', '2026-12-23'])
        self.assertEqual(
            tournament.format_tournament_date_range(),
            '20 Dec 2026 - 27 Dec 2026',
        )
        self.assertEqual(tournament.tournament_date_kanban, '20 Dec 2026 - 27 Dec 2026')
        self.assertIn('&', tournament.tournament_date_display)
