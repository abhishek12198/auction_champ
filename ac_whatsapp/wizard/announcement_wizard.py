# -*- coding: utf-8 -*-
##############################################################################
#
#  AuctionChamp WhatsApp — tournament announcement wizard
#
##############################################################################
from odoo import api, fields, models, _
from odoo.exceptions import UserError

from ..models.announcement import (
    ANNOUNCEMENT_TYPES, AUDIENCES, MAX_BODY_LENGTH, MAX_DETAIL_LENGTH,
    REQUEST_TIME_BUDGET,
)


class AcWhatsappAnnouncementWizard(models.TransientModel):
    _name = 'ac.whatsapp.announcement.wizard'
    _description = 'Tournament Announcement Wizard'

    tournament_id = fields.Many2one('auction.tournament', required=True, readonly=True)
    state = fields.Selection(
        [('draft', 'Draft'), ('sent', 'Sent'), ('group', 'Group')], default='draft',
    )

    tournament_name = fields.Char('Tournament Name', compute='_compute_tournament')
    tournament_description = fields.Char('Short Description', compute='_compute_tournament')
    tournament_dates = fields.Char('Tournament Dates', compute='_compute_tournament')
    tournament_venue = fields.Char('Venue', compute='_compute_tournament')
    profile_public = fields.Boolean(compute='_compute_tournament')
    api_configured = fields.Boolean(compute='_compute_tournament')
    group_link = fields.Char('WhatsApp Group', compute='_compute_tournament')
    current_announcement = fields.Text('Current announcement', compute='_compute_tournament')

    announcement_type = fields.Selection(ANNOUNCEMENT_TYPES, string='Type of Announcement')
    body = fields.Text(string='Announcement')
    audience = fields.Selection(AUDIENCES, string='Send To', default='players')
    recipient_info = fields.Char('Recipients', compute='_compute_recipients')
    is_long = fields.Boolean(compute='_compute_is_long')

    announcement_ref = fields.Integer(readonly=True)
    result = fields.Text(compute='_compute_result')
    has_pending = fields.Boolean(compute='_compute_result')
    has_failed = fields.Boolean(compute='_compute_result')
    group_message = fields.Text('Message for the group', compute='_compute_result')

    def name_get(self):
        return [(wiz.id, _('Announcement')) for wiz in self]

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        if not res.get('tournament_id') and self.env.context.get('active_model') == 'auction.tournament':
            res['tournament_id'] = self.env.context.get('active_id')
        return res

    def _tournament(self):
        self.ensure_one()
        tournament = self.env['auction.tournament'].browse(self.tournament_id.id)
        tournament._ac_wa_check_announcement_access()
        return tournament

    def _announcement(self):
        self.ensure_one()
        tournament = self._tournament()
        announcement = self.env['ac.whatsapp.announcement'].sudo().browse(
            self.announcement_ref
        ).exists()
        if not announcement or announcement.tournament_id.id != tournament.id:
            raise UserError(_('This announcement is no longer available.'))
        return announcement

    @api.depends('tournament_id', 'state')
    def _compute_tournament(self):
        configured = self.env['ac.whatsapp.api'].announcement_is_configured()
        for wiz in self:
            wiz.api_configured = configured
            if not wiz.tournament_id:
                wiz.update({
                    'tournament_name': False, 'tournament_description': False,
                    'tournament_dates': False, 'tournament_venue': False,
                    'profile_public': True, 'group_link': False,
                    'current_announcement': False,
                })
                continue
            tournament = wiz._tournament().sudo()
            latest = tournament._ac_wa_latest_announcement()
            wiz.update({
                'tournament_name': tournament.name,
                'tournament_description': tournament.description,
                'tournament_dates': tournament._ac_wa_announcement_dates() or _('To be announced'),
                'tournament_venue': tournament.get_venue_label() or _('To be announced'),
                'profile_public': tournament._ac_wa_profile_is_public(),
                'group_link': tournament._ac_wa_group_link() or False,
                'current_announcement': (
                    '%s (%s)\n%s' % (latest._type_label(), latest._timestamp_label(), latest.body)
                    if latest else False
                ),
            })

    @api.depends('tournament_id', 'audience')
    def _compute_recipients(self):
        for wiz in self:
            info = False
            if wiz.tournament_id and wiz.audience and wiz.audience != 'group':
                recipients, skipped = wiz._tournament()._ac_wa_announcement_recipients(wiz.audience)
                info = _('%s WhatsApp message(s) will be sent') % len(recipients)
                if skipped:
                    info += _(', %s skipped (no valid mobile number or duplicate)') % skipped
            wiz.recipient_info = info

    @api.depends('body')
    def _compute_is_long(self):
        for wiz in self:
            wiz.is_long = len(' '.join((wiz.body or '').split())) > MAX_DETAIL_LENGTH

    @api.depends('announcement_ref', 'state')
    def _compute_result(self):
        for wiz in self:
            wiz.update({
                'result': False, 'has_pending': False,
                'has_failed': False, 'group_message': False,
            })
            if not wiz.announcement_ref or not wiz.tournament_id:
                continue
            announcement = wiz._announcement()
            if announcement.audience == 'group':
                wiz.group_message = announcement._full_text()
            else:
                counts = announcement._counts()
                wiz.result = announcement._result_summary()
                wiz.has_pending = bool(counts['pending'])
                wiz.has_failed = bool(counts['failed'])

    def _reopen(self):
        return {
            'type': 'ir.actions.act_window',
            'name': _('Announcement'),
            'res_model': self._name,
            'res_id': self.id,
            'view_mode': 'form',
            'views': [(False, 'form')],
            'target': 'new',
        }

    def action_send(self):
        self.ensure_one()
        tournament = self._tournament()
        if self.state != 'draft' or self.announcement_ref:
            return self._reopen()
        if not self.announcement_type:
            raise UserError(_('Choose the type of announcement.'))
        body = (self.body or '').strip()
        if not body:
            raise UserError(_('Type the announcement.'))
        if len(body) > MAX_BODY_LENGTH:
            raise UserError(_('Keep the announcement within %s characters.') % MAX_BODY_LENGTH)
        if not self.audience:
            raise UserError(_('Choose who should receive the announcement.'))

        if self.audience == 'group':
            if not tournament._ac_wa_group_link():
                raise UserError(_(
                    'Add the WhatsApp Group Link in Helper Links on the tournament first.'
                ))
            announcement = tournament._ac_wa_create_announcement(
                self.announcement_type, body, 'group',
            )
            self.write({'state': 'group', 'announcement_ref': announcement.id})
            return {
                'type': 'ir.actions.client',
                'tag': 'ac_whatsapp.open_group_share',
                'params': {'url': announcement._share_url(), 'next': self._reopen()},
            }

        if not self.env['ac.whatsapp.api'].announcement_is_configured():
            raise UserError(_('WhatsApp is not configured. Ask an administrator to set it up in Settings → WhatsApp.'))
        recipients, skipped = tournament._ac_wa_announcement_recipients(self.audience)
        if not recipients:
            raise UserError(_('Nobody in this group has a valid mobile number.'))

        announcement = tournament._ac_wa_create_announcement(
            self.announcement_type, body, self.audience, recipients, skipped,
        )
        self.write({'state': 'sent', 'announcement_ref': announcement.id})
        announcement._deliver(REQUEST_TIME_BUDGET, abort_if_none_sent=True)
        return self._reopen()

    def action_refresh(self):
        self.ensure_one()
        return self._reopen()

    def action_retry_failed(self):
        self.ensure_one()
        announcement = self._announcement()
        announcement.recipient_ids.filtered(lambda r: r.state == 'failed').write(
            {'state': 'pending', 'error': False}
        )
        announcement._deliver(REQUEST_TIME_BUDGET)
        return self._reopen()

    def action_open_whatsapp(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_url', 'url': self._announcement()._share_url(), 'target': 'new'}

    def action_open_group(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_url', 'url': self._tournament()._ac_wa_group_link(), 'target': 'new'}

    def action_remove_current(self):
        self.ensure_one()
        tournament = self._tournament()
        self.env['ac.whatsapp.announcement'].sudo().search([
            ('tournament_id', '=', tournament.id), ('published', '=', True),
        ]).write({'published': False})
        return self._reopen()
