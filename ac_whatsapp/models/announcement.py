# -*- coding: utf-8 -*-
##############################################################################
#
#  AuctionChamp WhatsApp — tournament announcements
#
##############################################################################
import base64
import io
import json
import logging
import re
import secrets
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from urllib.parse import quote, urlparse

import pytz
import requests
from dateutil.relativedelta import relativedelta
from PIL import Image

from odoo import api, fields, models, tools, _
from odoo.exceptions import AccessError, UserError

from .whatsapp_api import AISENSY_CAMPAIGN_URL

_logger = logging.getLogger(__name__)

ANNOUNCEMENT_TYPES = [
    ('date_change', 'Change in tournament date'),
    ('venue_change', 'Change in tournament venue'),
    ('cancellation', 'Cancellation of tournament'),
    ('general', 'General announcement'),
]
# Wording used inside the approved Utility template.
WHATSAPP_TYPE_LABELS = {
    'date_change': 'Tournament date changed',
    'venue_change': 'Tournament venue changed',
    'cancellation': 'Tournament cancelled',
    'general': 'General update',
}
AUDIENCES = [
    ('players', 'Players'),
    ('organizers', 'Organizers'),
    ('both', 'Both'),
    ('group', 'WhatsApp Group'),
]

MAX_BODY_LENGTH = 2000
# The approved template has about 390 fixed characters; WhatsApp allows 1024.
PARAM_BUDGET = 580
MAX_DETAIL_LENGTH = 320
SEND_WORKERS = 8
SEND_TIMEOUT = 20
REQUEST_TIME_BUDGET = 30
CRON_TIME_BUDGET = 50
EARLY_ABORT_FAILURES = 3
LINK_PREFIX = 'update-'
LINK_RE = re.compile(r'^update-([A-Za-z0-9_-]{24})$')
FLOATING_LIFETIME = timedelta(days=1)
HISTORY_LIMIT = 50
LIVE_PLAYER_STATES = ('draft', 'auction', 'sold', 'unsold')


def _one_line(value, limit=None):
    text = ' '.join(str(value or '').split())
    if limit and len(text) > limit:
        cut = text[:limit - 3]
        space = cut.rfind(' ')
        if space > limit * 0.6:
            cut = cut[:space]
        text = cut.rstrip(' ,.;:-') + '...'
    return text


def _mask_phone(phone):
    phone = phone or ''
    return '*' * max(len(phone) - 4, 0) + phone[-4:]


def _post_campaign(payload):
    """HTTP only, safe to run in a worker thread."""
    try:
        return requests.post(
            AISENSY_CAMPAIGN_URL,
            headers={'Content-Type': 'application/json'},
            data=json.dumps(payload),
            timeout=SEND_TIMEOUT,
        ), None
    except Exception as exc:
        return None, 'Could not reach AiSensy API: %s' % exc


class AcWhatsappAnnouncement(models.Model):
    _name = 'ac.whatsapp.announcement'
    _description = 'Tournament Announcement'
    _order = 'sent_at desc, id desc'
    _rec_name = 'announcement_type'

    tournament_id = fields.Many2one(
        'auction.tournament', required=True, ondelete='cascade', index=True,
    )
    announcement_type = fields.Selection(ANNOUNCEMENT_TYPES, required=True)
    body = fields.Text(required=True)
    audience = fields.Selection(AUDIENCES, required=True)
    sent_at = fields.Datetime(required=True, default=fields.Datetime.now)
    sent_by_id = fields.Many2one('res.users', ondelete='set null')
    tz = fields.Char(default='Asia/Kolkata')
    published = fields.Boolean(default=True, index=True)
    access_token = fields.Char(
        required=True, copy=False, index=True,
        default=lambda self: secrets.token_urlsafe(18),
    )
    link_key = fields.Char()
    skipped_count = fields.Integer()
    recipient_ids = fields.One2many(
        'ac.whatsapp.announcement.recipient', 'announcement_id',
    )

    # ── Display ───────────────────────────────────────────────────────────

    def _type_label(self):
        self.ensure_one()
        return dict(ANNOUNCEMENT_TYPES).get(self.announcement_type, '')

    def _timestamp_label(self):
        self.ensure_one()
        try:
            tz = pytz.timezone(self.tz or 'Asia/Kolkata')
        except pytz.UnknownTimeZoneError:
            tz = pytz.timezone('Asia/Kolkata')
        local = pytz.utc.localize(self.sent_at).astimezone(tz)
        return '%d %s, %d:%s' % (
            local.day, local.strftime('%b %Y'),
            int(local.strftime('%I')), local.strftime('%M %p'),
        )

    def _public_values(self):
        self.ensure_one()
        remaining = (self.sent_at + FLOATING_LIFETIME - fields.Datetime.now()).total_seconds()
        return {
            'id': self.id,
            'floating_seconds': max(0, int(remaining)),
            'kind': self.announcement_type,
            'type_label': self._type_label(),
            'body': self.body or '',
            # QWeb collapses blank lines, so each line is rendered separately.
            'lines': (self.body or '').splitlines(),
            'preview_lines': [line for line in (self.body or '').splitlines() if line.strip()],
            'updated': self._timestamp_label(),
        }

    def _public_url(self):
        self.ensure_one()
        return '%s/calendar/squad/%s' % (
            self.tournament_id._ac_wa_base_url(), self.link_key,
        )

    # ── Message content ───────────────────────────────────────────────────

    def _template_values(self):
        self.ensure_one()
        tournament = self.tournament_id.sudo()
        values = {
            'tournament': _one_line(tournament.name, 80) or 'Tournament',
            'announcement_type': WHATSAPP_TYPE_LABELS.get(self.announcement_type, 'Update'),
            'date': _one_line(tournament._ac_wa_announcement_dates(), 60) or 'To be announced',
            'venue': _one_line(tournament.get_venue_label(), 60) or 'To be announced',
        }
        used = sum(len(v) for v in values.values()) + 40
        limit = max(80, min(MAX_DETAIL_LENGTH, PARAM_BUDGET - used))
        values.update({
            'detail': _one_line(self.body, limit),
            'description': _one_line(tournament.description, 80),
            'link_key': self.link_key or str(tournament.id),
        })
        return values

    def _full_text(self):
        """Plain WhatsApp text with the complete announcement."""
        self.ensure_one()
        tournament = self.tournament_id.sudo()
        lines = ['*%s*' % self._type_label(), '', '*%s*' % (tournament.name or 'Tournament')]
        if (tournament.description or '').strip():
            lines.append(tournament.description.strip())
        lines.append('')
        dates = tournament._ac_wa_announcement_dates()
        venue = tournament.get_venue_label()
        if dates:
            lines.append('📅 Date: %s' % dates)
        if venue:
            lines.append('📍 Venue: %s' % venue)
        if dates or venue:
            lines.append('')
        lines.extend([self.body or '', '', 'View update: %s' % self._public_url()])
        return '\n'.join(lines)

    def _share_url(self):
        return 'https://api.whatsapp.com/send?text=%s' % quote(self._full_text(), safe='')

    # ── Delivery ──────────────────────────────────────────────────────────

    @api.model
    def _commit_progress(self):
        if not getattr(threading.current_thread(), 'testing', False):
            self.env.cr.commit()

    def _send_batch(self, recipients, values, media_url):
        """Send to a batch and record each outcome. Returns the sent count."""
        Api = self.env['ac.whatsapp.api'].sudo()
        outcomes = []
        if Api.get_provider() == 'aisensy':
            payloads = [
                Api._aisensy_announcement_payload(
                    rec.phone,
                    dict(values, name=_one_line(rec.name, 40) or 'there'),
                    media_url,
                )
                for rec in recipients
            ]
            if len(payloads) == 1:
                responses = [_post_campaign(payloads[0])]
            else:
                with ThreadPoolExecutor(max_workers=SEND_WORKERS) as pool:
                    responses = list(pool.map(_post_campaign, payloads))
            for payload, (resp, error) in zip(payloads, responses):
                if error:
                    outcomes.append(error)
                    continue
                try:
                    Api._aisensy_parse_response(resp, payload)
                    outcomes.append(None)
                except Exception as exc:
                    outcomes.append(str(exc.args[0] if exc.args else exc))
        else:
            body = self._full_text()
            for rec in recipients:
                try:
                    Api._send_announcement_text(rec.phone, body, media_url)
                    outcomes.append(None)
                except Exception as exc:
                    outcomes.append(str(exc.args[0] if exc.args else exc))

        sent = 0
        for rec, error in zip(recipients, outcomes):
            if error is None:
                sent += 1
                rec.write({'state': 'sent', 'error': False})
            else:
                rec.write({'state': 'failed', 'error': error[:500]})
        return sent

    def _lock_pending(self, limit):
        self.env['ac.whatsapp.announcement.recipient'].flush()
        self.env.cr.execute("""
            SELECT id FROM ac_whatsapp_announcement_recipient
             WHERE announcement_id = %s AND state = 'pending'
             ORDER BY id LIMIT %s
               FOR UPDATE SKIP LOCKED
        """, (self.id, limit))
        return self.env['ac.whatsapp.announcement.recipient'].sudo().browse(
            [row[0] for row in self.env.cr.fetchall()]
        )

    def _deliver(self, time_budget, abort_if_none_sent=False):
        """Send pending messages until done or out of time."""
        self.ensure_one()
        values = self._template_values()
        media_url = self.tournament_id._ac_wa_logo_public_url()
        self.env['ac.whatsapp.api'].require_public_media_url(media_url)
        deadline = time.monotonic() + time_budget
        probing = abort_if_none_sent
        failures = 0
        while True:
            batch = self._lock_pending(1 if probing else SEND_WORKERS)
            if not batch:
                if probing:
                    self._raise_nothing_sent()
                return
            sent = self._send_batch(batch, values, media_url)
            if probing:
                if not sent:
                    failures += 1
                    if failures >= EARLY_ABORT_FAILURES:
                        self._raise_nothing_sent()
                    continue
                probing = False
            self._commit_progress()
            if time.monotonic() > deadline:
                self._queue_remaining()
                return

    def _raise_nothing_sent(self):
        failed = self.recipient_ids.filtered(lambda r: r.state == 'failed')[:1]
        raise UserError(_(
            'The announcement was not sent.\n%s'
        ) % (failed.error or _('No recipients were available.')))

    def _queue_remaining(self):
        cron = self.env.ref('ac_whatsapp.ir_cron_announcement_delivery', raise_if_not_found=False)
        if cron and self.recipient_ids.filtered(lambda r: r.state == 'pending'):
            cron.sudo()._trigger()

    @api.model
    def _cron_deliver_pending(self):
        pending = self.env['ac.whatsapp.announcement.recipient'].sudo().search(
            [('state', '=', 'pending')], order='id', limit=1,
        )
        if not pending:
            return
        announcement = pending.announcement_id
        announcement._deliver(CRON_TIME_BUDGET)
        remaining = self.env['ac.whatsapp.announcement.recipient'].sudo().search(
            [('state', '=', 'pending')], order='id', limit=1,
        )
        if remaining:
            remaining.announcement_id._queue_remaining()

    def _counts(self):
        self.ensure_one()
        counts = {'sent': 0, 'failed': 0, 'pending': 0}
        for rec in self.recipient_ids:
            counts[rec.state] += 1
        return counts

    def _result_summary(self):
        self.ensure_one()
        counts = self._counts()
        lines = [_('Sent: %s') % counts['sent']]
        if counts['pending']:
            lines.append(_('Still sending in the background: %s') % counts['pending'])
        lines.append(_('Skipped (no valid mobile number or duplicate): %s') % self.skipped_count)
        lines.append(_('Failed: %s') % counts['failed'])
        failed = self.recipient_ids.filtered(lambda r: r.state == 'failed')
        if failed:
            lines.append('')
            for rec in failed[:20]:
                lines.append('%s (%s): %s' % (
                    rec.name or '-', _mask_phone(rec.phone), _one_line(rec.error, 160),
                ))
            if len(failed) > 20:
                lines.append(_('...and %s more') % (len(failed) - 20))
        return '\n'.join(lines)


class AcWhatsappAnnouncementRecipient(models.Model):
    _name = 'ac.whatsapp.announcement.recipient'
    _description = 'Tournament Announcement Recipient'
    _order = 'id'

    announcement_id = fields.Many2one(
        'ac.whatsapp.announcement', required=True, ondelete='cascade', index=True,
    )
    name = fields.Char()
    phone = fields.Char(required=True)
    state = fields.Selection(
        [('pending', 'Pending'), ('sent', 'Sent'), ('failed', 'Failed')],
        default='pending', required=True, index=True,
    )
    error = fields.Char()


class AuctionTournament(models.Model):
    _inherit = 'auction.tournament'

    # ── Access ────────────────────────────────────────────────────────────

    def _ac_wa_check_announcement_access(self):
        """Only people who can edit this tournament may announce for it."""
        self.ensure_one()
        if self.env.su:
            return
        user = self.env.user
        if not (user.has_group('auction_module.group_auction_group')
                or user.has_group('auction_module.group_auction_group_admin')):
            raise AccessError(_('You are not allowed to send announcements.'))
        tournament = self.with_context(auction_skip_tournament_security=False)
        tournament.check_access_rights('write')
        tournament.check_access_rule('write')
        if not tournament.search_count([('id', '=', self.id)]):
            raise AccessError(_('You are not allowed to send announcements for this tournament.'))
        if hasattr(tournament, '_saas_assert_writable'):
            tournament.with_context(saas_skip_freeze=False)._saas_assert_writable(
                operation='send announcements',
            )

    def call_user_settings_action(self, action_name):
        if action_name == 'action_ac_wa_open_announcement':
            action = self.action_ac_wa_open_announcement()
            action['context']['from_user_settings'] = True
            return action
        if action_name == 'action_ac_wa_share_invitation':
            action = self.action_ac_wa_share_invitation()
            ctx = dict(action.get('context') or {})
            ctx['from_user_settings'] = True
            action['context'] = ctx
            return action
        return super().call_user_settings_action(action_name)

    def action_ac_wa_open_announcement(self):
        self.ensure_one()
        self._ac_wa_check_announcement_access()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Announcement'),
            'res_model': 'ac.whatsapp.announcement.wizard',
            'view_mode': 'form',
            'views': [(False, 'form')],
            'target': 'new',
            'context': {'default_tournament_id': self.id},
        }

    # ── Lookup ────────────────────────────────────────────────────────────

    def _ac_wa_published_announcements(self, limit=HISTORY_LIMIT):
        self.ensure_one()
        Announcement = self.env['ac.whatsapp.announcement'].sudo()
        # The table is missing when the server restarts before -u ac_whatsapp.
        if not tools.sql.table_exists(self.env.cr, Announcement._table):
            return Announcement
        return Announcement.search([
            ('tournament_id', '=', self.id), ('published', '=', True),
        ], limit=limit)

    def _ac_wa_latest_announcement(self):
        return self._ac_wa_published_announcements(limit=1)

    def _ac_wa_public_announcements(self):
        """Published announcements, newest first."""
        return [ann._public_values() for ann in self._ac_wa_published_announcements()]

    def _ac_wa_public_announcement(self):
        """Values for the banner on the public tournament profile."""
        latest = self._ac_wa_latest_announcement()
        return latest._public_values() if latest else False

    # ── Facts and links ───────────────────────────────────────────────────

    @api.model
    def _ac_wa_base_url(self):
        return (self.env['ir.config_parameter'].sudo().get_param('web.base.url') or '').rstrip('/')

    def _ac_wa_announcement_dates(self):
        self.ensure_one()
        return self.format_tournament_dates() or self.tournament_date_display or ''

    def _ac_wa_profile_is_public(self):
        """Mirror the visibility rules of /calendar/squad/<id>."""
        self.ensure_one()
        tournament = self.sudo().with_context(
            active_test=False, auction_skip_tournament_security=True,
        )
        if 'website_calendar_visible' not in tournament._fields:
            return False
        if not tournament.website_calendar_visible:
            return False
        complete = bool(tournament.auction_declared_complete)
        if not complete:
            Player = tournament.env['auction.team.player']
            domain = [('tournament_id', '=', tournament.id), ('icon_player', '=', False)]
            complete = (
                not Player.search_count(domain + [('state', 'in', ('draft', 'auction', 'unsold'))])
                and bool(Player.search_count(domain + [('state', '=', 'sold')]))
            )
        if not complete:
            return True
        dates = tournament._iter_tournament_dates()
        today = fields.Date.context_today(tournament)
        return bool(dates and dates[-1] >= today - relativedelta(months=3))

    def _ac_wa_logo_public_url(self):
        self.ensure_one()
        version = int(time.mktime(self.sudo().write_date.timetuple())) if self.sudo().write_date else 0
        return '%s/r/logo/%s/%s/%s.jpg' % (
            self._ac_wa_base_url(), self.env.cr.dbname, self.id, version,
        )

    def _ac_wa_logo_jpeg(self):
        """Logo as a JPEG, which WhatsApp always accepts."""
        self.ensure_one()
        raw = self.sudo().logo
        try:
            image = Image.open(io.BytesIO(base64.b64decode(raw or b'')))
            image.load()
        except Exception:
            with tools.file_open('auction_module/static/img/default_tournament_logo.jpg', 'rb') as handle:
                return handle.read()
        image.thumbnail((800, 800))
        if image.mode in ('RGBA', 'LA', 'P'):
            image = image.convert('RGBA')
            canvas = Image.new('RGB', image.size, (255, 255, 255))
            canvas.paste(image, mask=image.split()[3])
            image = canvas
        elif image.mode != 'RGB':
            image = image.convert('RGB')
        out = io.BytesIO()
        image.save(out, 'JPEG', quality=88)
        return out.getvalue()

    def _ac_wa_group_link(self):
        self.ensure_one()
        link = (self.sudo().whatsapp_group_link or '').strip()
        if not link:
            return ''
        if '://' not in link:
            link = 'https://' + link
        parsed = urlparse(link)
        if parsed.scheme not in ('http', 'https') or not parsed.netloc:
            return ''
        return link

    # ── Recipients ────────────────────────────────────────────────────────

    @api.model
    def _ac_wa_clean_phone(self, raw):
        raw = (raw or '').strip()
        if not raw or '@' in raw or re.search(r'[A-Za-z]', raw):
            return ''
        try:
            digits = self.env['ac.whatsapp.api'].normalize_phone(raw)
        except UserError:
            return ''
        return digits if 11 <= len(digits) <= 15 else ''

    def _ac_wa_organizer_contacts(self):
        self.ensure_one()
        tournament = self.sudo()
        users = tournament.organizer_uid | tournament.organizer_uids
        if 'saas_user_id' in tournament._fields:
            users |= tournament.saas_user_id
        contacts = []
        for user in users.filtered('active'):
            partner = user.partner_id
            phone = next((
                p for p in (partner.mobile, partner.phone, user.login)
                if self._ac_wa_clean_phone(p)
            ), '')
            contacts.append((user.name or 'Organizer', phone))
        contact = (tournament.organizer_contact or '').strip()
        if contact:
            parts = [p for p in re.split(r'[,/;|]', contact) if self._ac_wa_clean_phone(p)]
            name = tournament.organizer_name or 'Organizer'
            if parts:
                # Organizer Contact usually stands in for a login without a number.
                contacts = [c for c in contacts if c[1]]
                contacts.extend((name, p) for p in parts)
            elif not users:
                contacts.append((name, ''))
        return contacts

    def _ac_wa_announcement_recipients(self, audience):
        """Return ([(name, phone)], skipped_count) for an audience."""
        self.ensure_one()
        contacts = []
        if audience in ('players', 'both'):
            players = self.env['auction.team.player'].sudo().with_context(
                active_test=True, auction_skip_tournament_security=True,
            ).search_read([
                ('tournament_id', '=', self.id),
                ('state', 'in', LIVE_PLAYER_STATES),
            ], ['name', 'contact'], order='id')
            contacts.extend((p['name'] or 'Player', p['contact']) for p in players)
        if audience in ('organizers', 'both'):
            contacts.extend(self._ac_wa_organizer_contacts())
        seen, recipients, skipped = set(), [], 0
        for name, raw in contacts:
            phone = self._ac_wa_clean_phone(raw)
            if not phone or phone in seen:
                skipped += 1
                continue
            seen.add(phone)
            recipients.append((name, phone))
        return recipients, skipped

    def _ac_wa_create_announcement(self, announcement_type, body, audience, recipients=(), skipped=0):
        self.ensure_one()
        token = secrets.token_urlsafe(18)
        tz = self.env.context.get('tz') or self.env.user.tz or 'Asia/Kolkata'
        if tz == 'UTC':
            tz = 'Asia/Kolkata'
        return self.env['ac.whatsapp.announcement'].sudo().create({
            'tournament_id': self.id,
            'announcement_type': announcement_type,
            'body': body,
            'audience': audience,
            'sent_by_id': self.env.uid,
            'tz': tz,
            'access_token': token,
            'link_key': (
                str(self.id) if self._ac_wa_profile_is_public() else LINK_PREFIX + token
            ),
            'skipped_count': skipped,
            'recipient_ids': [
                (0, 0, {'name': name, 'phone': phone}) for name, phone in recipients
            ],
        })
