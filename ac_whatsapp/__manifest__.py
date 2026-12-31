# -*- coding: utf-8 -*-
##############################################################################
#
#  AuctionChamp WhatsApp Integration
#
##############################################################################
{
    'name': 'AuctionChamp WhatsApp',
    'version': '1.7.1',
    'summary': 'AiSensy / Twilio / Meta WhatsApp for invites and registration confirmation',
    'sequence': 17,
    'description': """
AuctionChamp WhatsApp
=====================
* AiSensy API campaigns for player registration confirmation and invites
* Twilio WhatsApp for player registration confirmation
* Optional Meta Cloud API provider
* Tournament Share on WhatsApp wizard
* Inbound Twilio webhook: /ac_whatsapp/twilio/reply
* Optional email with player-card PDF
* Registration Received message with a Cancel Registration link at /r/cancel/<key>;
  cancel requires a 4-digit WhatsApp code, then moves the player to Deleted
* Block Player Cancellation toggle on the tournament stops that cancellation
* Tournament announcements broadcast on WhatsApp and shown on the public profile
    """,
    'category': 'Auction/WhatsApp',
    'depends': ['auction_module', 'mail'],
    'external_dependencies': {
        'python': ['requests'],
    },
    'data': [
        'security/ir.model.access.csv',
        'data/ir_cron.xml',
        'views/res_config_settings_view.xml',
        'views/tournament_invite_wizard_views.xml',
        'views/announcement_wizard_views.xml',
        'views/announcement_templates.xml',
        'views/player_registration_inherit.xml',
        'views/player_cancel_templates.xml',
        'views/auction_team_player_views.xml',
        'views/auction_tournament_views.xml',
    ],
    'assets': {
        'web.assets_backend': [
            '/ac_whatsapp/static/src/js/tournament_share.js',
            '/ac_whatsapp/static/src/css/announcement.css',
            '/ac_whatsapp/static/src/js/announcement.js',
            '/ac_whatsapp/static/src/js/announcement_settings.js',
        ],
    },
    'installable': True,
    'application': False,
    'license': 'LGPL-3',
}
