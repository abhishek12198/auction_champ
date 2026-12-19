/** @odoo-module **/

import { patch } from "@web/core/utils/patch";
import { WebClient } from "@web/webclient/webclient";

/**
 * After login Odoo opens the first root menu action. Land on the Apps home
 * screen instead; deep links with menu_id / action still open as usual.
 */
patch(WebClient.prototype, "auction_backend_theme.WebClientAppsHome", {
    _loadDefaultApp() {
        this.env.bus.trigger("AC_SHOW_APPS_HOME");
        return Promise.resolve();
    },
});
