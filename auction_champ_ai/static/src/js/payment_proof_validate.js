/* global document, window, FormData, fetch */
(function () {
    'use strict';

    var form = document.getElementById('playerRegisterForm');
    if (!form) return;
    if (form.getAttribute('data-ai-payment-check') !== '1') return;

    var validateUrl = form.getAttribute('data-ai-payment-url') || '';
    if (!validateUrl) return;

    var submitBtn = document.getElementById('regStepSubmit');
    var paymentInput = document.getElementById('paymentInput');
    var DEFAULT_LABEL = 'Submit Registration';
    var VALIDATE_LABEL = 'Validate and Submit';
    var CHECKING_LABEL = 'Validating screenshot…';
    var INVALID_MSG = 'The screenshot is not valid. You need to upload a valid payment screenshot.';
    var bypass = false;
    var busy = false;
    var checkKey = '';
    var checkPromise = null;
    var checkResult = null;

    function hasPaymentFile() {
        return !!(paymentInput && paymentInput.files && paymentInput.files[0]);
    }

    function currentFileKey() {
        if (!hasPaymentFile()) return '';
        var file = paymentInput.files[0];
        return [file.name || '', file.size || 0, file.lastModified || 0].join(':');
    }

    function setSubmitLabel(text) {
        if (!submitBtn) return;
        var set = false;
        for (var i = 0; i < submitBtn.childNodes.length; i++) {
            var node = submitBtn.childNodes[i];
            if (node.nodeType === 3 && node.nodeValue && node.nodeValue.trim()) {
                node.nodeValue = text + (text.slice(-1) === ' ' ? '' : ' ');
                set = true;
                break;
            }
        }
        if (!set) {
            var span = submitBtn.querySelector('.reg-file-btn-text') || submitBtn;
            if (span !== submitBtn) span.textContent = text;
        }
        submitBtn.setAttribute('data-ai-label', text);
    }

    function syncSubmitLabel() {
        if (busy) return;
        setSubmitLabel(hasPaymentFile() ? VALIDATE_LABEL : DEFAULT_LABEL);
    }

    function showProofError(message) {
        var err = document.getElementById('paymentErrorMsg');
        var section = document.getElementById('paymentSection');
        var box = document.getElementById('paymentUploadBox');
        if (err) {
            err.textContent = '⚠️ ' + (message || INVALID_MSG);
            err.style.display = 'block';
        }
        if (section) {
            section.classList.add('is-missing', 'mob-open');
            try { section.scrollIntoView({ behavior: 'smooth', block: 'center' }); } catch (e) {}
        }
        if (box) {
            box.style.outline = '2px solid #e94560';
            box.style.borderRadius = '12px';
            setTimeout(function () { box.style.outline = ''; }, 4000);
        }
        if (window.showRegTopWarning) {
            window.showRegTopWarning(message || INVALID_MSG, section || box || paymentInput);
        } else {
            var alertBox = document.getElementById('regClientAlert');
            var alertMsg = document.getElementById('regClientAlertMsg');
            if (alertMsg) alertMsg.textContent = message || INVALID_MSG;
            if (alertBox) alertBox.style.display = 'flex';
        }
    }

    function clearProofError() {
        var err = document.getElementById('paymentErrorMsg');
        var section = document.getElementById('paymentSection');
        if (err) err.style.display = 'none';
        if (section) section.classList.remove('is-missing');
    }

    function unlockValidateUi() {
        busy = false;
        if (submitBtn) {
            submitBtn.removeAttribute('aria-busy');
            submitBtn.disabled = false;
        }
        syncSubmitLabel();
        var lock = document.getElementById('regSubmitLock');
        if (lock && lock.parentNode) lock.parentNode.removeChild(lock);
    }

    function parseValidateResponse(resp) {
        return resp.json().then(function (payload) {
            return { httpOk: resp.ok, payload: payload || {} };
        }).catch(function () {
            return { httpOk: false, payload: { ok: true, skipped: true } };
        });
    }

    function resetCheck() {
        checkKey = '';
        checkPromise = null;
        checkResult = null;
    }

    function startCheck() {
        if (!hasPaymentFile()) {
            resetCheck();
            return null;
        }
        var key = currentFileKey();
        if (checkPromise && checkKey === key) return checkPromise;
        checkKey = key;
        checkResult = null;
        var data = new FormData();
        data.append('payment_proof', paymentInput.files[0]);
        checkPromise = fetch(validateUrl, {
            method: 'POST',
            body: data,
            credentials: 'same-origin',
        }).then(parseValidateResponse).catch(function () {
            return { httpOk: false, payload: { ok: true, skipped: true } };
        }).then(function (result) {
            if (checkKey === key) checkResult = result;
            return result;
        });
        return checkPromise;
    }

    function submitForm() {
        hideValidateOverlay();
        busy = false;
        if (submitBtn) {
            submitBtn.disabled = false;
            submitBtn.removeAttribute('aria-busy');
        }
        // requestSubmit() does nothing while the click's own submit event is
        // still running. The check is often already finished by then, so the
        // real submit has to wait until that event ends.
        window.setTimeout(function () {
            bypass = true;
            if (form.requestSubmit) {
                form.requestSubmit();
            } else {
                if (window.acLockRegistrationSubmit) window.acLockRegistrationSubmit();
                form.submit();
            }
            bypass = false;
            if (!document.getElementById('regSubmitLock')) unlockValidateUi();
        }, 0);
    }

    function applyCheckResult(result) {
        var payload = (result && result.payload) || {};
        if (payload && payload.ok) {
            submitForm();
            return;
        }
        hideValidateOverlay();
        unlockValidateUi();
        showProofError((payload && payload.error) || INVALID_MSG);
    }

    function validateThenSubmit() {
        if (busy) return;
        if (!hasPaymentFile()) {
            submitForm();
            return;
        }
        busy = true;
        clearProofError();
        setSubmitLabel(CHECKING_LABEL);
        if (submitBtn) {
            submitBtn.setAttribute('aria-busy', 'true');
            submitBtn.disabled = true;
        }

        showValidateOverlay();
        var key = currentFileKey();
        if (checkResult && checkKey === key) {
            applyCheckResult(checkResult);
            return;
        }

        startCheck().then(function (result) {
            applyCheckResult(result);
        }).catch(function () {
            submitForm();
        });
    }

    function showValidateOverlay() {
        if (document.getElementById('regAiProofLock')) return;
        var style = document.getElementById('regAiProofLockStyle');
        if (!style) {
            style = document.createElement('style');
            style.id = 'regAiProofLockStyle';
            style.textContent = ''
                + '#regAiProofLock{position:fixed;inset:0;z-index:2147483000;display:flex;'
                + 'align-items:center;justify-content:center;background:rgba(8,14,28,.72);padding:24px;}'
                + '#regAiProofLock .reg-lock-card{max-width:360px;width:100%;background:#fff;color:#142033;'
                + 'border-radius:16px;padding:28px 24px;text-align:center;box-shadow:0 18px 50px rgba(0,0,0,.35);}'
                + '#regAiProofLock strong{display:block;font-size:1.1rem;margin-top:14px;}'
                + '#regAiProofLock p{margin:.45rem 0 0;font-size:.92rem;line-height:1.4;color:#3d4d66;}'
                + '#regAiProofLock .reg-lock-spin{width:42px;height:42px;margin:0 auto;border-radius:50%;'
                + 'border:3px solid #d5deea;border-top-color:#1565c0;animation:regAiProofSpin .7s linear infinite;}'
                + '@keyframes regAiProofSpin{to{transform:rotate(360deg)}}';
            document.head.appendChild(style);
        }
        var lock = document.createElement('div');
        lock.id = 'regAiProofLock';
        lock.setAttribute('role', 'alert');
        lock.setAttribute('aria-live', 'assertive');
        lock.innerHTML = '<div class="reg-lock-card"><div class="reg-lock-spin"></div>'
            + '<strong>Checking payment screenshot</strong>'
            + '<p>AI is verifying that this looks like a valid payment proof.</p></div>';
        document.body.appendChild(lock);
    }

    function hideValidateOverlay() {
        var lock = document.getElementById('regAiProofLock');
        if (lock && lock.parentNode) lock.parentNode.removeChild(lock);
    }

    form.addEventListener('submit', function (e) {
        if (bypass) return;
        if (!hasPaymentFile()) return;
        e.preventDefault();
        e.stopPropagation();
        e.stopImmediatePropagation();
        validateThenSubmit();
    }, true);

    if (paymentInput) {
        paymentInput.addEventListener('change', function () {
            syncSubmitLabel();
            startCheck();
        });
    }
    var clearBtn = document.getElementById('paymentClearBtn');
    if (clearBtn) {
        clearBtn.addEventListener('click', function () {
            setTimeout(function () {
                resetCheck();
                syncSubmitLabel();
            }, 0);
        });
    }
    form.addEventListener('reset', function () {
        setTimeout(function () {
            resetCheck();
            syncSubmitLabel();
        }, 0);
    });

    syncSubmitLabel();
})();
