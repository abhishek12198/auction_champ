# -*- coding: utf-8 -*-
##############################################################################
#
#  AuctionChamp - Professional Sports Auction Management Platform
#  Copyright (c) 2026 AuctionChamp. All Rights Reserved.
#
##############################################################################
import logging

from odoo import models
from odoo.http import request

_logger = logging.getLogger(__name__)


class IrHttp(models.AbstractModel):
    _inherit = 'ir.http'

    def session_info(self):
        result = super().session_info()
        try:
            if (
                request
                and request.session.uid
                and not request.session.get('ac_device_tracked')
            ):
                user = request.env.user
                if user and not user._is_public():
                    ua = request.httprequest.environ.get('HTTP_USER_AGENT', '')
                    forwarded = request.httprequest.environ.get('HTTP_X_FORWARDED_FOR')
                    ip = (
                        forwarded.split(',')[0].strip()
                        if forwarded
                        else request.httprequest.environ.get('REMOTE_ADDR') or ''
                    )
                    request.env['auctionchamp.user.device'].sudo().register_or_touch(
                        user,
                        request.session.sid,
                        user_agent=ua,
                        ip_address=ip,
                    )
                    request.session['ac_device_tracked'] = True
        except Exception:
            _logger.debug('QR device track on session_info failed', exc_info=True)
        return result
