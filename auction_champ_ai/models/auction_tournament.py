# -*- coding: utf-8 -*-
import re

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError


class AuctionTournament(models.Model):
    _inherit = 'auction.tournament'

    ac_setup_pending = fields.Boolean(
        string='Setup in progress',
        default=False,
        copy=False,
        help='When set, the tournament form opens in the guided step-by-step '
             'setup UI until the user finishes. Cleared by Finish.',
    )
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

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        # New tournament forms always start in guided setup.
        if 'ac_setup_pending' in fields_list:
            res['ac_setup_pending'] = True
        user = self.env.user
        if user.has_group('auction_module.group_auction_group_admin'):
            return res
        if 'organizer_uid' in fields_list and not res.get('organizer_uid'):
            res['organizer_uid'] = user.id
        if 'organizer_uids' in fields_list and not res.get('organizer_uids'):
            res['organizer_uids'] = [(6, 0, [user.id])]
        return res

    def _ac_organizer_vals(self, vals):
        """Fill Organizer from the signed-in user. Admin stays empty."""
        vals = dict(vals or {})
        user = self.env.user
        if user.has_group('auction_module.group_auction_group_admin'):
            return vals
        if not vals.get('organizer_uid'):
            vals['organizer_uid'] = user.id
        if not vals.get('organizer_uids'):
            vals['organizer_uids'] = [(4, user.id)]
        return vals

    def _ac_setup_action(self, tournament, step):
        view = self.env.ref('auction_module.view_auction_tournament_form')
        if not re.match(r'^[a-z0-9_]+$', step or ''):
            step = 'teams'
        return {
            'type': 'ir.actions.act_window',
            'name': tournament.name,
            'res_model': 'auction.tournament',
            'res_id': tournament.id,
            'view_mode': 'form',
            'views': [(view.id, 'form')],
            'target': 'current',
            'context': {
                'form_view_initial_mode': 'edit',
                'ac_setup_wizard': True,
                'ac_setup_step': step,
            },
        }

    @api.model
    def create_from_setup(self, vals, step='teams'):
        """Create a tournament for an auction user and open the setup form.

        Administrators save the form directly. Auction users have no create
        right, so the header step calls this and the row is assigned to them.
        """
        user = self.env.user
        if not user.has_group('auction_module.group_auction_group'):
            raise AccessError(_('Only an auction user can create a tournament.'))
        if user.has_group('auction_module.group_auction_group_admin'):
            raise UserError(_('Save the form to create the tournament.'))
        if not isinstance(vals, dict):
            raise UserError(_('Enter a tournament name.'))
        name = (vals.get('name') or '').strip()
        if not name:
            raise UserError(_('Enter a tournament name.'))
        clean = {'name': name}
        for key in (
            'description', 'tournament_dates', 'auction_venue',
            'organizer_name', 'organizer_contact',
        ):
            text = vals.get(key)
            if isinstance(text, str) and text.strip():
                clean[key] = text.strip()
        for key in ('tournament_date', 'auction_date'):
            if not vals.get(key):
                continue
            try:
                clean[key] = fields.Date.to_date(vals[key])
            except Exception:
                continue
        if vals.get('venue'):
            try:
                clean['venue'] = int(vals['venue'])
            except (TypeError, ValueError):
                pass
        selections = {
            'tournament_type': {'cricket', 'football', 'badminton', 'kabaddi'},
            'player_appearance_algorithm': {'random', 'linear'},
            'player_drawer_mode': {'automatic', 'manual'},
        }
        for key, allowed in selections.items():
            if vals.get(key) in allowed:
                clean[key] = vals[key]
        logo = vals.get('logo')
        if isinstance(logo, str) and 200 < len(logo) < 16000000:
            clean['logo'] = logo
        clean = self._ac_organizer_vals(clean)
        clean['ac_setup_pending'] = True
        tournament = self.sudo().create(clean)
        self.env['auction.ai.poster.wizard']._give_user_the_tournament(tournament)
        return self._ac_setup_action(tournament, step)

    def action_finish_setup(self):
        """Leave guided setup and keep the normal tournament form open."""
        self.ensure_one()
        self.write({'ac_setup_pending': False})
        view = self.env.ref('auction_module.view_auction_tournament_form')
        return {
            'type': 'ir.actions.act_window',
            'name': self.name,
            'res_model': 'auction.tournament',
            'res_id': self.id,
            'view_mode': 'form',
            'views': [(view.id, 'form')],
            'target': 'current',
            'context': {
                'form_view_initial_mode': 'edit',
                'ac_setup_wizard': False,
            },
        }

    def action_open_full_tournament(self):
        """Leave the short poster form and open the normal tournament form."""
        self.ensure_one()
        if self.ac_setup_pending:
            self.write({'ac_setup_pending': False})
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
