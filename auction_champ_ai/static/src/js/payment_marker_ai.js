/* global document, window, fetch, confirm, PM_VALIDATE_PROOFS_URL, PM_MARK_UNPAID_URL, PM_AI_PAYMENT_CHECK */
(function () {
    'use strict';
    if (!window.PM_AI_PAYMENT_CHECK && typeof PM_AI_PAYMENT_CHECK === 'undefined') return;
    if (!window.PMAPI) return;

    var validateUrl = (typeof PM_VALIDATE_PROOFS_URL !== 'undefined') ? PM_VALIDATE_PROOFS_URL : '';
    var markUrl = (typeof PM_MARK_UNPAID_URL !== 'undefined') ? PM_MARK_UNPAID_URL : '';
    if (!validateUrl) return;

    var busy = false;
    var api = window.PMAPI;
    var origRender = api.render;

    api.render = function (resetPage) {
        origRender(resetPage);
        if (api.paintFakeBar) api.paintFakeBar();
    };

    function toast(msg, ok) {
        if (api.showToast) api.showToast(msg, ok ? 'pm-toast-ok' : 'pm-toast-err');
    }

    function jsonrpc(url, params) {
        return fetch(url, {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            credentials: 'same-origin',
            body: JSON.stringify({
                jsonrpc: '2.0', id: Date.now(), method: 'call',
                params: params || {},
            }),
        }).then(function (r) { return r.json(); })
          .then(function (d) {
              if (d.error) {
                  return {error: (d.error.data && d.error.data.message) || d.error.message || 'Request failed'};
              }
              return d.result || {};
          });
    }

    function fakeIds() {
        return api.getPlayers().filter(function (p) { return !!p.proof_invalid; }).map(function (p) { return p.id; });
    }

    function markUnpaid(ids) {
        if (!ids.length || !markUrl) return;
        jsonrpc(markUrl, {player_ids: ids}).then(function (res) {
            if (!res || res.error || !res.success) {
                toast((res && res.error) || 'Could not mark unpaid', false);
                return;
            }
            var updated = {};
            (res.updated_ids || ids).forEach(function (id) { updated[id] = true; });
            api.getPlayers().forEach(function (p) {
                if (updated[p.id]) {
                    p.amount_paid = false;
                    p.proof_invalid = false;
                    p.proof_invalid_reason = '';
                }
            });
            toast('Marked ' + (res.count || ids.length) + ' player(s) unpaid', true);
            api.render(false);
        }).catch(function () { toast('Network error', false); });
    }

    var validateBtn = document.getElementById('pm-validate-proofs-btn');
    function setValidateBtn(busyNow) {
        if (!validateBtn) return;
        var label = validateBtn.querySelector('.pm-validate-lbl');
        validateBtn.disabled = !!busyNow;
        validateBtn.title = busyNow ? 'Validating…' : 'Validate proofs';
        validateBtn.setAttribute('aria-label', validateBtn.title);
        if (label) label.textContent = busyNow ? 'Validating…' : 'Validate proofs';
    }
    if (validateBtn) {
        validateBtn.addEventListener('click', function () {
            if (busy) return;
            var withProof = api.getPlayers().filter(function (p) { return !!p.proof_att_id; });
            if (!withProof.length) {
                toast('No payment screenshots to validate', false);
                return;
            }
            if (!confirm('AI will check ' + withProof.length +
                ' payment screenshot(s). Fake proofs will be highlighted. Continue?')) {
                return;
            }
            busy = true;
            setValidateBtn(true);
            toast('Validating payment screenshots…', true);
            jsonrpc(validateUrl, {}).then(function (res) {
                busy = false;
                setValidateBtn(false);
                if (!res || res.error) {
                    toast((res && res.error) || 'Validation failed', false);
                    return;
                }
                var invalidMap = {};
                (res.invalid || []).forEach(function (row) {
                    invalidMap[row.id] = row.reason || 'Invalid payment screenshot.';
                });
                api.getPlayers().forEach(function (p) {
                    if (invalidMap[p.id]) {
                        p.proof_invalid = true;
                        p.proof_invalid_reason = invalidMap[p.id];
                    } else {
                        p.proof_invalid = false;
                        p.proof_invalid_reason = '';
                    }
                });
                var fakeCount = (res.invalid || []).length;
                var S = api.getState();
                if (fakeCount) {
                    S.payFilter = 'fake';
                    var sel = document.getElementById('pm-pay-filter');
                    if (sel) sel.value = 'fake';
                    toast(fakeCount + ' fake proof(s) found', false);
                } else {
                    S.payFilter = 'all';
                    var selAll = document.getElementById('pm-pay-filter');
                    if (selAll) selAll.value = 'all';
                    toast('No fake proofs found · checked ' + (res.checked || 0), true);
                }
                api.render(true);
            }).catch(function () {
                busy = false;
                setValidateBtn(false);
                toast('Validation network error', false);
            });
        });
    }

    var bulkBtn = document.getElementById('pm-mark-unpaid-bulk');
    if (bulkBtn) {
        bulkBtn.addEventListener('click', function () {
            var ids = fakeIds();
            if (!ids.length) {
                toast('No fake proofs selected', false);
                return;
            }
            if (!confirm('Mark ' + ids.length + ' player(s) with fake proofs as Unpaid?')) return;
            markUnpaid(ids);
        });
    }

    var clearBtn = document.getElementById('pm-clear-fake');
    if (clearBtn) {
        clearBtn.addEventListener('click', function () {
            api.getPlayers().forEach(function (p) {
                p.proof_invalid = false;
                p.proof_invalid_reason = '';
            });
            var S = api.getState();
            S.payFilter = 'all';
            var sel = document.getElementById('pm-pay-filter');
            if (sel) sel.value = 'all';
            api.render(true);
        });
    }

    document.addEventListener('click', function (e) {
        var btn = e.target.closest('button.pm-mark-unpaid-one[data-unpaid-id]');
        if (!btn) return;
        var pid = parseInt(btn.getAttribute('data-unpaid-id'), 10);
        if (!pid) return;
        if (!confirm('Mark this player as Unpaid?')) return;
        markUnpaid([pid]);
    });
})();
