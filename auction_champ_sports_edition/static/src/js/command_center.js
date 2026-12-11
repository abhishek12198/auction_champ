odoo.define('auction_champ_sports_edition.CommandCenter', function (require) {
    'use strict';

    var AbstractAction = require('web.AbstractAction');
    var core = require('web.core');

    function escapeHtml(value) {
        return String(value == null ? '' : value)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    }

    var CommandCenter = AbstractAction.extend({
        events: {
            'click .cc-refresh-btn': '_onRefresh',
            'click .cc-open-showcase': '_onOpenShowcase',
            'click .cc-open-tournaments': '_onOpenTournaments',
            'click .cc-open-pool': '_onOpenPool',
            'click .cc-open-payment': '_onOpenPayment',
            'click .cc-open-dashboard': '_onOpenDashboard',
            'click .cc-open-tournament': '_onOpenTournament',
        },

        _data: null,
        _timer: null,

        init: function (parent, action) {
            this._super.apply(this, arguments);
            var title = (action && (action.display_name || action.name)) || 'Tournament Command Center';
            if (action) {
                action.name = title;
                action.display_name = title;
            }
            this._setTitle(title);
        },

        on_attach_callback: function () {
            this._super.apply(this, arguments);
            var title = this.getTitle() || 'Tournament Command Center';
            this._setTitle(title);
            if (this.updateControlPanel) {
                this.updateControlPanel({title: title});
            }
        },

        start: function () {
            this.$el.addClass('o_ac_command_center');
            this.$el.html(this._buildShell());
            var result = this._super.apply(this, arguments);
            this._loadData();
            var self = this;
            // Long interval only — avoid live-auction polling pressure
            this._timer = setInterval(function () { self._loadData(); }, 60000);
            return result;
        },

        destroy: function () {
            if (this._timer) {
                clearInterval(this._timer);
                this._timer = null;
            }
            this._super.apply(this, arguments);
        },

        _buildShell: function () {
            return [
                '<div class="cc-hdr">',
                    '<div class="cc-hdr-text">',
                        '<span class="cc-kicker">AuctionChamp Sports Edition</span>',
                        '<h1 class="cc-title">Tournament Command Center</h1>',
                        '<p class="cc-sub">Active tournaments, squads, and auction readiness at a glance.</p>',
                    '</div>',
                    '<div class="cc-hdr-actions">',
                        '<button type="button" class="cc-btn cc-refresh-btn">Refresh</button>',
                        '<button type="button" class="cc-btn primary cc-open-showcase">Open live auction</button>',
                    '</div>',
                '</div>',
                '<div class="cc-kpis" id="cc-kpis">',
                    this._kpiCard('Active tournaments', '—'),
                    this._kpiCard('Registered players', '—'),
                    this._kpiCard('Total teams', '—'),
                    this._kpiCard('Live auctions', '—'),
                '</div>',
                '<div class="cc-grid">',
                    '<section class="cc-card">',
                        '<h3>Recent tournament activity</h3>',
                        '<div id="cc-recent"><p class="cc-empty">Loading…</p></div>',
                    '</section>',
                    '<section class="cc-card">',
                        '<h3>Quick actions</h3>',
                        '<div class="cc-actions">',
                            '<button type="button" class="cc-btn primary cc-open-showcase">Live auction</button>',
                            '<button type="button" class="cc-btn cc-open-tournaments">Create / manage tournaments</button>',
                            '<button type="button" class="cc-btn cc-open-pool">Pool &amp; fixtures</button>',
                            '<button type="button" class="cc-btn cc-open-payment">Payment tracker</button>',
                            '<button type="button" class="cc-btn cc-open-dashboard">Player dashboard</button>',
                        '</div>',
                    '</section>',
                '</div>',
                '<div class="cc-grid">',
                    '<section class="cc-card">',
                        '<h3>Upcoming fixtures</h3>',
                        '<div id="cc-fixtures"><p class="cc-empty">Loading…</p></div>',
                    '</section>',
                    '<section class="cc-card">',
                        '<h3>Platform analytics</h3>',
                        '<div id="cc-analytics"><p class="cc-empty">Loading…</p></div>',
                    '</section>',
                '</div>',
            ].join('');
        },

        _kpiCard: function (label, value) {
            return [
                '<div class="cc-kpi">',
                    '<p class="cc-kpi-label">', label, '</p>',
                    '<p class="cc-kpi-value">', value, '</p>',
                '</div>',
            ].join('');
        },

        _loadData: function () {
            var self = this;
            return this._rpc({
                model: 'auction.tournament',
                method: 'get_command_center_data',
                args: [],
            }).then(function (data) {
                self._data = data || {};
                self._renderData();
            }).guardedCatch(function () {
                self.$('#cc-recent').html('<p class="cc-empty">Unable to load command center data.</p>');
                self.$('#cc-fixtures').html('<p class="cc-empty">Unable to load fixtures.</p>');
                self.$('#cc-analytics').html('<p class="cc-empty">Unable to load analytics.</p>');
            });
        },

        _renderData: function () {
            var data = this._data || {};
            var kpis = data.kpis || {};
            this.$('#cc-kpis').html([
                this._kpiCard('Active tournaments', this._num(kpis.active_tournaments)),
                this._kpiCard('Registered players', this._num(kpis.registered_players)),
                this._kpiCard('Total teams', this._num(kpis.total_teams)),
                this._kpiCard('Live auctions', this._num(kpis.live_auctions)),
            ].join(''));

            var recent = data.recent || [];
            if (!recent.length) {
                this.$('#cc-recent').html('<p class="cc-empty">No tournament activity yet.</p>');
            } else {
                this.$('#cc-recent').html(recent.map(function (row) {
                    var badge = row.live
                        ? '<span class="cc-badge live">Live</span>'
                        : (row.active
                            ? '<span class="cc-badge">Active</span>'
                            : '<span class="cc-badge">Inactive</span>');
                    return [
                        '<div class="cc-row cc-open-tournament" data-id="', row.id, '" role="button" tabindex="0">',
                            '<span class="cc-row-name">', escapeHtml(row.name || 'Tournament'), '</span>',
                            '<span class="cc-row-meta">', badge, ' ', escapeHtml(row.sport || ''), '</span>',
                        '</div>',
                    ].join('');
                }).join(''));
            }

            var fixtures = data.fixtures || [];
            if (!fixtures.length) {
                this.$('#cc-fixtures').html(
                    '<p class="cc-empty">No saved fixture boards yet. Use Pool Generator to publish schedules.</p>'
                );
            } else {
                this.$('#cc-fixtures').html(fixtures.map(function (row) {
                    return [
                        '<div class="cc-row cc-open-tournament" data-id="', row.id, '" role="button" tabindex="0">',
                            '<span class="cc-row-name">', escapeHtml(row.name || 'Tournament'), '</span>',
                            '<span class="cc-row-meta">', escapeHtml(row.updated || row.sport || ''), '</span>',
                        '</div>',
                    ].join('');
                }).join(''));
            }

            var funnel = data.funnel || {};
            var mix = data.sport_mix || [];
            var mixHtml = mix.length
                ? mix.map(function (s) {
                    return '<div class="cc-row"><span class="cc-row-name">' +
                        escapeHtml(s.label || s.key) +
                        '</span><span class="cc-row-meta">' +
                        (s.count || 0) +
                        '</span></div>';
                }).join('')
                : '<p class="cc-empty">No active sports yet.</p>';

            this.$('#cc-analytics').html([
                '<div class="cc-funnel">',
                    '<div class="cc-funnel-item"><strong>', this._num(funnel.draft), '</strong><span>Draft</span></div>',
                    '<div class="cc-funnel-item"><strong>', this._num(funnel.auction), '</strong><span>Auction</span></div>',
                    '<div class="cc-funnel-item"><strong>', this._num(funnel.sold), '</strong><span>Sold</span></div>',
                    '<div class="cc-funnel-item"><strong>', this._num(funnel.unsold), '</strong><span>Unsold</span></div>',
                '</div>',
                '<h3 style="margin-top:14px">Sport mix</h3>',
                mixHtml,
            ].join(''));
        },

        _num: function (v) {
            var n = parseInt(v, 10);
            return isNaN(n) ? '0' : String(n);
        },

        _onRefresh: function (ev) {
            ev.preventDefault();
            this._loadData();
        },

        _onOpenShowcase: function (ev) {
            ev.preventDefault();
            window.location.href = '/auction/showcase';
        },

        _onOpenTournaments: function (ev) {
            ev.preventDefault();
            this.do_action('auction_module.action_auction_tournament');
        },

        _onOpenPool: function (ev) {
            ev.preventDefault();
            this.do_action('auction_module.action_team_pool_generator');
        },

        _onOpenPayment: function (ev) {
            ev.preventDefault();
            this.do_action('auction_module.action_payment_marker');
        },

        _onOpenDashboard: function (ev) {
            ev.preventDefault();
            this.do_action('auction_module.action_player_dashboard_client');
        },

        _onOpenTournament: function (ev) {
            ev.preventDefault();
            var id = parseInt(this.$(ev.currentTarget).data('id'), 10);
            if (!id) {
                return;
            }
            this.do_action({
                type: 'ir.actions.act_window',
                res_model: 'auction.tournament',
                res_id: id,
                views: [[false, 'form']],
                target: 'current',
            });
        },
    });

    core.action_registry.add('auction_champ_sports_edition.command_center', CommandCenter);
    core.action_registry.add('command_center', CommandCenter);
    return CommandCenter;
});
