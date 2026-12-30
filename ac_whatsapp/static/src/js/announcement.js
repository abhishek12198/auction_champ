/** @odoo-module **/

import { registry } from "@web/core/registry";

registry.category("actions").add("ac_whatsapp.open_group_share", (env, action) => {
    const params = action.params || {};
    if (params.url) {
        window.open(params.url, "_blank", "noopener");
    }
    return params.next;
});
