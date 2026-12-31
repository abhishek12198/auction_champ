# -*- coding: utf-8 -*-
##############################################################################
#
#  AuctionChamp WhatsApp — tournament invitation share
#
##############################################################################
import base64
import io
import logging
import re
import time
from urllib.parse import quote

from PIL import Image

from odoo import fields, models, _

_logger = logging.getLogger(__name__)


class AuctionTournament(models.Model):
    _inherit = 'auction.tournament'

    block_player_cancellation = fields.Boolean(
        string='Block Player Cancellation',
        default=False,
        copy=False,
        help='When on, players cannot cancel their registration from the '
             'WhatsApp or email cancel link, even while it is in Draft. '
             'When off, players can cancel while their registration is in Draft.',
    )

    def _register_hook(self):
        super()._register_hook()
        # Create the column on a restart without -u, so tournament reads keep working.
        try:
            with self.env.cr.savepoint():
                self.env.cr.execute("""
                    SELECT 1 FROM information_schema.columns
                     WHERE table_name = 'auction_tournament'
                       AND column_name = 'block_player_cancellation'
                """)
                if not self.env.cr.fetchone():
                    self.env.cr.execute("""
                        ALTER TABLE auction_tournament
                            ADD COLUMN block_player_cancellation boolean DEFAULT FALSE
                    """)
        except Exception:
            _logger.warning(
                'Could not ensure auction_tournament.block_player_cancellation',
                exc_info=True,
            )

    def _ac_wa_one_line(self, value, limit=None):
        text = ' '.join(str(value or '').split())
        if limit and len(text) > limit:
            text = text[:limit - 3].rstrip() + '...'
        return text

    def _ac_wa_share_recipient_numbers(self):
        """Organizer Contact numbers, one per line, for the share wizard."""
        self.ensure_one()
        numbers = []
        for part in re.split(r'[,/;|\n]+', self.organizer_contact or ''):
            part = part.strip()
            if part and re.search(r'\d', part) and not re.search(r'[A-Za-z@]', part):
                numbers.append(part)
        return numbers

    def _ac_wa_invite_profile_url(self):
        """Public tournament profile, when the website calendar page is available."""
        self.ensure_one()
        if hasattr(self, '_ac_wa_profile_is_public') and not self._ac_wa_profile_is_public():
            return ''
        base = self._ac_wa_base_url() if hasattr(self, '_ac_wa_base_url') else (
            self.env['ir.config_parameter'].sudo().get_param('web.base.url', '') or ''
        ).rstrip('/')
        if not base:
            return ''
        return '{}/calendar/squad/{}'.format(base, self.id)

    def _ac_wa_invite_values(self):
        """Single-line values for the approved tournament invitation template."""
        self.ensure_one()
        date_label = ''
        if hasattr(self, 'format_tournament_dates'):
            date_label = self.format_tournament_dates(fmt='%d %B %Y') or ''
        venue = ''
        if hasattr(self, 'get_venue_label'):
            venue = self.get_venue_label() or ''
        return {
            'tournament': self._ac_wa_one_line(self.name or 'Tournament', 120) or 'Tournament',
            'description': self._ac_wa_one_line(self.description, 280) or '-',
            'date': self._ac_wa_one_line(date_label, 80) or '-',
            'venue': self._ac_wa_one_line(venue, 160) or '-',
            'registration_url': self._ac_wa_one_line(self.registration_url, 300) or '-',
            'profile_url': self._ac_wa_one_line(self._ac_wa_invite_profile_url(), 300) or '-',
            'organizer_name': self._ac_wa_one_line(self.organizer_name, 80) or 'AuctionChamp',
            'organizer_contact': self._ac_wa_one_line(self.organizer_contact, 80) or '-',
            'group_link': self._ac_wa_one_line(self.whatsapp_group_link, 200) or '-',
        }

    def _ac_wa_poster_public_url(self):
        """Absolute public JPEG URL for the tournament poster."""
        self.ensure_one()
        if not self.poster_image:
            return False
        base = self._ac_wa_base_url() if hasattr(self, '_ac_wa_base_url') else (
            self.env['ir.config_parameter'].sudo().get_param('web.base.url', '') or ''
        ).rstrip('/')
        version = int(time.mktime(self.sudo().write_date.timetuple())) if self.sudo().write_date else 0
        return '{}/r/poster/{}/{}/{}.jpg'.format(base, self.env.cr.dbname, self.id, version)

    def _ac_wa_poster_jpeg(self):
        """Poster as JPEG. WhatsApp image headers reject some other formats."""
        self.ensure_one()
        raw = self.sudo().poster_image
        if not raw:
            return b''
        try:
            image = Image.open(io.BytesIO(base64.b64decode(raw)))
            image.load()
        except Exception:
            return b''
        image.thumbnail((1600, 1600))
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

    def _ac_wa_invitation_caption(self):
        """Invitation text in the same layout as the approved WhatsApp template."""
        self.ensure_one()
        values = self._ac_wa_invite_values()
        return (
            '🏏 *You\'re Invited to Play!*\n\n'
            '*{tournament}*\n'
            '{description}\n\n'
            '📅 *Date:* {date}\n'
            '📍 *Venue:* {venue}\n\n'
            'Get ready for the battle! Register now and be part of the tournament.\n\n'
            '🔗 *Player Registration:* {registration_url}\n\n'
            '🏆 *Tournament Details:* {profile_url}\n\n'
            '🌐 www.auctionchamp.live\n\n'
            '*Registrations are OPEN! Secure your spot today!*\n\n'
            '— *Team {organizer_name}*. See you there.'
        ).format(**values)[:1024]

    def _ac_wa_invitation_message(self):
        """Text-only fallback for WhatsApp Web (includes poster URL)."""
        self.ensure_one()
        body = self._ac_wa_invitation_caption()
        poster_url = self._ac_wa_poster_public_url()
        if poster_url:
            return '🖼️ Tournament Poster:\n{}\n\n{}'.format(poster_url, body)[:4000]
        return body

    def _ac_wa_invitation_url(self, message=None):
        self.ensure_one()
        text = message if message is not None else self._ac_wa_invitation_message()
        return 'https://web.whatsapp.com/send?text={}'.format(quote(text, safe=''))

    def action_share_whatsapp(self):
        """Tournament Share on WhatsApp sends through the invitation wizard."""
        return self.action_ac_wa_share_invitation()

    def action_ac_wa_share_invitation(self):
        """Open invite wizard: send poster + invitation to the typed numbers."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Share on WhatsApp'),
            'res_model': 'ac.whatsapp.tournament.invite.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_tournament_id': self.id,
            },
        }
