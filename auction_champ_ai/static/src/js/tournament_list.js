odoo.define('auction_champ_ai.tournament_list', function (require) {
    'use strict';

    var ListController = require('web.ListController');
    var ListView = require('web.ListView');
    var KanbanController = require('web.KanbanController');
    var KanbanView = require('web.KanbanView');
    var viewRegistry = require('web.view_registry');
    var session = require('web.session');
    var core = require('web.core');

    var _t = core._t;

    var TournamentAiListController = ListController.extend({
        willStart: function () {
            var self = this;
            var ready = this._super.apply(this, arguments);
            return Promise.all([
                ready,
                session.user_has_group('auction_module.group_auction_group'),
            ]).then(function (results) {
                self._acUser = !!results[1];
            });
        },

        renderButtons: function ($node) {
            this._super.apply(this, arguments);
            if (!this._acUser || !this.$buttons) {
                return;
            }
            if (this.$buttons.find('.o_list_button_add').length) {
                return;
            }
            this.$buttons.prepend($('<button>', {
                type: 'button',
                class: 'btn btn-primary o_list_button_add',
                text: _t('Create'),
                title: _t('Create record'),
            }));
        },
    });

    var TournamentAiListView = ListView.extend({
        config: _.extend({}, ListView.prototype.config, {
            Controller: TournamentAiListController,
        }),
    });

    viewRegistry.add('auction_tournament_ai_list', TournamentAiListView);

    var TournamentAiKanbanController = KanbanController.extend({
        willStart: function () {
            var self = this;
            var ready = this._super.apply(this, arguments);
            return Promise.all([
                ready,
                session.user_has_group('auction_module.group_auction_group'),
            ]).then(function (results) {
                self._acUser = !!results[1];
            });
        },

        renderButtons: function ($node) {
            this._super.apply(this, arguments);
            if (!this._acUser || !this.hasButtons) {
                return;
            }
            if (this.$buttons && this.$buttons.find('.o-kanban-button-new').length) {
                return;
            }
            this.$buttons = $('<div>');
            this.$buttons.append($('<button>', {
                type: 'button',
                class: 'btn btn-primary o-kanban-button-new',
                text: _t('Create'),
                title: _t('Create record'),
            }));
            this.$buttons.on('click', 'button.o-kanban-button-new', this._onButtonNew.bind(this));
            if ($node) {
                this.$buttons.appendTo($node);
            }
        },
    });

    var TournamentAiKanbanView = KanbanView.extend({
        config: _.extend({}, KanbanView.prototype.config, {
            Controller: TournamentAiKanbanController,
        }),
    });

    viewRegistry.add('auction_tournament_ai_kanban', TournamentAiKanbanView);
});
