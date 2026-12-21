# -*- coding: utf-8 -*-
{
    'name': 'Auction Owner Connect',
    'version': '1.1.3',
    'summary': 'Auction meeting rooms: Discuss chat plus LiveKit audio for owners and the organizer',
    'description': """
        Private audio meeting rooms for a live auction. The organizer creates
        and controls rooms from Player Showcase (display auction). Team owners
        join from the owner console. Chat stays on a private Discuss channel.
        Audio travels through LiveKit, not Odoo.
    """,
    'category': 'Auction/Auction',
    'depends': ['auction_module', 'auction_auctioneer', 'auction_owner', 'mail'],
    'data': [
        'security/security.xml',
        'security/ir.model.access.csv',
        'views/settings.xml',
        'views/console_floor.xml',
    ],
    'installable': True,
    'application': False,
    'license': 'LGPL-3',
}
