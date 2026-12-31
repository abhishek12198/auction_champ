# -*- coding: utf-8 -*-
import json
from datetime import date, timedelta
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests.common import Form, HttpCase, TransactionCase, tagged

from .test_aisensy_provider import _FakeResponse

POST = 'odoo.addons.ac_whatsapp.models.announcement.requests.post'


def _ok(*args, **kwargs):
    return _FakeResponse(payload={'success': 'true', 'submitted_message_id': 'm1'})


def _fail(*args, **kwargs):
    return _FakeResponse(400, payload={'success': 'false', 'message': 'Campaign does not exist.'})


@tagged('post_install', '-at_install')
class TestAnnouncement(TransactionCase):

    def setUp(self):
        super().setUp()
        ICP = self.env['ir.config_parameter'].sudo()
        ICP.set_param('ac_whatsapp.provider', 'aisensy')
        ICP.set_param('ac_whatsapp.aisensy_api_key', 'test-key')
        ICP.set_param('ac_whatsapp.aisensy_announcement_campaign', 'Ann Test')
        ICP.set_param('ac_whatsapp.aisensy_announcement_params', '')
        ICP.set_param('ac_whatsapp.default_country_code', '91')
        ICP.set_param('web.base.url', 'https://auction.example')
        self.tournament = self.env['auction.tournament'].create({
            'name': 'Announce Cup',
            'description': 'Season 1',
            'tournament_type': 'cricket',
            'tournament_date': date(2027, 1, 12),
            'player_contact_unique': False,
        })

    def _player(self, name='Asha', contact='9876543210', **vals):
        return self.env['auction.team.player'].create(dict({
            'name': name, 'contact': contact,
            'tournament_id': self.tournament.id, 'state': 'draft',
        }, **vals))

    def _user(self, login, tournament, mobile=False):
        groups = self.env.ref('base.group_user') | self.env.ref('auction_module.group_auction_group')
        user = self.env['res.users'].with_context(no_reset_password=True).create({
            'name': login, 'login': login, 'email': '%s@example.com' % login,
            'notification_type': 'email',
            'groups_id': [(6, 0, groups.ids)],
            'tournament_id': tournament.id,
            'tournament_ids': [(6, 0, [tournament.id])],
        })
        user.partner_id.mobile = mobile
        return user

    def _wizard(self, user=None, **vals):
        Wizard = self.env['ac.whatsapp.announcement.wizard']
        if user:
            Wizard = Wizard.with_user(user)
        return Wizard.create(dict({
            'tournament_id': self.tournament.id,
            'announcement_type': 'date_change',
            'body': 'Moved to 12 Jan.\n\nमैच अब सुबह होगा',
            'audience': 'players',
        }, **vals))

    def _payloads(self, mocked):
        return [json.loads(call.kwargs['data']) for call in mocked.call_args_list]

    def test_form_prefills_tournament(self):
        action = self.tournament.action_ac_wa_open_announcement()
        form = Form(self.env[action['res_model']].with_context(**action['context']))
        self.assertEqual(form.tournament_name, 'Announce Cup')
        self.assertEqual(form.tournament_description, 'Season 1')
        self.assertEqual(form.tournament_dates, '12 Jan 2027')
        form.announcement_type = 'general'
        form.body = 'Hello'
        form.audience = 'both'
        self.assertTrue(form.save().id)

    def test_send_payload_and_publish(self):
        self._player()
        wizard = self._wizard()
        with patch(POST, side_effect=_ok) as mocked:
            wizard.action_send()
            wizard.action_send()  # a second click must not resend
        self.assertEqual(mocked.call_count, 1)
        payload = self._payloads(mocked)[0]
        latest = self.tournament._ac_wa_latest_announcement()
        self.assertEqual(payload['campaignName'], 'Ann Test')
        self.assertEqual(payload['destination'], '+919876543210')
        self.assertEqual(payload['templateParams'], [
            'Asha', 'Announce Cup', 'Tournament date changed', '12 Jan 2027',
            'To be announced', 'Moved to 12 Jan. मैच अब सुबह होगा', latest.link_key,
        ])
        self.assertTrue(payload['media']['url'].startswith('https://auction.example/r/logo/'))
        self.assertIn('\n\n', latest.body)
        self.assertIn('Sent: 1', wizard.result)
        self.assertEqual(str(self.tournament.tournament_date), '2027-01-12')

    def test_recipients(self):
        self._player('A', '9876543210')
        self._player('B', '+91 98765 43210')
        self._player('C', False)
        self._player('D', '9000000001', state='sold')
        self._player('E', '9000000002', active=False)
        organizer = self._user('ann_org', self.tournament, mobile='9111111111')
        self.tournament.write({
            'organizer_uid': organizer.id,
            'organizer_contact': '9111111111, 9222222222',
        })
        get = self.tournament._ac_wa_announcement_recipients
        players, skipped = get('players')
        self.assertEqual([p for _n, p in players], ['919876543210', '919000000001'])
        self.assertEqual(skipped, 2)
        organizers, _skipped = get('organizers')
        self.assertEqual([p for _n, p in organizers], ['919111111111', '919222222222'])
        both, _skipped = get('both')
        self.assertEqual(len(both), 4)

    def test_long_text_is_shortened_for_whatsapp(self):
        body = 'word ' * 300
        ann = self.tournament._ac_wa_create_announcement('general', body.strip(), 'players')
        detail = ann._template_values()['detail']
        self.assertLessEqual(len(detail), 320)
        self.assertTrue(detail.endswith('...'))
        self.assertEqual(ann.body, body.strip())

    def test_total_failure_raises(self):
        for i in range(5):
            self._player('P%s' % i, '98765432%02d' % i)
        with patch(POST, side_effect=_fail) as mocked, self.assertRaises(UserError):
            self._wizard().action_send()
        self.assertEqual(mocked.call_count, 3)

    def test_partial_failure_and_retry(self):
        for i in range(4):
            self._player('P%s' % i, '98765432%02d' % i)

        def flaky(*args, **kwargs):
            return _fail() if '9876543202' in kwargs['data'] else _ok()

        wizard = self._wizard()
        with patch(POST, side_effect=flaky):
            wizard.action_send()
        self.assertIn('Sent: 3', wizard.result)
        self.assertIn('Failed: 1', wizard.result)
        self.assertNotIn('9876543202', wizard.result)
        with patch(POST, side_effect=_ok) as mocked:
            wizard.action_retry_failed()
        self.assertEqual(mocked.call_count, 1)
        self.assertEqual(wizard._announcement()._counts()['sent'], 4)

    def test_overflow_goes_to_cron(self):
        for i in range(3):
            self._player('P%s' % i, '98765432%02d' % i)
        wizard = self._wizard()
        with patch(POST, side_effect=_ok), patch(
            'odoo.addons.ac_whatsapp.wizard.announcement_wizard.REQUEST_TIME_BUDGET', -1,
        ):
            wizard.action_send()
        ann = wizard._announcement()
        self.assertEqual(ann._counts()['pending'], 2)
        with patch(POST, side_effect=_ok):
            self.env['ac.whatsapp.announcement']._cron_deliver_pending()
        self.assertEqual(ann._counts()['sent'], 3)

    def test_group(self):
        wizard = self._wizard(audience='group')
        with self.assertRaises(UserError):
            wizard.action_send()
        self.tournament.whatsapp_group_link = 'https://chat.whatsapp.com/abc'
        with patch(POST, side_effect=_ok) as mocked:
            action = wizard.action_send()
        mocked.assert_not_called()
        self.assertTrue(action['params']['url'].startswith('https://api.whatsapp.com/send?text='))
        self.assertIn('*Change in tournament date*', wizard.group_message)
        self.assertEqual(wizard.action_open_group()['url'], 'https://chat.whatsapp.com/abc')

    def test_history_and_remove_latest(self):
        self.tournament._ac_wa_create_announcement('general', 'One', 'group')
        self.tournament._ac_wa_create_announcement('general', 'Two', 'group')
        def bodies():
            return [a['body'] for a in self.tournament._ac_wa_public_announcements()]

        self.assertEqual(bodies(), ['Two', 'One'])
        self._wizard().action_remove_current()
        self.assertEqual(bodies(), ['One'])
        self._wizard().action_remove_current()
        self.assertFalse(self.tournament._ac_wa_public_announcement())

    def test_floating_lasts_one_day(self):
        ann = self.tournament._ac_wa_create_announcement('general', 'One', 'group')
        ann.sent_at = fields.Datetime.now() - timedelta(hours=23)
        self.assertGreater(ann._public_values()['floating_seconds'], 0)
        ann.sent_at = fields.Datetime.now() - timedelta(hours=25)
        self.assertEqual(ann._public_values()['floating_seconds'], 0)

    def test_link_key(self):
        if 'website_calendar_visible' in self.tournament._fields:
            self.tournament.website_calendar_visible = True
            ann = self.tournament._ac_wa_create_announcement('general', 'x', 'group')
            self.assertEqual(ann.link_key, str(self.tournament.id))
            self.tournament.website_calendar_visible = False
        ann = self.tournament._ac_wa_create_announcement('general', 'x', 'group')
        self.assertEqual(ann.link_key, 'update-' + ann.access_token)

    def test_organiser_access(self):
        self._player()
        user = self._user('ann_owner', self.tournament)
        action = self.tournament.with_user(user).call_user_settings_action(
            'action_ac_wa_open_announcement')
        self.assertEqual(action['res_model'], 'ac.whatsapp.announcement.wizard')
        share = self.tournament.with_user(user).call_user_settings_action(
            'action_ac_wa_share_invitation')
        self.assertEqual(share['res_model'], 'ac.whatsapp.tournament.invite.wizard')
        with patch(POST, side_effect=_ok) as mocked:
            self._wizard(user=user).action_send()
        self.assertEqual(mocked.call_count, 1)

        other = self.env['auction.tournament'].create({
            'name': 'Other Cup', 'description': 'x', 'tournament_type': 'cricket',
        })
        stranger = self._user('ann_stranger', other)
        with patch(POST, side_effect=_ok) as mocked, self.assertRaises(AccessError):
            self._wizard(user=stranger).with_context(
                auction_skip_tournament_security=True).action_send()
        mocked.assert_not_called()


@tagged('post_install', '-at_install')
class TestAnnouncementHttp(HttpCase):

    def setUp(self):
        super().setUp()
        self.tournament = self.env['auction.tournament'].create({
            'name': 'Announce Http Cup', 'description': 'x', 'tournament_type': 'cricket',
        })

    def test_logo(self):
        resp = self.url_open('/r/logo/%s/%s/1.jpg' % (self.env.cr.dbname, self.tournament.id))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.content[:2], b'\xff\xd8')

    def test_poster_jpeg(self):
        import base64
        import io
        from PIL import Image
        image = Image.new('RGB', (40, 50), (20, 120, 40))
        out = io.BytesIO()
        image.save(out, 'PNG')
        self.tournament.poster_image = base64.b64encode(out.getvalue())
        resp = self.url_open('/r/poster/%s/%s/1.jpg' % (self.env.cr.dbname, self.tournament.id))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.content[:2], b'\xff\xd8')
        self.assertEqual(
            self.url_open('/r/poster/%s/0/1.jpg' % self.env.cr.dbname).status_code, 404,
        )

    def test_private_page(self):
        if 'website_calendar_visible' in self.tournament._fields:
            self.tournament.website_calendar_visible = False
        ann = self.tournament._ac_wa_create_announcement('cancellation', 'Rain <b>out</b>', 'group')
        resp = self.url_open('/calendar/squad/%s' % ann.link_key)
        self.assertEqual(resp.status_code, 200)
        self.assertIn('Rain &lt;b&gt;out&lt;/b&gt;', resp.text)
        self.assertEqual(self.url_open('/calendar/squad/update-%s' % ('a' * 24)).status_code, 404)
        ann.published = False
        self.assertEqual(self.url_open('/calendar/squad/%s' % ann.link_key).status_code, 404)

    def test_profile_banner(self):
        if 'website_calendar_visible' not in self.tournament._fields:
            self.skipTest('auction_champ_website is not installed')
        self.tournament.website_calendar_visible = True
        url = '/calendar/squad/%s' % self.tournament.id
        resp = self.url_open(url)
        self.assertEqual(resp.status_code, 200)
        self.assertNotIn('ac-ann-title', resp.text)
        self.assertNotIn('data-tab="announcements"', resp.text)
        ann = self.tournament._ac_wa_create_announcement('venue_change', 'New ground', 'group')
        resp = self.url_open(url)
        self.assertIn('Change in tournament venue', resp.text)
        self.assertIn('id="ac-ann-float"', resp.text)
        self.assertIn('data-tab="announcements"', resp.text)

        ann.sent_at = fields.Datetime.now() - timedelta(days=2)
        resp = self.url_open(url)
        self.assertNotIn('id="ac-ann-float"', resp.text)
        self.assertIn('data-panel="announcements"', resp.text)
        self.assertIn('New ground', resp.text)
