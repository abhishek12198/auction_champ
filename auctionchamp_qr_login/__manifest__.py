# -*- coding: utf-8 -*-
##############################################################################
#
#  AuctionChamp - Professional Sports Auction Management Platform
#  Copyright (c) 2026 AuctionChamp. All Rights Reserved.
#
##############################################################################
{
    'name': 'AuctionChamp QR Login',
    'version': '1.0.1',
    'summary': 'QR code login and multi-device session management',
    'description': """
AuctionChamp QR Code Login & Multi-Device Authentication
========================================================
Allows an authenticated mobile user to approve login on another device
by scanning a short-lived QR code. Extends the existing login page
without replacing password authentication.

Uses Odoo 15 session.authenticate for the final handoff (same pattern
as auth_oauth). Reuses auction_module Redis with PostgreSQL fallback.
    """,
    'category': 'Auction/Security',
    'author': 'AuctionChamp',
    'website': 'https://www.auctionchamp.live',
    'depends': [
        'auction_module',
        'auction_champ_website',
        'web',
        'website',
        'bus',
    ],
    'data': [
        'security/security.xml',
        'security/ir.model.access.csv',
        'data/ir_cron.xml',
        'data/ir_config_parameter.xml',
        'views/qr_login_templates.xml',
        'views/qr_device_templates.xml',
        'views/res_users_views.xml',
    ],
    # Login / security pages load CSS/JS via template <link>/<script> tags
    # (login does not reliably include web.assets_frontend).
    'installable': True,
    'application': False,
    'license': 'LGPL-3',
}
