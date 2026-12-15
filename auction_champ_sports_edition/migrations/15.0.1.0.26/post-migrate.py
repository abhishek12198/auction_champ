# -*- coding: utf-8 -*-


def migrate(cr, version):
    from odoo import api, SUPERUSER_ID
    from odoo.addons.auction_champ_sports_edition.hooks import (
        _hide_command_center_menu,
    )

    env = api.Environment(cr, SUPERUSER_ID, {})
    _hide_command_center_menu(env)
