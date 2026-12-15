# -*- coding: utf-8 -*-


def migrate(cr, version):
    from odoo import api, SUPERUSER_ID
    from odoo.addons.auction_champ_sports_edition.hooks import (
        _refresh_sports_web_icons,
    )

    env = api.Environment(cr, SUPERUSER_ID, {})
    _refresh_sports_web_icons(env)
