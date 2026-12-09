odoo.define('auction_champ_ai.tournament_list', function (require) {
    'use strict';

    var ListController = require('web.ListController');
    var ListView = require('web.ListView');
    var KanbanController = require('web.KanbanController');
    var KanbanView = require('web.KanbanView');
    var viewRegistry = require('web.view_registry');
    var session = require('web.session');

    function openPosterWizard(ev) {
        ev.preventDefault();
        ev.stopPropagation();
        this.do_action('auction_champ_ai.action_auction_ai_poster_wizard');
    }

    var AiPosterButtonMixin = {
        willStart: function () {
            var self = this;
            var ready = this._super.apply(this, arguments);
            var group = session.user_has_group('auction_module.group_auction_group');
            return Promise.all([ready, group]).then(function (results) {
                self.aiPoster = !!results[1];
            });
        },

        _ensureAiButton: function () {
            if (!this.$buttons) {
                return;
            }
            if (!this.aiPoster) {
                this.$buttons.find('.o_auction_ai_create').remove();
                return;
            }
            if (!this.$buttons.find('.o_auction_ai_create').length) {
                this.$buttons.append(
                    $('<button>', {
                        type: 'button',
                        class: 'btn btn-secondary o_auction_ai_create',
                        text: 'Create using AI',
                    })
                );
            }
            this.$buttons.off('click.aiPoster');
            this.$buttons.on('click.aiPoster', '.o_auction_ai_create', openPosterWizard.bind(this));
        },
    };

    var TournamentAiListController = ListController.extend(AiPosterButtonMixin, {
        buttons_template: 'AuctionTournamentAiList.buttons',

        renderButtons: function ($node) {
            this._super.apply(this, arguments);
            this._ensureAiButton();
        },
    });

    var TournamentAiListView = ListView.extend({
        config: _.extend({}, ListView.prototype.config, {
            Controller: TournamentAiListController,
        }),
    });

    viewRegistry.add('auction_tournament_ai_list', TournamentAiListView);

    var TournamentAiKanbanController = KanbanController.extend(AiPosterButtonMixin, {
        buttons_template: 'AuctionTournamentAiKanban.buttons',

        renderButtons: function ($node) {
            this._super.apply(this, arguments);
            if (this.aiPoster && !this.$buttons) {
                this.$buttons = $('<div>');
                if ($node) {
                    this.$buttons.appendTo($node);
                }
            }
            this._ensureAiButton();
        },
    });

    var TournamentAiKanbanView = KanbanView.extend({
        config: _.extend({}, KanbanView.prototype.config, {
            Controller: TournamentAiKanbanController,
        }),
    });

    viewRegistry.add('auction_tournament_ai_kanban', TournamentAiKanbanView);
});
