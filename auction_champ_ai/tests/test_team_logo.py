# -*- coding: utf-8 -*-
import base64
import io
import json
from unittest.mock import patch

from PIL import Image

from odoo.exceptions import AccessError, UserError
from odoo.tests.common import TransactionCase, tagged

from odoo.addons.auction_champ_ai.usecases.team_logo import TeamLogoUseCase


def _logo_png():
    image = Image.new('RGB', (80, 80), (20, 80, 40))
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


@tagged('post_install', '-at_install', 'auction_champ_ai')
class TestTeamLogo(TransactionCase):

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
        self.tournament = self.env['auction.tournament'].create({
            'name': 'Logo Cup',
            'description': 'Logo Cup',
        })
        self.png = base64.b64encode(_logo_png())

    def _attachment(self, name):
        return self.env['ir.attachment'].create({
            'name': name,
            'datas': self.png,
            'mimetype': 'image/png',
        })

    def test_parse_keeps_the_printed_name(self):
        parsed = TeamLogoUseCase().parse(json.dumps({'name': 'Habibi Calicut'}))
        self.assertEqual(parsed['name'], 'Habibi Calicut')
        self.assertEqual(TeamLogoUseCase().parse(json.dumps({'name': 'logo'}))['name'], '')

    def test_submit_creates_a_team_per_logo(self):
        logos = self._attachment('one.png') | self._attachment('two.png')
        wizard = self.env['auction.ai.team.logo.wizard'].create({
            'tournament_id': self.tournament.id,
            'logo_ids': [(6, 0, logos.ids)],
        })
        names = ['Habibi Calicut', 'KCB Capitals']

        def fake_open(request, timeout=0):
            return _reply({'name': names.pop(0)})

        with patch('urllib.request.urlopen', fake_open):
            wizard.action_submit()
        teams = self.tournament.team_ids.sorted('id')
        self.assertEqual(teams.mapped('name'), ['Habibi Calicut', 'KCB Capitals'])
        self.assertEqual(teams.mapped('manager'), [
            'Habibi Calicut-Owner',
            'KCB Capitals-Owner',
        ])
        self.assertTrue(all(team.logo for team in teams))

    def test_duplicate_name_keeps_the_owner_suffix(self):
        self.env['auction.team'].create({
            'name': 'Habibi Calicut',
            'manager': 'Habibi Calicut-Owner',
            'tournament_id': self.tournament.id,
        })
        wizard = self.env['auction.ai.team.logo.wizard'].create({
            'tournament_id': self.tournament.id,
            'logo_ids': [(6, 0, self._attachment('again.png').ids)],
        })
        with patch('urllib.request.urlopen', lambda request, timeout=0: _reply({'name': 'Habibi Calicut'})):
            wizard.action_submit()
        team = self.tournament.team_ids.filtered(lambda row: row.name == 'Habibi Calicut 2')
        self.assertEqual(team.manager, 'Habibi Calicut 2-Owner')

    def test_unreadable_logo_creates_nothing(self):
        wizard = self.env['auction.ai.team.logo.wizard'].create({
            'tournament_id': self.tournament.id,
            'logo_ids': [(6, 0, self._attachment('blank.png').ids)],
        })
        with patch('urllib.request.urlopen', lambda request, timeout=0: _reply({'name': ''})), \
                self.assertRaises(UserError):
            wizard.action_submit()
        self.assertFalse(self.tournament.team_ids)

    def test_auction_user_can_submit(self):
        user = self.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'Team Logo User',
            'login': 'team_logo_user_test',
            'email': 'team_logo_user_test@example.com',
            'groups_id': [(6, 0, [
                self.env.ref('base.group_user').id,
                self.env.ref('auction_module.group_auction_group').id,
            ])],
            'tournament_ids': [(4, self.tournament.id)],
        })
        logo = self.env['ir.attachment'].with_user(user).create({
            'name': 'user.png',
            'datas': self.png,
            'mimetype': 'image/png',
        })
        wizard = self.env['auction.ai.team.logo.wizard'].with_user(user).create({
            'tournament_id': self.tournament.id,
            'logo_ids': [(6, 0, logo.ids)],
        })
        with patch('urllib.request.urlopen', lambda request, timeout=0: _reply({'name': 'City Stars'})):
            wizard.action_submit()
        team = self.tournament.team_ids.filtered(lambda row: row.name == 'City Stars')
        self.assertEqual(team.manager, 'City Stars-Owner')

    def test_internal_user_cannot_open_the_wizard(self):
        user = self.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'Plain Team User',
            'login': 'plain_user_no_team_logo',
            'email': 'plain_user_no_team_logo@example.com',
            'groups_id': [(6, 0, [self.env.ref('base.group_user').id])],
        })
        with self.assertRaises(AccessError):
            self.env['auction.ai.team.logo.wizard'].with_user(user).create({
                'tournament_id': self.tournament.id,
            })

    def test_settings_action_opens_the_wizard(self):
        self.assertIn('action_add_team_ai', type(self.tournament)._USER_SETTINGS_ACTIONS)
        action = self.tournament.action_add_team_ai()
        self.assertEqual(action['res_model'], 'auction.ai.team.logo.wizard')
        self.assertEqual(action['context']['default_tournament_id'], self.tournament.id)
