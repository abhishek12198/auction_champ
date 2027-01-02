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

# wizard/team_pool_wizard.py
import json
import logging
import random

from odoo import models, fields, api
from odoo.exceptions import UserError
from odoo.tools import sql as sql_tools

_logger = logging.getLogger(__name__)

_FX_STAGE_LABELS = {
    'league': 'League',
    'quarter_final': 'Quarter Final',
    'semi_final': 'Semi Final',
    'final': 'Final',
}


class TeamPoolNameLine(models.TransientModel):
    _name = 'auction.team.pool.name.line'
    _description = 'Pool Custom Name Line'
    _order = 'pool_index asc'

    wizard_id = fields.Many2one('auction.team.pool.wizard', ondelete='cascade')
    pool_index = fields.Integer(string='#', readonly=True)
    default_label = fields.Char(string='Default', readonly=True)
    custom_name = fields.Char(string='Pool Name', required=True)


class TeamPoolWizard(models.TransientModel):
    _name = 'auction.team.pool.wizard'
    _description = 'Team Pool Generator'

    team_ids = fields.Many2many('auction.team', string='Select Teams', required=True)
    selected_team_count = fields.Integer(string='No of Teams Selected', required=True)
    pool_count = fields.Integer(string='Number of Pools', required=True, default=2)
    pool_name_ids = fields.One2many(
        'auction.team.pool.name.line', 'wizard_id', string='Pool Names',
    )
    # Stores the generated draw as JSON so renaming doesn't reshuffle teams
    pool_structure_json = fields.Text(readonly=True)
    result_html = fields.Html(string='Pool Result', readonly=True, sanitize=False)

    # ── fixture fields ────────────────────────────────────────────────────
    fixture_type = fields.Selection([
        ('pool_rr',       'Pool Round Robin (teams play within pool)'),
        ('cross_pool_rr', 'Cross Pool Round Robin (teams play outside pool)'),
        ('custom_outside','Custom Outside Pool Count (each team plays N teams outside pool)'),
    ], string='Fixture Type', default='pool_rr')
    outside_pool_count = fields.Integer(
        string='Matches per Team (League)',
        default=1,
        help='How many league matches each team should play. '
             'Default = (teams in that team\'s pool) − 1. '
             'Opponents are chosen randomly from the eligible pool for the selected fixture type.',
    )
    match_start_time = fields.Char(
        string='First Match Start Time',
        default='08:00',
        help='24-hour clock, e.g. 08:00. Used to stamp every fixture match.',
    )
    match_duration_minutes = fields.Integer(
        string='One Match Time (minutes)',
        default=30,
        help='Duration of one match. Next match starts after this many minutes '
             '(plus any gap).',
    )
    match_gap_minutes = fields.Integer(
        string='Gap Between Matches (minutes)',
        default=0,
        help='Extra minutes between the end of one match and the start of the next.',
    )
    knockout_break_minutes = fields.Integer(
        string='Break Before Knockouts (minutes)',
        default=0,
        help='Extra gap inserted once between the last league match and the first knockout.',
    )
    match_date = fields.Date(
        string='Match Day',
        help='Optional first calendar day for the schedule. Times past midnight roll to the next day.',
    )
    matches_per_day = fields.Integer(
        string='Matches per Day',
        default=0,
        help='How many matches to place on each tournament date. '
             'Required when the tournament has more than one date.',
    )
    enable_quarter_final = fields.Boolean(string='Quarter Finals', default=False)
    enable_semi_final = fields.Boolean(string='Semi Finals', default=False)
    enable_final = fields.Boolean(string='Final', default=False)
    qualifiers_per_pool = fields.Integer(
        string='Qualifiers per Pool',
        default=2,
        help='How many teams from each pool advance into the first knockout round.',
    )
    fixture_html = fields.Html(string='Fixture Schedule', readonly=True, sanitize=False)

    @api.model
    def _auto_init(self):
        """Avoid DuplicateColumn when schedule fields already exist in public.

        Production upgrades can leave columns on ``auction_team_pool_wizard``
        while ``information_schema`` rows from another schema hide them in
        Odoo's column map, so the next upgrade retries ``ADD COLUMN`` and
        fails. Scope introspection to ``current_schema`` (public).
        """
        cr = self._cr
        cr.execute("SET search_path TO public")

        def _table_columns(cr, tablename):
            cr.execute(
                """
                SELECT column_name, udt_name, character_maximum_length, is_nullable
                  FROM information_schema.columns
                 WHERE table_schema = current_schema()
                   AND table_name = %s
                """,
                (tablename,),
            )
            return {row['column_name']: row for row in cr.dictfetchall()}

        orig_table_columns = sql_tools.table_columns
        sql_tools.table_columns = _table_columns
        cr.execute("SAVEPOINT ac_pool_wizard_auto_init")
        try:
            super()._auto_init()
            cr.execute("RELEASE SAVEPOINT ac_pool_wizard_auto_init")
        except Exception as err:
            cr.execute("ROLLBACK TO SAVEPOINT ac_pool_wizard_auto_init")
            msg = str(err)
            if 'already exists' not in msg and 'DuplicateColumn' not in type(err).__name__:
                raise
            _logger.warning(
                "auction.team.pool.wizard schedule columns already present; "
                "ensuring IF NOT EXISTS then continuing (%s)",
                err,
            )
            # Last resort for a partial prior upgrade: create only missing cols.
            for col, typ in (
                ('match_start_time', 'varchar'),
                ('match_duration_minutes', 'int4'),
                ('match_gap_minutes', 'int4'),
                ('knockout_break_minutes', 'int4'),
                ('match_date', 'date'),
                ('matches_per_day', 'int4'),
                ('enable_quarter_final', 'bool'),
                ('enable_semi_final', 'bool'),
                ('enable_final', 'bool'),
                ('qualifiers_per_pool', 'int4'),
            ):
                cr.execute(
                    """
                    ALTER TABLE auction_team_pool_wizard
                    ADD COLUMN IF NOT EXISTS %s %s
                    """ % (col, typ)
                )
        finally:
            sql_tools.table_columns = orig_table_columns

    # ── helpers ──────────────────────────────────────────────────────────

    def _pool_label(self, index):
        """Return 'Pool A', 'Pool B' … 'Pool Z', 'Pool AA' … for any index."""
        n = index - 1
        label = ''
        while True:
            label = chr(65 + (n % 26)) + label
            n = n // 26 - 1
            if n < 0:
                break
        return 'Pool ' + label

    def _name_line_vals(self, index):
        default = self._pool_label(index)
        return {'pool_index': index, 'default_label': default, 'custom_name': default}

    def _prefetch_teams(self, teams_recordset):
        """Batch-fetch all fields needed for pool rendering in two queries (teams + tournaments)."""
        teams_recordset.read(['name', 'logo', 'tournament_id'])
        tournament_ids = teams_recordset.mapped('tournament_id')
        if tournament_ids:
            tournament_ids.read(['name'])

    # ── default_get: create REAL DB records so edits always persist ──────

    @api.model
    def default_get(self, fields_list):
        defaults = super().default_get(fields_list)
        count = defaults.get('pool_count', 2)
        defaults['pool_name_ids'] = [
            (0, 0, self._name_line_vals(i)) for i in range(1, count + 1)
        ]
        return defaults

    # ── onchange handlers ─────────────────────────────────────────────────

    @api.onchange('team_ids')
    def onchange_team_ids(self):
        if self.team_ids:
            self.selected_team_count = len(self.team_ids)

    @api.onchange('pool_count')
    def _onchange_pool_count(self):
        new_count = self.pool_count or 0
        # Preserve existing names by position; add/drop as needed
        existing = sorted(self.pool_name_ids, key=lambda l: l.pool_index)
        existing_names = [l.custom_name for l in existing]

        cmds = [(5, 0, 0)]
        for i in range(1, new_count + 1):
            default = self._pool_label(i)
            name = existing_names[i - 1] if i <= len(existing_names) else default
            cmds.append((0, 0, {
                'pool_index': i,
                'default_label': default,
                'custom_name': name,
            }))
        self.pool_name_ids = cmds

    # ── pool label map ────────────────────────────────────────────────────

    def _get_pool_labels(self):
        """Return {pool_index: display_name} from current pool_name_ids."""
        return {
            line.pool_index: (line.custom_name or '').strip() or line.default_label
            for line in self.pool_name_ids
        }

    # ── shared HTML renderer ──────────────────────────────────────────────

    def _render_html(self, pools, pool_labels):
        all_teams = [t for pool in pools for t in pool]
        tournament_name = (
            all_teams[0].tournament_id.name
            if all_teams and all_teams[0].tournament_id else 'Pool Draw'
        )
        max_teams = max(len(p) for p in pools)
        colors = ['#1565C0', '#B71C1C', '#2E7D32', '#6A1B9A',
                  '#E65100', '#006064', '#880E4F', '#37474F']

        wrap_s    = ('background:#0d0d2b;padding:32px 28px 36px;border-radius:16px;'
                     'font-family:Segoe UI,Arial,sans-serif;display:block;'
                     'width:100%;box-sizing:border-box;')
        title_s   = ('display:block;text-align:center;color:#FFD54F;font-size:1.4rem;'
                     'font-weight:800;letter-spacing:6px;text-transform:uppercase;margin-bottom:6px;')
        divider_s = ('display:block;width:80px;height:4px;background:#FFD54F;'
                     'margin:0 auto 20px;border-radius:2px;')
        grid_s    = 'display:flex;width:100%;'

        def hdr(color):
            return (f'display:block;flex:1;background:{color};color:#FFD54F;text-align:center;'
                    f'font-size:1rem;font-weight:800;letter-spacing:2px;'
                    f'padding:12px 8px;border-right:3px solid #0d0d2b;box-sizing:border-box;')

        def dcell():
            return ('display:block;flex:1;padding:9px 12px;'
                    'border-right:1px solid rgba(255,255,255,0.1);'
                    'border-bottom:1px solid rgba(255,255,255,0.1);'
                    'background:rgba(255,255,255,0.05);box-sizing:border-box;')

        def ecell():
            return ('display:block;flex:1;padding:9px 12px;'
                    'border-right:1px solid rgba(255,255,255,0.06);'
                    'border-bottom:1px solid rgba(255,255,255,0.06);'
                    'background:rgba(255,255,255,0.02);box-sizing:border-box;')

        header_cells = ''
        for i, pool in enumerate(pools, start=1):
            label = pool_labels.get(i, self._pool_label(i))
            color = colors[(i - 1) % len(colors)]
            header_cells += f'<div style="{hdr(color)}">{label}</div>'

        team_rows = ''
        for row in range(max_teams):
            cells = ''
            for pool in pools:
                if row < len(pool):
                    team = pool[row]
                    if team.logo:
                        b64 = team.logo.decode('utf-8') if isinstance(team.logo, bytes) else team.logo
                        img = (f'<img src="data:image/png;base64,{b64}" '
                               f'style="height:20px;width:20px;object-fit:contain;'
                               f'border-radius:3px;margin-right:8px;display:inline-block;'
                               f'vertical-align:middle;"/>')
                    else:
                        ini = ''.join(w[0].upper() for w in team.name.split()[:2])
                        img = (f'<span style="display:inline-block;height:20px;width:20px;'
                               f'background:#ffffff30;border-radius:3px;font-size:8px;'
                               f'font-weight:800;color:#fff;margin-right:8px;'
                               f'vertical-align:middle;text-align:center;line-height:20px;">'
                               f'{ini}</span>')
                    name = (f'<span style="color:#fff;font-size:.95rem;font-weight:600;'
                            f'vertical-align:middle;">{team.name}</span>')
                    cells += f'<div style="{dcell()}">{img}{name}</div>'
                else:
                    cells += f'<div style="{ecell()}"></div>'
            team_rows += f'<div style="{grid_s}">{cells}</div>'

        return (
            f'<div style="{wrap_s}">'
            f'<div style="{title_s}">{tournament_name}</div>'
            f'<div style="{divider_s}"></div>'
            f'<div style="{grid_s}">{header_cells}</div>'
            f'{team_rows}'
            f'</div>'
        )

    # ── actions ───────────────────────────────────────────────────────────

    def action_dummy(self):
        return

    def action_reset(self):
        self.result_html = False
        self.pool_structure_json = False

    def _even_split(self, total, parts):
        """Split ``total`` teams into ``parts`` pools as evenly as possible."""
        total = int(total or 0)
        parts = int(parts or 0)
        if parts <= 0:
            return []
        base, rem = divmod(max(total, 0), parts)
        return [base + (1 if i < rem else 0) for i in range(parts)]

    def _normalize_pool_sizes(self, pool_sizes, team_count, pool_count):
        """Return a list of pool sizes that sum to ``team_count``."""
        team_count = int(team_count or 0)
        pool_count = int(pool_count or 0)
        if pool_count <= 0 or team_count < pool_count:
            raise UserError('Invalid pool count for the selected teams.')
        default = self._even_split(team_count, pool_count)
        if not pool_sizes:
            return default
        sizes = []
        raw = list(pool_sizes or [])
        for i in range(pool_count):
            try:
                n = int(raw[i]) if i < len(raw) else default[i]
            except (TypeError, ValueError):
                n = default[i]
            sizes.append(n)
        if any(n < 1 for n in sizes):
            raise UserError('Each pool must have at least one team.')
        if sum(sizes) != team_count:
            raise UserError(
                'Pool team counts must add up to %s selected teams (currently %s).'
                % (team_count, sum(sizes))
            )
        return sizes

    def _normalize_reservations(self, reservations, valid_team_ids, pool_count):
        """Return {team_id: pool_index} with 1-based pool indexes only."""
        out = {}
        valid = {int(i) for i in (valid_team_ids or [])}
        raw = reservations or {}
        if not isinstance(raw, dict):
            return out
        pool_count = int(pool_count or 0)
        for key, val in raw.items():
            try:
                tid = int(key)
                pidx = int(val or 0)
            except (TypeError, ValueError):
                continue
            if tid not in valid or pidx < 1 or pidx > pool_count:
                continue
            out[tid] = pidx
        return out

    def _assign_teams_to_pools(self, teams, pool_count, reservations=None,
                               pool_sizes=None):
        """Place reserved teams first, then auto-fill remaining teams.

        reservations: optional {team_id: pool_index} (1-based). Unreserved
        teams fill each pool up to ``pool_sizes`` (defaults to an even split).
        If every team is reserved the draw is fully manual.
        """
        teams = list(teams)
        pool_count = int(pool_count or 0)
        if pool_count <= 0 or pool_count > len(teams):
            raise UserError('Invalid pool count for the selected teams.')
        sizes = self._normalize_pool_sizes(pool_sizes, len(teams), pool_count)
        team_map = {t.id: t for t in teams}
        reserved = self._normalize_reservations(
            reservations, list(team_map), pool_count,
        )
        pools = [[] for _ in range(pool_count)]
        placed = set()
        for tid, pidx in reserved.items():
            slot = pidx - 1
            if len(pools[slot]) >= sizes[slot]:
                raise UserError(
                    'Too many reserved teams for %s (max %s). '
                    'Move a team back to Auto or increase that pool size.'
                    % (self.new({})._pool_label(pidx), sizes[slot])
                )
            pools[slot].append(team_map[tid])
            placed.add(tid)
        rest = [t for t in teams if t.id not in placed]
        random.shuffle(rest)
        for i, target in enumerate(sizes):
            need = target - len(pools[i])
            if need < 0:
                raise UserError(
                    'Too many reserved teams for %s (max %s).'
                    % (self.new({})._pool_label(i + 1), target)
                )
            if need > len(rest):
                raise UserError(
                    'Not enough unreserved teams to fill the pools. '
                    'Adjust pool sizes or reservations.'
                )
            for _ in range(need):
                pools[i].append(rest.pop())
        if rest:
            raise UserError(
                'Pool sizes do not use all selected teams. '
                'Adjust the number of teams per pool.'
            )
        if any(not pool for pool in pools):
            raise UserError(
                'Every pool must have at least one team. '
                'Adjust team pool preferences or the number of pools.'
            )
        return pools

    def action_generate_pools(self):
        self.ensure_one()
        teams = list(self.team_ids)
        if self.pool_count <= 0 or self.pool_count > len(teams):
            self.result_html = '<div class="alert alert-danger">Invalid pool count.</div>'
            return

        try:
            pools = self._assign_teams_to_pools(teams, self.pool_count)
        except UserError as err:
            self.result_html = '<div class="alert alert-danger">%s</div>' % err.args[0]
            return

        # Persist structure so "Apply Names" can re-render without reshuffling
        self.pool_structure_json = json.dumps([[t.id for t in pool] for pool in pools])
        # Default league matches = (teams in pool) − 1
        self.outside_pool_count = self._default_matches_per_team(pools)
        self.fixture_html = False

        # Ensure name lines are in DB (edge case: wizard opened without triggering onchange)
        if not self.pool_name_ids:
            self.write({
                'pool_name_ids': [
                    (0, 0, self._name_line_vals(i)) for i in range(1, self.pool_count + 1)
                ]
            })

        # Pre-fetch all team fields in 2 queries before entering the render loop
        self._prefetch_teams(self.team_ids)
        self.result_html = self._render_html(pools, self._get_pool_labels())

    def action_apply_names(self):
        """Re-render the pool draw with updated custom names — no reshuffling."""
        self.ensure_one()
        if not self.pool_structure_json:
            raise UserError('Generate pools first, then you can apply custom names.')

        # _load_pools now does a single batch browse + prefetch
        pools = self._load_pools()
        self.result_html = self._render_html(pools, self._get_pool_labels())

    # ── fixture generation ────────────────────────────────────────────────

    def _load_pools(self):
        """Restore pool recordsets from the saved JSON structure.
        Uses a single batch browse + prefetch so _render_html and _team_dict
        never trigger per-team DB round-trips."""
        if not self.pool_structure_json:
            raise UserError('Generate pools first before creating a fixture.')
        structure = json.loads(self.pool_structure_json)
        AuctionTeam = self.env['auction.team']

        # Single browse for all team IDs → shared prefetch context
        all_ids = [tid for pool_ids in structure for tid in pool_ids]
        all_teams = AuctionTeam.browse(all_ids)
        self._prefetch_teams(all_teams)
        team_map = {t.id: t for t in all_teams}

        return [[team_map[tid] for tid in pool_ids] for pool_ids in structure]

    def _round_robin_rounds(self, teams):
        """Circle-method round-robin: returns list of rounds (no team plays twice per round)."""
        teams = list(teams)
        if len(teams) < 2:
            return []
        if len(teams) % 2 == 1:
            teams.append(None)  # dummy bye slot
        n = len(teams)
        half = n // 2
        fixed = teams[0]
        rotating = list(teams[1:])  # length n-1
        rounds = []
        for _ in range(n - 1):
            pairs = []
            # fixed vs last rotating slot
            a, b = fixed, rotating[-1]
            if a is not None and b is not None:
                pairs.append((a, b))
            # pair the remaining n-2 slots symmetrically (indices 0..n-3)
            for i in range(half - 1):
                a, b = rotating[i], rotating[n - 3 - i]
                if a is not None and b is not None:
                    pairs.append((a, b))
            rounds.append(pairs)
            # rotate: move last element to front
            rotating = [rotating[-1]] + rotating[:-1]
        return rounds

    def _bipartite_rounds(self, pool_a, pool_b):
        """Cross-pool rounds via cyclic offset — each team gets a gap between rounds."""
        a, b = list(pool_a), list(pool_b)
        if not a or not b:
            return []
        nb = len(b)
        rounds = []
        for r in range(max(len(a), nb)):
            pairs = [(a[i], b[(i + r) % nb]) for i in range(len(a))]
            rounds.append(pairs)
        return rounds

    def _default_matches_per_team(self, pools):
        """Default league matches = (teams in pool) − 1.

        With unequal pools, use the smallest pool size − 1 so every team can
        reach that count within its own pool for Pool Round Robin.
        """
        sizes = [len(p) for p in (pools or []) if p]
        if not sizes:
            return 1
        return max(1, min(sizes) - 1)

    def _league_matches_n(self, pools):
        n = int(self.outside_pool_count or 0)
        if n < 1:
            n = self._default_matches_per_team(pools)
        return max(1, n)

    def _coerce_match_counts(self, raw, pool_count):
        """One match-count per pool. A single number applies to every pool."""
        pool_count = max(0, int(pool_count or 0))
        if isinstance(raw, (list, tuple)):
            nums = []
            for item in raw:
                try:
                    nums.append(max(1, int(item or 1)))
                except (TypeError, ValueError):
                    nums.append(1)
            if not nums:
                nums = [1]
            if pool_count:
                if len(nums) < pool_count:
                    nums.extend([nums[-1]] * (pool_count - len(nums)))
                return nums[:pool_count]
            return nums
        try:
            n = max(1, int(raw or 1))
        except (TypeError, ValueError):
            n = 1
        if not pool_count:
            return [n]
        return [n] * pool_count

    def _match_count_list(self, pools):
        raw = self.env.context.get('match_counts')
        n = self._league_matches_n(pools)
        if not raw:
            return [n] * len(pools or [])
        return self._coerce_match_counts(raw, len(pools or []))

    def _feasible_regular_n(self, team_count, n, max_n=None):
        """Nearest n where every team can have exactly n matches (handshaking).

        team_count * n must be even. Prefer n+1 over n-1 when the requested
        value is impossible (e.g. 3 teams × 1 match → 2).
        """
        if team_count < 2:
            return 0
        if max_n is None:
            max_n = team_count - 1
        max_n = max(0, int(max_n))
        n = max(0, min(int(n), max_n))
        if n < 1:
            return 0
        if (team_count * n) % 2 == 0:
            return n
        candidates = []
        if n + 1 <= max_n and (team_count * (n + 1)) % 2 == 0:
            candidates.append(n + 1)
        if n - 1 >= 1 and (team_count * (n - 1)) % 2 == 0:
            candidates.append(n - 1)
        if not candidates:
            return 0
        # Nearest feasible; on a tie prefer the smaller N
        return min(candidates, key=lambda x: (abs(x - n), x))

    def _circulant_regular_pairs(self, teams, n):
        """Build an exact n-regular schedule on *teams* (circulant graph).

        Every team gets exactly n matches. If the requested n is impossible
        (odd degree-sum), it is auto-adjusted to the nearest feasible value.
        Returns (pairs, effective_n).
        """
        teams = list(teams)
        random.shuffle(teams)
        s = len(teams)
        if s < 2:
            return [], 0
        n = self._feasible_regular_n(s, n, max_n=s - 1)
        if n < 1:
            return [], 0

        pairs = []
        used = set()
        # Connect each team to the next floor(n/2) neighbours on the circle
        for k in range(1, (n // 2) + 1):
            for i in range(s):
                j = (i + k) % s
                edge = (min(i, j), max(i, j))
                if edge in used:
                    continue
                used.add(edge)
                pairs.append((teams[i], teams[j]))
        # When n is odd, s is even → add opposite (diameter) edges
        if n % 2 == 1:
            half = s // 2
            for i in range(half):
                j = i + half
                pairs.append((teams[i], teams[j]))
        return pairs, n

    def _select_exact_n_matches(self, teams, candidate_pairs, n):
        """Randomly choose matches so *every* team gets exactly n games.

        Uses a configuration-style stub matching with many retries, then a
        neediest-first greedy repair. Raises UserError if impossible.
        """
        teams = list(teams)
        if not teams or n < 1:
            return []
        team_map = {t.id: t for t in teams}
        team_ids = [t.id for t in teams]

        adj = {tid: set() for tid in team_ids}
        for ta, tb in candidate_pairs:
            if ta.id in adj and tb.id in adj and ta.id != tb.id:
                adj[ta.id].add(tb.id)
                adj[tb.id].add(ta.id)

        common = min(min(int(n), len(adj[tid])) for tid in team_ids)
        common = self._feasible_regular_n(len(team_ids), common, max_n=common)
        if common < 1:
            raise UserError(
                'Cannot give every team %d matches — not enough eligible opponents '
                'for a balanced schedule. Try a different N or pool setup.' % n
            )

        def _degree_map(pairs_list):
            deg = {tid: 0 for tid in team_ids}
            for a, b in pairs_list:
                deg[a.id] += 1
                deg[b.id] += 1
            return deg

        def _from_stubs():
            """Pair random stubs; reject invalid pairings and reshuffle."""
            for _ in range(200):
                stubs = []
                for tid in team_ids:
                    stubs.extend([tid] * common)
                random.shuffle(stubs)
                used = set()
                result = []
                ok = True
                # Greedy scan with local repair
                i = 0
                while i < len(stubs) - 1:
                    a = stubs[i]
                    # find a valid partner in the remaining stubs
                    found = False
                    for j in range(i + 1, len(stubs)):
                        b = stubs[j]
                        if a == b:
                            continue
                        edge = frozenset((a, b))
                        if edge in used or b not in adj[a]:
                            continue
                        used.add(edge)
                        result.append((team_map[a], team_map[b]))
                        # swap chosen partner next to i and advance by 2
                        stubs[i + 1], stubs[j] = stubs[j], stubs[i + 1]
                        found = True
                        break
                    if not found:
                        ok = False
                        break
                    i += 2
                if ok and len(result) == (len(team_ids) * common) // 2:
                    deg = _degree_map(result)
                    if all(deg[tid] == common for tid in team_ids):
                        return result
            return None

        def _try_greedy():
            degree = {tid: 0 for tid in team_ids}
            used = set()
            result = []
            for _ in range(len(team_ids) * common):
                needing = [tid for tid in team_ids if degree[tid] < common]
                if not needing:
                    break
                random.shuffle(needing)
                needing.sort(key=lambda tid: (
                    degree[tid] - common,
                    len([
                        o for o in adj[tid]
                        if degree[o] < common and frozenset((tid, o)) not in used
                    ]),
                ))
                progress = False
                for ta in needing:
                    opps = [
                        o for o in adj[ta]
                        if degree[o] < common and frozenset((ta, o)) not in used
                    ]
                    if not opps:
                        continue
                    random.shuffle(opps)
                    opps.sort(key=lambda o: degree[o] - common)
                    tb = opps[0]
                    used.add(frozenset((ta, tb)))
                    degree[ta] += 1
                    degree[tb] += 1
                    result.append((team_map[ta], team_map[tb]))
                    progress = True
                    break
                if not progress:
                    return None
            deg = _degree_map(result)
            return result if all(deg[tid] == common for tid in team_ids) else None

        built = _from_stubs()
        if built is not None:
            return built
        for _ in range(80):
            built = _try_greedy()
            if built is not None:
                return built

        if all(len(adj[tid]) == len(team_ids) - 1 for tid in team_ids):
            pairs, _eff = self._circulant_regular_pairs(teams, common)
            return pairs

        raise UserError(
            'Could not give every team exactly %d matches with the current pools. '
            'For cross-pool fixtures, keep pools the same size, or lower N.'
            % n
        )

    def _bipartite_exact_n(self, pool_a, pool_b, n):
        """Each team plays exactly n cross matches (requires equal pool sizes)."""
        a = list(pool_a)
        b = list(pool_b)
        if not a or not b:
            return []
        if len(a) != len(b):
            raise UserError(
                'Cross-pool fixtures need equal pool sizes so every team can '
                'get the same number of matches (pools are %d and %d). '
                'Balance the pools, or use Pool Round Robin.'
                % (len(a), len(b))
            )
        random.shuffle(a)
        random.shuffle(b)
        n = min(int(n), len(b))
        if n < 1:
            return []
        pairs = []
        for r in range(n):
            for i in range(len(a)):
                pairs.append((a[i], b[(i + r) % len(b)]))
        return pairs

    def _pack_matches_into_rounds(self, pairs):
        """Greedy round packing: no team appears twice in the same round."""
        rounds = []
        busy = {}  # team_id -> set(round_index)
        for ta, tb in pairs:
            r = 0
            while True:
                if r not in busy.get(ta.id, ()) and r not in busy.get(tb.id, ()):
                    while len(rounds) <= r:
                        rounds.append([])
                    rounds[r].append((ta, tb))
                    busy.setdefault(ta.id, set()).add(r)
                    busy.setdefault(tb.id, set()).add(r)
                    break
                r += 1
        return rounds

    def _generate_matches(self, pools):
        """Return list of (team_a, team_b, group_label) based on fixture_type.

        Every team gets exactly N league matches (N = Matches per Team).
        Opponents are chosen randomly from the eligible set for the fixture type.
        """
        pool_labels = self._get_pool_labels()
        ftype = self.fixture_type
        n = self._league_matches_n(pools)
        counts = self._match_count_list(pools)
        matches = []

        if ftype == 'pool_rr':
            for pi, pool in enumerate(pools, start=1):
                label = pool_labels.get(pi, self._pool_label(pi))
                pool_teams = list(pool)
                if len(pool_teams) < 2:
                    continue
                pool_n = counts[pi - 1] if pi - 1 < len(counts) else n
                pool_n = min(pool_n, len(pool_teams) - 1)
                # Circulant → every team gets the same match count (auto-adjusts
                # when requested N is impossible, e.g. 3 teams × 1 → 2)
                selected, _eff_n = self._circulant_regular_pairs(pool_teams, pool_n)
                rounds = self._pack_matches_into_rounds(selected)
                for r, round_matches in enumerate(rounds):
                    for ta, tb in round_matches:
                        matches.append((ta, tb, '%s  —  Round %d' % (label, r + 1)))

        elif ftype in ('cross_pool_rr', 'custom_outside'):
            all_teams = [t for pool in pools for t in pool]
            if len(pools) < 2 or len(all_teams) < 2:
                return matches

            sizes = [len(p) for p in pools]
            outside_avail = [len(all_teams) - sz for sz in sizes]
            cross_n = min(n, min(outside_avail) if outside_avail else 0)
            if cross_n < 1:
                raise UserError(
                    'Not enough teams outside each pool to give every team '
                    '%d cross-pool matches. Reduce N or change the pools.' % n
                )

            # Two pools: cyclic construction needs equal sizes for exact N each
            if len(pools) == 2:
                selected = self._bipartite_exact_n(pools[0], pools[1], cross_n)
            else:
                if len(set(sizes)) != 1:
                    raise UserError(
                        'For cross-pool fixtures with more than 2 pools, keep '
                        'all pools the same size so every team can get exactly '
                        '%d matches. Current sizes: %s'
                        % (cross_n, ', '.join(str(s) for s in sizes))
                    )
                candidates = []
                for pi in range(len(pools)):
                    for pj in range(pi + 1, len(pools)):
                        for ta in pools[pi]:
                            for tb in pools[pj]:
                                candidates.append((ta, tb))
                selected = self._select_exact_n_matches(
                    all_teams, candidates, cross_n)

            team_pool = {}
            for pi, pool in enumerate(pools, start=1):
                for team in pool:
                    team_pool[team.id] = pi
            rounds = self._pack_matches_into_rounds(selected)
            for r, round_matches in enumerate(rounds):
                for ta, tb in round_matches:
                    pi = team_pool.get(ta.id)
                    pj = team_pool.get(tb.id)
                    if pi and pj:
                        la = pool_labels.get(pi, self._pool_label(pi))
                        lb = pool_labels.get(pj, self._pool_label(pj))
                        if pi > pj:
                            la, lb = lb, la
                        group = '%s  ×  %s  —  Round %d' % (la, lb, r + 1)
                    else:
                        group = 'Cross Pool Matches  —  Round %d' % (r + 1)
                    matches.append((ta, tb, group))

        return matches

    # ── schedule + knockout helpers ───────────────────────────────────────

    def _place_label(self, place):
        return {1: '1st', 2: '2nd', 3: '3rd'}.get(int(place), '%dth' % int(place))

    def _parse_hhmm(self, value, default='08:00'):
        """Parse 'HH:MM' / 'H:MM' / '8:00 AM' into minutes from midnight."""
        raw = (value or default or '08:00').strip()
        upper = raw.upper().replace('.', '')
        ampm = None
        if upper.endswith('AM') or upper.endswith('PM'):
            ampm = 'PM' if upper.endswith('PM') else 'AM'
            upper = upper[:-2].strip()
        parts = upper.replace(' ', '').split(':')
        try:
            hour = int(parts[0])
            minute = int(parts[1]) if len(parts) > 1 else 0
        except (TypeError, ValueError, IndexError):
            return self._parse_hhmm(default, '08:00') if value != default else 8 * 60
        if ampm:
            hour = hour % 12
            if ampm == 'PM':
                hour += 12
        hour = max(0, min(23, hour))
        minute = max(0, min(59, minute))
        return hour * 60 + minute

    def _format_hhmm(self, minutes):
        minutes = int(minutes or 0) % (24 * 60)
        return '%02d:%02d' % (minutes // 60, minutes % 60)

    def _format_time_label(self, minutes, day_offset=0, match_date=False):
        minutes = int(minutes or 0) % (24 * 60)
        hour24 = minutes // 60
        minute = minutes % 60
        suffix = 'AM' if hour24 < 12 else 'PM'
        hour12 = hour24 % 12 or 12
        label = '%d:%02d %s' % (hour12, minute, suffix)
        date_label = self._format_match_date_label(match_date)
        if date_label:
            return '%s · %s' % (date_label, label)
        day_offset = int(day_offset or 0)
        if day_offset > 0:
            label = 'Day %d · %s' % (day_offset + 1, label)
        return label

    def _format_match_date_label(self, match_date):
        iso = self._normalize_schedule_date(match_date)
        if not iso:
            return ''
        try:
            return fields.Date.from_string(iso).strftime('%d %b')
        except Exception:
            return iso

    def _normalize_schedule_date(self, value):
        if not value:
            return False
        if not isinstance(value, str):
            try:
                value = fields.Date.to_string(value)
            except Exception:
                return False
        raw = str(value).strip()[:10]
        try:
            fields.Date.from_string(raw)
        except Exception:
            return False
        return raw

    def _parse_schedule_dates(self, raw):
        dates = []
        seen = set()
        if isinstance(raw, str):
            raw = [part.strip() for part in raw.replace(';', ',').split(',')]
        for item in raw or []:
            iso = self._normalize_schedule_date(item)
            if iso and iso not in seen:
                seen.add(iso)
                dates.append(iso)
        return sorted(dates)

    def _schedule_tournament(self):
        if not self:
            return self.env['auction.tournament']
        self.ensure_one()
        tournament = self.team_ids[:1].tournament_id
        if tournament:
            return tournament
        try:
            return self._client_current_tournament()
        except Exception:
            return self.env['auction.tournament']

    def _date_plus_days(self, iso, days):
        iso = self._normalize_schedule_date(iso)
        if not iso:
            return False
        try:
            base = fields.Date.from_string(iso)
        except Exception:
            return False
        from datetime import timedelta
        return fields.Date.to_string(base + timedelta(days=int(days or 0)))

    def _placeholder_team(self, name):
        name = (name or 'TBD').strip() or 'TBD'
        initials = ''.join(w[0].upper() for w in name.split()[:2]) or '?'
        return {
            'id': False,
            'name': name,
            'initials': initials[:3],
            'logo_url': False,
            'placeholder': True,
        }

    def _normalize_schedule(self, schedule=None):
        """Build schedule options. Missing keys use safe defaults (old fixtures unaffected)."""
        src = schedule if isinstance(schedule, dict) else {}
        if not src:
            src = {
                'start_time': getattr(self, 'match_start_time', None) or '08:00',
                'duration_minutes': getattr(self, 'match_duration_minutes', None) or 30,
                'gap_minutes': getattr(self, 'match_gap_minutes', None) or 0,
                'knockout_break_minutes': getattr(self, 'knockout_break_minutes', None) or 0,
                'match_date': getattr(self, 'match_date', None) or False,
                'matches_per_day': getattr(self, 'matches_per_day', None) or 0,
                'enable_quarter_final': getattr(self, 'enable_quarter_final', False),
                'enable_semi_final': getattr(self, 'enable_semi_final', False),
                'enable_final': getattr(self, 'enable_final', False),
                'qualifiers_per_pool': getattr(self, 'qualifiers_per_pool', None) or 2,
            }
        duration = max(1, int(src.get('duration_minutes') or 30))
        gap = max(0, int(src.get('gap_minutes') or 0))
        ko_break = max(0, int(src.get('knockout_break_minutes') or 0))
        qualifiers = max(1, int(src.get('qualifiers_per_pool') or 2))
        match_date = self._normalize_schedule_date(src.get('match_date'))
        if 'dates' in src:
            dates = self._parse_schedule_dates(src.get('dates'))
        else:
            dates = []
            tournament = self[:1]._schedule_tournament() if self else False
            if tournament:
                dates = [
                    fields.Date.to_string(d)
                    for d in tournament._iter_tournament_dates()
                    if d
                ]
        if not dates and match_date:
            dates = [match_date]
        if dates and not match_date:
            match_date = dates[0]
        try:
            matches_per_day = max(0, int(src.get('matches_per_day') or 0))
        except (TypeError, ValueError):
            matches_per_day = 0
        return {
            'start_time': self._format_hhmm(self._parse_hhmm(src.get('start_time') or '08:00')),
            'duration_minutes': duration,
            'gap_minutes': gap,
            'knockout_break_minutes': ko_break,
            'match_date': match_date or False,
            'dates': dates,
            'matches_per_day': matches_per_day,
            'enable_quarter_final': bool(src.get('enable_quarter_final')),
            'enable_semi_final': bool(src.get('enable_semi_final')),
            'enable_final': bool(src.get('enable_final')),
            'qualifiers_per_pool': qualifiers,
        }

    def _seed_qualifier_labels(self, pools, pool_labels, qualifiers):
        labels = []
        for pi, pool in enumerate(pools, start=1):
            if not pool:
                continue
            pool_name = pool_labels.get(pi, self._pool_label(pi))
            max_q = min(int(qualifiers), len(pool))
            for q in range(1, max_q + 1):
                labels.append('%s %s' % (self._place_label(q), pool_name))
        return labels

    def _pair_labels(self, labels):
        labels = list(labels or [])
        if len(labels) < 2:
            return []
        if len(labels) % 2 == 1:
            labels.append('Bye')
        pairs = []
        n = len(labels)
        for i in range(n // 2):
            pairs.append((labels[i], labels[n - 1 - i]))
        return pairs

    def _winner_labels(self, count, prefix):
        return ['Winner %s%d' % (prefix, i) for i in range(1, int(count) + 1)]

    def _knockout_match_dicts(self, pools, schedule):
        """Placeholder knockout matches appended after league (only when toggles are on)."""
        schedule = self._normalize_schedule(schedule)
        qf_on = schedule['enable_quarter_final']
        sf_on = schedule['enable_semi_final']
        final_on = schedule['enable_final']
        if not (qf_on or sf_on or final_on):
            return []

        pool_labels = self._get_pool_labels()
        qualifiers = schedule['qualifiers_per_pool']
        seeds = self._seed_qualifier_labels(pools, pool_labels, qualifiers)
        advancing = len(seeds)
        if advancing < 2 and (qf_on or sf_on or final_on):
            raise UserError(
                'Not enough qualifying slots for knockouts. '
                'Add pools/teams or lower Qualifiers per Pool.'
            )

        out = []

        def _add_pairs(pairs, stage, section):
            for idx, (la, lb) in enumerate(pairs, start=1):
                out.append({
                    'group': '%s  —  Match %d' % (section, idx),
                    'section': section,
                    'stage': stage,
                    'stage_label': _FX_STAGE_LABELS.get(stage, section),
                    'team_a': self._placeholder_team(la),
                    'team_b': self._placeholder_team(lb),
                })

        qf_count = 0
        if qf_on:
            if advancing < 4:
                raise UserError(
                    'Quarter Finals need at least 4 advancing teams '
                    '(pools × qualifiers). Lower stages, or turn QF off and use Semi/Final.'
                )
            qf_pairs = self._pair_labels(seeds)
            _add_pairs(qf_pairs, 'quarter_final', 'Quarter Finals')
            qf_count = len(qf_pairs)

        sf_count = 0
        if sf_on:
            if qf_on:
                sf_labels = self._winner_labels(qf_count, 'QF')
            else:
                sf_labels = seeds
            sf_pairs = self._pair_labels(sf_labels)
            if not sf_pairs:
                raise UserError('Semi Finals need at least 2 advancing sides.')
            _add_pairs(sf_pairs, 'semi_final', 'Semi Finals')
            sf_count = len(sf_pairs)

        if final_on:
            if sf_on:
                final_pairs = self._pair_labels(self._winner_labels(sf_count, 'SF'))
            elif qf_on:
                # Final from QF winners when SF skipped: take first two QF winners
                final_pairs = self._pair_labels(self._winner_labels(min(2, qf_count), 'QF'))
            else:
                final_pairs = self._pair_labels(seeds[:2] if len(seeds) >= 2 else [
                    'Finalist 1', 'Finalist 2'
                ])
            if not final_pairs:
                final_pairs = [('Finalist 1', 'Finalist 2')]
            # Exactly one final match
            _add_pairs(final_pairs[:1], 'final', 'Final')

        return out

    def _stamp_scheduled_match(self, match, minutes, day_offset, match_date=False):
        stage = match.get('stage') or 'league'
        match['stage'] = stage
        match['stage_label'] = match.get('stage_label') or _FX_STAGE_LABELS.get(
            stage, 'League'
        )
        match['time_minutes'] = int(minutes)
        match['day_offset'] = int(day_offset or 0)
        match['time'] = self._format_hhmm(minutes)
        if match_date:
            match['match_date'] = match_date
        elif 'match_date' in match and not match_date:
            match.pop('match_date', None)
        match['time_label'] = self._format_time_label(
            minutes, day_offset, match.get('match_date')
        )
        return match

    def _assign_match_times_by_dates(self, matches, schedule):
        """Place up to matches_per_day fixtures on each configured date."""
        dates = schedule.get('dates') or []
        per_day = int(schedule.get('matches_per_day') or 0)
        if per_day < 1:
            raise UserError(
                'Enter matches per day so the fixture can be placed on each tournament date.'
            )
        if not dates:
            raise UserError('Add at least one match date before generating the fixture.')
        needed = len(matches or [])
        capacity = len(dates) * per_day
        if needed > capacity:
            raise UserError(
                '%d matches need more room than %d date(s) × %d matches per day. '
                'Add a date or increase matches per day.'
                % (needed, len(dates), per_day)
            )
        step = schedule['duration_minutes'] + schedule['gap_minutes']
        ko_break = schedule['knockout_break_minutes']
        start = self._parse_hhmm(schedule['start_time'])
        idx = 0
        for day_i, match_date in enumerate(dates):
            t = start
            prev_stage = None
            placed = 0
            while idx < needed and placed < per_day:
                match = matches[idx]
                stage = match.get('stage') or 'league'
                if prev_stage == 'league' and stage != 'league' and ko_break:
                    t += ko_break
                if t >= 24 * 60:
                    raise UserError(
                        'Matches on %s run past midnight. '
                        'Reduce matches per day, shorten the match time, or start earlier.'
                        % match_date
                    )
                self._stamp_scheduled_match(match, t, day_i, match_date)
                t += step
                prev_stage = stage
                idx += 1
                placed += 1
        return matches

    def _assign_match_times(self, matches, schedule):
        """Stamp sequential times onto matches. Safe no-op on empty list."""
        schedule = self._normalize_schedule(schedule)
        dates = schedule.get('dates') or []
        per_day = int(schedule.get('matches_per_day') or 0)
        if dates and (per_day > 0 or len(dates) > 1):
            return self._assign_match_times_by_dates(matches, schedule)
        step = schedule['duration_minutes'] + schedule['gap_minutes']
        t = self._parse_hhmm(schedule['start_time'])
        day = 0
        prev_stage = None
        ko_break = schedule['knockout_break_minutes']
        base_date = schedule.get('match_date') or (dates[0] if dates else False)
        for match in matches or []:
            stage = match.get('stage') or 'league'
            if (
                prev_stage == 'league'
                and stage != 'league'
                and ko_break
            ):
                t += ko_break
            while t >= 24 * 60:
                t -= 24 * 60
                day += 1
            match_date = self._date_plus_days(base_date, day) if base_date else False
            self._stamp_scheduled_match(match, t, day, match_date)
            t += step
            prev_stage = stage
        return matches

    def _serialize_match_team(self, team):
        """Persist real team id, or placeholder name for knockout slots."""
        team = team or {}
        tid = team.get('id')
        if tid:
            return {'id': int(tid)}
        return {
            'id': False,
            'name': team.get('name') or 'TBD',
            'initials': team.get('initials') or '?',
            'placeholder': True,
        }

    def _serialize_fixture_match(self, match):
        """Write match JSON. Keeps legacy fields; adds schedule fields when present."""
        match = match or {}
        row = {
            'group': match.get('group') or '',
            'section': match.get('section') or '',
            'team_a': self._serialize_match_team(match.get('team_a')),
            'team_b': self._serialize_match_team(match.get('team_b')),
        }
        # Optional newer fields — only stored when present so old readers stay fine
        for key in (
            'stage', 'stage_label', 'time', 'time_label',
            'time_minutes', 'day_offset', 'match_date',
        ):
            if match.get(key) not in (None, False, ''):
                row[key] = match.get(key)
        return row

    def _hydrate_match_team(self, team, team_map):
        """Resolve stored team ref. Placeholders and missing optional fields are OK."""
        team = team or {}
        tid = int(team.get('id') or 0)
        if tid and tid in team_map:
            return team_map[tid]
        if tid and tid not in team_map:
            return None  # deleted team
        # Placeholder / TBD side (knockouts) — keep as stored
        if team.get('placeholder') or team.get('name') or not tid:
            return {
                'id': False,
                'name': team.get('name') or 'TBD',
                'initials': team.get('initials') or '?',
                'logo_url': False,
                'placeholder': True,
            }
        return None

    def _build_fixture_payload(self, pools, schedule=None):
        """League matches + optional knockouts + times for generate actions."""
        schedule = self._normalize_schedule(schedule)
        league_tuples = self._generate_matches(pools)
        if not league_tuples and not (
            schedule['enable_quarter_final']
            or schedule['enable_semi_final']
            or schedule['enable_final']
        ):
            return []

        cache = {}

        def _payload(team):
            if team.id not in cache:
                # Client-shaped payload when available; fall back to wizard dict
                if hasattr(self, '_client_team_payload'):
                    cache[team.id] = self._client_team_payload(team)
                else:
                    cache[team.id] = self._team_dict(team)
            return cache[team.id]

        matches = []
        for ta, tb, grp in league_tuples:
            matches.append({
                'group': grp,
                'section': grp.split('  —  ')[0].strip() if '  —  ' in grp else grp,
                'stage': 'league',
                'stage_label': 'League',
                'team_a': _payload(ta),
                'team_b': _payload(tb),
            })
        matches.extend(self._knockout_match_dicts(pools, schedule))
        if not matches:
            return []
        self._assign_match_times(matches, schedule)
        return matches

    def _team_dict(self, team):
        b64 = None
        if team.logo:
            b64 = team.logo.decode('utf-8') if isinstance(team.logo, bytes) else team.logo
        return {
            'name': team.name,
            'logo': b64,
            'initials': ''.join(w[0].upper() for w in team.name.split()[:2]),
        }

    def action_generate_fixture(self):
        """Generate fixture schedule — embeds JSON into fixture_html for the DnD board."""
        self.ensure_one()
        pools = self._load_pools()
        schedule = self._normalize_schedule()
        matches_data = self._build_fixture_payload(pools, schedule)
        if not matches_data:
            raise UserError(
                'No matches could be generated. '
                'Check pool size vs. outside count, or choose a different fixture type.'
            )

        # Collect tournament name + subtitle for the DnD header
        flat_teams = [t for pool in pools for t in pool]
        tournament = next(
            (t.tournament_id.name for t in flat_teams if t.tournament_id),
            'Fixture Schedule',
        )
        type_labels = {
            'pool_rr':        'Pool Round Robin  (N = %s)' % self.outside_pool_count,
            'cross_pool_rr':  'Cross Pool Round Robin  (N = %s)' % self.outside_pool_count,
            'custom_outside': 'Custom Cross Pool  (N = %s)' % self.outside_pool_count,
        }
        subtitle = type_labels.get(self.fixture_type, '')
        ko_bits = []
        if schedule['enable_quarter_final']:
            ko_bits.append('QF')
        if schedule['enable_semi_final']:
            ko_bits.append('SF')
        if schedule['enable_final']:
            ko_bits.append('Final')
        if ko_bits:
            subtitle = (subtitle + ' + ' if subtitle else '') + ' / '.join(ko_bits)

        payload = json.dumps({
            'tournament': tournament,
            'subtitle': subtitle,
            'schedule': schedule,
            'matches': matches_data,
        })

        # Embed JSON in a hidden textarea so fixture_dnd.js can read it
        self.fixture_html = (
            f'<textarea id="fixture-data" style="display:none">{payload}</textarea>'
            f'<div style="color:#6c757d;font-size:.82rem;padding:6px 0;text-align:center;">'
            f'✅ {len(matches_data)} matches generated — drag cards below to reorder</div>'
        )

    # ── Client action JSON API ────────────────────────────────────────────

    def _client_team_payload(self, team):
        return {
            'id': team.id,
            'name': team.name or '',
            'logo_url': (
                '/web/image/auction.team/%s/logo' % team.id if team.logo else False
            ),
            'initials': ''.join(
                w[0].upper() for w in (team.name or '?').split()[:2]
            ) or '?',
            'manager': team.manager or '',
        }

    @api.model
    def _client_current_tournament(self):
        """Active tournament for Pool Generator — follows the navbar badge."""
        user = self.env.user
        get_working = getattr(user, 'get_working_tournament', None)
        if callable(get_working):
            tournament = get_working()
            if tournament:
                return tournament
        if user.tournament_id:
            return user.tournament_id
        raise UserError('Select a tournament in the navbar before using the Pool Generator.')

    @api.model
    def _client_build_pools(self, structure, pool_names=None):
        """Turn [[team_id, …], …] into the client pool payload."""
        if not structure:
            return [], 'Pool Draw'
        wiz = self.new({})
        name_map = {}
        for i, name in enumerate(pool_names or [], start=1):
            name_map[i] = (name or '').strip() or wiz._pool_label(i)

        all_ids = [tid for pool_ids in structure for tid in pool_ids]
        teams = self.env['auction.team'].browse(all_ids).exists()
        team_map = {t.id: t for t in teams}
        tournament_name = (
            teams[:1].tournament_id.name if teams[:1].tournament_id else 'Pool Draw'
        )
        result_pools = []
        for i, pool_ids in enumerate(structure, start=1):
            result_pools.append({
                'index': i,
                'name': name_map.get(i) or wiz._pool_label(i),
                'teams': [
                    self._client_team_payload(team_map[tid])
                    for tid in pool_ids if tid in team_map
                ],
            })
        return result_pools, tournament_name

    @api.model
    def _client_refresh_fixture(self, fixture_data):
        """Rebuild fixture match team payloads from current team records.

        Backward compatible: fixtures saved before schedule/knockout fields still
        load as league matches with no times. Placeholders keep their stored names.
        Does not rewrite the DB — callers decide when to write.
        """
        if not fixture_data:
            return False
        matches_in = fixture_data.get('matches') or []
        team_ids = set()
        for m in matches_in:
            for key in ('team_a', 'team_b'):
                team = m.get(key) or {}
                if team.get('id'):
                    team_ids.add(int(team['id']))
        team_map = {
            t.id: self._client_team_payload(t)
            for t in self.env['auction.team'].browse(list(team_ids)).exists()
        }
        matches = []
        for m in matches_in:
            ta = self._hydrate_match_team(m.get('team_a') or {}, team_map)
            tb = self._hydrate_match_team(m.get('team_b') or {}, team_map)
            if not ta or not tb:
                # Skip only when a *real* team id was stored but the team was deleted.
                continue
            row = {
                'group': m.get('group') or '',
                'section': m.get('section') or '',
                'team_a': ta,
                'team_b': tb,
            }
            # Preserve optional schedule fields when present; omit when absent (legacy JSON)
            stage = m.get('stage')
            if stage:
                row['stage'] = stage
                row['stage_label'] = (
                    m.get('stage_label')
                    or _FX_STAGE_LABELS.get(stage, 'League')
                )
            for key in ('time', 'time_label', 'time_minutes', 'day_offset', 'match_date'):
                if m.get(key) not in (None, False, ''):
                    row[key] = m.get(key)
            matches.append(row)
        result = {
            'tournament': fixture_data.get('tournament') or '',
            'subtitle': fixture_data.get('subtitle') or '',
            'fixture_type': fixture_data.get('fixture_type') or 'pool_rr',
            'outside_n': fixture_data.get('outside_n') or 1,
            'outside_ns': fixture_data.get('outside_ns') or False,
            'matches': matches,
        }
        # Pass through schedule meta only if the saved fixture already had it
        if isinstance(fixture_data.get('schedule'), dict) and fixture_data.get('schedule'):
            result['schedule'] = fixture_data.get('schedule')
        return result

    @api.model
    def _client_tournament_filter_meta(self):
        """In-page tournament dropdown is unused: navbar badge is the selector."""
        is_saas = False
        try:
            Acc = self.env['ac.saas.account']
            is_saas = bool(Acc._get_account_for_user())
        except Exception:
            is_saas = False
        is_admin = self.env.user.has_group('auction_module.group_auction_group_admin')
        return [], False, is_saas, is_admin

    @api.model
    def client_bootstrap(self, tournament_id=None):
        """Initial payload for the Pool Generator client action."""
        choices, show_filter, is_saas, is_admin = self._client_tournament_filter_meta()

        tournament = False
        try:
            tournament = self._client_current_tournament()
        except UserError:
            tournament = self.env.user.tournament_id

        Team = self.env['auction.team']
        domain = [('tournament_id', '=', tournament.id)] if tournament else []
        teams = Team.search(domain, order='name')

        saved_pools = False
        saved_fixture = False
        default_pool_count = 2
        if tournament and tournament.pool_draw_json:
            try:
                raw = json.loads(tournament.pool_draw_json)
                structure = raw.get('structure') or []
                pool_names = raw.get('pool_names') or []
                pools, tname = self._client_build_pools(structure, pool_names)
                if pools:
                    saved_pools = {
                        'structure': structure,
                        'pools': pools,
                        'pool_names': pool_names,
                        'pool_count': raw.get('pool_count') or len(structure) or 2,
                        'team_ids': raw.get('team_ids') or [
                            tid for pool in structure for tid in pool
                        ],
                        'tournament_name': tname,
                        'reservations': raw.get('reservations') or {},
                        'pool_sizes': raw.get('pool_sizes') or [
                            len(pool or []) for pool in structure
                        ],
                    }
                    default_pool_count = saved_pools['pool_count']
            except (ValueError, TypeError):
                saved_pools = False

        if tournament and tournament.fixture_schedule_json:
            try:
                saved_fixture = self._client_refresh_fixture(
                    json.loads(tournament.fixture_schedule_json)
                )
                if saved_fixture and not saved_fixture.get('matches'):
                    saved_fixture = False
            except (ValueError, TypeError):
                saved_fixture = False

        return {
            'tournament': {
                'id': tournament.id if tournament else False,
                'name': tournament.name if tournament else '',
                'logo_url': (
                    '/web/image/auction.tournament/%s/logo' % tournament.id
                    if tournament and tournament.logo else False
                ),
                'dates': [
                    fields.Date.to_string(d)
                    for d in (tournament._iter_tournament_dates() if tournament else [])
                    if d
                ],
            },
            'teams': [self._client_team_payload(t) for t in teams],
            'default_pool_count': default_pool_count,
            'saved_pools': saved_pools,
            'saved_fixture': saved_fixture,
            'tournaments': choices,
            'show_tournament_filter': show_filter,
            'is_saas': is_saas,
            'is_admin': is_admin,
            'fixture_types': [
                {'value': 'pool_rr', 'label': 'Pool Round Robin',
                 'hint': 'Random opponents within the same pool (N matches per team)'},
                {'value': 'cross_pool_rr', 'label': 'Cross Pool Round Robin',
                 'hint': 'Random opponents from other pools (N matches per team)'},
                {'value': 'custom_outside', 'label': 'Custom Outside Matches',
                 'hint': 'Same as cross-pool: each team plays N outside opponents'},
            ],
        }

    @api.model
    def client_pool_labels(self, pool_count):
        """Default Pool A / Pool B … labels for N pools."""
        wiz = self.new({'pool_count': pool_count or 2})
        count = max(1, int(pool_count or 2))
        return [
            {'index': i, 'default_label': wiz._pool_label(i), 'custom_name': wiz._pool_label(i)}
            for i in range(1, count + 1)
        ]

    @api.model
    def _resolve_publish_tournament(self, structure=None):
        """Use the teams' tournament (sudo) so projector slug always matches."""
        tournament = False
        if structure:
            flat = [tid for pool in structure for tid in (pool or [])]
            if flat:
                team = self.env['auction.team'].sudo().browse(int(flat[0])).exists()
                if team and team.tournament_id:
                    tournament = team.tournament_id
        if not tournament:
            try:
                tournament = self.with_context(
                    tournament_id=self.env.context.get('tournament_id')
                )._client_current_tournament()
            except UserError:
                tournament = self.env.user.tournament_id
        if not tournament:
            raise UserError('Select a tournament before using the Pool Generator.')
        return tournament.sudo()

    @api.model
    def _projector_reveal_until(self, seconds=5):
        from datetime import datetime, timedelta
        return datetime.utcnow() + timedelta(seconds=seconds)

    @api.model
    def _publish_pools_live(self, structure, pool_names=None, reveal_seconds=5):
        """Write pool draw to the active tournament and push it to the projector."""
        structure = [[int(tid) for tid in pool] for pool in (structure or [])]
        tournament = self._resolve_publish_tournament(structure)
        pool_names = list(pool_names or [])
        while len(pool_names) < len(structure):
            pool_names.append(self.new({})._pool_label(len(pool_names) + 1))
        pools, tournament_name = self._client_build_pools(structure, pool_names)
        if not pools:
            raise UserError('No valid teams found in this pool draw.')
        payload = {
            'structure': structure,
            'pool_names': [
                (pool_names[i] if i < len(pool_names) else None) or self.new({})._pool_label(i + 1)
                for i in range(len(structure))
            ],
            'pool_count': len(structure),
            'team_ids': [tid for pool in structure for tid in pool],
            'tournament_name': tournament_name or tournament.name or 'Pool Draw',
        }
        vals = {
            'pool_draw_json': json.dumps(payload),
            'pool_draw_user_id': self.env.uid,
            'pool_draw_datetime': fields.Datetime.now(),
            'fixture_schedule_json': False,
            'fixture_schedule_snapshot': False,
            'fixture_schedule_user_id': False,
            'fixture_schedule_datetime': False,
            'projector_board_mode': 'pools',
            'projector_board_reveal_until': (
                self._projector_reveal_until(reveal_seconds)
                if reveal_seconds and reveal_seconds > 0 else False
            ),
        }
        try:
            tournament.write(vals)
        except Exception as err:
            # Fallback if new columns are missing mid-upgrade
            raise UserError(
                'Could not publish pools to projector. Upgrade auction_module '
                'and restart Odoo, then try again. (%s)' % err
            )
        return pools, tournament_name or tournament.name, structure

    @api.model
    def _publish_fixture_live(self, structure, fixture_data, pool_names=None,
                              fixture_type='pool_rr', outside_n=1, reveal_seconds=5):
        """Write fixture + pools to tournament and push fixture board to projector."""
        structure = [[int(tid) for tid in pool] for pool in (structure or [])]
        tournament = self._resolve_publish_tournament(structure)
        pool_names = list(pool_names or [])
        while len(pool_names) < len(structure):
            pool_names.append(self.new({})._pool_label(len(pool_names) + 1))
        pools, tournament_name = self._client_build_pools(structure, pool_names)
        pool_payload = {
            'structure': structure,
            'pool_names': [
                (pool_names[i] if i < len(pool_names) else None) or self.new({})._pool_label(i + 1)
                for i in range(len(structure))
            ],
            'pool_count': len(structure),
            'team_ids': [tid for pool in structure for tid in pool],
            'tournament_name': tournament_name or tournament.name or 'Pool Draw',
        }
        matches = []
        for m in (fixture_data or {}).get('matches') or []:
            ta = m.get('team_a') or {}
            tb = m.get('team_b') or {}
            # Real teams need ids; knockout placeholders keep name-only sides
            if not (
                (ta.get('id') or ta.get('placeholder') or ta.get('name'))
                and (tb.get('id') or tb.get('placeholder') or tb.get('name'))
            ):
                continue
            matches.append(self._serialize_fixture_match(m))
        if not matches:
            raise UserError('Fixture has no valid matches to publish.')
        fix_payload = {
            'tournament': (fixture_data or {}).get('tournament') or tournament.name or 'Fixture Schedule',
            'subtitle': (fixture_data or {}).get('subtitle') or '',
            'fixture_type': fixture_type or (fixture_data or {}).get('fixture_type') or 'pool_rr',
            'outside_n': int(outside_n or (fixture_data or {}).get('outside_n') or 1),
            'matches': matches,
        }
        raw_ns = (fixture_data or {}).get('outside_ns')
        if isinstance(raw_ns, (list, tuple)) and raw_ns:
            fix_payload['outside_ns'] = self._coerce_match_counts(raw_ns, len(raw_ns))
        if isinstance((fixture_data or {}).get('schedule'), dict) and (fixture_data or {}).get('schedule'):
            fix_payload['schedule'] = (fixture_data or {}).get('schedule')
        try:
            tournament.write({
                'pool_draw_json': json.dumps(pool_payload),
                'pool_draw_user_id': self.env.uid,
                'pool_draw_datetime': fields.Datetime.now(),
                'fixture_schedule_json': json.dumps(fix_payload),
                'fixture_schedule_user_id': self.env.uid,
                'fixture_schedule_datetime': fields.Datetime.now(),
                'projector_board_mode': 'fixtures',
                'projector_board_reveal_until': (
                    self._projector_reveal_until(reveal_seconds)
                    if reveal_seconds and reveal_seconds > 0 else False
                ),
            })
        except Exception as err:
            raise UserError(
                'Could not publish fixtures to projector. Upgrade auction_module '
                'and restart Odoo, then try again. (%s)' % err
            )
        return self._client_refresh_fixture(fix_payload)

    @api.model
    def client_generate_pools(self, team_ids, pool_count, pool_names=None,
                              reservations=None, pool_sizes=None):
        """Shuffle selected teams into pools and live-publish to the projector.

        Optional ``reservations`` ({team_id: pool_index, 1-based}) force those
        teams into the chosen pool before the remaining teams are auto-filled.
        Optional ``pool_sizes`` sets how many teams each pool should get.
        """
        team_ids = [int(t) for t in (team_ids or [])]
        pool_count = int(pool_count or 0)
        teams = list(self.env['auction.team'].browse(team_ids).exists())
        if pool_count <= 0 or pool_count > len(teams):
            raise UserError('Invalid pool count for the selected teams.')
        if len(teams) < 2:
            raise UserError('Select at least 2 teams to generate pools.')

        pools = self._assign_teams_to_pools(
            teams, pool_count, reservations, pool_sizes,
        )

        name_map = {}
        for i, name in enumerate(pool_names or [], start=1):
            name_map[i] = (name or '').strip() or self.new({})._pool_label(i)

        structure = [[t.id for t in pool] for pool in pools]
        names = [name_map.get(i) for i in range(1, pool_count + 1)]
        result_pools, tournament_name, structure = self._publish_pools_live(
            structure, names, reveal_seconds=5
        )
        return {
            'tournament_name': tournament_name,
            'structure': structure,
            'pools': result_pools,
            'published': True,
        }

    @api.model
    def client_apply_names(self, structure, pool_names=None):
        """Re-label pools without reshuffling and refresh the projector board."""
        if not structure:
            raise UserError('Generate pools first, then you can apply custom names.')
        result_pools, tournament_name, structure = self._publish_pools_live(
            structure, pool_names, reveal_seconds=0
        )
        return {
            'tournament_name': tournament_name,
            'structure': structure,
            'pools': result_pools,
            'published': True,
        }

    @api.model
    def client_clear_projector_boards(self):
        """Clear saved pools/fixtures and hide them on the projector (Pool Generator Clear)."""
        tournament = self._client_current_tournament()
        tournament.action_clear_pool_fixture_boards()
        return {
            'cleared': True,
            'tournament_id': tournament.id,
        }

    @api.model
    def client_save_pools(self, structure, pool_names=None, clear_fixture=True,
                          reservations=None, pool_sizes=None):
        """Persist the current pool draw on the active tournament."""
        tournament = self._client_current_tournament()
        if not structure:
            raise UserError('Generate pools before saving.')
        structure = [[int(tid) for tid in pool] for pool in structure]
        pool_names = list(pool_names or [])
        while len(pool_names) < len(structure):
            pool_names.append(self.new({})._pool_label(len(pool_names) + 1))
        pools, tournament_name = self._client_build_pools(structure, pool_names)
        if not pools:
            raise UserError('No valid teams found in this pool draw.')
        team_ids = [tid for pool in structure for tid in pool]
        payload = {
            'structure': structure,
            'pool_names': [
                (pool_names[i] if i < len(pool_names) else None) or self.new({})._pool_label(i + 1)
                for i in range(len(structure))
            ],
            'pool_count': len(structure),
            'team_ids': team_ids,
            'tournament_name': tournament_name,
            'reservations': self._normalize_reservations(
                reservations, team_ids, len(structure),
            ),
            'pool_sizes': self._normalize_pool_sizes(
                pool_sizes or [len(pool) for pool in structure],
                len(team_ids),
                len(structure),
            ),
        }
        vals = {
            'pool_draw_json': json.dumps(payload),
            'pool_draw_user_id': self.env.uid,
            'pool_draw_datetime': fields.Datetime.now(),
            'projector_board_mode': 'pools',
            'projector_board_reveal_until': False,
        }
        if clear_fixture:
            vals.update({
                'fixture_schedule_json': False,
                'fixture_schedule_snapshot': False,
                'fixture_schedule_user_id': False,
                'fixture_schedule_datetime': False,
            })
        tournament.write(vals)
        return {
            'ok': True,
            'message': 'Pool draw saved to %s' % (tournament.name or 'tournament'),
            'pools': pools,
            'structure': structure,
            'tournament_name': tournament_name,
        }

    @api.model
    def _strip_data_url(self, image_data):
        """Accept raw base64 or data:image/png;base64,... and return raw base64."""
        if not image_data:
            return False
        raw = image_data
        if isinstance(raw, bytes):
            raw = raw.decode('ascii', errors='ignore')
        raw = (raw or '').strip()
        if not raw:
            return False
        if ',' in raw and raw.lower().startswith('data:'):
            raw = raw.split(',', 1)[1]
        return raw or False

    @api.model
    def client_save_to_tournament(self, structure, pool_names=None, fixture_data=None,
                                  pool_image=None, fixture_image=None,
                                  fixture_type='pool_rr', outside_n=1,
                                  reservations=None, pool_sizes=None):
        """Save pool + fixture data and both snapshot images on the tournament."""
        tournament = self._client_current_tournament()
        if not structure:
            raise UserError('Generate pools before saving.')

        # Always save pools (JSON)
        pool_res = self.client_save_pools(
            structure, pool_names,
            clear_fixture=not (fixture_data and fixture_data.get('matches')),
            reservations=reservations,
            pool_sizes=pool_sizes,
        )

        vals = {}
        pool_b64 = self._strip_data_url(pool_image)
        if pool_b64:
            vals['pool_draw_snapshot'] = pool_b64
            vals['pool_draw_user_id'] = self.env.uid
            vals['pool_draw_datetime'] = fields.Datetime.now()

        fixture_res = False
        if fixture_data and fixture_data.get('matches'):
            fixture_res = self.client_save_fixture(
                structure, fixture_data, pool_names=pool_names,
                fixture_type=fixture_type, outside_n=outside_n,
            )
            fixture_b64 = self._strip_data_url(fixture_image)
            if fixture_b64:
                vals['fixture_schedule_snapshot'] = fixture_b64
                vals['fixture_schedule_user_id'] = self.env.uid
                vals['fixture_schedule_datetime'] = fields.Datetime.now()
        else:
            vals.update({
                'fixture_schedule_snapshot': False,
                'fixture_schedule_user_id': False,
                'fixture_schedule_datetime': False,
            })

        if vals:
            tournament.write(vals)

        parts = ['Pool draw']
        if fixture_res:
            parts.append('fixture')
        if pool_b64 or (fixture_res and self._strip_data_url(fixture_image)):
            parts.append('snapshot(s)')
        return {
            'ok': True,
            'message': 'Saved %s to %s' % (
                ' + '.join(parts), tournament.name or 'tournament'
            ),
            'pools': pool_res.get('pools'),
            'structure': pool_res.get('structure'),
            'tournament_name': pool_res.get('tournament_name'),
            'fixture': (fixture_res or {}).get('fixture') if fixture_res else False,
            'has_pool_snapshot': bool(pool_b64),
            'has_fixture_snapshot': bool(
                fixture_res and self._strip_data_url(fixture_image)
            ),
        }

    @api.model
    def client_save_fixture(self, structure, fixture_data, pool_names=None,
                            fixture_type='pool_rr', outside_n=1):
        """Persist the current fixture schedule on the active tournament."""
        tournament = self._client_current_tournament()
        if not structure:
            raise UserError('Generate pools before saving a fixture.')
        if not fixture_data or not fixture_data.get('matches'):
            raise UserError('Generate a fixture before saving.')

        # Keep pools in sync without wiping the fixture we are about to save
        self.client_save_pools(structure, pool_names, clear_fixture=False)
        matches = []
        for m in fixture_data.get('matches') or []:
            ta = m.get('team_a') or {}
            tb = m.get('team_b') or {}
            if not (
                (ta.get('id') or ta.get('placeholder') or ta.get('name'))
                and (tb.get('id') or tb.get('placeholder') or tb.get('name'))
            ):
                continue
            matches.append(self._serialize_fixture_match(m))
        if not matches:
            raise UserError('Fixture has no valid matches to save.')

        payload = {
            'tournament': fixture_data.get('tournament') or tournament.name or 'Fixture Schedule',
            'subtitle': fixture_data.get('subtitle') or '',
            'fixture_type': fixture_type or fixture_data.get('fixture_type') or 'pool_rr',
            'outside_n': int(outside_n or fixture_data.get('outside_n') or 1),
            'matches': matches,
        }
        raw_ns = fixture_data.get('outside_ns')
        if isinstance(raw_ns, (list, tuple)) and raw_ns:
            payload['outside_ns'] = self._coerce_match_counts(
                raw_ns, len(structure) or len(raw_ns)
            )
        if isinstance(fixture_data.get('schedule'), dict) and fixture_data.get('schedule'):
            payload['schedule'] = fixture_data.get('schedule')
        refreshed = self._client_refresh_fixture(payload)
        tournament.write({
            'fixture_schedule_json': json.dumps(payload),
            'fixture_schedule_user_id': self.env.uid,
            'fixture_schedule_datetime': fields.Datetime.now(),
            'projector_board_mode': 'fixtures',
            'projector_board_reveal_until': False,
        })
        return {
            'ok': True,
            'message': 'Fixture saved to %s' % (tournament.name or 'tournament'),
            'fixture': refreshed,
        }

    @api.model
    def client_generate_fixture(self, structure, pool_names=None,
                                fixture_type='pool_rr', outside_pool_count=1,
                                schedule=None):
        """Build fixture match list for the client DnD board.

        ``schedule`` is optional (start time, duration, knockout toggles). Older
        callers that omit it still get league-only fixtures with default timing.
        Existing tournament JSON is only replaced when the client saves/publishes.
        """
        if not structure:
            raise UserError('Generate pools first before creating a fixture.')

        counts = self._coerce_match_counts(outside_pool_count, len(structure))
        sched = schedule if isinstance(schedule, dict) else {}
        wiz_vals = {
            'team_ids': [(6, 0, [tid for pool in structure for tid in pool])],
            'selected_team_count': sum(len(p) for p in structure),
            'pool_count': len(structure),
            'pool_structure_json': json.dumps(structure),
            'fixture_type': fixture_type or 'pool_rr',
            'outside_pool_count': counts[0] if counts else 1,
            'match_start_time': sched.get('start_time') or '08:00',
            'match_duration_minutes': int(sched.get('duration_minutes') or 30),
            'match_gap_minutes': int(sched.get('gap_minutes') or 0),
            'knockout_break_minutes': int(sched.get('knockout_break_minutes') or 0),
            'matches_per_day': int(sched.get('matches_per_day') or 0),
            'enable_quarter_final': bool(sched.get('enable_quarter_final')),
            'enable_semi_final': bool(sched.get('enable_semi_final')),
            'enable_final': bool(sched.get('enable_final')),
            'qualifiers_per_pool': int(sched.get('qualifiers_per_pool') or 2),
            'pool_name_ids': [
                (0, 0, {
                    'pool_index': i,
                    'default_label': self.new({})._pool_label(i),
                    'custom_name': (
                        (pool_names[i - 1] if pool_names and i <= len(pool_names) else None)
                        or self.new({})._pool_label(i)
                    ),
                })
                for i in range(1, len(structure) + 1)
            ],
        }
        if sched.get('match_date'):
            wiz_vals['match_date'] = sched.get('match_date')
        wiz = self.create(wiz_vals)
        wiz = wiz.with_context(match_counts=counts)
        pools = wiz._load_pools()
        schedule_norm = wiz._normalize_schedule(sched)
        matches_data = wiz._build_fixture_payload(pools, schedule_norm)
        if not matches_data:
            raise UserError(
                'No matches could be generated. '
                'Check pool size vs. outside count, or choose a different fixture type.'
            )

        flat_teams = [t for pool in pools for t in pool]
        tournament = next(
            (t.tournament_id.name for t in flat_teams if t.tournament_id),
            'Fixture Schedule',
        )
        type_labels = {
            'pool_rr': 'Pool Round Robin (N = %s)' % wiz.outside_pool_count,
            'cross_pool_rr': 'Cross Pool Round Robin (N = %s)' % wiz.outside_pool_count,
            'custom_outside': 'Custom Cross Pool (N = %s)' % wiz.outside_pool_count,
        }
        subtitle = type_labels.get(wiz.fixture_type, '')
        if wiz.fixture_type == 'pool_rr' and len(set(counts)) > 1:
            labels = wiz._get_pool_labels()
            bits = [
                '%s N=%d' % (labels.get(i, wiz._pool_label(i)), counts[i - 1])
                for i in range(1, len(counts) + 1)
            ]
            subtitle = 'Pool Round Robin (%s)' % ', '.join(bits)
        ko_bits = []
        if schedule_norm['enable_quarter_final']:
            ko_bits.append('QF')
        if schedule_norm['enable_semi_final']:
            ko_bits.append('SF')
        if schedule_norm['enable_final']:
            ko_bits.append('Final')
        if ko_bits:
            subtitle = (subtitle + ' + ' if subtitle else '') + ' / '.join(ko_bits)

        result = {
            'tournament': tournament,
            'subtitle': subtitle,
            'fixture_type': wiz.fixture_type,
            'outside_n': wiz.outside_pool_count,
            'outside_ns': counts,
            'schedule': schedule_norm,
            'matches': matches_data,
        }
        # Live-publish to projector (5s reveal to match console)
        try:
            self._publish_fixture_live(
                structure, result,
                pool_names=pool_names,
                fixture_type=wiz.fixture_type,
                outside_n=wiz.outside_pool_count,
                reveal_seconds=5,
            )
            result['published'] = True
        except UserError:
            result['published'] = False
        return result
