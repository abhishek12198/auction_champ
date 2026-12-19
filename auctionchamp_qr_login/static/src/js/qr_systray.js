/** @odoo-module **/

import { registry } from "@web/core/registry";

const { Component } = owl;

/**
 * Mobile shortcut: open the QR scanner without going through Preferences.
 * Sequence 52 sits just left of the tournament switcher (sequence 51)
 * because the navbar reverses systray order.
 */
class QrScanSystrayItem extends Component {}

QrScanSystrayItem.template = "auctionchamp_qr_login.QrScanSystrayItem";

registry.category("systray").add(
    "auctionchamp_qr_login.scan",
    { Component: QrScanSystrayItem },
    { sequence: 52 }
);
