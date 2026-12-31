# -*- coding: utf-8 -*-
"""Delete confirmation auto-open registration flag."""
from odoo.tests.common import TransactionCase, tagged


@tagged('post_install', '-at_install', 'auction_player_delete_auto_open')
class TestPlayerDeleteAutoOpen(TransactionCase):

    def _tournament(self, **vals):
        data = {
            'name': 'Delete Auto Open Cup',
            'description': 'delete auto-open tests',
            'tournament_type': 'cricket',
            'max_registrations': 1,
            'registration_open': True,
        }
        data.update(vals)
        return self.env['auction.tournament'].create(data)

    def _player(self, tournament, name='Delete Player'):
        return self.env['auction.team.player'].create({
            'name': name,
            'tournament_id': tournament.id,
            'state': 'draft',
        })

    def _close_registration(self, tournament):
        tournament.write({'registration_open': False})
        self.assertFalse(tournament.registration_open)

    def test_default_unlink_auto_opens_closed_registration(self):
        tournament = self._tournament()
        player = self._player(tournament)
        self._close_registration(tournament)
        player.unlink()
        self.assertTrue(tournament.registration_open)

    def test_unlink_can_keep_closed_registration(self):
        tournament = self._tournament()
        player = self._player(tournament)
        self._close_registration(tournament)
        player.with_context(auto_open_registration_on_delete=False).unlink()
        self.assertFalse(tournament.registration_open)
        deleted = self.env['auction.team.player.deleted'].search([
            ('tournament_id', '=', tournament.id),
        ])
        self.assertTrue(deleted)

    def test_wizard_defaults_auto_open_true(self):
        tournament = self._tournament()
        player = self._player(tournament)
        wizard = self.env['auction.team.player.delete.wizard'].with_context(
            active_model='auction.team.player',
            active_ids=player.ids,
        ).create({})
        self.assertTrue(wizard.auto_open_registration)
        self.assertEqual(wizard.player_ids, player)

    def test_wizard_checked_auto_opens_registration(self):
        tournament = self._tournament()
        player = self._player(tournament)
        self._close_registration(tournament)
        wizard = self.env['auction.team.player.delete.wizard'].with_context(
            active_model='auction.team.player',
            active_ids=player.ids,
        ).create({'auto_open_registration': True})
        wizard.action_confirm_delete()
        self.assertFalse(player.exists())
        self.assertTrue(tournament.registration_open)

    def test_wizard_unchecked_keeps_closed_registration(self):
        tournament = self._tournament()
        player = self._player(tournament)
        self._close_registration(tournament)
        wizard = self.env['auction.team.player.delete.wizard'].with_context(
            active_model='auction.team.player',
            active_ids=player.ids,
        ).create({'auto_open_registration': False})
        wizard.action_confirm_delete()
        self.assertFalse(player.exists())
        self.assertFalse(tournament.registration_open)
