# -*- coding: utf-8 -*-
##############################################################################
#
#  AuctionChamp - Professional Sports Auction Management Platform
#
#  Copyright (c) 2026 AuctionChamp.
#  All Rights Reserved.
#
##############################################################################

import base64
import io
import re
import zipfile
from datetime import datetime

from odoo import api, fields, models, _
from odoo.exceptions import UserError


class AuctionRosterBulkDownloadWizardLine(models.TransientModel):
    _name = 'auction.roster.bulk.download.wizard.line'
    _description = 'Bulk Roster Download Line'
    _order = 'team_name, id'

    wizard_id = fields.Many2one(
        'auction.roster.bulk.download.wizard', required=True, ondelete='cascade',
    )
    auction_id = fields.Many2one(
        'auction.auction', string='Team Auction', required=True,
    )
    selected = fields.Boolean(string='Include', default=True)
    team_name = fields.Char(related='auction_id.team_id.name', string='Team', readonly=True)
    manager = fields.Char(related='auction_id.manager', string='Owner', readonly=True)
    tournament_id = fields.Many2one(
        related='auction_id.tournament_id', string='Tournament', readonly=True,
    )


class AuctionRosterBulkDownloadWizard(models.TransientModel):
    _name = 'auction.roster.bulk.download.wizard'
    _description = 'Bulk Download Roster / Template'

    line_ids = fields.One2many(
        'auction.roster.bulk.download.wizard.line', 'wizard_id', string='Teams',
    )
    include_roster = fields.Boolean(string='Squad Roster PDF', default=True)
    include_template = fields.Boolean(string='Squad Template PDF', default=True)
    team_count = fields.Integer(compute='_compute_counts')
    selected_count = fields.Integer(compute='_compute_counts')

    @api.depends('line_ids.selected')
    def _compute_counts(self):
        for wiz in self:
            lines = wiz.line_ids
            wiz.team_count = len(lines)
            wiz.selected_count = len(lines.filtered('selected'))

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        active_model = self.env.context.get('active_model')
        active_ids = self.env.context.get('active_ids') or []
        if active_model == 'auction.auction' and active_ids:
            auctions = self.env['auction.auction'].browse(active_ids).exists()
            res['line_ids'] = [
                (0, 0, {
                    'auction_id': auction.id,
                    'selected': True,
                })
                for auction in auctions.sorted(
                    lambda a: ((a.team_id.name or '').lower(), a.id)
                )
            ]
        return res

    def action_select_all(self):
        self.ensure_one()
        self.line_ids.write({'selected': True})
        return self._reopen()

    def action_select_none(self):
        self.ensure_one()
        self.line_ids.write({'selected': False})
        return self._reopen()

    def _reopen(self):
        return {
            'type': 'ir.actions.act_window',
            'name': _('Bulk Download Roster / Template'),
            'res_model': self._name,
            'res_id': self.id,
            'view_mode': 'form',
            'target': 'new',
        }

    def action_download(self):
        self.ensure_one()
        if not self.include_roster and not self.include_template:
            raise UserError(_('Select at least one document type: Roster or Template.'))

        selected = self.line_ids.filtered('selected')
        if not selected:
            raise UserError(_('Select at least one team to download.'))

        auctions = selected.mapped('auction_id').exists().sorted(
            lambda a: ((a.team_id.name or '').lower(), a.id)
        )
        if not auctions:
            raise UserError(_('No valid teams found for download.'))

        files = []
        used_names = set()
        if self.include_roster:
            files.extend(self._render_report_files(
                'auction_module.action_report_auction_players',
                auctions,
                'Squad_Roster',
                used_names,
            ))
        if self.include_template:
            files.extend(self._render_report_files(
                'auction_module.action_report_auction_template',
                auctions,
                'Squad_Template',
                used_names,
            ))
        if not files:
            raise UserError(_('Could not generate any PDF files.'))

        if len(files) == 1:
            filename, content = files[0]
            mimetype = 'application/pdf'
        else:
            filename, content = self._build_zip(files, auctions)
            mimetype = 'application/zip'

        attachment = self.env['ir.attachment'].create({
            'name': filename,
            'type': 'binary',
            'datas': base64.b64encode(content),
            'mimetype': mimetype,
            'res_model': 'auction.auction',
            'res_id': auctions[0].id,
        })
        return {
            'type': 'ir.actions.act_url',
            'url': '/web/content/%s?download=true' % attachment.id,
            'target': 'self',
        }

    def _render_report_files(self, report_xmlid, auctions, suffix, used_names):
        report = self.env.ref(report_xmlid)
        out = []
        for auction in auctions:
            try:
                pdf_content, _mime = report._render_qweb_pdf(auction.ids)
            except Exception as exc:
                raise UserError(_(
                    'Could not generate %s for team "%s": %s'
                ) % (suffix.replace('_', ' '), auction.team_id.name or auction.id, exc)) from exc
            if not pdf_content:
                continue
            name = self._safe_pdf_name(auction, suffix, used_names)
            out.append((name, pdf_content))
        return out

    def _safe_pdf_name(self, auction, suffix, used_names):
        team_name = (auction.team_id.name if auction.team_id else 'Team') or 'Team'
        safe = re.sub(r'[^\w\-]+', '_', team_name).strip('_') or 'Team'
        base = '%s_%s.pdf' % (safe, suffix)
        if base not in used_names:
            used_names.add(base)
            return base
        idx = 2
        while True:
            candidate = '%s_%s_%d.pdf' % (safe, suffix, idx)
            if candidate not in used_names:
                used_names.add(candidate)
                return candidate
            idx += 1

    def _build_zip(self, files, auctions):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as zf:
            for name, content in files:
                zf.writestr(name, content)

        tournaments = auctions.mapped('tournament_id')
        if len(tournaments) == 1 and tournaments:
            label = tournaments.name or 'Auction'
        else:
            label = 'Auction_Teams'
        safe = re.sub(r'[^\w\-]+', '_', label).strip('_') or 'Auction'
        kinds = []
        if self.include_roster:
            kinds.append('Rosters')
        if self.include_template:
            kinds.append('Templates')
        zip_name = '%s_%s_%s.zip' % (
            safe,
            '_'.join(kinds) or 'PDFs',
            datetime.now().strftime('%Y%m%d_%H%M%S'),
        )
        return zip_name, buf.getvalue()
