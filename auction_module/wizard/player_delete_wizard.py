# -*- coding: utf-8 -*-
##############################################################################
#
#  AuctionChamp - Professional Sports Auction Management Platform
#
#  Copyright (c) 2026 AuctionChamp.
#  All Rights Reserved.
#
##############################################################################

from odoo import api, fields, models, _
from odoo.exceptions import UserError


class AuctionTeamPlayerDeleteWizard(models.TransientModel):
    _name = 'auction.team.player.delete.wizard'
    _description = 'Confirm Delete Player'

    player_ids = fields.Many2many(
        'auction.team.player',
        'ac_player_delete_wiz_rel',
        'wizard_id',
        'player_id',
        string='Players to Delete',
        readonly=True,
    )
    auto_open_registration = fields.Boolean(
        string='Auto-open registration',
        default=True,
        help='When checked, registration reopens automatically if it is closed '
             'and the live player count is back under Max Registrations. '
             'Uncheck to leave a closed registration closed after this deletion.',
    )
    confirm_message = fields.Char(
        string='Confirmation',
        compute='_compute_confirm_message',
    )

    @api.depends('player_ids')
    def _compute_confirm_message(self):
        for wizard in self:
            count = len(wizard.player_ids)
            if count > 1:
                wizard.confirm_message = _(
                    'Are you sure you want to delete these %s players? '
                    'They will be moved to the recycle bin.'
                ) % count
            else:
                wizard.confirm_message = _(
                    'Are you sure you want to delete this player? '
                    'It will be moved to the recycle bin.'
                )

    @api.model
    def default_get(self, fields_list):
        defaults = super().default_get(fields_list)
        active_ids = self.env.context.get('active_ids') or []
        if (
            self.env.context.get('active_model') == 'auction.team.player'
            and active_ids
        ):
            defaults['player_ids'] = [(6, 0, active_ids)]
        defaults.setdefault('auto_open_registration', True)
        return defaults

    def action_confirm_delete(self):
        self.ensure_one()
        players = self.player_ids.exists()
        if not players:
            raise UserError(_('Please select at least one player to delete.'))
        players.with_context(
            auto_open_registration_on_delete=bool(self.auto_open_registration),
        ).unlink()
        return {'type': 'ir.actions.act_window_close'}
