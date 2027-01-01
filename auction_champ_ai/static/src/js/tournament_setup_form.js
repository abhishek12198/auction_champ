odoo.define('auction_champ_ai.tournament_setup_form', function (require) {
    'use strict';

    var FormController = require('web.FormController');
    var FormRenderer = require('web.FormRenderer');
    var FormView = require('web.FormView');
    var viewRegistry = require('web.view_registry');
    var session = require('web.session');
    var core = require('web.core');
    var rpc = require('web.rpc');
    var Dialog = require('web.Dialog');

    var _t = core._t;
    var POSTER_LIMIT = 12 * 1024 * 1024;

    function setupStorageKey(resId) {
        return 'ac_tournament_setup:' + (resId || 'new');
    }

    function readSetupFlag(resId) {
        try {
            return sessionStorage.getItem(setupStorageKey(resId)) === '1';
        } catch (e) {
            return false;
        }
    }

    function writeSetupFlag(resId, on) {
        try {
            var key = setupStorageKey(resId);
            if (on) {
                sessionStorage.setItem(key, '1');
                if (resId) {
                    sessionStorage.removeItem(setupStorageKey('new'));
                }
            } else {
                sessionStorage.removeItem(key);
                sessionStorage.removeItem(setupStorageKey('new'));
            }
        } catch (e) {
            /* private mode / blocked storage */
        }
    }

    function readSetupStep(resId) {
        try {
            return sessionStorage.getItem(setupStorageKey(resId) + ':step') || '';
        } catch (e) {
            return '';
        }
    }

    function writeSetupStep(resId, step) {
        try {
            var key = setupStorageKey(resId) + ':step';
            if (step) {
                sessionStorage.setItem(key, step);
            } else {
                sessionStorage.removeItem(key);
            }
        } catch (e) {
            /* ignore */
        }
    }

    function asDate(value) {
        if (!value) {
            return false;
        }
        if (typeof value === 'string') {
            return value;
        }
        if (value.format) {
            return value.format('YYYY-MM-DD');
        }
        return false;
    }

    function asId(value) {
        if (Array.isArray(value)) {
            return value[0] || false;
        }
        if (typeof value === 'number') {
            return value;
        }
        return false;
    }

    var SetupFormRenderer = FormRenderer.extend({
        init: function () {
            this._super.apply(this, arguments);
            var context = this.state.context || {};
            var resId = this.state.res_id || false;
            var isNew = !resId;
            var pending = !!(this.state.data && this.state.data.ac_setup_pending);
            /* Only the tournament flag controls guided setup. Action context
               ``ac_setup_wizard`` used to flip steps back on after Finish + reload. */
            this.acSetup = !!(isNew || pending);
            if (this.acSetup) {
                writeSetupFlag(resId || 'new', true);
            } else {
                writeSetupFlag(resId || 'new', false);
                writeSetupStep(resId || 'new', '');
            }
            var storedStep = this.acSetup
                ? (readSetupStep(resId) || (isNew ? readSetupStep('new') : ''))
                : '';
            this.acStepKey = isNew
                ? (context.ac_setup_step || storedStep || 'poster')
                : (this.acSetup ? (context.ac_setup_step || storedStep || 'header') : 'header');
            this.acPendingStep = null;
            this._posterB64 = '';
            this._posterName = '';
            this._posterUrl = '';
            this._acBusy = false;
        },

        start: function () {
            var self = this;
            return this._super.apply(this, arguments).then(function () {
                self.$el.on('change.acSetup', '.o_ac_poster_file', self._onPosterFile.bind(self));
                self.$el.on('click.acSetup', '[data-ac-action]', self._onChromeClick.bind(self));
            });
        },

        destroy: function () {
            if (this.$el) {
                this.$el.off('.acSetup');
            }
            this._super.apply(this, arguments);
        },

        _renderTabPage: function (page, pageId) {
            var $page = this._super.apply(this, arguments);
            $page.attr('data-ac-step', page.attrs.name || pageId);
            $page.attr('data-ac-label', page.attrs.string || page.attrs.name || pageId);
            return $page;
        },

        _updateView: function ($newContent) {
            if (this.acPendingStep) {
                this.acStepKey = this.acPendingStep;
                this.acPendingStep = null;
            }
            /* After create/save, re-sync from the record flag only. */
            if (this.state.res_id) {
                this.acSetup = !!(this.state.data && this.state.data.ac_setup_pending);
            } else {
                this.acSetup = true;
            }
            this._super.apply(this, arguments);
            this._mountSetup();
        },

        autofocus: function () {
            if (this.acSetup && this.acStepKey === 'poster') {
                var input = this.el.querySelector('.o_ac_poster_file');
                if (input) {
                    return true;
                }
            }
            return this._super.apply(this, arguments);
        },

        _mountSetup: function () {
            this.$('.o_ac_chrome').remove();
            if (!this.acSetup) {
                writeSetupFlag(this.state.res_id || 'new', false);
                writeSetupStep(this.state.res_id || 'new', '');
                this.$el.removeClass('o_ac_setup o_ac_setup_busy');
                this.$el.removeAttr('data-ac-current');
                this.$('.tab-pane').removeClass('o_ac_on');
                var $link = this.$('.o_notebook .nav-item:not(.o_invisible_modifier) .nav-link').first();
                if ($link.length) {
                    $link.trigger('click');
                }
                this.trigger_up('ac_setup_mode', {active: false});
                return;
            }
            writeSetupFlag(this.state.res_id || 'new', true);
            writeSetupStep(this.state.res_id || 'new', this.acStepKey);
            this.$el.addClass('o_ac_setup');
            var $bg = this.$('.o_form_sheet_bg');
            if (!$bg.length) {
                $bg = this.$el;
            }
            $bg.prepend(this._renderChrome());
            this._applySetupStep();
            this.trigger_up('ac_setup_mode', {active: true});
        },

        _stepDefs: function () {
            /* Short titles for the setup chrome — long notebook labels
               (e.g. "Presentation & Theme") overflow and cover the sheet on phones. */
            var shortLabels = {
                presentation: _t('Theme'),
                registration: _t('Registration'),
            };
            var steps = [];
            if (!this.state.res_id) {
                steps.push({key: 'poster', label: _t('Poster')});
            }
            steps.push({key: 'header', label: _t('Header')});
            var panes = this.$('.o_notebook .tab-pane');
            this.$('.o_notebook .nav-item').each(function (index) {
                if ($(this).hasClass('o_invisible_modifier')) {
                    return;
                }
                var page = panes.get(index);
                if (!page) {
                    return;
                }
                var key = page.getAttribute('data-ac-step');
                if (!key) {
                    return;
                }
                var fullLabel = page.getAttribute('data-ac-label') || key;
                steps.push({
                    key: key,
                    label: shortLabels[key] || fullLabel,
                    fullLabel: fullLabel,
                });
            });
            return steps;
        },

        _renderChrome: function () {
            var $chrome = $('<div>', {class: 'o_ac_chrome'});
            var $nav = $('<nav>', {class: 'o_ac_steps', 'aria-label': _t('Setup steps')});
            var $title = $('<h2>', {class: 'o_ac_step_title'});
            var $actions = $('<div>', {class: 'o_ac_step_actions', role: 'group'});
            var $poster = this._renderPoster();
            $chrome.append($nav, $title, $poster, $actions);
            return $chrome;
        },

        _renderPoster: function () {
            var $poster = $('<section>', {class: 'o_ac_poster', 'aria-label': _t('Poster')});
            var $file = $('<input>', {
                type: 'file',
                class: 'o_ac_poster_file d-none',
                accept: 'image/*',
            });
            var $empty = $('<div>', {class: 'o_ac_drop o_ac_poster_empty'});
            $empty.append($('<p>', {class: 'o_ac_lead'}).text(
                _t('Optional. Add a poster to create the tournament from it, or skip and enter the header yourself.')
            ));
            $empty.append($('<button>', {
                type: 'button',
                class: 'btn btn-secondary o_ac_add_poster',
                'data-ac-action': 'add-poster',
                text: _t('Add poster'),
            }));
            var $filled = $('<div>', {class: 'o_ac_drop o_ac_poster_filled d-none'});
            $filled.append($('<img>', {class: 'o_ac_poster_preview', alt: _t('Tournament poster')}));
            var $meta = $('<div>');
            $meta.append($('<p>', {class: 'o_ac_file'}));
            $meta.append($('<p>', {class: 'o_ac_lead'}).text(
                _t('Create using AI reads the name, dates, venues, printed organizer, and crest.')
            ));
            $meta.append($('<button>', {
                type: 'button',
                class: 'btn btn-secondary',
                'data-ac-action': 'remove-poster',
                text: _t('Remove poster'),
            }));
            $filled.append($meta);
            var $status = $('<p>', {class: 'o_ac_status o_ac_lead', role: 'status'});
            $poster.append(
                $('<h2>').text(_t('Tournament poster')),
                $file,
                $empty,
                $filled,
                $status
            );
            if (this._posterUrl) {
                $empty.addClass('d-none');
                $filled.removeClass('d-none');
                $filled.find('img').attr('src', this._posterUrl);
                $filled.find('.o_ac_file').text(this._posterName);
            }
            return $poster;
        },

        _applySetupStep: function () {
            if (!this.acSetup) {
                return;
            }
            writeSetupFlag(this.state.res_id || 'new', true);
            writeSetupStep(this.state.res_id || 'new', this.acStepKey);
            var steps = this._stepDefs();
            var self = this;
            var index = _.findIndex(steps, function (step) {
                return step.key === self.acStepKey;
            });
            if (index < 0) {
                index = 0;
                this.acStepKey = steps.length ? steps[0].key : 'header';
            }
            var current = steps[index];
            this.$el.attr('data-ac-current', current.key);
            var $nav = this.$('.o_ac_steps').empty();
            steps.forEach(function (step, stepIndex) {
                var locked = !self.state.res_id && step.key !== 'poster' && step.key !== 'header';
                var $btn = $('<button>', {
                    type: 'button',
                    class: 'o_ac_step',
                    'data-ac-action': 'goto',
                    'data-ac-key': step.key,
                    disabled: locked,
                });
                if (stepIndex === index) {
                    $btn.addClass('o_ac_step_current').attr('aria-current', 'step');
                } else if (stepIndex < index) {
                    $btn.addClass('o_ac_step_done');
                } else {
                    $btn.addClass('o_ac_step_todo');
                }
                var tip = locked
                    ? _t('Create the tournament on Header to use this step.')
                    : (step.fullLabel || step.label);
                $btn.append($('<span>', {class: 'o_ac_step_no', 'aria-hidden': 'true'}).text(String(stepIndex + 1)));
                $btn.append($('<span>', {class: 'o_ac_step_label'}).text(step.label));
                $btn.attr('title', tip);
                $btn.attr('aria-label', tip);
                $nav.append($btn);
            });
            this.$('.o_ac_step_title').text(current.key === 'poster' ? '' : current.label);
            this.$('.tab-pane').removeClass('o_ac_on active show');
            if (current.key !== 'poster' && current.key !== 'header') {
                this.$('.tab-pane[data-ac-step="' + current.key + '"]').addClass('o_ac_on active show');
            }
            this._fillNavActions(steps, index);
        },

        _fillNavActions: function (steps, index) {
            var current = steps[index];
            var last = index === steps.length - 1;
            var $actions = this.$('.o_ac_step_actions').empty();
            if (!$actions.length) {
                return;
            }
            if (current.key === 'poster') {
                $actions.append(this._navButton('skip', _t('Skip poster'), false));
                if (this._posterB64) {
                    $actions.append(this._navButton('ai', _t('Create using AI'), true));
                }
                return;
            }
            if (index > 0) {
                $actions.append(this._navButton('back', _t('Back'), false));
            }
            if (last) {
                $actions.append(this._navButton('finish', _t('Finish'), true));
            } else if (current.key === 'header' && !this.state.res_id) {
                $actions.append(this._navButton('next', _t('Create tournament'), true));
            } else {
                $actions.append(this._navButton('next', _t('Next'), true));
            }
        },

        _navButton: function (action, label, primary) {
            return $('<button>', {
                type: 'button',
                class: 'o_ac_nav_btn ' + (primary ? 'btn btn-primary' : 'btn btn-secondary'),
                'data-ac-action': action,
                text: label,
            });
        },

        _onChromeClick: function (ev) {
            var button = ev.target.closest('[data-ac-action]');
            if (!button || !this.el.contains(button) || this._acBusy) {
                return;
            }
            var action = button.getAttribute('data-ac-action');
            if (action === 'add-poster') {
                var input = this.el.querySelector('.o_ac_poster_file');
                if (input) {
                    input.click();
                }
                return;
            }
            if (action === 'remove-poster') {
                this._posterB64 = '';
                this._posterName = '';
                this._posterUrl = '';
                this.$('.o_ac_poster_empty').removeClass('d-none');
                this.$('.o_ac_poster_filled').addClass('d-none');
                this.$('.o_ac_poster_file').val('');
                this._applySetupStep();
                return;
            }
            if (action === 'skip') {
                this.acStepKey = 'header';
                this._applySetupStep();
                return;
            }
            if (action === 'back') {
                var steps = this._stepDefs();
                var index = _.findIndex(steps, {key: this.acStepKey});
                if (index > 0) {
                    this.acStepKey = steps[index - 1].key;
                    this._applySetupStep();
                }
                return;
            }
            if (action === 'goto') {
                if (button.disabled) {
                    return;
                }
                var key = button.getAttribute('data-ac-key');
                if (!this.state.res_id && key !== 'poster' && key !== 'header') {
                    return;
                }
                this.acStepKey = key;
                this._applySetupStep();
                return;
            }
            if (action === 'ai') {
                if (!this._posterB64) {
                    return;
                }
                this.trigger_up('ac_setup_ai', {poster: this._posterB64});
                return;
            }
            if (action === 'finish') {
                this.trigger_up('ac_setup_finish');
                return;
            }
            if (action === 'next') {
                var nextSteps = this._stepDefs();
                var nextIndex = _.findIndex(nextSteps, {key: this.acStepKey});
                if (nextIndex < 0 || nextIndex >= nextSteps.length - 1) {
                    this.trigger_up('ac_setup_finish');
                    return;
                }
                this.trigger_up('ac_setup_next', {nextKey: nextSteps[nextIndex + 1].key});
            }
        },

        _onPosterFile: function (ev) {
            var file = ev.target.files && ev.target.files[0];
            if (!file) {
                return;
            }
            if (file.type && file.type.indexOf('image/') !== 0) {
                Dialog.alert(this, _t('Upload a poster image, such as a JPG or PNG.'));
                ev.target.value = '';
                return;
            }
            if (file.size > POSTER_LIMIT) {
                Dialog.alert(this, _t('The poster is larger than 12 MB. Use a smaller image.'));
                ev.target.value = '';
                return;
            }
            var self = this;
            var reader = new FileReader();
            reader.onload = function () {
                var result = String(reader.result || '');
                var parts = result.split(',');
                self._posterUrl = result;
                self._posterB64 = parts.length > 1 ? parts[1] : '';
                self._posterName = file.name;
                self.$('.o_ac_poster_empty').addClass('d-none');
                self.$('.o_ac_poster_filled').removeClass('d-none');
                self.$('.o_ac_poster_preview').attr('src', result);
                self.$('.o_ac_file').text(file.name);
                self._applySetupStep();
            };
            reader.readAsDataURL(file);
        },

        _setBusy: function (busy, message) {
            this._acBusy = !!busy;
            this.$el.toggleClass('o_ac_setup_busy', !!busy);
            this.$('.o_ac_steps button, .o_ac_step_actions button').prop('disabled', !!busy);
            var $status = this.$('.o_ac_status');
            $status.text(message || '');
        },
    });

    var SetupFormController = FormController.extend({
        custom_events: _.extend({}, FormController.prototype.custom_events, {
            ac_setup_mode: '_onSetupMode',
            ac_setup_next: '_onSetupNext',
            ac_setup_ai: '_onSetupAi',
            ac_setup_finish: '_onSetupFinish',
        }),

        start: function () {
            var self = this;
            return this._super.apply(this, arguments).then(function () {
                if (self.renderer && self.renderer.acSetup && self.mode !== 'edit') {
                    return self._setMode('edit');
                }
            }).then(function () {
                self._syncSetupButtons();
            });
        },

        update: function () {
            var self = this;
            return this._super.apply(this, arguments).then(function () {
                self._syncSetupButtons();
            });
        },

        _onSetupMode: function (ev) {
            ev.stopPropagation();
            this._syncSetupButtons();
        },

        _syncSetupButtons: function () {
            if (!this.$buttons) {
                return;
            }
            var hide = !!(this.renderer && this.renderer.acSetup);
            this.$buttons.find('.o_form_button_edit, .o_form_button_save, .o_form_button_create').toggleClass('o_hidden', hide);
        },

        _onSetupNext: function (ev) {
            ev.stopPropagation();
            if (!this.renderer || this.renderer._acBusy) {
                return;
            }
            var nextKey = ev.data.nextKey;
            if (this.model.isNew(this.handle)) {
                this._createAndContinue(nextKey);
                return;
            }
            this._advance(nextKey);
        },

        _advance: function (nextKey) {
            var self = this;
            var showStep = function () {
                self.renderer.acPendingStep = null;
                self.renderer.acStepKey = nextKey;
                self.renderer._applySetupStep();
            };
            if (!this.model.isDirty(this.handle)) {
                showStep();
                return Promise.resolve();
            }
            var invalid = this.renderer.canBeSaved(this.handle) || [];
            var blocking = invalid.filter(function (name) {
                return self.renderer.$('.o_field_widget[name="' + name + '"]').filter(':visible').length;
            });
            if (blocking.length) {
                this._notifyInvalidFields(blocking);
                return Promise.reject();
            }
            if (invalid.length) {
                showStep();
                return Promise.resolve();
            }
            this.renderer.acPendingStep = nextKey;
            return this.saveRecord(this.handle, {stayInEdit: true}).then(function () {
                if (self.renderer.acStepKey !== nextKey) {
                    showStep();
                }
            }).guardedCatch(function () {
                self.renderer.acPendingStep = null;
                showStep();
            });
        },

        _onSetupFinish: function (ev) {
            ev.stopPropagation();
            var self = this;
            var applyNormalForm = function () {
                writeSetupFlag(self.renderer.state.res_id || 'new', false);
                writeSetupStep(self.renderer.state.res_id || 'new', '');
                self.renderer.acSetup = false;
                if (self.renderer.state.data) {
                    self.renderer.state.data.ac_setup_pending = false;
                }
                if (self.renderer.state.context) {
                    self.renderer.state.context.ac_setup_wizard = false;
                    delete self.renderer.state.context.ac_setup_step;
                }
                self.renderer._mountSetup();
                self._syncSetupButtons();
            };
            var leaveSetup = function () {
                if (!self.model.isNew(self.handle) && self.renderer.state.res_id) {
                    return self._rpc({
                        model: 'auction.tournament',
                        method: 'action_finish_setup',
                        args: [[self.renderer.state.res_id]],
                    }).then(function (action) {
                        applyNormalForm();
                        if (action) {
                            return self.do_action(action);
                        }
                    }).guardedCatch(function () {
                        /* Still leave the stepped UI if the write failed visibly. */
                        applyNormalForm();
                    });
                }
                applyNormalForm();
                return Promise.resolve();
            };
            if (this.model.isNew(this.handle) || this.model.isDirty(this.handle)) {
                this._saveThen(null).then(leaveSetup);
                return;
            }
            leaveSetup();
        },

        _saveThen: function (nextKey) {
            var self = this;
            if (!this.canBeSaved(this.handle)) {
                return Promise.reject();
            }
            if (nextKey) {
                this.renderer.acPendingStep = nextKey;
            }
            return this.saveRecord(this.handle, {stayInEdit: true}).guardedCatch(function () {
                self.renderer.acPendingStep = null;
            });
        },

        _createAndContinue: function (nextKey) {
            var self = this;
            if (!this.canBeSaved(this.handle)) {
                return;
            }
            session.user_has_group('auction_module.group_auction_group_admin').then(function (isAdmin) {
                if (isAdmin) {
                    self._saveThen(nextKey);
                    return;
                }
                self.renderer._setBusy(true, _t('Creating the tournament.'));
                rpc.query({
                    model: 'auction.tournament',
                    method: 'create_from_setup',
                    args: [self._setupVals(), nextKey || 'teams'],
                }).then(function (action) {
                    self.renderer._setBusy(false);
                    self.do_action(action);
                }).guardedCatch(function () {
                    self.renderer._setBusy(false);
                });
            });
        },

        _setupVals: function () {
            var data = this.model.get(this.handle).data;
            var local = this.model.localData[this.handle];
            var vals = {};
            ['name', 'description', 'tournament_dates', 'auction_venue', 'organizer_name', 'organizer_contact', 'tournament_type', 'player_appearance_algorithm', 'player_drawer_mode'].forEach(function (key) {
                if (typeof data[key] === 'string' && data[key].trim()) {
                    vals[key] = data[key].trim();
                }
            });
            var tournamentDate = asDate(data.tournament_date);
            var auctionDate = asDate(data.auction_date);
            if (tournamentDate) {
                vals.tournament_date = tournamentDate;
            }
            if (auctionDate) {
                vals.auction_date = auctionDate;
            }
            var venue = asId(data.venue);
            if (venue) {
                vals.venue = venue;
            }
            if (local && local._changes && local._changes.logo && typeof data.logo === 'string') {
                vals.logo = data.logo;
            }
            return vals;
        },

        _onSetupAi: function (ev) {
            ev.stopPropagation();
            if (this.renderer._acBusy || !ev.data.poster) {
                return;
            }
            var self = this;
            this.renderer._setBusy(true, _t('Reading the poster.'));
            rpc.query({
                model: 'auction.ai.poster.wizard',
                method: 'create',
                args: [{poster: ev.data.poster}],
            }).then(function (wizardId) {
                return rpc.query({
                    model: 'auction.ai.poster.wizard',
                    method: 'action_submit',
                    args: [[wizardId]],
                });
            }).then(function (action) {
                self.renderer._setBusy(false);
                self.do_action(action);
            }).guardedCatch(function () {
                self.renderer._setBusy(false);
            });
        },
    });

    var SetupFormView = FormView.extend({
        config: _.extend({}, FormView.prototype.config, {
            Controller: SetupFormController,
            Renderer: SetupFormRenderer,
        }),
    });

    viewRegistry.add('auction_tournament_setup_form', SetupFormView);
});
