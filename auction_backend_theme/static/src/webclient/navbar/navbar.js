/** @odoo-module **/

import { patch } from "@web/core/utils/patch";
import { session } from "@web/session";

import { NavBar } from "@web/webclient/navbar/navbar";
import { AppsMenu } from "@auction_backend_theme/webclient/appsmenu/appsmenu";
import { AppsBar } from "@auction_backend_theme/webclient/appsbar/appsbar";

// Inject our custom component classes so the navbar template can resolve them
patch(NavBar, "auction_backend_theme.NavBar", {
    components: {
        ...NavBar.components,
        AppsMenu,
        AppsBar,
    },
});

// Expose SaaS account expiry warning (set by ac_saas_manager session_info)
// + force full navigation to marketing website from the logo
patch(NavBar.prototype, "auction_backend_theme.NavBar.saasExpiry", {
    setup() {
        this._super(...arguments);
        this.saasExpiryWarning = session.saas_expiry_warning || false;
        this.saasAccountFrozen = Boolean(session.saas_account_frozen);
        if (this.saasAccountFrozen) {
            document.body.classList.add("o_saas_account_frozen");
        }
        // First mobile paint should already include the menus icon, not a row of
        // overflowing section labels.
        this._acSyncMobileSections();
    },
    /**
     * Leave the backend SPA and open the public website root.
     * Plain href="/" is often intercepted by the webclient router on mobile.
     */
    onWebsiteHomeClick() {
        window.location.assign("/");
    },
    _acSameSections(left, right) {
        return left.length === right.length &&
            left.every((section, index) => right[index] && right[index].id === section.id);
    },
    _acSyncMobileSections() {
        if (this.env.isSmall && this.currentAppSections.length) {
            this.currentAppSectionsExtra = this.currentAppSections.slice();
        }
    },
    /**
     * On mobile, every app section lives in the menus dropdown beside the logo.
     * Desktop keeps Odoo's width-based overflow behaviour.
     */
    async adapt() {
        if (!this.env.isSmall) {
            return this._super(...arguments);
        }
        if (!this.el) {
            return;
        }
        const extras = this.currentAppSections.slice();
        const sectionsMenu = this.appSubMenus.el;
        if (sectionsMenu) {
            for (const section of sectionsMenu.querySelectorAll(":scope > *:not(.o_menu_sections_more)")) {
                section.classList.add("d-none");
            }
        }
        if (this._acSameSections(this.currentAppSectionsExtra, extras)) {
            return;
        }
        this.currentAppSectionsExtra = extras;
        return this.render();
    },
});
