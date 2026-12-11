# -*- coding: utf-8 -*-
from odoo import api, models

from odoo.addons.auction_champ_sports_edition.hooks import (
    _apply_optional_sports_web_icons,
)


class ResUsers(models.Model):
    _inherit = 'res.users'

    def _auction_reorder_root_menus(self):
        """Keep original auction_module root order; pin Command Center before them."""
        res = super()._auction_reorder_root_menus()
        menu = self.env.ref(
            'auction_champ_sports_edition.menu_command_center',
            raise_if_not_found=False,
        )
        if menu and menu.exists() and (menu.sequence != 5 or menu.parent_id):
            menu.write({
                'sequence': 5,
                'parent_id': False,
            })
        return res

    @api.model
    def _auction_sports_apply_optional_icons(self):
        """Apply sports icons to optional roots (SaaS Manager) on install/upgrade."""
        _apply_optional_sports_web_icons(self.env)
        return True
