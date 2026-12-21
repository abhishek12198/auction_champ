# -*- coding: utf-8 -*-
import base64
import json
import time

from unittest.mock import patch

from odoo.exceptions import AccessError, UserError
from odoo.tests.common import TransactionCase, tagged


def _jwt_payload(token):
    part = token.split('.')[1]
    pad = '=' * (-len(part) % 4)
    return json.loads(base64.urlsafe_b64decode(part + pad))


@tagged('post_install', '-at_install', 'ac_owner_connect')
class TestConnectAccess(TransactionCase):

    def _tournament(self, name):
        return self.env['auction.tournament'].create({
            'name': name,
            'description': name,
            'tournament_type': 'cricket',
        })

    def _user(self, login, groups, tournament):
        return self.env['res.users'].with_context(no_reset_password=True).create({
            'name': login,
            'login': login,
            'email': '%s@example.com' % login,
            'notification_type': 'email',
            'groups_id': [(6, 0, groups.ids)],
            'tournament_id': tournament.id,
            'tournament_ids': [(6, 0, [tournament.id])],
        })

    def setUp(self):
        super().setUp()
        self.Session = self.env['ac.connect.session']
        self.Meeting = self.env['ac.meeting.room']
        self.tournament_a = self._tournament('Floor A')
        self.tournament_b = self._tournament('Floor B')
        internal = self.env.ref('base.group_user')
        auctioneer_group = self.env.ref('auction_auctioneer.group_auctioneer')
        owner_group = self.env.ref('auction_owner.group_auction_owner')
        admin_group = self.env.ref('auction_module.group_auction_group_admin')
        self.auctioneer = self._user(
            'floor_auctioneer_a', internal | auctioneer_group, self.tournament_a,
        )
        self.auction_admin = self._user(
            'floor_admin_a', internal | admin_group, self.tournament_a,
        )
        self.owner_a = self._user(
            'floor_owner_a', internal | owner_group, self.tournament_a,
        )
        self.owner_b = self._user(
            'floor_owner_b', internal | owner_group, self.tournament_b,
        )
        self.team_a = self.env['auction.team'].create({
            'name': 'Side A',
            'tournament_id': self.tournament_a.id,
            'manager': 'Owner A',
            'owner_user_id': self.owner_a.id,
        })
        self.team_b = self.env['auction.team'].create({
            'name': 'Side B',
            'tournament_id': self.tournament_b.id,
            'manager': 'Owner B',
            'owner_user_id': self.owner_b.id,
        })
        self.owner_a.write({'auction_team_id': self.team_a.id})
        self.owner_b.write({'auction_team_id': self.team_b.id})
        icp = self.env['ir.config_parameter'].sudo()
        icp.set_param('ac_owner_connect.livekit_url', 'ws://127.0.0.1:7880')
        icp.set_param('ac_owner_connect.livekit_api_url', 'http://127.0.0.1:7880')
        icp.set_param('ac_owner_connect.livekit_api_key', 'APIauctionchamp')
        icp.set_param('ac_owner_connect.livekit_api_secret', 'floor-test-secret-floor-test-secret')

    def test_other_tournament_owner_is_denied(self):
        session_model = self.Session.with_user(self.owner_b)
        with self.assertRaises(AccessError):
            session_model.connect_state(self.tournament_a)
        with self.assertRaises(AccessError):
            session_model.post_message(self.tournament_a, 'nope')
        with self.assertRaises(AccessError):
            session_model.open_floor(self.tournament_a)
        with self.assertRaises(AccessError):
            self.Session.with_user(self.auctioneer).open_floor(self.tournament_b)
        with self.assertRaises(AccessError):
            self.Meeting.with_user(self.owner_b).meeting_state(self.tournament_a)
        with self.assertRaises(AccessError):
            self.Meeting.with_user(self.owner_a).create_meeting(
                self.tournament_a, {'name': 'Nope'},
            )

    def test_auction_admin_can_manage_meetings(self):
        created = self.Meeting.with_user(self.auction_admin).create_meeting(
            self.tournament_a, {'name': 'Showcase call', 'meeting_mode': 'open'},
        )
        self.assertTrue(created['ok'])
        state = self.Meeting.with_user(self.auction_admin).meeting_state(self.tournament_a)
        self.assertEqual(state['role'], 'auctioneer')
        self.assertTrue(any(row['name'] == 'Showcase call' for row in state['meetings']))

    def test_floor_message_creates_no_mail(self):
        self.Session.with_user(self.auctioneer).open_floor(self.tournament_a)
        mail_model = self.env['mail.mail'].sudo()
        before = mail_model.search_count([])
        result = self.Session.with_user(self.owner_a).post_message(
            self.tournament_a, 'Still bidding',
        )
        self.assertTrue(result['ok'])
        self.assertEqual(result['message']['body'], 'Still bidding')
        self.assertEqual(mail_model.search_count([]), before)
        self.assertEqual(result['message']['author'], 'Side A')

    def test_declared_complete_closes_and_resume_stays_closed(self):
        session = self.Session.with_user(self.auctioneer).open_floor(self.tournament_a)
        channel = session.channel_id
        self.Session.with_user(self.owner_a).post_message(self.tournament_a, 'Before the end')
        self.tournament_a.write({'auction_declared_complete': True})
        session.invalidate_cache()
        channel.invalidate_cache()
        self.assertEqual(session.state, 'closed')
        self.assertFalse(channel.with_context(active_test=False).active)
        self.tournament_a.write({'auction_declared_complete': False})
        session.invalidate_cache()
        self.assertEqual(session.state, 'closed')
        reopened = self.Session.with_user(self.auctioneer).open_floor(self.tournament_a)
        self.assertEqual(reopened.id, session.id)
        self.assertEqual(reopened.channel_id.id, channel.id)
        self.assertTrue(reopened.channel_id.active)
        history = self.Session.with_user(self.owner_a).fetch_messages(self.tournament_a)
        self.assertEqual(
            [row['body'] for row in history['messages']],
            ['Before the end'],
        )

    def test_owner_cannot_join_ended_or_foreign_meeting(self):
        created = self.Meeting.with_user(self.auctioneer).create_meeting(
            self.tournament_a, {'name': 'Owners call', 'meeting_mode': 'controlled'},
        )
        self.assertTrue(created['ok'])
        meeting = self.Meeting.sudo().search([
            ('tournament_id', '=', self.tournament_a.id),
        ], limit=1)
        self.assertTrue(meeting.room_uid)
        self.assertNotEqual(meeting.room_uid, meeting.name)
        meeting.sudo().write({'state': 'ended'})
        with self.assertRaises(UserError):
            self.Meeting.with_user(self.owner_a).livekit_token(
                self.tournament_a, meeting.id,
            )
        with self.assertRaises(AccessError):
            self.Meeting.with_user(self.owner_b).livekit_token(
                self.tournament_a, meeting.id,
            )

    def test_livekit_token_is_room_scoped_and_hides_secret(self):
        self.Meeting.with_user(self.auctioneer).create_meeting(
            self.tournament_a,
            {'name': 'Auction floor', 'meeting_mode': 'controlled'},
        )
        meeting = self.Meeting.sudo().search([
            ('tournament_id', '=', self.tournament_a.id),
        ], limit=1)
        meeting.sudo().write({'state': 'live'})
        now = int(time.time())
        host = self.Meeting.with_user(self.auctioneer).livekit_token(
            self.tournament_a, meeting.id,
        )
        guest = self.Meeting.with_user(self.owner_a).livekit_token(
            self.tournament_a, meeting.id,
        )
        self.assertTrue(host['ok'])
        self.assertTrue(guest['ok'])
        self.assertNotIn('floor-test-secret', host['token'])
        self.assertNotIn('floor-test-secret', guest['token'])
        host_claims = _jwt_payload(host['token'])
        guest_claims = _jwt_payload(guest['token'])
        self.assertEqual(host_claims['video']['room'], meeting.room_uid)
        self.assertEqual(guest_claims['video']['room'], meeting.room_uid)
        self.assertTrue(host_claims['video']['canPublish'])
        self.assertFalse(guest_claims['video']['canPublish'])
        self.assertEqual(host_claims['sub'], 'user-%s' % self.auctioneer.id)
        self.assertEqual(guest_claims['sub'], 'user-%s' % self.owner_a.id)
        self.assertGreater(host_claims['exp'], now)
        self.assertLessEqual(host_claims['exp'], now + 16 * 60)
        sources = host_claims['video'].get('canPublishSources') or []
        self.assertTrue(not sources or 'camera' not in sources)
        self.assertEqual(guest['url'], 'ws://127.0.0.1:7880')

    def test_owner_attendance_follows_live_meeting_join(self):
        self.Meeting.with_user(self.auctioneer).create_meeting(
            self.tournament_a,
            {
                'name': 'Owners roll call',
                'access_mode': 'tournament_owners',
                'availability': 'anytime',
            },
        )
        meeting = self.Meeting.sudo().search([
            ('tournament_id', '=', self.tournament_a.id),
        ], limit=1)
        before = self.Meeting.with_user(self.auctioneer).meeting_state(self.tournament_a)
        self.assertFalse(before['owners_meeting_id'])
        self.assertEqual(len(before['owners']), 1)
        self.assertEqual(before['owners'][0]['team_id'], self.team_a.id)
        self.assertFalse(before['owners'][0]['online'])
        self.assertEqual(before['owners'][0]['status'], 'Offline')

        owner_view = self.Meeting.with_user(self.owner_a).meeting_state(self.tournament_a)
        self.assertNotIn('owners', owner_view)

        meeting.sudo().write({'state': 'live'})
        identity = 'user-%s' % self.owner_a.id
        with patch.object(type(meeting), '_live_snapshot', return_value=(True, {
            identity: {'connection_status': 'connected', 'is_muted': True},
        })):
            joined = self.Meeting.with_user(self.auctioneer).meeting_state(self.tournament_a)
            payload = self.Meeting.with_user(self.auctioneer).participants_payload(
                self.tournament_a, meeting.id,
            )
        self.assertEqual(joined['owners_meeting_id'], meeting.id)
        self.assertTrue(joined['owners'][0]['online'])
        self.assertEqual(joined['owners'][0]['status'], 'Online')
        self.assertTrue(payload['owners'][0]['online'])

        with patch.object(type(meeting), '_live_snapshot', return_value=(True, {})):
            left = self.Meeting.with_user(self.auctioneer).meeting_state(self.tournament_a)
        self.assertFalse(left['owners'][0]['online'])
        self.assertEqual(left['owners'][0]['status'], 'Offline')

        participant = meeting._get_or_create_participant(self.owner_a, 'owner')
        participant.sudo().write({'connection_status': 'connected'})
        with patch.object(type(meeting), '_live_snapshot', return_value=(False, {})):
            fallback = self.Meeting.with_user(self.auctioneer).meeting_state(self.tournament_a)
        self.assertTrue(fallback['owners'][0]['online'])

    def test_missing_livekit_room_is_detected(self):
        client = self.env['ac.livekit.client']
        missing = Exception('requested room does not exist')
        missing.status = 404
        missing.code = 'not_found'
        self.assertTrue(client._is_missing_room(missing))
        participant_missing = Exception('requested participant does not exist')
        participant_missing.status = 404
        participant_missing.code = 'not_found'
        self.assertFalse(client._is_missing_room(participant_missing))
        self.assertFalse(client._is_missing_room(Exception('connection refused')))
