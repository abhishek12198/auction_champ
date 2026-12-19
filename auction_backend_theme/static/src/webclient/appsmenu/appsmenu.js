/** @odoo-module **/

import { Dropdown } from "@web/core/dropdown/dropdown";

const { onMounted } = owl.hooks;

/**
 * True when the backend URL is a bare /web landing (login, logo, refresh)
 * rather than a deep link into a specific app/action.
 */
export function isAppsHomeLanding(router) {
    const hash = (router && router.current && router.current.hash) || {};
    return !(
        hash.action ||
        hash.action_id ||
        hash.menu_id ||
        hash.model ||
        hash.id
    );
}

export class AppsMenu extends Dropdown {
    setup() {
        super.setup();
        this.env.bus.on("ACTION_MANAGER:UI-UPDATED", this, () => this.close());
        this.env.bus.on("AC_SHOW_APPS_HOME", this, () => this.showAppsHome());

        // Open immediately on a login /web landing so the first paint is the
        // stadium Apps screen, not an empty action manager.
        if (isAppsHomeLanding(this.env.services.router)) {
            this.state.open = true;
            this.state.groupIsOpen = true;
        }

        onMounted(() => {
            if (isAppsHomeLanding(this.env.services.router)) {
                this.showAppsHome();
            }
        });
    }

    showAppsHome() {
        if (!this.state.open) {
            return this.open();
        }
        return Promise.resolve();
    }
}

Object.assign(AppsMenu, {
    template: "auction_backend_theme.AppsMenu",
});
