# -*- coding: utf-8 -*-
import calendar
from datetime import timedelta

from odoo import fields
from odoo.tests import tagged
from odoo.tests.common import TransactionCase


@tagged('post_install', '-at_install')
class TestBreakCountdown(TransactionCase):

    def setUp(self):
        super().setUp()
        self.tournament = self.env['auction.tournament'].create({
            'name': 'Break Countdown Cup',
            'description': 'break countdown',
        })

    def _epoch_ms(self, value):
        return calendar.timegm(value.utctimetuple()) * 1000

    def test_no_countdown_outside_a_break(self):
        self.assertEqual(self.tournament._break_ends_at_ms(), 0)

    def test_countdown_runs_from_break_start(self):
        self.tournament.action_toggle_break_time()
        started = self.tournament.break_started_at
        self.assertTrue(started)
        self.assertEqual(
            self.tournament._break_ends_at_ms(),
            self._epoch_ms(started + timedelta(minutes=2)),
        )

    def test_pause_uses_the_minutes_chosen_in_the_modal(self):
        self.tournament.action_set_break_time(True, 5)
        self.assertEqual(self.tournament.break_duration_minutes, 5)
        self.assertEqual(
            self.tournament._break_ends_at_ms(),
            self._epoch_ms(self.tournament.break_started_at + timedelta(minutes=5)),
        )

    def test_pause_without_a_choice_keeps_the_saved_duration(self):
        self.tournament.break_duration_minutes = 7
        self.tournament.action_toggle_break_time()
        self.assertEqual(self.tournament.break_duration_minutes, 7)

    def test_repeated_pause_keeps_the_running_countdown(self):
        self.tournament.action_set_break_time(True)
        earlier = fields.Datetime.now() - timedelta(minutes=3)
        self.tournament.write({'break_started_at': earlier})
        self.tournament.action_set_break_time(True)
        self.assertEqual(self.tournament.break_started_at, earlier)

    def test_new_break_restarts_the_countdown(self):
        self.tournament.action_set_break_time(True)
        earlier = fields.Datetime.now() - timedelta(hours=1)
        self.tournament.write({'break_started_at': earlier})
        self.tournament.action_set_break_time(False)
        self.assertEqual(self.tournament._break_ends_at_ms(), 0)
        self.tournament.action_set_break_time(True)
        self.assertGreater(self.tournament.break_started_at, earlier)

    def test_zero_duration_hides_the_countdown(self):
        self.tournament.break_duration_minutes = 0
        self.tournament.action_set_break_time(True)
        self.assertEqual(self.tournament._break_ends_at_ms(), 0)
