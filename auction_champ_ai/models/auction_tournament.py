# -*- coding: utf-8 -*-
from odoo import _, api, fields, models
from odoo.exceptions import AccessError


class AuctionTournament(models.Model):
    _inherit = 'auction.tournament'

    ai_from_poster = fields.Boolean(
        string='Created from poster',
        default=False,
        copy=False,
    )
    ai_gap_description = fields.Boolean(copy=False)
    ai_gap_dates = fields.Boolean(copy=False)
    ai_gap_venue = fields.Boolean(copy=False)
    ai_gap_auction_date = fields.Boolean(copy=False)
    ai_gap_auction_venue = fields.Boolean(copy=False)
    ai_gap_organizer_name = fields.Boolean(copy=False)
    ai_gap_organizer_contact = fields.Boolean(copy=False)
    ai_gap_logo = fields.Boolean(copy=False)
    ai_gap_max_registrations = fields.Boolean(copy=False)
    ai_has_gaps = fields.Boolean(
        compute='_compute_ai_has_gaps',
    )

    @api.depends(
        'ai_gap_description', 'ai_gap_dates', 'ai_gap_venue',
        'ai_gap_auction_date', 'ai_gap_auction_venue',
        'ai_gap_organizer_name', 'ai_gap_organizer_contact', 'ai_gap_logo',
        'ai_gap_max_registrations',
    )
    def _compute_ai_has_gaps(self):
        gap_fields = (
            'ai_gap_description', 'ai_gap_dates', 'ai_gap_venue',
            'ai_gap_auction_date', 'ai_gap_auction_venue',
            'ai_gap_organizer_name', 'ai_gap_organizer_contact', 'ai_gap_logo',
            'ai_gap_max_registrations',
        )
        for tournament in self:
            tournament.ai_has_gaps = any(tournament[name] for name in gap_fields)

    def action_open_full_tournament(self):
        """Leave the short poster form and open the normal tournament form."""
        self.ensure_one()
        view = self.env.ref('auction_module.view_auction_tournament_form')
        return {
            'type': 'ir.actions.act_window',
            'name': self.name,
            'res_model': 'auction.tournament',
            'res_id': self.id,
            'view_mode': 'form',
            'views': [(view.id, 'form')],
            'target': 'current',
        }

    def _setup_complete(self):
        super()._setup_complete()
        actions = set(type(self)._USER_SETTINGS_ACTIONS)
        actions.add('action_add_team_ai')
        type(self)._USER_SETTINGS_ACTIONS = actions

    def action_add_team_ai(self):
        """Open the multi-logo wizard that creates teams from their badges."""
        self.ensure_one()
        if not self.env.user.has_group('auction_module.group_auction_group'):
            raise AccessError(_('Only an auction user can create teams from logos.'))
        return {
            'type': 'ir.actions.act_window',
            'name': _('Add Team AI'),
            'res_model': 'auction.ai.team.logo.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_tournament_id': self.id},
        }
