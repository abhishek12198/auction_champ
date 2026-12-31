# -*- coding: utf-8 -*-
from odoo import fields, models

from .whatsapp_api import (
    AISENSY_DEFAULT_ANNOUNCEMENT_CAMPAIGN,
    AISENSY_DEFAULT_ANNOUNCEMENT_PARAMS,
    AISENSY_DEFAULT_INVITE_CAMPAIGN,
    AISENSY_DEFAULT_INVITE_PARAMS,
    AISENSY_DEFAULT_OTP_PARAMS,
    AISENSY_DEFAULT_REG_PARAMS,
)


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    ac_whatsapp_provider = fields.Selection(
        [
            ('twilio', 'Twilio'),
            ('meta', 'Meta Cloud API'),
            ('aisensy', 'AiSensy'),
        ],
        string='WhatsApp Provider',
        config_parameter='ac_whatsapp.provider',
        default='twilio',
        required=True,
    )

    # ── Twilio ────────────────────────────────────────────────────────────
    ac_whatsapp_twilio_account_sid = fields.Char(
        string='Twilio Account SID',
        config_parameter='ac_whatsapp.twilio_account_sid',
        help='From Twilio Console (starts with AC…).',
    )
    ac_whatsapp_twilio_auth_token = fields.Char(
        string='Twilio Auth Token',
        config_parameter='ac_whatsapp.twilio_auth_token',
        help='Auth Token from Twilio Console. Keep secret.',
    )
    ac_whatsapp_twilio_from = fields.Char(
        string='Twilio WhatsApp From',
        config_parameter='ac_whatsapp.twilio_from',
        default='whatsapp:+14155238886',
        help='Sandbox or approved sender, e.g. whatsapp:+14155238886',
    )
    ac_whatsapp_twilio_registration_content_sid = fields.Char(
        string='Registration Content SID',
        config_parameter='ac_whatsapp.twilio_registration_content_sid',
        help='Twilio Content Template SID (HX…) used for player registration confirmations.',
    )
    ac_whatsapp_twilio_registration_variables = fields.Char(
        string='Registration Content Variables (JSON)',
        config_parameter='ac_whatsapp.twilio_registration_variables',
        help='Optional JSON mapping template slots to placeholders, e.g. '
             '{"1":"{{name}}","2":"{{tournament}}"}. '
             'Placeholders: name, tournament, sl_no, role, mobile, email, card_url. '
             'Default is {"1":"{{name}}","2":"{{tournament}}}.',
    )
    ac_whatsapp_twilio_inbound_reply = fields.Char(
        string='Inbound auto-reply text',
        config_parameter='ac_whatsapp.twilio_inbound_reply',
        default='Message received! Thanks for contacting AuctionChamp.',
        help='TwiML reply body for POST /ac_whatsapp/twilio/reply',
    )

    # ── Meta (optional) ───────────────────────────────────────────────────
    ac_whatsapp_access_token = fields.Char(
        string='Meta Access Token',
        config_parameter='ac_whatsapp.access_token',
        help='Permanent or temporary System User token from Meta Developer Console.',
    )
    ac_whatsapp_phone_number_id = fields.Char(
        string='Meta Phone Number ID',
        config_parameter='ac_whatsapp.phone_number_id',
        help='WhatsApp Cloud API Phone Number ID (not the +91 number).',
    )
    ac_whatsapp_business_account_id = fields.Char(
        string='Meta WABA ID',
        config_parameter='ac_whatsapp.waba_id',
        help='Optional. WABA ID from Meta Business Suite.',
    )

    # ── AiSensy ───────────────────────────────────────────────────────────
    ac_whatsapp_aisensy_api_key = fields.Char(
        string='AiSensy API Campaign Key',
        config_parameter='ac_whatsapp.aisensy_api_key',
        help='AiSensy → Developer → API Campaign key. Keep secret.',
    )
    ac_whatsapp_aisensy_registration_campaign = fields.Char(
        string='Registration campaign name',
        config_parameter='ac_whatsapp.aisensy_registration_campaign',
        help='Live API campaign name used after player registration.',
    )
    ac_whatsapp_aisensy_registration_params = fields.Char(
        string='Registration template params (JSON)',
        config_parameter='ac_whatsapp.aisensy_registration_params',
        default=AISENSY_DEFAULT_REG_PARAMS,
        help='JSON list matching the approved template variable count exactly. '
             'The default matches player_registration_received, where '
             'cancel_key fills the Cancel Registration URL button. '
             'Placeholders: name, tournament, sl_no, role, mobile, email, '
             'card_url, cancel_url, cancel_key, registration_url.',
    )
    ac_whatsapp_aisensy_invite_campaign = fields.Char(
        string='Invitation campaign name',
        config_parameter='ac_whatsapp.aisensy_invite_campaign',
        default=AISENSY_DEFAULT_INVITE_CAMPAIGN,
        help='Live API campaign name used by Share on WhatsApp.',
    )
    ac_whatsapp_aisensy_invite_params = fields.Char(
        string='Invitation template params (JSON)',
        config_parameter='ac_whatsapp.aisensy_invite_params',
        default=AISENSY_DEFAULT_INVITE_PARAMS,
        help='JSON list matching the invitation template. '
             'Placeholders: tournament, description, date, venue, '
             'registration_url, organizer_contact, group_link, caption, poster_url.',
    )
    ac_whatsapp_aisensy_invite_attach_poster = fields.Boolean(
        string='Attach tournament poster on invitation',
        config_parameter='ac_whatsapp.aisensy_invite_attach_poster',
        default=True,
        help='Send the public poster URL as campaign media. Turn off if the '
             'invitation template has no media header.',
    )
    ac_whatsapp_aisensy_otp_campaign = fields.Char(
        string='Cancel code campaign name',
        config_parameter='ac_whatsapp.aisensy_otp_campaign',
        help='Live API campaign for the Authentication template that sends the '
             '4-digit cancel code.',
    )
    ac_whatsapp_aisensy_otp_params = fields.Char(
        string='Cancel code template params (JSON)',
        config_parameter='ac_whatsapp.aisensy_otp_params',
        default=AISENSY_DEFAULT_OTP_PARAMS,
        help='JSON list for the cancel-code Authentication template. '
             'The default sends the 4-digit code as {{otp}}.',
    )
    ac_whatsapp_aisensy_announcement_campaign = fields.Char(
        string='Announcement campaign name',
        config_parameter='ac_whatsapp.aisensy_announcement_campaign',
        default=AISENSY_DEFAULT_ANNOUNCEMENT_CAMPAIGN,
        help='Live API campaign used by the Announcement button on a tournament.',
    )
    ac_whatsapp_aisensy_announcement_params = fields.Char(
        string='Announcement template params (JSON)',
        config_parameter='ac_whatsapp.aisensy_announcement_params',
        default=AISENSY_DEFAULT_ANNOUNCEMENT_PARAMS,
        help='JSON list matching the announcement template. '
             'Placeholders: name, tournament, announcement_type, date, venue, '
             'detail, description, link_key.',
    )
    ac_whatsapp_aisensy_text_campaign = fields.Char(
        string='Optional one-variable text campaign',
        config_parameter='ac_whatsapp.aisensy_text_campaign',
        help='Optional live campaign whose template has a single {{1}} body '
             'variable. Used only for generic send_text calls.',
    )

    ac_whatsapp_default_country_code = fields.Char(
        string='Default country code',
        config_parameter='ac_whatsapp.default_country_code',
        default='91',
        help='Used when recipients enter a 10-digit local mobile (e.g. 91 for India).',
    )
    ac_whatsapp_auto_send_registration = fields.Boolean(
        string='Auto-send registration WhatsApp',
        config_parameter='ac_whatsapp.auto_send_registration',
        default=True,
        help='After a successful /player/register, send a WhatsApp confirmation '
             'to the player mobile.',
    )
