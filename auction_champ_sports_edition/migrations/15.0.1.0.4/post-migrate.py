# -*- coding: utf-8 -*-


def migrate(cr, version):
    from odoo import api, SUPERUSER_ID
    from odoo.addons.auction_champ_sports_edition.hooks import _remove_sport_root_menus

    env = api.Environment(cr, SUPERUSER_ID, {})
    _remove_sport_root_menus(env)
