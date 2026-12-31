# -*- coding: utf-8 -*-
##############################################################################
#
#  AuctionChamp WhatsApp — send tournament invitation via Cloud API
#
##############################################################################
from odoo import api, fields, models, _
from odoo.exceptions import UserError

from ..models.whatsapp_api import AISENSY_DEFAULT_INVITE_CAMPAIGN


class AcWhatsappTournamentInviteWizard(models.TransientModel):
    _name = 'ac.whatsapp.tournament.invite.wizard'
    _description = 'Send Tournament Invite via WhatsApp Business API'

    tournament_id = fields.Many2one(
        'auction.tournament', required=True, readonly=True,
    )
    poster_image = fields.Binary(
        related='tournament_id.poster_image', readonly=True,
    )
    phone_numbers = fields.Text(
        string='Recipient mobile numbers',
        required=True,
        help='One number per line (or comma-separated). '
             'Filled from the tournament Organizer Contact. '
             '10-digit Indian numbers get +91 automatically unless you include a country code.',
    )
    caption = fields.Text(
        string='Invitation',
        required=True,
        readonly=True,
        help='Sent with the tournament poster. AiSensy delivers the approved invitation template.',
    )
    api_configured = fields.Boolean()
    media_warning = fields.Text(readonly=True)
    result_log = fields.Text(string='Result', readonly=True)

    @api.model
    def _invite_send_ready(self):
        Api = self.env['ac.whatsapp.api']
        if not Api.is_configured():
            return False
        if Api.get_provider() != 'aisensy':
            return True
        campaign = (
            self.env['ir.config_parameter'].sudo().get_param('ac_whatsapp.aisensy_invite_campaign')
            or AISENSY_DEFAULT_INVITE_CAMPAIGN
        ).strip()
        return bool(campaign)

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        tid = self.env.context.get('default_tournament_id') or self.env.context.get('active_id')
        if tid:
            tournament = self.env['auction.tournament'].browse(tid)
            res['tournament_id'] = tournament.id
            if 'caption' in fields_list or not fields_list:
                res['caption'] = tournament._ac_wa_invitation_caption()
            if 'phone_numbers' in fields_list or not fields_list:
                numbers = tournament._ac_wa_share_recipient_numbers()
                if numbers:
                    res['phone_numbers'] = '\n'.join(numbers)
        res['api_configured'] = self._invite_send_ready()
        tournament = self.env['auction.tournament'].browse(res.get('tournament_id'))
        if tournament:
            res['media_warning'] = self.new({
                'tournament_id': tournament.id,
            })._poster_media_warning()
        return res

    def _poster_media_warning(self):
        """Warn when WhatsApp cannot download the poster from this server."""
        self.ensure_one()
        if not self.tournament_id or not self._poster_required_for_api():
            return False
        poster_url = self.tournament_id._ac_wa_poster_public_url()
        if not poster_url:
            return False
        return self.env['ac.whatsapp.api'].public_media_url_problem(poster_url) or False

    def _poster_required_for_api(self):
        """AiSensy text-only invite templates can send without a poster."""
        Api = self.env['ac.whatsapp.api']
        if Api.get_provider() != 'aisensy':
            return True
        raw = self.env['ir.config_parameter'].sudo().get_param(
            'ac_whatsapp.aisensy_invite_attach_poster'
        )
        if raw in (None, False, ''):
            return True
        return str(raw).strip().lower() in ('1', 'true', 'yes', 'y', 'on')

    def _parse_phones(self):
        self.ensure_one()
        raw = (self.phone_numbers or '').replace(',', '\n').replace(';', '\n')
        phones = []
        for line in raw.splitlines():
            line = line.strip()
            if line:
                phones.append(line)
        if not phones:
            raise UserError(_('Enter at least one mobile number.'))
        return phones

    def action_send_via_api(self):
        self.ensure_one()
        if not self._invite_send_ready():
            raise UserError(_(
                'Configure WhatsApp first:\n'
                'Settings → WhatsApp, including the tournament invitation campaign.'
            ))
        if not self.tournament_id.poster_image and self._poster_required_for_api():
            raise UserError(_(
                'Upload a tournament poster first (Registration tab), '
                'then send the invitation.'
            ))
        warning = self._poster_media_warning()
        if warning:
            raise UserError(warning)

        Api = self.env['ac.whatsapp.api']
        phones = self._parse_phones()
        caption = (self.caption or '').strip() or self.tournament_id._ac_wa_invitation_caption()
        ok, failed = [], []
        for phone in phones:
            try:
                result = Api.send_tournament_invitation(
                    self.tournament_id, phone, caption=caption,
                )
                ok.append('%s → %s' % (phone, result.get('message_id') or 'sent'))
            except UserError as exc:
                failed.append('%s → %s' % (phone, exc.args[0] if exc.args else str(exc)))
            except Exception as exc:
                failed.append('%s → %s' % (phone, str(exc)))

        lines = []
        if ok:
            lines.append(_('Submitted (%s):') % len(ok))
            lines.extend(ok)
            lines.append(_(
                'AiSensy accepted the request. The phone receives the message '
                'only after WhatsApp downloads the poster.'
            ))
        if failed:
            if lines:
                lines.append('')
            lines.append(_('Failed (%s):') % len(failed))
            lines.extend(failed)
        self.result_log = '\n'.join(lines)

        if not ok and failed:
            raise UserError(_('Could not send any messages:\n%s') % '\n'.join(failed))

        return {
            'type': 'ir.actions.act_window',
            'res_model': self._name,
            'res_id': self.id,
            'view_mode': 'form',
            'target': 'new',
        }

    def action_open_whatsapp_web(self):
        """Fallback: open WhatsApp Web with text (no native image attach)."""
        self.ensure_one()
        tournament = self.tournament_id
        message = self.caption or tournament._ac_wa_invitation_message()
        return {
            'type': 'ir.actions.act_url',
            'url': tournament._ac_wa_invitation_url(message),
            'target': 'new',
        }
