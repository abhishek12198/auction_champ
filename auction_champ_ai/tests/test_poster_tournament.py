# -*- coding: utf-8 -*-
import base64
import io
import json
from unittest.mock import patch

from PIL import Image

from odoo.exceptions import AccessError, UserError
from odoo.tests.common import TransactionCase, tagged

from odoo.addons.auction_champ_ai.services.poster_image import crop_logo, prepare_model_image


def _poster_png():
    image = Image.new('RGB', (200, 200), (10, 20, 200))
    for x in range(20, 80):
        for y in range(10, 50):
            image.putpixel((x, y), (255, 255, 255))
    output = io.BytesIO()
    image.save(output, format='PNG')
    return output.getvalue()


def _reply(payload):
    class Body(object):
        def __init__(self):
            self._raw = json.dumps({
                'choices': [{'message': {'content': json.dumps(payload)}}],
            }).encode('utf-8')
            self.status = 200

        def read(self):
            return self._raw

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    return Body()


_EXTRACTED = {
    'name': 'City Premier League',
    'description': 'Night auction',
    'tournament_dates': ['2026-12-20', '2026-12-21'],
    'auction_date': '2026-12-18',
    'auction_venue': 'Town Hall',
    'venue_name': 'Chennai',
    'max_registrations': 240,
    'organizer_name': 'City Club',
    'organizer_contact': '',
    'logo_box': {'x': 0.1, 'y': 0.05, 'w': 0.3, 'h': 0.2},
}


@tagged('post_install', '-at_install', 'auction_champ_ai')
class TestPosterTournament(TransactionCase):

    def setUp(self):
        super().setUp()
        self.env['auction.ai.config'].create({
            'enabled': True,
            'base_url': 'https://api.example.test/v1',
            'api_key': 'sk-test-key',
            'model_name': 'gpt-test',
            'timeout': 20,
            'max_tokens': 100,
        })
        self.poster = base64.b64encode(_poster_png())

    def test_logo_crop_uses_the_box(self):
        raw = _poster_png()
        cropped = crop_logo(raw, {'x': 0.1, 'y': 0.05, 'w': 0.3, 'h': 0.2})
        self.assertTrue(cropped)
        image = Image.open(io.BytesIO(cropped))
        self.assertLess(image.size[0], 200)
        self.assertIsNone(crop_logo(raw, {'x': 0, 'y': 0, 'w': 1, 'h': 1}))
        # The model sometimes returns one edge in pixels. y=40 on a 200px image is 0.2.
        pixel_y = crop_logo(raw, {'x': 0.1, 'y': 40, 'w': 0.4, 'h': 0.3})
        self.assertTrue(pixel_y)
        self.assertIsNone(crop_logo(raw, {'x': 0.1, 'y': 190, 'w': 0.4, 'h': 0.02}))
        model_image = prepare_model_image(raw)
        self.assertTrue(model_image.startswith(b'\xff\xd8'))

    def test_submit_creates_tournament_and_marks_gaps(self):
        self.env['auction.location'].create({'name': 'Chennai'})
        seen = {}

        def fake_open(request, timeout=0):
            seen['timeout'] = timeout
            seen['body'] = request.data.decode('utf-8')
            return _reply(_EXTRACTED)

        wizard = self.env['auction.ai.poster.wizard'].create({'poster': self.poster})
        with patch('urllib.request.urlopen', fake_open):
            action = wizard.action_submit()
        self.assertGreaterEqual(seen['timeout'], 60)
        self.assertIn('image_url', seen['body'])
        self.assertNotIn('sk-test-key', seen['body'])
        tournament = self.env['auction.tournament'].browse(action['res_id'])
        self.assertEqual(tournament.name, 'City Premier League')
        self.assertEqual(tournament.description, 'Night auction')
        self.assertEqual(str(tournament.tournament_date), '2026-12-20')
        self.assertEqual(str(tournament.auction_date), '2026-12-18')
        self.assertEqual(tournament.auction_venue, 'Town Hall')
        self.assertEqual(tournament.organizer_name, 'City Club')
        self.assertEqual(tournament.venue.name, 'Chennai')
        self.assertEqual(tournament.max_registrations, 240)
        self.assertFalse(tournament.ai_gap_max_registrations)
        self.assertTrue(tournament.poster_image)
        self.assertTrue(tournament.logo)
        self.assertTrue(tournament.ai_from_poster)
        self.assertFalse(tournament.ai_gap_description)
        self.assertFalse(tournament.ai_gap_dates)
        self.assertFalse(tournament.ai_gap_venue)
        self.assertFalse(tournament.ai_gap_auction_date)
        self.assertFalse(tournament.ai_gap_logo)
        self.assertTrue(tournament.ai_gap_organizer_contact)
        self.assertTrue(tournament.ai_has_gaps)
        self.assertEqual(action['views'][0][0], self.env.ref('auction_module.view_auction_tournament_form').id)
        self.assertEqual(action['context']['form_view_initial_mode'], 'edit')
        self.assertTrue(action['context']['ac_setup_wizard'])
        self.assertEqual(action['context']['ac_setup_step'], 'header')
        self.assertFalse(tournament.organizer_uid)
        self.assertEqual(action['target'], 'current')
        log = self.env['auction.ai.request'].search([
            ('use_case', '=', 'poster_tournament'),
            ('tournament_id', '=', tournament.id),
        ], limit=1)
        self.assertEqual(log.status, 'done')
        self.assertIn('[poster image]', log.request_preview)
        self.assertNotIn('base64', log.request_preview)
        self.assertLess(log.prompt_chars, 100000)
        self.assertIn('Known venues', seen['body'])

    def test_missing_name_does_not_create_a_tournament(self):
        payload = dict(_EXTRACTED, name='')

        def fake_open(request, timeout=0):
            return _reply(payload)

        wizard = self.env['auction.ai.poster.wizard'].create({'poster': self.poster})
        before = self.env['auction.tournament'].search_count([])
        with patch('urllib.request.urlopen', fake_open):
            with self.assertRaises(UserError):
                wizard.action_submit()
        self.assertEqual(self.env['auction.tournament'].search_count([]), before)

    def test_single_printed_date_fills_the_tournament_date(self):
        payload = dict(_EXTRACTED)
        payload['tournament_dates'] = []
        payload['description'] = ''
        payload['venue_name'] = ''
        payload['auction_venue'] = ''
        payload['max_registrations'] = 0
        payload['organizer_name'] = ''
        payload['logo_box'] = {'x': 0, 'y': 0, 'w': 1, 'h': 1}

        def fake_open(request, timeout=0):
            return _reply(payload)

        wizard = self.env['auction.ai.poster.wizard'].create({'poster': self.poster})
        with patch('urllib.request.urlopen', fake_open):
            action = wizard.action_submit()
        tournament = self.env['auction.tournament'].browse(action['res_id'])
        self.assertEqual(str(tournament.tournament_date), '2026-12-18')
        self.assertEqual(tournament.description, 'City Premier League')
        self.assertTrue(tournament.ai_gap_description)
        self.assertTrue(tournament.ai_gap_logo)
        self.assertTrue(tournament.ai_gap_venue)
        self.assertTrue(tournament.ai_gap_max_registrations)
        self.assertEqual(tournament.max_registrations, 0)
        self.assertFalse(tournament.ai_gap_dates)

    def test_venue_inside_a_longer_line_matches_the_city(self):
        self.env['auction.location'].create({'name': 'Chen'})
        self.env['auction.location'].create({'name': 'Zedville'})
        payload = dict(_EXTRACTED)
        payload['venue_name'] = 'Zedville Indoor Stadium'
        payload['auction_venue'] = ''

        def fake_open(request, timeout=0):
            return _reply(payload)

        wizard = self.env['auction.ai.poster.wizard'].create({'poster': self.poster})
        with patch('urllib.request.urlopen', fake_open):
            action = wizard.action_submit()
        tournament = self.env['auction.tournament'].browse(action['res_id'])
        self.assertEqual(tournament.venue.name, 'Zedville')
        self.assertFalse(tournament.ai_gap_venue)

    def test_player_count_labels_fill_max_registrations(self):
        from odoo.addons.auction_champ_ai.usecases.poster_tournament import (
            PosterTournamentUseCase,
        )
        parsed = PosterTournamentUseCase().parse(json.dumps({
            'name': 'Slot Cup',
            'total_players': '128 players',
        }))
        self.assertEqual(parsed['max_registrations'], 128)
        parsed = PosterTournamentUseCase().parse(json.dumps({
            'name': 'Slot Cup',
            'max_slots': '1,500',
        }))
        self.assertEqual(parsed['max_registrations'], 1500)

    def test_auction_user_can_create_from_the_poster(self):
        user = self.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'Poster User',
            'login': 'poster_user_test',
            'email': 'poster_user_test@example.com',
            'groups_id': [(6, 0, [
                self.env.ref('base.group_user').id,
                self.env.ref('auction_module.group_auction_group').id,
            ])],
        })

        def fake_open(request, timeout=0):
            return _reply(_EXTRACTED)

        wizard = self.env['auction.ai.poster.wizard'].with_user(user).create({
            'poster': self.poster,
        })
        with patch('urllib.request.urlopen', fake_open):
            action = wizard.action_submit()
        tournament = self.env['auction.tournament'].browse(action['res_id'])
        self.assertEqual(tournament.name, 'City Premier League')
        self.assertEqual(tournament.organizer_uid, user)
        self.assertIn(user, tournament.organizer_uids)
        self.assertIn(tournament, user.tournament_ids)
        self.assertEqual(user.tournament_id, tournament)
        self.assertEqual(action['context']['ac_setup_step'], 'header')
        tournament.with_user(user).write({'description': 'Filled by the organiser'})
        self.assertEqual(tournament.description, 'Filled by the organiser')

    def test_internal_user_cannot_open_the_wizard(self):
        user = self.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'Plain User',
            'login': 'plain_user_no_poster',
            'email': 'plain_user_no_poster@example.com',
            'groups_id': [(6, 0, [self.env.ref('base.group_user').id])],
        })
        with self.assertRaises(AccessError):
            self.env['auction.ai.poster.wizard'].with_user(user).create({
                'poster': self.poster,
            })

    def test_auction_user_setup_assigns_the_signed_in_organizer(self):
        user = self.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'Setup User',
            'login': 'setup_user_test',
            'email': 'setup_user_test@example.com',
            'groups_id': [(6, 0, [
                self.env.ref('base.group_user').id,
                self.env.ref('auction_module.group_auction_group').id,
            ])],
        })
        action = self.env['auction.tournament'].with_user(user).create_from_setup({
            'name': 'Manual Cup',
            'tournament_type': 'football',
            'description': 'Evening league',
        }, 'teams')
        tournament = self.env['auction.tournament'].browse(action['res_id'])
        self.assertEqual(tournament.name, 'Manual Cup')
        self.assertEqual(tournament.tournament_type, 'football')
        self.assertEqual(tournament.description, 'Evening league')
        self.assertEqual(tournament.organizer_uid, user)
        self.assertIn(user, tournament.organizer_uids)
        self.assertIn(tournament, user.tournament_ids)
        self.assertTrue(action['context']['ac_setup_wizard'])
        self.assertEqual(action['context']['ac_setup_step'], 'teams')
        with self.assertRaises(UserError):
            self.env['auction.tournament'].create_from_setup({'name': 'Admin path'})
