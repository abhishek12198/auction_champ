# -*- coding: utf-8 -*-
##############################################################################
#
#  AuctionChamp WhatsApp — public announcement page and logo
#
##############################################################################
from odoo import http
from odoo.http import request

from odoo.addons.auction_module.controllers.main import Auction as AuctionController

from ..models.announcement import LINK_RE


class AcWhatsappAnnouncementController(http.Controller):

    @http.route(
        '/r/logo/<string:db_name>/<int:tournament_id>/<string:version>.jpg',
        type='http', auth='none', website=False, csrf=False, sitemap=False,
    )
    def announcement_logo(self, db_name, tournament_id, version, **kw):
        """Tournament logo as JPEG for the WhatsApp image header."""
        auction = AuctionController()
        with auction._with_db(db_name) as ok:
            if not ok:
                return request.not_found()
            tournament = request.env['auction.tournament'].sudo().with_context(
                active_test=False,
            ).browse(tournament_id).exists()
            if not tournament or not hasattr(tournament, '_ac_wa_logo_jpeg'):
                return request.not_found()
            content = tournament._ac_wa_logo_jpeg()
        return request.make_response(content, [
            ('Content-Type', 'image/jpeg'),
            ('Cache-Control', 'public, max-age=86400'),
        ])

    @http.route(
        '/r/poster/<string:db_name>/<int:tournament_id>/<string:version>.jpg',
        type='http', auth='none', website=False, csrf=False, sitemap=False,
    )
    def tournament_poster(self, db_name, tournament_id, version, **kw):
        """Tournament poster as JPEG for the WhatsApp invitation image header."""
        auction = AuctionController()
        with auction._with_db(db_name) as ok:
            if not ok:
                return request.not_found()
            tournament = request.env['auction.tournament'].sudo().with_context(
                active_test=False,
            ).browse(tournament_id).exists()
            if not tournament or not hasattr(tournament, '_ac_wa_poster_jpeg'):
                return request.not_found()
            content = tournament._ac_wa_poster_jpeg()
            if not content:
                return request.not_found()
        return request.make_response(content, [
            ('Content-Type', 'image/jpeg'),
            ('Cache-Control', 'public, max-age=86400'),
        ])

    # Lives under /calendar/squad/ because the approved template fixes that prefix.
    @http.route(
        '/calendar/squad/<string:link_key>',
        type='http', auth='public', website=False, sitemap=False,
    )
    def announcement_page(self, link_key, **kw):
        """Announcement-only page for tournaments without a public profile."""
        match = LINK_RE.match(link_key or '')
        if not match:
            return request.not_found()
        announcement = request.env['ac.whatsapp.announcement'].sudo().search([
            ('access_token', '=', match.group(1)), ('published', '=', True),
        ], limit=1)
        if not announcement:
            return request.not_found()
        tournament = announcement.tournament_id
        history = [ann._public_values() for ann in tournament._ac_wa_published_announcements()
                   if ann != announcement]
        html = request.render('ac_whatsapp.announcement_page', {
            'announcement': announcement._public_values(),
            'history': history,
            'tournament_name': tournament.name or '',
            'description': tournament.description or '',
            'dates': tournament._ac_wa_announcement_dates(),
            'venue': tournament.get_venue_label(),
            'logo_url': '/r/logo/%s/%s/0.jpg' % (request.env.cr.dbname, tournament.id),
        }, lazy=False)
        return request.make_response(html, [
            ('Content-Type', 'text/html; charset=utf-8'),
            ('Cache-Control', 'no-store'),
            ('X-Robots-Tag', 'noindex, nofollow'),
        ])
