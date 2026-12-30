# -*- coding: utf-8 -*-
import re
from unittest.mock import patch

from odoo.tests.common import HttpCase, TransactionCase, tagged

from odoo.addons.auction_module.controllers.main import (
    _find_tournament_contact_player,
)


@tagged('post_install', '-at_install', 'ac_whatsapp_cancel')
class TestRegistrationCancel(TransactionCase):

    def _tournament(self, **vals):
        data = {
            'name': 'Cancel Link Cup',
            'description': 'cancel tests',
            'tournament_type': 'cricket',
            'player_contact_unique': True,
            'registration_open': True,
        }
        data.update(vals)
        return self.env['auction.tournament'].create(data)

    def _player(self, tournament, **vals):
        data = {
            'name': 'Cancel Player',
            'contact': '9876543210',
            'tournament_id': tournament.id,
            'state': 'draft',
        }
        data.update(vals)
        return self.env['auction.team.player'].create(data)

    def test_create_assigns_cancel_token(self):
        player = self._player(self._tournament())
        self.assertTrue(player.cancel_access_token)
        self.assertNotEqual(player.cancel_access_token, player.card_access_token)
        self.assertNotEqual(player.cancel_access_token, player.registration_token)

    def test_confirmation_message_contains_cancel_url(self):
        player = self._player(self._tournament())
        body = player._ac_wa_confirmation_message(db_name='testdb')
        self.assertIn('/r/cancel/testdb-%s' % player.cancel_access_token, body)
        self.assertIn('Registration Received', body)
        self.assertIn('Hi Cancel Player,', body)
        self.assertIn('player registration for Cancel Link Cup.', body)
        self.assertIn('Player Registration No:', body)
        self.assertNotIn('verification', body.lower())

    def test_cancel_key_uses_unique_alphanumeric_token(self):
        tournament = self._tournament()
        first = self._player(tournament)
        second = self._player(tournament, name='Other Player', contact='9876500000')
        legacy = 'Legacy_token-Legacy_token-123456'
        (first | second).write({'cancel_access_token': legacy})
        key = first._ac_wa_cancel_key(db_name='my-db')
        self.assertRegex(first.cancel_access_token, r'^[0-9a-f]{32}$')
        self.assertEqual(key, 'my-db-%s' % first.cancel_access_token)
        self.assertEqual(first._ac_wa_cancel_key(db_name='my-db'), key)
        self.assertNotEqual(first.cancel_access_token, second.cancel_access_token)

    def test_cancel_url_uses_short_link(self):
        player = self._player(self._tournament())
        self.assertTrue(
            player._ac_wa_cancel_url(db_name='testdb').endswith(
                '/r/cancel/testdb-%s' % player.cancel_access_token
            )
        )

    def test_wrong_token_does_not_cancel(self):
        player = self._player(self._tournament())
        result = player.action_ac_wa_cancel_registration('wrong-token')
        self.assertFalse(result.get('ok'))
        self.assertEqual(result.get('reason'), 'invalid_token')
        self.assertTrue(player.exists())
        self.assertEqual(player.state, 'draft')

    def test_draft_cancel_moves_player_to_deleted(self):
        tournament = self._tournament()
        player = self._player(tournament)
        token = player.cancel_access_token
        player_id = player.id
        result = player.action_ac_wa_cancel_registration(token)
        self.assertTrue(result.get('ok'))
        self.assertFalse(player.exists())
        deleted = self.env['auction.team.player.deleted'].search([
            ('original_player_id', '=', player_id),
            ('tournament_id', '=', tournament.id),
        ], limit=1)
        self.assertTrue(deleted)
        self.assertEqual(deleted.state_at_delete, 'draft')
        self.assertFalse(deleted.is_restored)

    def test_auction_player_cannot_cancel(self):
        player = self._player(self._tournament(), state='auction')
        result = player.action_ac_wa_cancel_registration(player.cancel_access_token)
        self.assertFalse(result.get('ok'))
        self.assertEqual(result.get('reason'), 'not_draft')
        self.assertTrue(player.exists())
        self.assertEqual(player.state, 'auction')

    def test_sold_player_cannot_cancel(self):
        player = self._player(self._tournament(), state='sold')
        result = player.action_ac_wa_cancel_registration(player.cancel_access_token)
        self.assertFalse(result.get('ok'))
        self.assertEqual(result.get('reason'), 'not_draft')
        self.assertTrue(player.exists())

    def test_cancelled_mobile_can_register_again(self):
        tournament = self._tournament()
        player = self._player(tournament, contact='9123456780')
        player.action_ac_wa_cancel_registration(player.cancel_access_token)
        existing = _find_tournament_contact_player(
            self.env, tournament, '9123456780',
        )
        self.assertFalse(existing)
        again = self._player(tournament, name='Cancel Player Two', contact='9123456780')
        self.assertTrue(again.exists())
        self.assertEqual(again.state, 'draft')

    def test_cancel_otp_must_match_before_delete(self):
        player = self._player(self._tournament())
        with patch.object(type(player), '_ac_wa_new_cancel_otp', return_value='1234'), \
                patch.object(
                    type(self.env['ac.whatsapp.api']),
                    'send_cancel_otp',
                    return_value={'ok': True},
                ):
            sent = player.action_ac_wa_send_cancel_otp(player.cancel_access_token)
        self.assertTrue(sent.get('ok'))
        self.assertTrue(player.exists())
        bad = player.action_ac_wa_verify_cancel_otp(player.cancel_access_token, '0000')
        self.assertFalse(bad.get('ok'))
        self.assertEqual(bad.get('reason'), 'mismatch')
        self.assertTrue(player.exists())
        good = player.action_ac_wa_verify_cancel_otp(player.cancel_access_token, '1234')
        self.assertTrue(good.get('ok'))
        self.assertFalse(player.exists())

    def test_cancel_otp_wrong_token_does_not_send(self):
        player = self._player(self._tournament())
        with patch.object(
            type(self.env['ac.whatsapp.api']),
            'send_cancel_otp',
            return_value={'ok': True},
        ) as mocked:
            result = player.action_ac_wa_send_cancel_otp('wrong-token')
        self.assertFalse(result.get('ok'))
        mocked.assert_not_called()
        self.assertFalse(player.cancel_otp_hash)

    def test_tournament_block_stops_draft_cancel(self):
        tournament = self._tournament()
        self.assertFalse(tournament.block_player_cancellation)
        tournament.block_player_cancellation = True
        player = self._player(tournament)
        token = player.cancel_access_token
        with patch.object(
            type(self.env['ac.whatsapp.api']),
            'send_cancel_otp',
            return_value={'ok': True},
        ) as mocked:
            for result in (
                player.action_ac_wa_send_cancel_otp(token),
                player.action_ac_wa_verify_cancel_otp(token, '1234'),
                player.action_ac_wa_cancel_registration(token),
            ):
                self.assertFalse(result.get('ok'))
                self.assertEqual(result.get('reason'), 'cancel_blocked')
        mocked.assert_not_called()
        self.assertTrue(player.exists())
        self.assertEqual(player.state, 'draft')

        tournament.block_player_cancellation = False
        self.assertTrue(player.action_ac_wa_cancel_registration(token).get('ok'))
        self.assertFalse(player.exists())

    def test_tournament_block_stops_issued_code(self):
        tournament = self._tournament()
        player = self._player(tournament)
        token = player.cancel_access_token
        with patch.object(type(player), '_ac_wa_new_cancel_otp', return_value='1234'), \
                patch.object(
                    type(self.env['ac.whatsapp.api']),
                    'send_cancel_otp',
                    return_value={'ok': True},
                ):
            self.assertTrue(player.action_ac_wa_send_cancel_otp(token).get('ok'))
        tournament.block_player_cancellation = True
        result = player.action_ac_wa_verify_cancel_otp(token, '1234')
        self.assertEqual(result.get('reason'), 'cancel_blocked')
        self.assertTrue(player.exists())

    def test_tournament_block_keeps_reviewed_reason(self):
        tournament = self._tournament(block_player_cancellation=True)
        player = self._player(tournament, state='auction')
        result = player.action_ac_wa_cancel_registration(player.cancel_access_token)
        self.assertEqual(result.get('reason'), 'not_draft')

    def test_organiser_can_toggle_block(self):
        tournament = self._tournament()
        groups = (
            self.env.ref('base.group_user')
            | self.env.ref('auction_module.group_auction_group')
        )
        user = self.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'Block Organiser',
            'login': 'block_organiser',
            'email': 'block_organiser@example.com',
            'notification_type': 'email',
            'groups_id': [(6, 0, groups.ids)],
            'tournament_id': tournament.id,
            'tournament_ids': [(6, 0, [tournament.id])],
        })
        tournament.with_user(user).write({'block_player_cancellation': True})
        self.assertTrue(tournament.block_player_cancellation)

    def test_cancel_reopens_registration_under_max(self):
        tournament = self._tournament(max_registrations=1, registration_open=True)
        player = self._player(tournament)
        self.assertEqual(tournament.max_registrations, 1)
        tournament.write({'registration_open': False})
        player.action_ac_wa_cancel_registration(player.cancel_access_token)
        tournament.invalidate_cache(['registration_open'])
        self.assertTrue(tournament.registration_open)
        live = self.env['auction.team.player'].search_count([
            ('tournament_id', '=', tournament.id),
            ('state', 'in', ('draft', 'auction', 'sold', 'unsold')),
        ])
        self.assertEqual(live, 0)


@tagged('post_install', '-at_install', 'ac_whatsapp_cancel')
class TestRegistrationCancelHttp(HttpCase):

    def _tournament(self):
        return self.env['auction.tournament'].create({
            'name': 'Cancel Http Cup',
            'description': 'cancel http tests',
            'tournament_type': 'cricket',
            'registration_open': True,
        })

    def _player(self, tournament, **vals):
        data = {
            'name': 'Http Cancel Player',
            'contact': '9988776655',
            'tournament_id': tournament.id,
            'state': 'draft',
        }
        data.update(vals)
        return self.env['auction.team.player'].create(data)

    def _cancel_url(self, player, token=None):
        token = player.cancel_access_token if token is None else token
        return '/%s/player/cancel/%s?token=%s' % (
            self.env.cr.dbname, player.id, token,
        )

    def test_get_does_not_cancel(self):
        player = self._player(self._tournament())
        response = self.url_open(self._cancel_url(player))
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'Cancel this registration?', response.content)
        player.invalidate_cache()
        self.assertTrue(player.exists())
        self.assertEqual(player.state, 'draft')

    def test_get_wrong_token_is_forbidden(self):
        player = self._player(self._tournament())
        response = self.url_open(self._cancel_url(player, token='not-the-token'))
        self.assertEqual(response.status_code, 403)
        self.assertTrue(player.exists())

    def test_get_missing_token_is_forbidden(self):
        player = self._player(self._tournament())
        url = '/%s/player/cancel/%s' % (self.env.cr.dbname, player.id)
        response = self.url_open(url)
        self.assertEqual(response.status_code, 403)
        self.assertTrue(player.exists())

    def _mock_otp(self):
        return patch.object(
            type(self.env['auction.team.player']),
            '_ac_wa_new_cancel_otp',
            return_value='1234',
        ), patch.object(
            type(self.env['ac.whatsapp.api']),
            'send_cancel_otp',
            return_value={'ok': True},
        )

    def test_post_requests_code_before_cancelling(self):
        player = self._player(self._tournament())
        player_id = player.id
        get_response = self.url_open(self._cancel_url(player))
        self.assertEqual(get_response.status_code, 200)
        match = re.search(
            r'name="csrf_token"[^>]*value="([^"]+)"',
            get_response.text or '',
        )
        self.assertTrue(match, 'cancel form must include a CSRF token')
        csrf = match.group(1)
        otp_patch, send_patch = self._mock_otp()
        with otp_patch, send_patch:
            post = self.url_open(
                '/%s/player/cancel/%s' % (self.env.cr.dbname, player_id),
                data={
                    'token': player.cancel_access_token,
                    'csrf_token': csrf,
                    'step': 'request_code',
                },
            )
        self.assertEqual(post.status_code, 200)
        self.assertIn(b'Enter the 4-digit code', post.content)
        self.assertTrue(self.env['auction.team.player'].browse(player_id).exists())
        verify = self.url_open(
            '/%s/player/cancel/%s' % (self.env.cr.dbname, player_id),
            data={
                'token': player.cancel_access_token,
                'csrf_token': csrf,
                'step': 'verify',
                'otp': '1234',
            },
        )
        self.assertEqual(verify.status_code, 200)
        self.assertIn(b'You are no longer registered', verify.content)
        self.assertFalse(
            self.env['auction.team.player'].browse(player_id).exists()
        )
        deleted = self.env['auction.team.player.deleted'].search([
            ('original_player_id', '=', player_id),
        ], limit=1)
        self.assertTrue(deleted)

    def _short_url(self, player):
        return '/r/cancel/%s' % player._ac_wa_cancel_key()

    def test_short_link_confirms_then_cancels(self):
        player = self._player(self._tournament())
        player_id = player.id
        url = self._short_url(player)
        response = self.url_open(url)
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'Cancel this registration?', response.content)
        self.assertTrue(player.exists())
        csrf = re.search(
            r'name="csrf_token"[^>]*value="([^"]+)"', response.text or '',
        ).group(1)
        otp_patch, send_patch = self._mock_otp()
        with otp_patch, send_patch:
            post = self.url_open(url, data={
                'token': player.cancel_access_token,
                'csrf_token': csrf,
                'step': 'request_code',
            })
        self.assertEqual(post.status_code, 200)
        self.assertIn(b'Enter the 4-digit code', post.content)
        self.assertTrue(player.exists())
        forwarded = self.url_open(url, data={
            'token': player.cancel_access_token,
            'csrf_token': csrf,
            'step': 'verify',
            'otp': '9999',
        })
        self.assertEqual(forwarded.status_code, 200)
        self.assertIn(b'That code is not correct', forwarded.content)
        self.assertTrue(self.env['auction.team.player'].browse(player_id).exists())
        done = self.url_open(url, data={
            'token': player.cancel_access_token,
            'csrf_token': csrf,
            'step': 'verify',
            'otp': '1234',
        })
        self.assertEqual(done.status_code, 200)
        self.assertIn(b'You are no longer registered', done.content)
        self.assertFalse(self.env['auction.team.player'].browse(player_id).exists())
        self.assertEqual(self.url_open(url).status_code, 404)

    def test_short_link_rejects_unknown_and_malformed_keys(self):
        player = self._player(self._tournament())
        unknown = '/r/cancel/%s-%s' % (self.env.cr.dbname, '0' * 32)
        self.assertEqual(self.url_open(unknown).status_code, 404)
        self.assertEqual(self.url_open('/r/cancel/nonsense').status_code, 404)
        self.assertTrue(player.exists())

    def test_short_link_post_requires_matching_token(self):
        player = self._player(self._tournament())
        url = self._short_url(player)
        response = self.url_open(url)
        csrf = re.search(
            r'name="csrf_token"[^>]*value="([^"]+)"', response.text or '',
        ).group(1)
        post = self.url_open(url, data={'token': 'wrong', 'csrf_token': csrf})
        self.assertEqual(post.status_code, 403)
        self.assertTrue(player.exists())

    def test_short_link_blocks_reviewed_player(self):
        player = self._player(self._tournament(), state='auction')
        response = self.url_open(self._short_url(player))
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'can no longer be cancelled', response.content)
        self.assertEqual(player.state, 'auction')

    def test_get_auction_player_is_blocked(self):
        player = self._player(self._tournament(), state='auction')
        response = self.url_open(self._cancel_url(player))
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'can no longer be cancelled', response.content)
        self.assertTrue(player.exists())
        self.assertEqual(player.state, 'auction')

    def test_tournament_block_applies_to_open_cancel_page(self):
        tournament = self._tournament()
        player = self._player(tournament)
        url = self._short_url(player)
        response = self.url_open(url)
        csrf = re.search(
            r'name="csrf_token"[^>]*value="([^"]+)"', response.text or '',
        ).group(1)
        tournament.write({'block_player_cancellation': True})
        tournament.flush()

        for link in (url, self._cancel_url(player)):
            blocked = self.url_open(link)
            self.assertEqual(blocked.status_code, 200)
            self.assertIn(b'Cancellation is turned off', blocked.content)
            self.assertNotIn(b'Yes, cancel registration', blocked.content)

        otp_patch, send_patch = self._mock_otp()
        with otp_patch, send_patch as mocked:
            for step in ('request_code', 'resend', 'verify'):
                post = self.url_open(url, data={
                    'token': player.cancel_access_token,
                    'csrf_token': csrf,
                    'step': step,
                    'otp': '1234',
                })
                self.assertEqual(post.status_code, 200)
                self.assertIn(b'Cancellation is turned off', post.content)
            mocked.assert_not_called()
        self.assertTrue(player.exists())

        tournament.write({'block_player_cancellation': False})
        tournament.flush()
        self.assertIn(b'Cancel this registration?', self.url_open(url).content)
