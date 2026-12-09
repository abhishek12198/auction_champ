# -*- coding: utf-8 -*-
from odoo import http
from odoo.http import content_disposition, request


class AiSquadPoster(http.Controller):

    @http.route('/auction/ai-squad-poster', type='http', auth='user', website=False)
    def ai_squad_poster(self, ids='', **kw):
        wanted = []
        for part in (ids or '').split(','):
            part = part.strip()
            if part.isdigit():
                wanted.append(int(part))
        auctions = request.env['auction.auction'].search([('id', 'in', wanted)])
        if not auctions:
            return request.not_found()
        order = {auction_id: index for index, auction_id in enumerate(wanted)}
        auctions = auctions.sorted(key=lambda auction: order.get(auction.id, 0))
        filename, payload = auctions._ai_squad_poster_zip()
        return request.make_response(payload, [
            ('Content-Type', 'application/zip'),
            ('Content-Disposition', content_disposition(filename)),
        ])
