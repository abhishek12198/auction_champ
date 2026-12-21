# -*- coding: utf-8 -*-
from odoo import models


class AuctionTournament(models.Model):
    _inherit = 'auction.tournament'

    def write(self, vals):
        res = super().write(vals)
        if vals.get('auction_declared_complete'):
            sessions = self.env['ac.connect.session'].sudo().search([
                ('tournament_id', 'in', self.ids),
                ('state', '=', 'open'),
            ])
            if sessions:
                sessions.action_close()
            meetings = self.env['ac.meeting.room'].sudo().search([
                ('tournament_id', 'in', self.ids),
                ('state', '=', 'live'),
            ])
            if meetings:
                meetings.action_end()
        return res
