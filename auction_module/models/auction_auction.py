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

class Auction(models.Model):

    _name = 'auction.auction'
    _description = 'Team Auction Rules'
    _inherit = ['auction.tournament.security.mixin', 'auction.live.snapshot.mixin']
    _rec_name = 'team_id'
    _order = 'remaining_players_count,id'

    @api.model
    def default_get(self, fields_list):
        defaults = super().default_get(fields_list)
        if not defaults.get('tournament_id'):
            user_tournament = self.env.user.tournament_id
            if user_tournament:
                defaults['tournament_id'] = user_tournament.id
        return defaults

    team_id = fields.Many2one('auction.team', 'Team')
    team_logo = fields.Binary(related='team_id.logo')
    manager = fields.Char(related='team_id.manager', string="Owner")
    player_ids = fields.One2many('auction.auction.player', 'auction_id', 'Players')
    total_point = fields.Integer(string="Total points")
    active = fields.Boolean(default=True)
    max_players = fields.Integer(string='Max no of players')
    base_point = fields.Integer(
        string='Global Base Point',
        help='Default minimum bid and purse reserve. A tier with Base Point 0 uses this. '
             'Configured in Set Auction Rules — no hidden default.',
    )
    max_limited = fields.Selection([('yes', 'Yes'), ('no', 'No')], default='no')
    max_points = fields.Integer('Max Points')
    remaining_points = fields.Integer(compute='_calculate_remaining_points', store=True, string="Remaining points")
    remaining_players_count = fields.Integer(compute='_calculate_remaining_players_count', store=True, string="Remaining players required")
    tournament_id = fields.Many2one('auction.tournament', 'Tournament', index=True)
    max_call = fields.Integer(compute='_calculate_max_call', string="Max Call")
    auction_bid_slab_ids = fields.One2many('auction.auction.bid.slab', 'auction_id', 'Slab')
    tier_limit_ids = fields.One2many('auction.auction.tier.limit', 'auction_id', 'Tier Limits')
    tier_recruitment_html = fields.Html(
        compute='_compute_tier_recruitment_html',
        string='Tier Recruitment',
        sanitize=False,
    )
    tier_base_kanban_html = fields.Html(
        compute='_compute_tier_base_kanban_html',
        string='Tier Base Bids',
        sanitize=False,
        help='Compact tier-wise base bid chips for the auction kanban card.',
    )
    point_unit_name = fields.Char(
        string='Value Unit',
        compute='_compute_point_unit_displays',
    )
    total_point_display = fields.Char(
        string='Total Purse (display)',
        compute='_compute_point_unit_displays',
    )
    remaining_points_display = fields.Char(
        string='Remaining Budget (display)',
        compute='_compute_point_unit_displays',
    )
    max_call_display = fields.Char(
        string='Max Call (display)',
        compute='_compute_point_unit_displays',
    )

    @api.depends(
        'total_point', 'remaining_points', 'max_call',
        'tournament_id', 'tournament_id.point_unit_id',
        'tournament_id.point_unit_id.symbol',
        'tournament_id.point_unit_id.position',
        'tournament_id.point_unit_id.with_space',
        'tournament_id.point_unit_id.name',
    )
    def _compute_point_unit_displays(self):
        for record in self:
            t = record.tournament_id
            if t:
                unit = t.get_point_unit()
                record.point_unit_name = unit.name if unit else 'Points'
                record.total_point_display = t.format_points(record.total_point or 0)
                record.remaining_points_display = t.format_points(record.remaining_points or 0)
                record.max_call_display = t.format_points(record.max_call or 0)
            else:
                record.point_unit_name = 'Points'
                record.total_point_display = '{:,}'.format(int(record.total_point or 0))
                record.remaining_points_display = '{:,}'.format(int(record.remaining_points or 0))
                record.max_call_display = '{:,}'.format(int(record.max_call or 0))

    @api.depends('player_ids', 'player_ids.points', 'total_point')
    def _calculate_remaining_points(self):
        for record in self:
            points_from_players = 0
            if record.player_ids:
                points_from_players = sum([line.points for line in record.player_ids])
            record.remaining_points = record.total_point - points_from_players

    @api.depends('player_ids', 'max_players')
    def _calculate_remaining_players_count(self):
        for record in self:
            players_recruited = 0
            if record.player_ids:
                players_recruited = len(record.player_ids)
            record.remaining_players_count = record.max_players - players_recruited

    @api.depends(
        'player_ids',
        'player_ids.points',
        'total_point',
        'max_players',
        'base_point',
        'auction_bid_slab_ids',
        'tier_limit_ids',
        'tier_limit_ids.max_call',
        'tier_limit_ids.base_point',
        'tier_limit_ids.min_players',
        'tier_limit_ids.max_players',
    )
    def _calculate_max_call(self):
        # Must be per-tournament. A global is_on_stage lookup picks the wrong
        # player when two auctions run at once and corrupts max_call.
        self.mapped('tournament_id')
        self.mapped('player_ids.player_id.tier_id')
        self.mapped('player_ids.tier_id')
        self.mapped('tier_limit_ids.tier_id')
        self.mapped('auction_bid_slab_ids')
        Player = self.env['auction.team.player'].sudo().with_context(
            auction_skip_tournament_security=True,
        )
        tids = self.mapped('tournament_id').ids
        on_stage = Player.search([
            ('is_on_stage', '=', True),
            ('tournament_id', 'in', tids),
        ]) if tids else Player.browse()
        by_tid = {p.tournament_id.id: p for p in on_stage}
        for record in self:
            player = by_tid.get(record.tournament_id.id) if record.tournament_id else None
            record.max_call = record.get_max_bid_for_team(record, player)

    @api.depends(
        'player_ids', 'player_ids.tier_id',
        'tier_limit_ids', 'tier_limit_ids.tier_id',
        'tier_limit_ids.min_players', 'tier_limit_ids.max_players',
    )
    def _compute_tier_recruitment_html(self):
        for record in self:
            if not record.tier_limit_ids:
                record.tier_recruitment_html = ''
                continue
            pills = []
            for tl in record.tier_limit_ids:
                recruited = sum(
                    1 for p in record.player_ids
                    if p.player_id.tier_id.id == tl.tier_id.id
                )
                min_p = int(tl.min_players or 0)
                max_p = int(tl.max_players or 0)
                is_full = max_p > 0 and recruited >= max_p
                need_more = min_p > 0 and recruited < min_p
                tier_name = tl.tier_id.name or 'Tier'
                color = tl.tier_id.color or '#3498db'
                range_label = record._format_tier_range_label(min_p, max_p)
                badge = ''
                if is_full:
                    badge = '<span class="atb-full-badge">FULL</span>'
                elif need_more:
                    badge = '<span class="atb-full-badge" style="opacity:.85;">MIN</span>'
                pills.append(
                    f'<div class="atb-pill{" atb-pill--full" if is_full else ""}"'
                    f' style="border-color:{color};background:{color}1a;">'
                    f'<span class="atb-dot" style="background:{color};box-shadow:0 0 0 3px {color}33;"></span>'
                    f'<span class="atb-tier-name">{tier_name}</span>'
                    f'<span class="atb-count">{recruited}&nbsp;/&nbsp;{range_label}</span>'
                    f'{badge}'
                    f'</div>'
                )
            record.tier_recruitment_html = (
                '<div class="atb-banner">' + ''.join(pills) + '</div>'
            )

    @api.depends(
        'base_point',
        'tier_limit_ids',
        'tier_limit_ids.base_point',
        'tier_limit_ids.tier_id',
        'tier_limit_ids.tier_id.name',
    )
    def _compute_tier_base_kanban_html(self):
        for record in self:
            if not record.tier_limit_ids:
                record.tier_base_kanban_html = False
                continue
            chips = []
            for tl in record.tier_limit_ids:
                base = tl.base_point if tl.base_point > 0 else (record.base_point or 0)
                tier_name = (tl.tier_id.name or 'Tier').replace('<', '').replace('>', '')
                chips.append(
                    '<span class="auk-tier-chip" title="Base bid for %s">'
                    '<span class="auk-tier-chip-name">%s</span>'
                    '<span class="auk-tier-chip-base">%s</span>'
                    '</span>' % (tier_name, tier_name, base)
                )
            record.tier_base_kanban_html = (
                '<div class="auk-tier-bases">'
                '<span class="auk-tier-bases-label">Tier Base</span>'
                '<div class="auk-tier-bases-row">%s</div>'
                '</div>' % ''.join(chips)
            )

    def _get_budget_safe_max(self, team, player=None):
        # Compute directly from stored fields — never read non-stored computed fields
        # inside another computed field to avoid ORM cache re-entrancy issues.
        points_used = sum(p.points for p in team.player_ids) if team.player_ids else 0
        remaining_points = team.total_point - points_used
        remaining_players = team.max_players - len(team.player_ids)

        if remaining_players <= 0:
            return 0

        slots_to_account = remaining_players - 1
        if slots_to_account <= 0:
            return max(remaining_points, 0)

        if not team.tier_limit_ids:
            base = team.base_point or 0
            return max(remaining_points - (slots_to_account * base), 0)

        # Per-tier reserve: fill future slots at minimum cost (cheapest configured
        # tier base first). A tier with Base Point 0 uses the global base from
        # Set Auction Rules — never a hidden 100/1000.
        player_tier_id = player.tier_id.id if (player and player.tier_id) else False
        recruited_by_tier = {}
        for line in team.player_ids:
            tid = False
            if line.tier_id:
                tid = line.tier_id.id
            elif line.player_id and line.player_id.tier_id:
                tid = line.player_id.tier_id.id
            if tid:
                recruited_by_tier[tid] = recruited_by_tier.get(tid, 0) + 1

        tier_options = []
        for tl in team.tier_limit_ids:
            recruited = recruited_by_tier.get(tl.tier_id.id, 0)
            max_p = int(tl.max_players or 0)
            # max_players 0 = unlimited tier slots (still capped by squad size)
            if max_p > 0:
                available = max(max_p - recruited, 0)
            else:
                available = max(remaining_players, slots_to_account)
            if player_tier_id and tl.tier_id.id == player_tier_id:
                available = max(available - 1, 0)
            if available <= 0:
                continue
            tier_min_bid = tl.base_point if tl.base_point > 0 else (team.base_point or 0)
            tier_options.append((tier_min_bid, available))

        tier_options.sort(key=lambda x: x[0])

        reserve = 0
        remaining_to_account = slots_to_account
        for bid, avail in tier_options:
            take = min(avail, remaining_to_account)
            reserve += take * bid
            remaining_to_account -= take
            if remaining_to_account <= 0:
                break

        if remaining_to_account > 0:
            fallback = min(
                (bid for bid, _avail in tier_options),
                default=(team.base_point or 0),
            )
            reserve += remaining_to_account * fallback

        return max(remaining_points - reserve, 0)

    def _get_rule_cap(self, safe_max, player=None):
        if player and player.tier_id and self.tier_limit_ids:
            tl = self.tier_limit_ids.filtered(lambda l: l.tier_id.id == player.tier_id.id)
            if tl and tl[0].max_call > 0:
                return min(tl[0].max_call, safe_max)
        return safe_max

    @api.model
    def _format_tier_range_label(self, min_players, max_players):
        """Display min/max for UI. max 0 = unlimited; min 0 = no floor."""
        min_p = int(min_players or 0)
        max_p = int(max_players or 0)
        max_label = '∞' if max_p <= 0 else str(max_p)
        if min_p > 0:
            return '%s–%s' % (min_p, max_label)
        return max_label

    def _tier_recruited_counts(self, exclude_player_ids=None):
        """Map tier_id -> recruited count on this auction roster."""
        self.ensure_one()
        exclude = set(exclude_player_ids or [])
        counts = {}
        for line in self.player_ids:
            player = line.player_id
            if not player or player.id in exclude:
                continue
            tid = player.tier_id.id if player.tier_id else False
            if tid:
                counts[tid] = counts.get(tid, 0) + 1
        return counts

    def _tier_min_deficit(self, counts_by_tier):
        """Players still required to satisfy every Min / team rule."""
        self.ensure_one()
        deficit = 0
        for tl in self.tier_limit_ids:
            min_p = int(tl.min_players or 0)
            if min_p <= 0 or not tl.tier_id:
                continue
            have = int(counts_by_tier.get(tl.tier_id.id, 0))
            if have < min_p:
                deficit += (min_p - have)
        return deficit

    def tier_add_block_reason(self, tier_id, exclude_player_ids=None):
        """Why this team cannot take one more player of ``tier_id``, else ''.

        Max / team 0 = unlimited. Min / team 0 = no floor.
        Buying a player must leave enough remaining squad slots to still
        meet every tier minimum.
        """
        self.ensure_one()
        if not tier_id or not self.tier_limit_ids:
            return ''

        counts = self._tier_recruited_counts(exclude_player_ids=exclude_player_ids)
        tl = self.tier_limit_ids.filtered(lambda l: l.tier_id.id == tier_id)[:1]
        if tl:
            max_p = int(tl.max_players or 0)
            have = int(counts.get(tier_id, 0))
            if max_p > 0 and have >= max_p:
                return _(
                    'Tier slot full (max %(max)s for "%(tier)s")'
                ) % {'max': max_p, 'tier': tl.tier_id.name or ''}

        # After adding this player, remaining squad slots must cover all mins.
        squad_max = int(self.max_players or 0)
        current = len([
            line for line in self.player_ids
            if line.player_id and line.player_id.id not in set(exclude_player_ids or [])
        ])
        after_count = current + 1
        if squad_max > 0:
            remaining_after = squad_max - after_count
            if remaining_after < 0:
                return _('Squad full')
        else:
            remaining_after = 10 ** 9

        after_counts = dict(counts)
        after_counts[tier_id] = after_counts.get(tier_id, 0) + 1
        deficit = self._tier_min_deficit(after_counts)
        if deficit > remaining_after:
            return _(
                'Not enough squad slots left to meet tier minimums '
                '(need %(need)s more reserved slots)'
            ) % {'need': deficit}

        return ''

    def _assert_roster_tier_limits(self, players):
        """Raise if a proposed roster breaks min/max tier rules (move/swap)."""
        self.ensure_one()
        counts = {}
        for player in players:
            tid = player.tier_id.id if player and player.tier_id else False
            if tid:
                counts[tid] = counts.get(tid, 0) + 1

        for tl in self.tier_limit_ids:
            if not tl.tier_id:
                continue
            count = counts.get(tl.tier_id.id, 0)
            max_p = int(tl.max_players or 0)
            if max_p > 0 and count > max_p:
                raise UserError(_(
                    '"%(team)s" would have %(count)s players in tier "%(tier)s" '
                    '(max %(max)s). Adjust the move or tier limits first.'
                ) % {
                    'team': self.team_id.name,
                    'count': count,
                    'tier': tl.tier_id.name,
                    'max': max_p,
                })

        squad_max = int(self.max_players or 0)
        total = len(players)
        remaining = (squad_max - total) if squad_max > 0 else 10 ** 9
        deficit = self._tier_min_deficit(counts)
        if remaining < deficit:
            raise UserError(_(
                '"%(team)s" would not leave enough squad slots to meet tier '
                'minimums (need %(need)s more reserved slots).'
            ) % {
                'team': self.team_id.name,
                'need': deficit,
            })

    def _snap_to_slab(self, amount):
        """Adjust amount DOWN to the nearest valid slab step."""
        try:
            amount = int(amount or 0)
        except (TypeError, ValueError):
            amount = 0
        for slab in self.auction_bid_slab_ids.sorted('from_amount', reverse=True):
            if amount < slab.from_amount:
                continue
            base = slab.from_amount or 0
            inc = slab.increment or 0
            if inc <= 0:
                return min(amount, slab.to_amount or amount)
            snapped = base + ((amount - base) // inc) * inc
            snapped = min(snapped, amount)
            if slab.to_amount:
                snapped = min(snapped, slab.to_amount)
            return snapped
        return amount

    def get_max_bid_for_team(self, team, player=None):
        self.ensure_one()

        # 1️⃣ Per-tier budget safety (reserves each tier's remaining slots at their min bid)
        safe_max = self._get_budget_safe_max(team, player)

        # 2️⃣ Tier-level per-player cap (0 = unlimited)
        rule_cap = self._get_rule_cap(safe_max, player)

        # 3️⃣ Slab snapping
        return self._snap_to_slab(rule_cap)

    def action_open_roster_bulk_download(self):
        """Open bulk download wizard for roster and/or blank squad template PDFs."""
        auctions = self.exists()
        if not auctions:
            raise UserError(_('Please select at least one team.'))
        wizard = self.env['auction.roster.bulk.download.wizard'].create({
            'include_roster': True,
            'include_template': True,
            'line_ids': [
                (0, 0, {'auction_id': auction.id, 'selected': True})
                for auction in auctions.sorted(
                    lambda a: ((a.team_id.name or '').lower(), a.id)
                )
            ],
        })
        return {
            'type': 'ir.actions.act_window',
            'name': _('Bulk Download Roster / Template'),
            'res_model': 'auction.roster.bulk.download.wizard',
            'res_id': wizard.id,
            'view_mode': 'form',
            'target': 'new',
        }


class AuctionPlayer(models.Model):

    _name = 'auction.auction.player'
    _description = 'Auction Player Line'
    _inherit = ['auction.tournament.security.mixin', 'auction.live.snapshot.mixin']

    auction_id = fields.Many2one('auction.auction', 'Auction', ondelete='cascade')
    player_id = fields.Many2one('auction.team.player', 'Player')
    contact    = fields.Char(related='player_id.contact',      string='Contact')
    role       = fields.Char(related='player_id.role',         string='Role')
    tier_id    = fields.Many2one(related='player_id.tier_id',  string='Tier', comodel_name='auction.player.tier')
    icon_player = fields.Boolean(related='player_id.icon_player',   string='Key Player')
    points = fields.Integer(string='Sold For')
    # Fields used by the signed-players kanban card
    tier_color = fields.Char(string='Tier Color', compute='_compute_tier_color')
    points_display = fields.Char(
        string='Sold For (display)',
        compute='_compute_points_display',
    )
    point_unit_name = fields.Char(
        string='Value Unit',
        compute='_compute_points_display',
    )

    def _compute_tier_color(self):
        for rec in self:
            rec.tier_color = rec.player_id.tier_id.color or '#3498db'

    @api.depends(
        'points',
        'auction_id',
        'auction_id.tournament_id',
        'auction_id.tournament_id.point_unit_id',
        'auction_id.tournament_id.point_unit_id.symbol',
        'auction_id.tournament_id.point_unit_id.position',
        'auction_id.tournament_id.point_unit_id.with_space',
        'auction_id.tournament_id.point_unit_id.name',
    )
    def _compute_points_display(self):
        for rec in self:
            tournament = rec.auction_id.tournament_id if rec.auction_id else False
            if tournament:
                rec.points_display = tournament.format_points(rec.points or 0)
                unit = tournament.get_point_unit()
                rec.point_unit_name = unit.name if unit else 'Points'
            else:
                rec.points_display = '{:,}'.format(int(rec.points or 0))
                rec.point_unit_name = 'Points'

    def action_recall_to_auction(self):
        context = self.env.context.copy()
        restore_state = context.get('restore_to_state') or 'auction'
        if restore_state not in ('draft', 'auction'):
            restore_state = 'auction'
        recalled = self.env['auction.team.player']
        for line in self:
            player_obj = line.player_id
            if player_obj:
                player_obj._restore_sold_player_to_auction(restore_state, context)
                recalled |= player_obj
            line.unlink()
        if recalled and not context.get('skip_reopen_live'):
            recalled._reopen_live_after_recall(recalled.mapped('tournament_id'))
        return True

class AuctionBidSlab(models.Model):

    _name = 'auction.auction.bid.slab'
    _description = 'Auction Bid Slab'
    _inherit = ['auction.tournament.security.mixin', 'auction.live.snapshot.mixin']

    auction_id = fields.Many2one('auction.auction', ondelete='cascade')
    from_amount = fields.Integer(required=True)
    to_amount = fields.Integer(required=True)
    increment = fields.Integer(required=True)


class AuctionAuctionTierLimit(models.Model):
    _name = 'auction.auction.tier.limit'
    _inherit = ['auction.tournament.security.mixin', 'auction.live.snapshot.mixin']
    _description = 'Auction Team Tier Limit'

    auction_id = fields.Many2one('auction.auction', ondelete='cascade')
    tier_id = fields.Many2one('auction.player.tier', string='Tier', required=True)
    min_players = fields.Integer(
        string='Min Players',
        required=True,
        default=0,
        help='Minimum players of this tier each team must recruit. 0 = no minimum.',
    )
    max_players = fields.Integer(
        string='Max Players',
        required=True,
        default=1,
        help='Maximum players of this tier each team may recruit. 0 = unlimited.',
    )
    base_point = fields.Integer(string='Base Point', default=0,
        help="Minimum bid for this tier. 0 = use the auction Global Base Point.")
    max_call = fields.Integer(string='Max Call for a Player', default=0,
        help="Maximum bid allowed for a single player of this tier. Leave 0 for no cap.")

    @api.constrains('min_players', 'max_players')
    def _check_tier_min_max(self):
        for rec in self:
            if rec.min_players < 0:
                raise ValidationError(_('Min / team cannot be negative.'))
            if rec.max_players < 0:
                raise ValidationError(_('Max / team cannot be negative.'))
            if rec.max_players > 0 and rec.min_players > rec.max_players:
                raise ValidationError(_(
                    'Min / team (%(min)s) cannot exceed Max / team (%(max)s) for tier "%(tier)s".'
                ) % {
                    'min': rec.min_players,
                    'max': rec.max_players,
                    'tier': rec.tier_id.name or '',
                })
