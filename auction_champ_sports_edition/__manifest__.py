# -*- coding: utf-8 -*-
##############################################################################
#
#  AuctionChamp - Professional Sports Auction Management Platform
#
#  Copyright (c) 2026 AuctionChamp.
#  All Rights Reserved.
#
##############################################################################

{
    'name': 'AuctionChamp Sports Edition',
    'version': '15.0.1.0.19',
    'summary': 'Premium sports-themed backend chrome and Tournament Command Center',
    'icon': '/auction_champ_sports_edition/static/description/icon.png',
    'description': """
AuctionChamp Sports Edition
===========================
Layers a royal-blue sports administration theme on top of auction_backend_theme:

* Royal-blue sidebar / navbar with gold CTAs only
* Glossy sports icon family for existing root apps
* Tournament Command Center client action
* Keeps the original AuctionChamp menu structure

Does not modify live auction, Redis polling, projector, or existing menu XML IDs.
Uninstall to roll back to auction_backend_theme visuals and original root menus.
    """,
    'author': 'AuctionChamp',
    'website': 'https://www.auctionchamp.live',
    'category': 'Theme/Backend',
    'depends': [
        'auction_backend_theme',
        'auction_module',
    ],
    'data': [
        'views/actions.xml',
        'views/menus.xml',
        'views/assets.xml',
        'views/webclient_templates.xml',
    ],
    'assets': {
        'web._assets_primary_variables': [
            'auction_champ_sports_edition/static/src/scss/colors.scss',
        ],
        'web._assets_backend_helpers': [
            'auction_champ_sports_edition/static/src/scss/variables.scss',
        ],
        # Also declared in views/assets.xml (ir.asset) for reliable bundle inclusion
        'web.assets_backend': [
            'auction_champ_sports_edition/static/src/scss/chrome.scss',
            'auction_champ_sports_edition/static/src/scss/surfaces.scss',
            'auction_champ_sports_edition/static/src/scss/views.scss',
            'auction_champ_sports_edition/static/src/scss/player_dashboard.scss',
            'auction_champ_sports_edition/static/src/scss/tournament_settings.scss',
            'auction_champ_sports_edition/static/src/css/command_center.css',
            'auction_champ_sports_edition/static/src/js/command_center.js',
        ],
    },
    'post_init_hook': 'post_init_hook',
    'uninstall_hook': 'uninstall_hook',
    'installable': True,
    'application': False,
    'auto_install': False,
    'license': 'Other proprietary',
}
