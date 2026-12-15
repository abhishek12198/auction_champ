/** @odoo-module **/

const { Component, hooks } = owl;
const { useState, onMounted, onWillUnmount } = hooks;

const STORAGE_KEY = "ac_sidebar_folded";
const BODY_CLASS = "ac-sidebar-folded";

function readFolded() {
    try {
        return window.localStorage.getItem(STORAGE_KEY) === "1";
    } catch (_err) {
        return false;
    }
}

function writeFolded(folded) {
    try {
        window.localStorage.setItem(STORAGE_KEY, folded ? "1" : "0");
    } catch (_err) {
        // ignore quota / private-mode failures
    }
}

export class AppsBar extends Component {
    setup() {
        this.state = useState({ folded: readFolded() });
        this._applyBodyClass(this.state.folded);

        onMounted(() => {
            // Re-sync in case another tab / early paint changed storage.
            const folded = readFolded();
            this.state.folded = folded;
            this._applyBodyClass(folded);
        });
        onWillUnmount(() => {
            // Keep body class — other UI (padding) may still depend on it
            // until a full page reload; storage remains the source of truth.
        });
    }

    getAppHref(app) {
        // Never emit action_id=false/undefined — with a Home Action set, Odoo
        // treats incomplete hashes like /web and re-opens the landing page.
        let href = `#menu_id=${app.id}`;
        if (app.actionID) {
            href += `&action_id=${app.actionID}`;
        }
        return href;
    }

    onWebsiteHomeClick() {
        window.location.assign("/");
    }

    toggleFold(ev) {
        if (ev) {
            ev.preventDefault();
            ev.stopPropagation();
        }
        const folded = !this.state.folded;
        this.state.folded = folded;
        writeFolded(folded);
        this._applyBodyClass(folded);
    }

    _applyBodyClass(folded) {
        document.body.classList.toggle(BODY_CLASS, Boolean(folded));
    }
}

Object.assign(AppsBar, {
    template: "auction_backend_theme.AppsBar",
    props: {
        apps: Array,
        currentApp: { type: Object, optional: true },
        saasAccountFrozen: { type: Boolean, optional: true },
    },
});
