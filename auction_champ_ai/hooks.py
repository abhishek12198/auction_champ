# -*- coding: utf-8 -*-
"""Module install/upgrade hooks for AuctionChamp AI."""

_LEGACY_LIVE_FACT_XMLIDS = (
    'auction_champ_ai.public_live_board_facts',
    'auction_champ_ai.access_auction_ai_live_fact_admin',
    'auction_champ_ai.access_auction_ai_live_fact_system',
)


def post_init_hook(cr, registry):
    """Drop leftover Interesting Facts records when they still exist.

    XML ``<delete>`` fails hard when the xmlid was never installed on a
    database. Resolve with raise_if_not_found=False instead.
    """
    from odoo import SUPERUSER_ID, api

    env = api.Environment(cr, SUPERUSER_ID, {})
    for xmlid in _LEGACY_LIVE_FACT_XMLIDS:
        record = env.ref(xmlid, raise_if_not_found=False)
        if record:
            record.unlink()
