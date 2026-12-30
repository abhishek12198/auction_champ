# -*- coding: utf-8 -*-
##############################################################################
#
#  AuctionChamp WhatsApp — player fields + confirmation helpers
#
##############################################################################
import base64
import hashlib
import logging
import re
import secrets
from datetime import timedelta
from html import escape
from urllib.parse import quote

from odoo import api, fields, models, _
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

_CANCEL_TOKEN_RE = re.compile(r'^[0-9a-f]{32}$')
CANCEL_KEY_RE = re.compile(
    r'^(?P<db_name>[A-Za-z0-9_.\-]+)-(?P<token>[A-Za-z0-9_\-]{32})$'
)
CANCEL_OTP_TTL_MINUTES = 10
CANCEL_OTP_MAX_ATTEMPTS = 5
CANCEL_OTP_RESEND_SECONDS = 60


def _new_cancel_token():
    return secrets.token_hex(16)


class AuctionTeamPlayer(models.Model):
    _inherit = 'auction.team.player'

    email = fields.Char(
        string='Email',
        help='Optional. Used to email the player-card PDF after registration.',
    )
    card_access_token = fields.Char(
        string='Card Access Token',
        copy=False,
        index=True,
        default=lambda self: secrets.token_urlsafe(24),
        help='Secret token required to download the player card via public link.',
    )
    cancel_access_token = fields.Char(
        string='Cancel Access Token',
        copy=False,
        index=True,
        # No default: Odoo would reuse one default value for every existing row.
        help='Secret token required to cancel this registration via the public link.',
    )
    cancel_otp_hash = fields.Char(copy=False)
    cancel_otp_salt = fields.Char(copy=False)
    cancel_otp_expires = fields.Datetime(copy=False)
    cancel_otp_sent_at = fields.Datetime(copy=False)
    cancel_otp_attempts = fields.Integer(copy=False, default=0)
    registration_confirm_sent = fields.Boolean(
        string='Registration Confirm Sent',
        default=False,
        copy=False,
        help='True after the registration confirmation email was attempted.',
    )
    registration_whatsapp_sent = fields.Boolean(
        string='Registration WhatsApp Sent',
        default=False,
        copy=False,
        help='True after a registration confirmation WhatsApp message was sent.',
    )

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not vals.get('card_access_token'):
                vals['card_access_token'] = secrets.token_urlsafe(24)
            if not vals.get('cancel_access_token'):
                vals['cancel_access_token'] = _new_cancel_token()
        return super().create(vals_list)

    def init(self):
        super().init()
        # Replace cancel tokens that were shared by earlier installs.
        cr = self.env.cr
        cr.execute("""
            SELECT id FROM auction_team_player
             WHERE cancel_access_token IN (
                SELECT cancel_access_token FROM auction_team_player
                 WHERE cancel_access_token IS NOT NULL
                 GROUP BY cancel_access_token
                HAVING count(*) > 1
             )
        """)
        ids = [row[0] for row in cr.fetchall()]
        for start in range(0, len(ids), 1000):
            chunk = ids[start:start + 1000]
            cr.execute("""
                UPDATE auction_team_player p
                   SET cancel_access_token = v.token
                  FROM unnest(%s::int[], %s::varchar[]) AS v(id, token)
                 WHERE p.id = v.id
            """, (chunk, [_new_cancel_token() for _id in chunk]))
        if ids:
            self.invalidate_cache(['cancel_access_token'])

    def _ac_wa_normalize_phone(self):
        """Return digits-only mobile suitable for wa.me (best-effort)."""
        self.ensure_one()
        return ''.join(ch for ch in (self.contact or '') if ch.isdigit())

    def _ac_wa_card_url(self, db_name=None):
        """Absolute secure PDF URL for this player."""
        self.ensure_one()
        if not self.card_access_token:
            self.sudo().write({'card_access_token': secrets.token_urlsafe(24)})
        base = self.env['ir.config_parameter'].sudo().get_param('web.base.url', '').rstrip('/')
        db_name = db_name or self.env.cr.dbname
        return '{}/{}/player/card/{}?token={}'.format(
            base, db_name, self.id, self.card_access_token,
        )

    def _ac_wa_cancel_key(self, db_name=None):
        """Suffix for the short /r/cancel/<key> link: '<db>-<token>'."""
        self.ensure_one()
        return '{}-{}'.format(
            db_name or self.env.cr.dbname, self._ac_wa_ensure_cancel_token(),
        )

    def _ac_wa_ensure_cancel_token(self):
        """Return a unique alphanumeric cancel token, creating one if needed."""
        self.ensure_one()
        Player = self.env['auction.team.player'].sudo().with_context(active_test=False)
        token = self.cancel_access_token or ''
        shared = token and Player.search_count([
            ('cancel_access_token', '=', token),
            ('id', '!=', self.id),
        ])
        if shared or not _CANCEL_TOKEN_RE.match(token):
            token = _new_cancel_token()
            self.sudo().write({'cancel_access_token': token})
        return token

    def _ac_wa_cancel_url(self, db_name=None):
        """Absolute public URL that lets this player cancel while still draft."""
        self.ensure_one()
        base = self.env['ir.config_parameter'].sudo().get_param('web.base.url', '').rstrip('/')
        return '{}/r/cancel/{}'.format(base, self._ac_wa_cancel_key(db_name=db_name))

    def _ac_wa_cancel_token_matches(self, token):
        """Constant-time compare of the public cancel token."""
        self.ensure_one()
        expected = (self.cancel_access_token or '').strip()
        given = (token or '').strip()
        if not expected or not given or len(expected) != len(given):
            return False
        return secrets.compare_digest(expected, given)

    def _ac_wa_cancel_block_reason(self):
        """Return why this player cannot cancel, or False when allowed."""
        self.ensure_one()
        if self.state != 'draft':
            return 'not_draft'
        if self.tournament_id.sudo().block_player_cancellation:
            return 'cancel_blocked'
        return False

    def _ac_wa_cancel_needs_refund_note(self):
        """True when a paid tournament fee may need an organiser refund."""
        self.ensure_one()
        tournament = self.tournament_id
        fee = 0
        if tournament and 'registration_fee' in tournament._fields:
            fee = tournament.registration_fee or 0
        return bool(self.amount_paid and fee)

    def _ac_wa_cancel_otp_pending(self):
        """True when a cancel code is still valid and can be entered."""
        self.ensure_one()
        return bool(
            self.cancel_otp_hash
            and self.cancel_otp_expires
            and self.cancel_otp_expires >= fields.Datetime.now()
            and (self.cancel_otp_attempts or 0) < CANCEL_OTP_MAX_ATTEMPTS
        )

    def _ac_wa_masked_cancel_mobile(self):
        """Show only the last 4 digits of the registered WhatsApp number."""
        self.ensure_one()
        digits = ''.join(ch for ch in (self.contact or '') if ch.isdigit())
        if len(digits) < 4:
            return 'your WhatsApp number'
        return '******%s' % digits[-4:]

    def _ac_wa_hash_cancel_otp(self, code, salt):
        self.ensure_one()
        raw = '%s:%s:%s' % (salt, self.id, code)
        return hashlib.sha256(raw.encode('utf-8')).hexdigest()

    def _ac_wa_clear_cancel_otp(self):
        self.ensure_one()
        self.sudo().write({
            'cancel_otp_hash': False,
            'cancel_otp_salt': False,
            'cancel_otp_expires': False,
            'cancel_otp_attempts': 0,
        })

    def _ac_wa_new_cancel_otp(self):
        return '%04d' % secrets.randbelow(10000)

    def action_ac_wa_send_cancel_otp(self, token, force=False):
        """Send a 4-digit WhatsApp code before a draft registration can be cancelled."""
        self.ensure_one()
        if not self._ac_wa_cancel_token_matches(token):
            return {'ok': False, 'reason': 'invalid_token'}
        block_reason = self._ac_wa_cancel_block_reason()
        if block_reason:
            return {'ok': False, 'reason': block_reason}
        if not (self.contact or '').strip():
            return {'ok': False, 'reason': 'no_mobile'}

        now = fields.Datetime.now()
        if (
            not force
            and self._ac_wa_cancel_otp_pending()
        ):
            return {
                'ok': True,
                'resent': False,
                'mobile': self._ac_wa_masked_cancel_mobile(),
            }
        if (
            force
            and self.cancel_otp_sent_at
            and (now - self.cancel_otp_sent_at).total_seconds() < CANCEL_OTP_RESEND_SECONDS
        ):
            return {
                'ok': False,
                'reason': 'cooldown',
                'mobile': self._ac_wa_masked_cancel_mobile(),
            }

        code = self._ac_wa_new_cancel_otp()
        salt = secrets.token_hex(8)
        try:
            self.env['ac.whatsapp.api'].sudo().send_cancel_otp(
                self.contact, self, code,
            )
        except UserError as exc:
            _logger.warning(
                'Cancel OTP WhatsApp failed for player %s: %s', self.id, exc,
            )
            return {'ok': False, 'reason': 'send_failed'}
        except Exception:
            _logger.exception('Cancel OTP WhatsApp failed for player %s', self.id)
            return {'ok': False, 'reason': 'send_failed'}

        self.sudo().write({
            'cancel_otp_hash': self._ac_wa_hash_cancel_otp(code, salt),
            'cancel_otp_salt': salt,
            'cancel_otp_expires': now + timedelta(minutes=CANCEL_OTP_TTL_MINUTES),
            'cancel_otp_sent_at': now,
            'cancel_otp_attempts': 0,
        })
        return {
            'ok': True,
            'resent': True,
            'mobile': self._ac_wa_masked_cancel_mobile(),
        }

    def action_ac_wa_verify_cancel_otp(self, token, code):
        """Cancel only after the WhatsApp code matches."""
        self.ensure_one()
        if not self._ac_wa_cancel_token_matches(token):
            return {'ok': False, 'reason': 'invalid_token'}
        block_reason = self._ac_wa_cancel_block_reason()
        if block_reason:
            return {'ok': False, 'reason': block_reason}
        if not self.cancel_otp_hash or not self.cancel_otp_salt:
            return {'ok': False, 'reason': 'no_code'}
        if not self.cancel_otp_expires or self.cancel_otp_expires < fields.Datetime.now():
            self._ac_wa_clear_cancel_otp()
            return {'ok': False, 'reason': 'expired'}
        if (self.cancel_otp_attempts or 0) >= CANCEL_OTP_MAX_ATTEMPTS:
            self._ac_wa_clear_cancel_otp()
            return {'ok': False, 'reason': 'locked'}

        given = ''.join(ch for ch in (code or '') if ch.isdigit())
        expected = self._ac_wa_hash_cancel_otp(given, self.cancel_otp_salt)
        if len(given) != 4 or not secrets.compare_digest(expected, self.cancel_otp_hash):
            attempts = (self.cancel_otp_attempts or 0) + 1
            vals = {'cancel_otp_attempts': attempts}
            if attempts >= CANCEL_OTP_MAX_ATTEMPTS:
                vals.update({
                    'cancel_otp_hash': False,
                    'cancel_otp_salt': False,
                    'cancel_otp_expires': False,
                })
                self.sudo().write(vals)
                return {'ok': False, 'reason': 'locked'}
            self.sudo().write(vals)
            return {'ok': False, 'reason': 'mismatch'}

        self._ac_wa_clear_cancel_otp()
        return self.action_ac_wa_cancel_registration(token)

    def action_ac_wa_cancel_registration(self, token):
        """Cancel a draft registration by moving the player to the recycle bin.

        Returns a dict with ``ok`` and either player details or a ``reason``.
        """
        self.ensure_one()
        if not self._ac_wa_cancel_token_matches(token):
            return {'ok': False, 'reason': 'invalid_token'}
        block_reason = self._ac_wa_cancel_block_reason()
        if block_reason:
            return {'ok': False, 'reason': block_reason}
        info = {
            'ok': True,
            'name': self.name or 'Player',
            'tournament': self.tournament_id.name if self.tournament_id else 'the tournament',
            'sl_no': self.sl_no or '',
            'amount_paid': self._ac_wa_cancel_needs_refund_note(),
        }
        self.sudo().unlink()
        return info

    def _ac_wa_confirmation_message(self, db_name=None):
        """Plain-text registration confirmation.

        Mirrors the AiSensy template; the Cancel Registration button is
        replaced by its link because plain text cannot carry buttons.
        """
        self.ensure_one()
        tournament_name = (
            self.tournament_id.name if self.tournament_id else 'the tournament'
        )
        serial_number = self.sl_no or '—'
        cancel_url = self._ac_wa_cancel_url(db_name=db_name)
        return (
            'Registration Received\n'
            '\n'
            'Hi {player_name},\n'
            '\n'
            'Thank you for registering. We have received your player '
            'registration for {tournament_name}.\n'
            '\n'
            'Player Registration No: {serial_number}\n'
            '\n'
            'Please keep this registration number for your records and '
            'future communication with the organiser.\n'
            '\n'
            'Your registration is currently under review. You can cancel it '
            'using the link below until the review is complete.\n'
            '\n'
            'Cancel Registration: {cancel_url}\n'
            '\n'
            'We look forward to seeing you at the tournament.\n'
            '\n'
            'AuctionChamp Team'
        ).format(
            player_name=self.name or 'Player',
            tournament_name=tournament_name,
            serial_number=serial_number,
            cancel_url=cancel_url,
        )

    def _ac_wa_share_url(self, db_name=None):
        """WhatsApp URL with confirmation text (prefills chat to player mobile)."""
        self.ensure_one()
        text = self._ac_wa_confirmation_message(db_name=db_name)
        phone = self._ac_wa_normalize_phone()
        encoded = quote(text)
        if phone:
            return 'https://api.whatsapp.com/send?phone={}&text={}'.format(phone, encoded)
        return 'https://api.whatsapp.com/send?text={}'.format(encoded)

    def action_ac_wa_send_registration_whatsapp(self, db_name=None):
        """Send registration confirmation to the player's WhatsApp (AiSensy / Twilio / Meta)."""
        Api = self.env['ac.whatsapp.api']
        for player in self:
            contact = (player.contact or '').strip()
            if not contact:
                _logger.info(
                    'ac_whatsapp: skip WhatsApp confirm — no mobile for player %s',
                    player.id,
                )
                continue
            if not Api.is_configured():
                _logger.warning(
                    'ac_whatsapp: WhatsApp API not configured for provider %s; '
                    'skip player %s. For AiSensy set the API key and live '
                    'registration campaign name in Settings → WhatsApp.',
                    Api.get_provider(),
                    player.id,
                )
                continue
            try:
                Api.send_registration_confirmation(contact, player, db_name=db_name)
                player.sudo().write({'registration_whatsapp_sent': True})
                _logger.info(
                    'ac_whatsapp: registration WhatsApp sent for player %s',
                    player.id,
                )
            except Exception:
                _logger.exception(
                    'Failed to send registration WhatsApp for player %s',
                    player.id,
                )
        return True

    def _ac_wa_maybe_send_registration_whatsapp(self, db_name=None):
        """Auto-send if enabled in settings and not already sent."""
        ICP = self.env['ir.config_parameter'].sudo()
        raw = ICP.get_param('ac_whatsapp.auto_send_registration')
        if raw in (None, False, ''):
            enabled = True  # default on until explicitly disabled
        else:
            enabled = str(raw).strip().lower() in ('1', 'true', 'yes', 'y', 'on')
        if not enabled:
            return False
        players = self.filtered(
            lambda p: p.exists()
            and (p.contact or '').strip()
            and not p.registration_whatsapp_sent
        )
        if not players:
            return False
        return players.action_ac_wa_send_registration_whatsapp(db_name=db_name)

    def _ac_wa_render_card_pdf(self):
        """Return (pdf_bytes, filename) for this player's themed card."""
        self.ensure_one()
        tournament = self.tournament_id
        if self.photo and not self.photo_card:
            self._compute_photo_card()
            self.flush(['photo_card'])
        if tournament and tournament.logo and not tournament.logo_card:
            tournament._compute_logo_card()
            tournament.flush(['logo_card'])

        theme = (tournament.player_display_template or 'vanilla') if tournament else 'vanilla'
        if tournament and tournament.tournament_type == 'football':
            report_ref = 'auction_module.action_report_player_card_football'
        else:
            report_map = {
                'vanilla': 'auction_module.action_report_player_card',
                'butterscotch': 'auction_module.action_report_player_card_butterscotch',
                'strawberry': 'auction_module.action_report_player_card_strawberry',
                'cherry': 'auction_module.action_report_player_card_cherry',
                'pistah': 'auction_module.action_report_player_card_pistah',
                'lemon': 'auction_module.action_report_player_card_lemon',
                'standard': 'auction_module.action_report_player_card_standard',
                'blueberry': 'auction_module.action_report_player_card_blackberry',
                'blackberry': 'auction_module.action_report_player_card_blackberry_matte',
            }
            report_ref = report_map.get(theme, 'auction_module.action_report_player_card')

        report = self.env.ref(report_ref).sudo().with_context(skip_player_card_compress=True)
        pdf_content, _ = report._render_qweb_pdf([self.id])
        safe_name = ''.join(
            ch if ch.isalnum() or ch in ('-', '_') else '_'
            for ch in (self.name or 'player')
        )[:40]
        return pdf_content, 'player_card_%s.pdf' % safe_name

    def action_ac_wa_send_registration_email(self):
        """Email confirmation + player-card PDF when email is set."""
        Mail = self.env['mail.mail'].sudo()
        Attachment = self.env['ir.attachment'].sudo()
        for player in self:
            email = (player.email or '').strip()
            if not email:
                continue
            try:
                pdf_content, filename = player._ac_wa_render_card_pdf()
                card_url = player._ac_wa_card_url()
                attachment = Attachment.create({
                    'name': filename,
                    'type': 'binary',
                    'datas': base64.b64encode(pdf_content),
                    'mimetype': 'application/pdf',
                    # Do not bind to the player: that makes mail.message inherit
                    # tournament/SaaS record rules and can block attachment read
                    # during send for non-superuser admins.
                })
                cancel_url = player._ac_wa_cancel_url()
                body = _(
                    '<p>Hi %(name)s,</p>'
                    '<p>Thank you for registering. We have received your player '
                    'registration for <strong>%(tournament)s</strong>.</p>'
                    '<p>Player Registration No: <strong>%(serial)s</strong></p>'
                    '<p>Please keep this registration number for your records and '
                    'future communication with the organiser.</p>'
                    '<p>Your player card PDF is attached. '
                    'You can also download it securely here:<br/>'
                    '<a href="%(url)s">%(url)s</a></p>'
                    '<p>Your registration is currently under review. You can cancel it '
                    'using the link below until the review is complete.</p>'
                    '<p><a href="%(cancel_url)s">Cancel Registration</a></p>'
                    '<p>We look forward to seeing you at the tournament.</p>'
                    '<p>AuctionChamp Team</p>'
                ) % {
                    'name': escape(player.name or 'Player'),
                    'tournament': escape(player.tournament_id.name or 'the tournament'),
                    'serial': player.sl_no or '—',
                    'url': card_url,
                    'cancel_url': cancel_url,
                }
                Mail.create({
                    'subject': _('Registration received — %s') % (
                        player.tournament_id.name or 'AuctionChamp'
                    ),
                    'body_html': body,
                    'email_to': email,
                    'attachment_ids': [(4, attachment.id)],
                    'auto_delete': True,
                }).send()
                player.sudo().write({'registration_confirm_sent': True})
            except Exception:
                _logger.exception(
                    'Failed to email registration confirmation for player %s',
                    player.id,
                )
        return True
