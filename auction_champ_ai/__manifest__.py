# -*- coding: utf-8 -*-
{
    'name': 'AuctionChamp AI',
    'version': '1.7.32',
    'post_init_hook': 'post_init_hook',
    'summary': 'AuctionChamp AI on the Gemini free tier. No paid credits.',
    'sequence': 18,
    'description': """
AuctionChamp AI
===============
Holds the provider connection, the request log, and the registry that each
AI use case plugs into.

A reply is advice for one tournament. Selling a player, placing a bid, and
editing a purse stay on the existing auction buttons.
    """,
    'category': 'Auction/Auction',
    'depends': ['auction_module', 'ac_saas_manager'],
    'data': [
        'security/security.xml',
        'security/ir.model.access.csv',
        'views/ai_config_views.xml',
        'views/ai_request_views.xml',
        'views/poster_wizard_views.xml',
        'views/tournament_gaps_views.xml',
        'views/tournament_list_views.xml',
        'views/tournament_setup_views.xml',
        'views/team_logo_wizard_views.xml',
        'views/ai_squad_poster_action.xml',
        'views/ai_squad_poster_template.xml',
        'views/payment_proof_registration.xml',
        'views/payment_marker_ai.xml',
        'views/menu.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'auction_champ_ai/static/src/js/tournament_list.js',
            'auction_champ_ai/static/src/js/tournament_setup_form.js',
            'auction_champ_ai/static/src/css/tournament_setup.css',
        ],
    },
    'installable': True,
    'application': False,
    'license': 'LGPL-3',
}
