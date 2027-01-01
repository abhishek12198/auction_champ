# -*- coding: utf-8 -*-
import base64
import io

from PIL import Image

from odoo.tests.common import TransactionCase, tagged

from odoo.addons.auction_champ_ai.services.squad_poster import face_crop_uri, role_line
from odoo.addons.auction_champ_ai.services.squad_poster_pil import plan


def _png():
    image = Image.new('RGB', (80, 160), (20, 40, 120))
    output = io.BytesIO()
    image.save(output, format='PNG')
    return base64.b64encode(output.getvalue())


@tagged('post_install', '-at_install', 'auction_champ_ai')
class TestAiSquadPoster(TransactionCase):

    def test_role_line_matches_the_poster_labels(self):
        self.assertEqual(role_line('Batter')[0], 'BATTER')
        self.assertEqual(role_line('All-Rounder')[0], 'ALL-ROUNDER')
        self.assertEqual(role_line('Wicket Keeper')[1], 'wk')

    def test_face_crop_is_a_portrait(self):
        uri = face_crop_uri(_png(), 40, 48)
        self.assertTrue(uri.startswith('data:image/jpeg;base64,'))

    def test_reserved_photos_are_twelve_to_ten_against_squad_photos(self):
        geometry = plan({'icons': [{}], 'players': [{}] * 12, 'sponsors': []})
        squad_w = geometry['sq_cw'] - 8
        squad_h = int(geometry['sq_ch'] * 0.74)
        reserved_w = geometry['icon_cw'] - 8
        reserved_h = geometry['icon_ch'] - 8
        self.assertAlmostEqual(reserved_w / float(squad_w), 1.2, places=2)
        self.assertAlmostEqual(reserved_h / float(squad_h), 1.2, places=2)
        self.assertLess(geometry['icon_cw'], 306)
        self.assertLess(geometry['icon_ch'], 286)

    def test_action_opens_the_selected_rule(self):
        tournament = self.env['auction.tournament'].create({
            'name': 'Poster Cup',
            'description': 'Poster Cup',
        })
        team = self.env['auction.team'].create({
            'name': 'Capitals',
            'manager': 'Girish Menon',
            'tournament_id': tournament.id,
        })
        auction = self.env['auction.auction'].create({
            'team_id': team.id,
            'tournament_id': tournament.id,
        })
        action = auction.action_ai_squad_poster()
        self.assertIn('/web/content/', action['url'])
        self.assertIn('download=true', action['url'])
        self.assertEqual(action['target'], 'self')
