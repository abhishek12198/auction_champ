# -*- coding: utf-8 -*-
##############################################################################
#
#  AuctionChamp WhatsApp — Meta Cloud API + Twilio + AiSensy client
#
##############################################################################
import base64
import io
import ipaddress
import json
import logging
import re
from urllib.parse import urlparse

import requests

from odoo import api, models, _
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

GRAPH_VERSION = 'v21.0'
AISENSY_CAMPAIGN_URL = 'https://backend.aisensy.com/campaign/t1/api/v2'
# Approved template player_registration_received: three body values, then
# the suffix of the dynamic Cancel Registration URL button.
AISENSY_DEFAULT_REG_PARAMS = '["{{name}}","{{tournament}}","{{sl_no}}","{{cancel_key}}"]'
AISENSY_DEFAULT_OTP_PARAMS = '["{{otp}}"]'
# Approved template tournament_registration_update: six body values, then
# the suffix of the dynamic View update URL button.
AISENSY_DEFAULT_ANNOUNCEMENT_CAMPAIGN = 'Tournament Announcements'
AISENSY_DEFAULT_ANNOUNCEMENT_PARAMS = (
    '["{{name}}","{{tournament}}","{{announcement_type}}","{{date}}",'
    '"{{venue}}","{{detail}}","{{link_key}}"]'
)
# Approved template tournament_play_invite: seven body values and an IMAGE header.
AISENSY_DEFAULT_INVITE_CAMPAIGN = 'Tournament Play Invite'
AISENSY_PREVIOUS_INVITE_CAMPAIGN = 'Tournament Invite'
AISENSY_DEFAULT_INVITE_PARAMS = (
    '["{{tournament}}","{{description}}","{{date}}","{{venue}}",'
    '"{{registration_url}}","{{profile_url}}","{{organizer_name}}"]'
)
# Earlier installs saved a shorter list, or the previous seven-value invite.
AISENSY_LEGACY_INVITE_PARAMS = '["{{tournament}}","{{registration_url}}"]'
AISENSY_PREVIOUS_INVITE_PARAMS = (
    '["{{tournament}}","{{description}}","{{date}}","{{venue}}",'
    '"{{registration_url}}","{{organizer_contact}}","{{group_link}}"]'
)
_AISENSY_DEFAULT_INVITE_PARAMS = AISENSY_DEFAULT_INVITE_PARAMS

try:
    from twilio.rest import Client as TwilioClient
except ImportError:  # pragma: no cover
    TwilioClient = None


class AcWhatsappApi(models.AbstractModel):
    _name = 'ac.whatsapp.api'
    _description = 'WhatsApp API Client (Twilio / Meta / AiSensy)'

    # ── Provider / config ─────────────────────────────────────────────────

    @api.model
    def get_provider(self):
        ICP = self.env['ir.config_parameter'].sudo()
        return (ICP.get_param('ac_whatsapp.provider') or 'twilio').strip().lower()

    @api.model
    def is_configured(self):
        provider = self.get_provider()
        if provider == 'twilio':
            return self._twilio_is_configured()
        if provider == 'aisensy':
            return self._aisensy_is_configured()
        return self._meta_is_configured()

    @api.model
    def normalize_phone(self, phone, default_country_code=None):
        """Return digits-only E.164 without leading +."""
        ICP = self.env['ir.config_parameter'].sudo()
        if default_country_code is None:
            default_country_code = (
                ICP.get_param('ac_whatsapp.default_country_code') or '91'
            ).strip()
        digits = re.sub(r'\D', '', phone or '')
        if not digits:
            raise UserError(_('Please enter a valid mobile number.'))
        if digits.startswith(default_country_code) and len(digits) >= 10 + len(default_country_code):
            return digits
        if len(digits) == 10 and default_country_code:
            return '%s%s' % (default_country_code, digits)
        if digits.startswith('0') and len(digits) == 11 and default_country_code:
            return '%s%s' % (default_country_code, digits[1:])
        return digits

    @api.model
    def public_media_url_problem(self, url):
        """Return why WhatsApp cannot download this media URL, or False."""
        url = (url or '').strip()
        shown = url.split('?', 1)[0][:180] or '-'
        parsed = urlparse(url)
        host = (parsed.hostname or '').strip().lower().rstrip('.')
        local_host = (
            not host
            or host in ('localhost', 'localhost.localdomain')
            or host.endswith('.localhost')
            or host.endswith('.local')
        )
        private_ip = False
        if host and not local_host:
            try:
                ip = ipaddress.ip_address(host)
            except ValueError:
                ip = None
            private_ip = bool(ip and (
                ip.is_private or ip.is_loopback or ip.is_link_local
                or ip.is_reserved or ip.is_multicast or ip.is_unspecified
            ))
        if parsed.scheme != 'https' or local_host or private_ip:
            return _(
                'WhatsApp cannot download the poster from %s. '
                'AiSensy accepts the request and then fails with Media upload error, '
                'so the phone never receives the message. '
                'Set the website address to a public HTTPS URL that serves this poster, then send again.'
            ) % shown
        return False

    @api.model
    def require_public_media_url(self, url):
        problem = self.public_media_url_problem(url)
        if problem:
            raise UserError(problem)
        return url

    @api.model
    def _whatsapp_address(self, phone):
        """Twilio WhatsApp address: whatsapp:+E164."""
        digits = self.normalize_phone(phone)
        return 'whatsapp:+%s' % digits

    # ── Public send API (routes by provider) ──────────────────────────────

    @api.model
    def send_text(self, phone, body):
        provider = self.get_provider()
        if provider == 'twilio':
            return self._twilio_send_text(phone, body)
        if provider == 'aisensy':
            return self._aisensy_send_text(phone, body)
        return self._meta_send_text(phone, body)

    @api.model
    def send_registration_confirmation(self, phone, player, db_name=None):
        """
        Send player registration confirmation.
        Twilio / Meta: free-form text body.
        AiSensy: live API campaign with approved template params.
        """
        provider = self.get_provider()
        if provider == 'twilio':
            return self._twilio_send_registration(phone, player, db_name=db_name)
        if provider == 'aisensy':
            return self._aisensy_send_registration(phone, player, db_name=db_name)
        body = player._ac_wa_confirmation_message(db_name=db_name)
        return self._meta_send_text(phone, body)

    @api.model
    def send_cancel_otp(self, phone, player, otp):
        """Send the 4-digit cancel code to the registered WhatsApp number."""
        provider = self.get_provider()
        if provider == 'aisensy':
            return self._aisensy_send_cancel_otp(phone, player, otp)
        body = '%s is your verification code. For your security, do not share this code.' % otp
        return self.send_text(phone, body)

    @api.model
    def registration_includes_cancel(self):
        """Whether the registration message gives the player a cancel option."""
        if self.get_provider() != 'aisensy':
            return True
        raw = (
            self.env['ir.config_parameter'].sudo().get_param(
                'ac_whatsapp.aisensy_registration_params'
            ) or AISENSY_DEFAULT_REG_PARAMS
        )
        return '{{cancel_key}}' in raw or '{{cancel_url}}' in raw

    @api.model
    def send_image(self, phone, media_id=None, image_link=None, caption=None):
        provider = self.get_provider()
        if provider == 'twilio':
            if not image_link:
                raise UserError(_(
                    'Twilio image messages require a public image URL '
                    '(media_id upload is Meta-only).'
                ))
            return self._twilio_send_media(phone, image_link, body=caption)
        if provider == 'aisensy':
            if not image_link:
                raise UserError(_(
                    'AiSensy image messages require a public image URL.'
                ))
            return self._aisensy_send_invite_or_media(
                phone, media_url=image_link, caption=caption,
            )
        return self._meta_send_image(
            phone, media_id=media_id, image_link=image_link, caption=caption,
        )

    @api.model
    def send_tournament_invitation(self, tournament, phone, caption=None):
        tournament.ensure_one()
        caption = caption if caption is not None else tournament._ac_wa_invitation_caption()
        poster_url = tournament._ac_wa_poster_public_url()
        provider = self.get_provider()
        if provider == 'twilio':
            if poster_url:
                return self._twilio_send_media(phone, poster_url, body=caption)
            return self._twilio_send_text(phone, caption)
        if provider == 'aisensy':
            return self._aisensy_send_invitation(
                tournament, phone, caption=caption, poster_url=poster_url,
            )
        if tournament.poster_image:
            media_id = self.upload_tournament_poster(tournament)
            return self._meta_send_image(phone, media_id=media_id, caption=caption)
        return self._meta_send_text(phone, caption)

    # ══════════════════════════════════════════════════════════════════════
    # Twilio
    # ══════════════════════════════════════════════════════════════════════

    @api.model
    def _twilio_is_configured(self):
        ICP = self.env['ir.config_parameter'].sudo()
        sid = (ICP.get_param('ac_whatsapp.twilio_account_sid') or '').strip()
        token = (ICP.get_param('ac_whatsapp.twilio_auth_token') or '').strip()
        from_wa = (ICP.get_param('ac_whatsapp.twilio_from') or '').strip()
        return bool(sid and token and from_wa and TwilioClient is not None)

    @api.model
    def _twilio_client(self):
        if TwilioClient is None:
            raise UserError(_(
                'Python package "twilio" is not installed.\n'
                'Run: pip install twilio'
            ))
        ICP = self.env['ir.config_parameter'].sudo()
        sid = (ICP.get_param('ac_whatsapp.twilio_account_sid') or '').strip()
        token = (ICP.get_param('ac_whatsapp.twilio_auth_token') or '').strip()
        from_wa = (ICP.get_param('ac_whatsapp.twilio_from') or '').strip()
        if not sid or not token or not from_wa:
            raise UserError(_(
                'Twilio WhatsApp is not configured.\n'
                'Go to Settings → WhatsApp and set Account SID, Auth Token, '
                'and From WhatsApp number (e.g. whatsapp:+14155238886).'
            ))
        if not from_wa.startswith('whatsapp:'):
            from_wa = 'whatsapp:+%s' % re.sub(r'\D', '', from_wa)
        return TwilioClient(sid, token), from_wa

    @api.model
    def _twilio_send_text(self, phone, body):
        client, from_wa = self._twilio_client()
        to_wa = self._whatsapp_address(phone)
        try:
            message = client.messages.create(
                from_=from_wa,
                to=to_wa,
                body=body or '',
            )
        except Exception as exc:
            _logger.exception('Twilio WhatsApp text send failed')
            raise UserError(_('Twilio WhatsApp error: %s') % exc) from exc
        return {'ok': True, 'message_id': message.sid, 'provider': 'twilio', 'raw': message.sid}

    @api.model
    def _twilio_send_media(self, phone, media_url, body=None):
        self.require_public_media_url(media_url)
        client, from_wa = self._twilio_client()
        to_wa = self._whatsapp_address(phone)
        kwargs = {
            'from_': from_wa,
            'to': to_wa,
            'media_url': [media_url],
        }
        if body:
            kwargs['body'] = (body or '')[:1600]
        try:
            message = client.messages.create(**kwargs)
        except Exception as exc:
            _logger.exception('Twilio WhatsApp media send failed')
            raise UserError(_('Twilio WhatsApp error: %s') % exc) from exc
        return {'ok': True, 'message_id': message.sid, 'provider': 'twilio', 'raw': message.sid}

    @api.model
    def _twilio_build_content_variables(self, player, db_name=None):
        """
        Build content_variables JSON for the registration Content Template.
        Default maps Twilio sample slots:
          1 = player name, 2 = tournament name
        Override via setting ac_whatsapp.twilio_registration_variables
        (JSON object whose values may use placeholders).
        """
        ICP = self.env['ir.config_parameter'].sudo()
        card_url = player._ac_wa_card_url(db_name=db_name)
        tournament = player.tournament_id
        if tournament and tournament.tournament_type == 'football':
            role_or_pos = (
                player.dominant_position_id.name
                or player.dominant_position_id.code
                or player.role
                or ''
            )
        else:
            role_or_pos = player.role or ''

        values = {
            'name': player.name or 'Player',
            'tournament': tournament.name if tournament else 'Tournament',
            'sl_no': str(player.sl_no or ''),
            'role': role_or_pos,
            'mobile': player.contact or '',
            'email': (player.email or '').strip(),
            'card_url': card_url,
        }

        raw_map = (ICP.get_param('ac_whatsapp.twilio_registration_variables') or '').strip()
        if raw_map:
            try:
                template_map = json.loads(raw_map)
            except Exception as exc:
                raise UserError(_(
                    'Invalid Twilio registration variables JSON in Settings: %s'
                ) % exc) from exc
            out = {}
            for key, pattern in template_map.items():
                text = str(pattern)
                for placeholder, val in values.items():
                    text = text.replace('{{%s}}' % placeholder, val)
                out[str(key)] = text
            return out

        # Default matches typical 2-variable Content Template (like Twilio sample)
        return {
            '1': values['name'],
            '2': values['tournament'],
        }

    @api.model
    def _twilio_send_registration(self, phone, player, db_name=None):
        """
        Send plain text registration confirmation only (no Content Template).
        Content Templates like Twilio's sample appointment SID add buttons and
        replace the body with template copy — not wanted for registration.
        """
        body = player._ac_wa_confirmation_message(db_name=db_name)
        return self._twilio_send_text(phone, body)

    # ══════════════════════════════════════════════════════════════════════
    # Meta Cloud API (kept as alternate provider)
    # ══════════════════════════════════════════════════════════════════════

    @api.model
    def _meta_is_configured(self):
        ICP = self.env['ir.config_parameter'].sudo()
        token = (ICP.get_param('ac_whatsapp.access_token') or '').strip()
        phone_id = (ICP.get_param('ac_whatsapp.phone_number_id') or '').strip()
        return bool(token and phone_id)

    @api.model
    def _meta_credentials(self):
        ICP = self.env['ir.config_parameter'].sudo()
        token = (ICP.get_param('ac_whatsapp.access_token') or '').strip()
        phone_id = (ICP.get_param('ac_whatsapp.phone_number_id') or '').strip()
        if not token or not phone_id:
            raise UserError(_(
                'Meta WhatsApp Cloud API is not configured.\n'
                'Go to Settings → WhatsApp and set Access Token and Phone Number ID, '
                'or switch Provider to Twilio or AiSensy.'
            ))
        return token, phone_id

    @api.model
    def _graph_url(self, path):
        return 'https://graph.facebook.com/%s/%s' % (GRAPH_VERSION, path.lstrip('/'))

    @api.model
    def _raise_api_error(self, response, fallback='WhatsApp API request failed'):
        try:
            data = response.json()
        except Exception:
            data = {}
        err = (data.get('error') or {})
        msg = err.get('message') or response.text or fallback
        code = err.get('code')
        details = err.get('error_data', {}).get('details') or err.get('error_user_msg') or ''
        full = msg
        if details:
            full = '%s\n%s' % (msg, details)
        if code:
            full = '[%s] %s' % (code, full)
        _logger.error('WhatsApp API error: %s | body=%s', full, data)
        raise UserError(_('WhatsApp API error: %s') % full)

    @api.model
    def upload_media_bytes(self, content, filename, mime_type):
        token, phone_id = self._meta_credentials()
        url = self._graph_url('%s/media' % phone_id)
        files = {'file': (filename, io.BytesIO(content), mime_type)}
        data = {'messaging_product': 'whatsapp', 'type': mime_type}
        try:
            resp = requests.post(
                url,
                headers={'Authorization': 'Bearer %s' % token},
                data=data,
                files=files,
                timeout=60,
            )
        except Exception as exc:
            _logger.exception('WhatsApp media upload failed')
            raise UserError(_('Could not reach WhatsApp API: %s') % exc) from exc
        if resp.status_code >= 400:
            self._raise_api_error(resp, 'Media upload failed')
        media_id = (resp.json() or {}).get('id')
        if not media_id:
            raise UserError(_('WhatsApp did not return a media id.'))
        return media_id

    @api.model
    def upload_tournament_poster(self, tournament):
        tournament.ensure_one()
        if not tournament.poster_image:
            raise UserError(_('This tournament has no poster image. Upload one first.'))
        raw = base64.b64decode(tournament.poster_image)
        mime = 'image/jpeg'
        filename = 'tournament_poster.jpg'
        if raw[:8] == b'\x89PNG\r\n\x1a\n':
            mime = 'image/png'
            filename = 'tournament_poster.png'
        return self.upload_media_bytes(raw, filename, mime)

    @api.model
    def _meta_send_image(self, phone, media_id=None, image_link=None, caption=None):
        token, phone_id = self._meta_credentials()
        to = self.normalize_phone(phone)
        if not media_id and not image_link:
            raise UserError(_('Image media id or public link is required.'))
        image_payload = {}
        if media_id:
            image_payload['id'] = media_id
        else:
            image_payload['link'] = image_link
        if caption:
            image_payload['caption'] = (caption or '')[:1024]
        payload = {
            'messaging_product': 'whatsapp',
            'recipient_type': 'individual',
            'to': to,
            'type': 'image',
            'image': image_payload,
        }
        return self._meta_send_message(payload)

    @api.model
    def _meta_send_text(self, phone, body):
        to = self.normalize_phone(phone)
        payload = {
            'messaging_product': 'whatsapp',
            'recipient_type': 'individual',
            'to': to,
            'type': 'text',
            'text': {'preview_url': True, 'body': body or ''},
        }
        return self._meta_send_message(payload)

    @api.model
    def _meta_send_message(self, payload):
        token, phone_id = self._meta_credentials()
        url = self._graph_url('%s/messages' % phone_id)
        try:
            resp = requests.post(
                url,
                headers={
                    'Authorization': 'Bearer %s' % token,
                    'Content-Type': 'application/json',
                },
                data=json.dumps(payload),
                timeout=45,
            )
        except Exception as exc:
            _logger.exception('WhatsApp send failed')
            raise UserError(_('Could not reach WhatsApp API: %s') % exc) from exc
        if resp.status_code >= 400:
            self._raise_api_error(resp, 'Send message failed')
        data = resp.json() or {}
        messages = data.get('messages') or []
        wa_id = messages[0].get('id') if messages else False
        return {'ok': True, 'message_id': wa_id, 'provider': 'meta', 'raw': data}

    # ══════════════════════════════════════════════════════════════════════
    # AiSensy API Campaigns
    # ══════════════════════════════════════════════════════════════════════

    @api.model
    def _aisensy_is_configured(self):
        ICP = self.env['ir.config_parameter'].sudo()
        api_key = (ICP.get_param('ac_whatsapp.aisensy_api_key') or '').strip()
        campaigns = [
            (ICP.get_param('ac_whatsapp.aisensy_registration_campaign') or '').strip(),
            (ICP.get_param('ac_whatsapp.aisensy_invite_campaign') or '').strip(),
            (ICP.get_param('ac_whatsapp.aisensy_text_campaign') or '').strip(),
        ]
        return bool(api_key and any(campaigns))

    def _register_hook(self):
        super()._register_hook()
        # Upgrade saved invitation params that no longer match the approved template.
        try:
            ICP = self.env['ir.config_parameter'].sudo()
            current = (ICP.get_param('ac_whatsapp.aisensy_invite_params') or '').strip()
            if self._aisensy_invite_params_are_legacy(current):
                ICP.set_param('ac_whatsapp.aisensy_invite_params', AISENSY_DEFAULT_INVITE_PARAMS)
            campaign = (ICP.get_param('ac_whatsapp.aisensy_invite_campaign') or '').strip()
            if campaign in ('', AISENSY_PREVIOUS_INVITE_CAMPAIGN):
                ICP.set_param('ac_whatsapp.aisensy_invite_campaign', AISENSY_DEFAULT_INVITE_CAMPAIGN)
        except Exception:
            _logger.warning('Could not upgrade AiSensy invitation template params', exc_info=True)

    @api.model
    def _aisensy_invite_params_are_legacy(self, raw):
        compact = ''.join((raw or '').split())
        legacy = {
            ''.join(AISENSY_LEGACY_INVITE_PARAMS.split()),
            ''.join(AISENSY_PREVIOUS_INVITE_PARAMS.split()),
        }
        return (not compact) or compact in legacy

    @api.model
    def _aisensy_invite_param_patterns(self):
        raw = (
            self.env['ir.config_parameter'].sudo().get_param('ac_whatsapp.aisensy_invite_params')
            or ''
        ).strip()
        if self._aisensy_invite_params_are_legacy(raw):
            return AISENSY_DEFAULT_INVITE_PARAMS
        return raw

    @api.model
    def _aisensy_api_key(self):
        api_key = (
            self.env['ir.config_parameter'].sudo().get_param('ac_whatsapp.aisensy_api_key')
            or ''
        ).strip()
        if not api_key:
            raise UserError(_(
                'AiSensy is not configured.\n'
                'Go to Settings → WhatsApp and set the AiSensy API Campaign key.'
            ))
        return api_key

    @api.model
    def _aisensy_destination(self, phone):
        return '+%s' % self.normalize_phone(phone)

    @api.model
    def _aisensy_player_values(self, player, db_name=None):
        player.ensure_one()
        tournament = player.tournament_id
        if tournament and tournament.tournament_type == 'football':
            role_or_pos = (
                player.dominant_position_id.name
                or player.dominant_position_id.code
                or player.role
                or ''
            )
        else:
            role_or_pos = player.role or ''
        return {
            'name': player.name or 'Player',
            'tournament': tournament.name if tournament else 'Tournament',
            'sl_no': str(player.sl_no or ''),
            'role': role_or_pos,
            'mobile': player.contact or '',
            'email': (player.email or '').strip(),
            'card_url': player._ac_wa_card_url(db_name=db_name),
            'cancel_url': player._ac_wa_cancel_url(db_name=db_name),
            'cancel_key': player._ac_wa_cancel_key(db_name=db_name),
            'registration_url': (tournament.registration_url or '') if tournament else '',
        }

    @api.model
    def _aisensy_fill_params(self, raw_patterns, values, default_json):
        raw = (raw_patterns or '').strip() or default_json
        try:
            patterns = json.loads(raw)
        except Exception as exc:
            raise UserError(_('Invalid AiSensy template params JSON in Settings: %s') % exc) from exc
        if not isinstance(patterns, list):
            raise UserError(_('AiSensy template params must be a JSON list of strings.'))
        filled = []
        for pattern in patterns:
            text = str(pattern)
            for placeholder, val in values.items():
                text = text.replace('{{%s}}' % placeholder, val or '')
            filled.append(text if text else '-')
        return filled

    @api.model
    def _aisensy_send_campaign(
        self, phone, campaign_name, user_name, template_params=None, media_url=None,
        media_filename=None, buttons=None,
    ):
        campaign_name = (campaign_name or '').strip()
        if not campaign_name:
            raise UserError(_(
                'Set the AiSensy API campaign name in Settings → WhatsApp.'
            ))
        if '/' in campaign_name:
            raise UserError(_(
                'AiSensy campaign names cannot contain "/". Copy the live API campaign name from Campaigns.'
            ))
        payload = {
            'apiKey': self._aisensy_api_key(),
            'campaignName': campaign_name,
            'destination': self._aisensy_destination(phone),
            'userName': (user_name or 'AuctionChamp Player')[:256],
            'source': 'AuctionChamp',
            'templateParams': list(template_params or []),
        }
        if media_url:
            self.require_public_media_url(media_url)
            payload['media'] = {
                'url': media_url,
                'filename': media_filename or 'tournament_poster.jpg',
            }
        if buttons:
            payload['buttons'] = buttons
        try:
            resp = requests.post(
                AISENSY_CAMPAIGN_URL,
                headers={'Content-Type': 'application/json'},
                data=json.dumps(payload),
                timeout=45,
            )
        except Exception as exc:
            _logger.exception('AiSensy WhatsApp send failed')
            raise UserError(_('Could not reach AiSensy API: %s') % exc) from exc
        return self._aisensy_parse_response(resp, payload)

    @api.model
    def _aisensy_parse_response(self, resp, payload):
        try:
            data = resp.json() or {}
        except Exception:
            data = {}
        if resp.status_code >= 400 or str(data.get('success', 'true')).lower() == 'false':
            msg = (
                data.get('errorMessage')
                or data.get('message')
                or resp.text
                or 'AiSensy API request failed'
            )
            if 'template params does not match' in str(msg).lower():
                msg = _(
                    '%s. Sent %s template value(s); the approved campaign template '
                    'needs a different count. Update the template params '
                    'in Settings → WhatsApp so the JSON list length matches the template.'
                ) % (msg, len(payload.get('templateParams') or []))
            trace = data.get('aisTraceId')
            if trace:
                msg = '%s (aisTraceId: %s)' % (msg, trace)
            _logger.error('AiSensy API error: %s | body=%s', msg, data)
            raise UserError(_('AiSensy WhatsApp error: %s') % msg)
        return {
            'ok': True,
            'message_id': data.get('submitted_message_id') or data.get('messageId'),
            'provider': 'aisensy',
            'raw': data,
        }

    @api.model
    def _aisensy_send_registration(self, phone, player, db_name=None):
        ICP = self.env['ir.config_parameter'].sudo()
        campaign = (ICP.get_param('ac_whatsapp.aisensy_registration_campaign') or '').strip()
        if not campaign:
            raise UserError(_(
                'Set the AiSensy registration campaign name in Settings → WhatsApp.'
            ))
        values = self._aisensy_player_values(player, db_name=db_name)
        # WhatsApp rejects template values containing newlines, tabs or long runs of spaces.
        values = {key: ' '.join(str(val or '').split()) for key, val in values.items()}
        params = self._aisensy_fill_params(
            ICP.get_param('ac_whatsapp.aisensy_registration_params'),
            values,
            AISENSY_DEFAULT_REG_PARAMS,
        )
        return self._aisensy_send_campaign(
            phone,
            campaign,
            player.name or 'Player',
            template_params=params,
        )

    @api.model
    def _aisensy_send_invitation(self, tournament, phone, caption=None, poster_url=None):
        ICP = self.env['ir.config_parameter'].sudo()
        campaign = (
            ICP.get_param('ac_whatsapp.aisensy_invite_campaign')
            or AISENSY_DEFAULT_INVITE_CAMPAIGN
        ).strip()
        if not campaign:
            raise UserError(_(
                'Set the AiSensy invitation campaign name in Settings → WhatsApp.'
            ))
        values = tournament._ac_wa_invite_values()
        values.update({
            'caption': caption or tournament._ac_wa_invitation_caption(),
            'poster_url': poster_url or '',
        })
        values = {key: ' '.join(str(val or '').split()) for key, val in values.items()}
        params = self._aisensy_fill_params(
            self._aisensy_invite_param_patterns(),
            values,
            _AISENSY_DEFAULT_INVITE_PARAMS,
        )
        if campaign in (AISENSY_DEFAULT_INVITE_CAMPAIGN, AISENSY_PREVIOUS_INVITE_CAMPAIGN) and len(params) != 7:
            raise UserError(_(
                'The tournament invitation campaign needs 7 template values, '
                'but Settings → WhatsApp currently sends %s. '
                'Set the invitation template params to %s.'
            ) % (len(params), AISENSY_DEFAULT_INVITE_PARAMS))
        raw_attach = ICP.get_param('ac_whatsapp.aisensy_invite_attach_poster')
        if raw_attach in (None, False, ''):
            attach_poster = True
        else:
            attach_poster = str(raw_attach).strip().lower() in ('1', 'true', 'yes', 'y', 'on')
        media_url = poster_url if (attach_poster and poster_url) else None
        return self._aisensy_send_campaign(
            phone,
            campaign,
            tournament.name or 'AuctionChamp',
            template_params=params,
            media_url=media_url,
            media_filename='tournament_poster.jpg',
        )

    @api.model
    def _aisensy_send_cancel_otp(self, phone, player, otp):
        ICP = self.env['ir.config_parameter'].sudo()
        campaign = (ICP.get_param('ac_whatsapp.aisensy_otp_campaign') or '').strip()
        if not campaign:
            raise UserError(_(
                'Set the AiSensy cancel code campaign name in Settings → WhatsApp.'
            ))
        code = ''.join(ch for ch in str(otp or '') if ch.isdigit())
        params = self._aisensy_fill_params(
            ICP.get_param('ac_whatsapp.aisensy_otp_params'),
            {'otp': code},
            AISENSY_DEFAULT_OTP_PARAMS,
        )
        return self._aisensy_send_campaign(
            phone,
            campaign,
            player.name or 'AuctionChamp Player',
            template_params=params,
            buttons=[{
                'type': 'button',
                'sub_type': 'url',
                'index': 0,
                'parameters': [{'type': 'text', 'text': code}],
            }],
        )

    @api.model
    def _aisensy_send_text(self, phone, body):
        ICP = self.env['ir.config_parameter'].sudo()
        campaign = (ICP.get_param('ac_whatsapp.aisensy_text_campaign') or '').strip()
        if not campaign:
            raise UserError(_(
                'AiSensy can send only approved API campaign templates.\n'
                'Set a one-variable text campaign in Settings → WhatsApp, '
                'or use the registration / invitation campaigns.'
            ))
        return self._aisensy_send_campaign(
            phone,
            campaign,
            'AuctionChamp',
            template_params=[(body or '-')[:1024]],
        )

    @api.model
    def _aisensy_send_invite_or_media(self, phone, media_url=None, caption=None):
        ICP = self.env['ir.config_parameter'].sudo()
        campaign = (
            ICP.get_param('ac_whatsapp.aisensy_invite_campaign')
            or ICP.get_param('ac_whatsapp.aisensy_text_campaign')
            or ''
        ).strip()
        return self._aisensy_send_campaign(
            phone,
            campaign,
            'AuctionChamp',
            template_params=[(caption or '-')[:1024]],
            media_url=media_url,
        )

    # ── Tournament announcements ──────────────────────────────────────────

    @api.model
    def _announcement_campaign(self):
        ICP = self.env['ir.config_parameter'].sudo()
        return (
            ICP.get_param('ac_whatsapp.aisensy_announcement_campaign')
            or AISENSY_DEFAULT_ANNOUNCEMENT_CAMPAIGN
        ).strip()

    @api.model
    def announcement_is_configured(self):
        if self.get_provider() == 'aisensy':
            ICP = self.env['ir.config_parameter'].sudo()
            return bool(
                (ICP.get_param('ac_whatsapp.aisensy_api_key') or '').strip()
                and self._announcement_campaign()
            )
        return self.is_configured()

    @api.model
    def _aisensy_announcement_payload(self, phone, values, media_url):
        """Build the campaign request for one announcement recipient."""
        campaign = self._announcement_campaign()
        if '/' in campaign:
            raise UserError(_(
                'AiSensy campaign names cannot contain "/". Copy the live API campaign name from Campaigns.'
            ))
        ICP = self.env['ir.config_parameter'].sudo()
        params = self._aisensy_fill_params(
            ICP.get_param('ac_whatsapp.aisensy_announcement_params'),
            values,
            AISENSY_DEFAULT_ANNOUNCEMENT_PARAMS,
        )
        self.require_public_media_url(media_url)
        return {
            'apiKey': self._aisensy_api_key(),
            'campaignName': campaign,
            'destination': self._aisensy_destination(phone),
            'userName': (values.get('name') or 'AuctionChamp Player')[:256],
            'source': 'AuctionChamp',
            'templateParams': [' '.join(p.split()) or '-' for p in params],
            'media': {'url': media_url, 'filename': 'tournament_logo.jpg'},
        }

    @api.model
    def _send_announcement_text(self, phone, body, media_url):
        """Twilio / Meta fallback for an announcement."""
        self.require_public_media_url(media_url)
        if self.get_provider() == 'twilio':
            return self._twilio_send_media(phone, media_url, body=body)
        if len(body) <= 1024:
            return self._meta_send_image(phone, image_link=media_url, caption=body)
        return self._meta_send_text(phone, body)
