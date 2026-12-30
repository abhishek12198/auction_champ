odoo.define('ac_whatsapp.announcement_settings', function (require) {
    "use strict";

    var TournamentSettingsUser = require('auction_module.TournamentSettingsUser');

    TournamentSettingsUser.include({
        _registerHtml: function (d) {
            var html = this._super(d);
            var marker = '<div class="tsu-actions">';
            var button = this._btn('Announcement', {
                action: 'action_ac_wa_open_announcement',
                icon: 'fa-bullhorn',
            });
            return html.replace(marker, marker + button);
        },
    });
});
