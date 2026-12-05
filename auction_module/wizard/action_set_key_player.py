# -*- coding: utf-8 -*-
##############################################################################
#
#  AuctionChamp - Professional Sports Auction Management Platform
#
#  Copyright (c) 2026 AuctionChamp.
#  All Rights Reserved.
#
#  CONFIDENTIAL & PROPRIETARY
#
#  This source code, including but not limited to its algorithms, business
#  logic, database structures, models, controllers, views, reports, templates,
#  APIs, documentation, and related materials, constitutes proprietary and
#  confidential information owned exclusively by AuctionChamp.
#
#  This software is protected by applicable copyright laws and international
#  intellectual property treaties. Unauthorized copying, reproduction,
#  modification, distribution, publication, sublicensing, reverse engineering,
#  decompilation, disassembly, disclosure, or use of this software, in whole
#  or in part, is strictly prohibited without the prior written permission of
#  AuctionChamp.
#
#  This software is licensed, not sold. Possession of the source code does not
#  grant any right to copy, modify, redistribute, or create derivative works
#  except as expressly permitted under a valid written license agreement with
#  AuctionChamp.
#
#  Any unauthorized use may result in civil and criminal penalties under
#  applicable intellectual property and copyright laws.
#
#  Company  : AuctionChamp
#  Website  : www.auctionchamp.live
#  Email    : auctionchamp.live@gmail.com
#
#  © 2026 AuctionChamp. All Rights Reserved.
#
##############################################################################

import base64

from odoo import api, models, fields, _
from odoo.exceptions import UserError, ValidationError
from odoo.tools.image import image_data_uri

import werkzeug
import werkzeug.exceptions

class SetKeyPlayer(models.TransientModel):
    _name = 'auction.set.key.player'
    _description = 'Set Key Player'

    team_id = fields.Many2one(
        'auction.team',
        'Team',
        domain="[('tournament_id', '=', tournament_id)]",
    )
    team_selection = fields.Selection(selection='_get_team_selection', string='Select Team')
    player_id = fields.Many2one('auction.team.player', 'Player')
    tournament_id = fields.Many2one('auction.tournament', string='Tournament', readonly=True)
    player_photo = fields.Binary()
    team_logo = fields.Binary()
    icon_tier_id = fields.Many2one('auction.player.tier', string='Reserved Tier Record')
    icon_tier_selection = fields.Selection(
        selection='_get_icon_tier_selection', string='Reserved Tier',
    )
    icon_tier_count = fields.Integer()

    def _icon_tiers(self, player=None):
        """Icon tiers of this player's tournament, in board order."""
        player = player if player is not None else self._player_from_context()
        domain = [('is_an_icon_tier', '=', True)]
        tournament = player.tournament_id if player else False
        if not tournament and self.env.context.get('default_tournament_id'):
            tournament = self.env['auction.tournament'].browse(
                self.env.context['default_tournament_id']
            ).exists()
        if tournament:
            domain.append(('tournament_id', '=', tournament.id))
        else:
            domain.append(('id', '=', False))
        return self.env['auction.player.tier'].search(
            domain, order='sequence asc, name asc, id asc',
        )

    def _player_from_context(self):
        """Resolve the player being assigned (wizard active record)."""
        if self.player_id:
            return self.player_id
        active_id = self.env.context.get('active_id')
        active_model = self.env.context.get('active_model')
        if active_id and active_model == 'auction.team.player':
            return self.env['auction.team.player'].browse(active_id)
        if active_id and not active_model:
            # Fallback when only active_id is passed from player form buttons
            player = self.env['auction.team.player'].browse(active_id)
            return player if player.exists() else self.env['auction.team.player']
        return self.env['auction.team.player']

    def _get_team_selection(self):
        """Only show teams from the player's tournament."""
        domain = []
        player = self._player_from_context()
        tournament = player.tournament_id if player else False
        if not tournament and self.env.context.get('default_tournament_id'):
            tournament = self.env['auction.tournament'].browse(
                self.env.context['default_tournament_id']
            )
        if tournament:
            domain = [('tournament_id', '=', tournament.id)]
        else:
            # No tournament on player — avoid listing every team across all tournaments
            domain = [('id', '=', False)]
        teams = self.env['auction.team'].search(domain, order='name asc')
        return [(str(t.id), t.name) for t in teams]

    def _get_icon_tier_selection(self):
        return [(str(tier.id), tier.name) for tier in self._icon_tiers()]

    @api.model
    def fields_get(self, allfields=None, attributes=None):
        # Ensure selection badges are rebuilt with the active player's tournament
        res = super().fields_get(allfields, attributes)
        if 'team_selection' in res:
            res['team_selection']['selection'] = self._get_team_selection()
        if 'icon_tier_selection' in res:
            res['icon_tier_selection']['selection'] = self._get_icon_tier_selection()
        return res

    @api.model
    def default_get(self, fields_list):
        defaults = super(SetKeyPlayer, self).default_get(fields_list)
        active_id = self.env.context.get('active_id') or self.env.context.get('default_player_id')
        if active_id:
            player = self.env['auction.team.player'].browse(active_id)
            if player.exists():
                icon_tiers = self._icon_tiers(player)
                defaults.update({
                    'player_photo': player.photo,
                    'player_id': player.id,
                    'tournament_id': player.tournament_id.id if player.tournament_id else False,
                    'icon_tier_count': len(icon_tiers),
                })
                if len(icon_tiers) == 1:
                    defaults['icon_tier_id'] = icon_tiers.id
                    defaults['icon_tier_selection'] = str(icon_tiers.id)
        return defaults

    @api.onchange('team_selection')
    def onchange_team_selection(self):
        if self.team_selection:
            self.team_id = int(self.team_selection)
            self.team_logo = self.team_id.logo
        else:
            self.team_id = False
            self.team_logo = False

    @api.onchange('icon_tier_selection')
    def onchange_icon_tier_selection(self):
        if self.icon_tier_selection:
            self.icon_tier_id = int(self.icon_tier_selection)
        elif self.icon_tier_count > 1:
            self.icon_tier_id = False

    @api.onchange('team_id')
    def onchange_team(self):
        if self.team_id:
            self.team_logo = self.team_id.logo
        else:
            self.team_logo = False

    def button_set_keyplayer(self):
        player_id = self.env.context.get('active_id', False)
        if player_id:
            player = self.player_id
            team = self.team_id
            # Fallback: if onchange value was flushed during form-save,
            # reconstruct team from team_selection (always persisted as a simple Selection)
            if not team and self.team_selection:
                team = self.env['auction.team'].browse(int(self.team_selection))

            if not team:
                raise UserError('Please select a team before confirming.')
            if player.tournament_id and team.tournament_id != player.tournament_id:
                raise UserError(
                    'Selected team "%s" does not belong to tournament "%s".'
                    % (team.name, player.tournament_id.display_name)
                )

            icon_tier = self.icon_tier_id
            if not icon_tier and self.icon_tier_selection:
                icon_tier = self.env['auction.player.tier'].browse(
                    int(self.icon_tier_selection)
                ).exists()
            icon_tiers = self._icon_tiers(player)
            if not icon_tier and len(icon_tiers) == 1:
                icon_tier = icon_tiers
            if not icon_tier:
                if icon_tiers:
                    raise UserError('Select a Reserved Tier before confirming.')
                raise UserError(
                    'No Reserved Tier is configured for this tournament. '
                    'Please mark one tier as "Reserved Tier" in Player Tiers before promoting a player.'
                )
            if icon_tier not in icon_tiers:
                raise UserError(
                    '"%s" is not a Reserved Tier of this tournament.' % icon_tier.name
                )

            player.write({
                'icon_player': True,
                'state': 'sold',
                'assigned_team_id': team.id,
                'previous_tier_id': player.tier_id.id if player.tier_id else False,
                'tier_id': icon_tier.id,
            })

            team.key_player_ids = [(4, player.id)]

            message = player.name + ' set as Icon Player for team ' + team.name + ' and moved to "%s" tier successfully!' % icon_tier.name
            self.env.user.notify_success(message)


