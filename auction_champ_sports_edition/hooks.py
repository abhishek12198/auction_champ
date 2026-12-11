# -*- coding: utf-8 -*-

# Original web_icon paths from auction_module/views/menu.xml
_ORIGINAL_WEB_ICONS = {
    'auction_module.menu_action_auction_tournament':
        'auction_module,static/img/tournament_root.png',
    'auction_module.menu_action_player_dashboard':
        'auction_module,static/src/description/player_dashboard.png',
    'auction_module.menu_action_launch_auction_root':
        'auction_module,static/src/description/auction.png',
    'auction_module.menu_action_team_pool_wizard':
        'auction_module,static/description/pool.png',
    'auction_module.menu_action_auction_root':
        'auction_module,static/src/description/auctions_settings.png',
    'auction_module.menu_action_payment_marker':
        'auction_module,static/src/description/auctions_settings.png',
    # Optional SaaS root (only present when ac_saas_manager is installed)
    'ac_saas_manager.menu_ac_saas_root':
        'ac_saas_manager,static/src/img/icon.png',
}

# Sports-edition icons for modules that may not always be installed
_OPTIONAL_SPORTS_WEB_ICONS = {
    'ac_saas_manager.menu_ac_saas_root':
        'auction_champ_sports_edition,static/src/icons/saas_manager.png',
}

_SPORT_MENU_XMLIDS = (
    'auction_champ_sports_edition.menu_sport_cricket',
    'auction_champ_sports_edition.menu_sport_football',
    'auction_champ_sports_edition.menu_sport_kabaddi',
    'auction_champ_sports_edition.menu_sport_badminton',
)
_SPORT_ACTION_XMLIDS = (
    'auction_champ_sports_edition.action_tournaments_cricket',
    'auction_champ_sports_edition.action_tournaments_football',
    'auction_champ_sports_edition.action_tournaments_kabaddi',
    'auction_champ_sports_edition.action_tournaments_badminton',
)


def _remove_sport_root_menus(env):
    """Remove sport-type root menus/actions from earlier Sports Edition builds."""
    for xmlid in _SPORT_MENU_XMLIDS + _SPORT_ACTION_XMLIDS:
        rec = env.ref(xmlid, raise_if_not_found=False)
        if rec and rec.exists():
            rec.unlink()


def _apply_optional_sports_web_icons(env):
    """Remap optional root menus (e.g. SaaS Manager) when those modules exist."""
    for xmlid, web_icon in _OPTIONAL_SPORTS_WEB_ICONS.items():
        menu = env.ref(xmlid, raise_if_not_found=False)
        if menu and menu.exists() and menu.web_icon != web_icon:
            menu.write({'web_icon': web_icon})


def post_init_hook(cr, registry):
    """Cleanup legacy sport roots and pin Command Center order after install."""
    from odoo import api, SUPERUSER_ID
    env = api.Environment(cr, SUPERUSER_ID, {})
    _remove_sport_root_menus(env)
    _apply_optional_sports_web_icons(env)
    env['res.users']._auction_reorder_root_menus()


def uninstall_hook(cr, registry):
    """Restore original root menu icons when Sports Edition is removed."""
    from odoo import api, SUPERUSER_ID
    env = api.Environment(cr, SUPERUSER_ID, {})
    for xmlid, web_icon in _ORIGINAL_WEB_ICONS.items():
        menu = env.ref(xmlid, raise_if_not_found=False)
        if menu and menu.exists():
            menu.write({
                'web_icon': web_icon,
                'web_icon_data': False,
            })
