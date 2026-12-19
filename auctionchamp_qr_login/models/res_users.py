# -*- coding: utf-8 -*-
##############################################################################
#
#  AuctionChamp - Professional Sports Auction Management Platform
#  Copyright (c) 2026 AuctionChamp. All Rights Reserved.
#
##############################################################################
import logging

from odoo import fields, models
from odoo.exceptions import AccessDenied

_logger = logging.getLogger(__name__)


class ResUsers(models.Model):
    _inherit = 'res.users'

    qr_session_nonce = fields.Integer(
        default=0, copy=False,
        help='Bumped to invalidate all Odoo sessions for this user.')

    def _get_session_token_fields(self):
        return super()._get_session_token_fields() | {'qr_session_nonce'}

    def _check_credentials(self, password, env):
        """Accept a single-use QR handoff secret (interactive auth only).

        Device registration happens in the complete controller after the
        session sid rotates — not here.
        """
        try:
            return super()._check_credentials(password, env)
        except AccessDenied:
            passwd_allowed = env.get('interactive') if isinstance(env, dict) else False
            if not passwd_allowed:
                raise
            if not self.env.user.active:
                raise
            QrLogin = self.env['auctionchamp.qr.login'].sudo()
            record = QrLogin.consume_handoff(self.env.uid, password)
            if record:
                _logger.info(
                    'QR handoff consumed for user_id=%s public_id=%s',
                    self.env.uid, record.public_id,
                )
                return
            raise
