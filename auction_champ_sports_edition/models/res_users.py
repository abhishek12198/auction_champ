# -*- coding: utf-8 -*-
from odoo import api, models

from odoo.addons.auction_champ_sports_edition.hooks import (
    _refresh_sports_web_icons,
)


class ResUsers(models.Model):
    _inherit = 'res.users'

    def _auction_reorder_root_menus(self):
        """Keep original auction_module root order. Command Center stays hidden."""
        from odoo.addons.auction_champ_sports_edition.hooks import (
            _hide_command_center_menu,
        )
        res = super()._auction_reorder_root_menus()
        _hide_command_center_menu(self.env)
        return res

    @api.model
    def _auction_sports_apply_optional_icons(self):
        """Apply / refresh sports icons on install and upgrade."""
        from odoo.addons.auction_champ_sports_edition.hooks import (
            _hide_command_center_menu,
        )
        _refresh_sports_web_icons(self.env)
        _hide_command_center_menu(self.env)
        return True
