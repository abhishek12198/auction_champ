odoo.define('auction_module.player_delete_confirm', function (require) {
    'use strict';

    var BasicController = require('web.BasicController');
    var ListController = require('web.ListController');
    var core = require('web.core');
    var _t = core._t;

    var PLAYER_MODEL = 'auction.team.player';

    function resIdsFromLocal(controller, localIds) {
        if (!localIds || !localIds.length || !controller.model) {
            return [];
        }
        if (controller.model.localIdsToResIds) {
            return (controller.model.localIdsToResIds(localIds) || []).filter(Boolean);
        }
        return [];
    }

    function openPlayerDeleteWizard(controller, resIds) {
        resIds = (resIds || []).filter(Boolean);
        if (!resIds.length) {
            return Promise.resolve();
        }
        var isForm = controller.viewType === 'form';
        var formResId = isForm ? resIds[0] : false;
        return controller.do_action({
            type: 'ir.actions.act_window',
            name: resIds.length > 1 ? _t('Delete Players') : _t('Delete Player'),
            res_model: 'auction.team.player.delete.wizard',
            views: [[false, 'form']],
            view_mode: 'form',
            target: 'new',
            context: {
                active_model: PLAYER_MODEL,
                active_ids: resIds,
                active_id: resIds[0],
            },
        }, {
            on_close: function () {
                if (isForm && formResId) {
                    return controller._rpc({
                        model: PLAYER_MODEL,
                        method: 'search_count',
                        args: [[['id', '=', formResId]]],
                    }).then(function (count) {
                        if (!count) {
                            controller.trigger_up('history_back');
                            return;
                        }
                        return controller.reload();
                    });
                }
                return controller.reload();
            },
        });
    }

    BasicController.include({
        /**
         * Replace the standard delete confirm with a wizard that includes the
         * auto-open registration checkbox.
         */
        _deleteRecords: function (ids) {
            if (this.modelName === PLAYER_MODEL) {
                return openPlayerDeleteWizard(this, resIdsFromLocal(this, ids));
            }
            return this._super.apply(this, arguments);
        },
    });

    ListController.include({
        _deleteRecordsInCurrentDomain: async function () {
            if (this.modelName !== PLAYER_MODEL) {
                return this._super.apply(this, arguments);
            }
            var resIds = await this.getSelectedIdsWithDomain();
            return openPlayerDeleteWizard(this, resIds);
        },
    });
});
