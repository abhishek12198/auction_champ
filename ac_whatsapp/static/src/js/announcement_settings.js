odoo.define('ac_whatsapp.announcement_settings', function (require) {
    "use strict";

    var TournamentSettingsUser = require('auction_module.TournamentSettingsUser');

    TournamentSettingsUser.include({
        _extrasHtml: function (d) {
            var html = this._super(d);
            var marker = '<div class="tsu-actions">';
            var buttons = this._btn('Share on WhatsApp', {
                action: 'action_ac_wa_share_invitation',
                icon: 'fa-whatsapp',
                cls: 'tsu-btn-green',
            }) + this._btn('Announcements', {
                action: 'action_ac_wa_open_announcement',
                icon: 'fa-bullhorn',
            });
            return html.replace(marker, marker + buttons);
        },
    });
});
