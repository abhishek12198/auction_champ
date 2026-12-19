/* global QRCode */
(function () {
    'use strict';

    var POLL_MS = 2000;
    var state = {
        mode: 'password',
        publicId: null,
        expiresAt: null,
        ttl: 90,
        timerId: null,
        pollId: null,
        handoff: null,
        login: null,
        redirect: '/web',
        busy: false,
    };

    function $(id) {
        return document.getElementById(id);
    }

    function jsonRpc(url, params) {
        return fetch(url, {
            method: 'POST',
            credentials: 'same-origin',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({
                jsonrpc: '2.0',
                method: 'call',
                params: params || {},
                id: Date.now(),
            }),
        }).then(function (r) { return r.json(); }).then(function (payload) {
            if (payload.error) {
                throw new Error((payload.error.data && payload.error.data.message) || payload.error.message || 'request_failed');
            }
            return payload.result;
        });
    }

    function setStatus(text, kind) {
        var el = $('acQrStatus');
        if (!el) return;
        el.textContent = text;
        el.classList.remove('is-success', 'is-error');
        if (kind === 'success') el.classList.add('is-success');
        if (kind === 'error') el.classList.add('is-error');
    }

    function setLoading(on) {
        var el = $('acQrLoading');
        if (!el) return;
        el.classList.toggle('is-hidden', !on);
    }

    function drawQr(text) {
        var canvas = $('acQrCanvas');
        if (!canvas || typeof QRCode === 'undefined') return;
        // Clear
        var ctx = canvas.getContext('2d');
        ctx.fillStyle = '#ffffff';
        ctx.fillRect(0, 0, canvas.width, canvas.height);
        QRCode.toCanvas(canvas, text, {
            width: 220,
            margin: 2,
            color: {dark: '#0d1b2a', light: '#ffffff'},
            errorCorrectionLevel: 'M',
        }, function (err) {
            if (err) {
                setStatus('Could not render QR code.', 'error');
            }
        });
    }

    function stopTimers() {
        if (state.timerId) {
            clearInterval(state.timerId);
            state.timerId = null;
        }
        if (state.pollId) {
            clearInterval(state.pollId);
            state.pollId = null;
        }
    }

    function updateTimer() {
        var timer = $('acQrTimer');
        var num = $('acQrSeconds');
        var ring = $('acQrRing');
        var expiry = $('acQrExpiry');
        if (!state.expiresAt) return;
        var left = Math.max(0, Math.ceil((state.expiresAt - Date.now()) / 1000));
        if (num) num.textContent = String(left);
        if (ring && state.ttl) {
            var pct = Math.max(0, Math.min(100, (left / state.ttl) * 100));
            ring.setAttribute('stroke-dasharray', pct.toFixed(1) + ', 100');
        }
        if (timer) {
            timer.classList.toggle('is-expiring', left <= 20 && left > 0);
            timer.classList.toggle('is-expired', left === 0);
        }
        if (expiry && state.expiresAt) {
            expiry.textContent = 'Expires at ' + new Date(state.expiresAt).toLocaleTimeString();
        }
        if (left === 0) {
            // Keep polling: the server is the authority, and approval extends
            // the handoff window after the original QR countdown ends.
            setStatus('Waiting for approval… If this code expired, tap Refresh QR.');
        }
    }

    function startTimers() {
        stopTimers();
        updateTimer();
        state.timerId = setInterval(updateTimer, 250);
        state.pollId = setInterval(pollStatus, POLL_MS);
    }

    function pollStatus() {
        if (!state.publicId || state.busy) return;
        fetch('/auction/qr/status/' + encodeURIComponent(state.publicId), {
            credentials: 'same-origin',
            cache: 'no-store',
            headers: {'Accept': 'application/json'},
        })
            .then(function (r) {
                if (!r.ok) {
                    throw new Error('status_http_' + r.status);
                }
                return r.json();
            })
            .then(function (data) {
                if (!data || !data.status) return;
                if (data.status === 'pending') {
                    setStatus('Open Auction Champ on your mobile and scan this QR code.');
                } else if (data.status === 'scanned') {
                    setStatus('QR code scanned. Please approve the login request on your mobile.');
                } else if (data.status === 'approved') {
                    setStatus('Authentication successful. Redirecting to Auction Champ...', 'success');
                    if (data.handoff && data.login) {
                        completeLogin(data.login, data.handoff);
                    }
                } else if (data.status === 'rejected') {
                    stopTimers();
                    setStatus('Login request rejected.', 'error');
                } else if (data.status === 'expired') {
                    stopTimers();
                    setStatus('This QR code has expired. Generate a new code to continue.', 'error');
                } else if (data.status === 'completed') {
                    stopTimers();
                    setStatus('Authentication successful. Redirecting to Auction Champ...', 'success');
                    window.location.href = state.redirect || '/web';
                } else if (data.status === 'invalid') {
                    stopTimers();
                    setStatus('This QR session is no longer valid.', 'error');
                }
            })
            .catch(function () {
                setStatus('Could not check login status. Retrying…');
            });
    }

    function completeLogin(login, handoff) {
        if (state.busy) return;
        state.busy = true;
        stopTimers();
        var loader = $('acLoginLoader');
        var loaderMsg = $('acLoginLoaderMsg');
        if (loader) {
            loader.classList.add('is-on');
            loader.setAttribute('aria-hidden', 'false');
        }
        if (loaderMsg) loaderMsg.textContent = 'Authentication successful. Redirecting…';

        jsonRpc('/auction/qr/complete', {
            public_id: state.publicId,
            handoff: handoff,
            login: login,
            redirect: state.redirect,
        }).then(function (result) {
            if (result && result.redirect) {
                window.location.href = result.redirect;
                return;
            }
            state.busy = false;
            setStatus('Login could not be completed. Please refresh the QR code.', 'error');
            if (loader) {
                loader.classList.remove('is-on');
                loader.setAttribute('aria-hidden', 'true');
            }
        }).catch(function () {
            state.busy = false;
            setStatus('Login could not be completed. Please refresh the QR code.', 'error');
            if (loader) {
                loader.classList.remove('is-on');
                loader.setAttribute('aria-hidden', 'true');
            }
        });
    }

    function createQr() {
        if (state.busy) return;
        setLoading(true);
        setStatus('Open Auction Champ on your mobile and scan this QR code.');
        var redirectEl = $('acQrRedirect');
        state.redirect = (redirectEl && redirectEl.value) || '/web';

        jsonRpc('/auction/qr/create', {redirect: state.redirect})
            .then(function (data) {
                setLoading(false);
                if (!data || data.error) {
                    setStatus(data && data.error ? String(data.error) : 'Could not create QR session.', 'error');
                    return;
                }
                state.publicId = data.public_id;
                state.ttl = data.ttl_seconds || 90;
                // Prefer server TTL to avoid timezone skew on expires_at strings
                state.expiresAt = Date.now() + state.ttl * 1000;
                drawQr(data.auth_url);
                startTimers();
            })
            .catch(function () {
                setLoading(false);
                setStatus('Could not create QR session.', 'error');
            });
    }

    function setMode(mode) {
        state.mode = mode;
        var tabs = document.querySelectorAll('.ac-qr-mode-tab');
        tabs.forEach(function (tab) {
            var active = tab.getAttribute('data-ac-login-mode') === mode;
            tab.classList.toggle('is-active', active);
            tab.setAttribute('aria-selected', active ? 'true' : 'false');
        });
        var form = $('acLoginForm');
        var panel = $('acQrPanel');
        if (form) form.hidden = mode === 'qr';
        if (panel) panel.hidden = mode !== 'qr';
        if (mode === 'qr') {
            createQr();
        } else {
            stopTimers();
        }
    }

    function bind() {
        if (!$('acQrPanel')) return;
        document.querySelectorAll('.ac-qr-mode-tab').forEach(function (tab) {
            tab.addEventListener('click', function () {
                setMode(tab.getAttribute('data-ac-login-mode') || 'password');
            });
        });
        var refresh = $('acQrRefresh');
        if (refresh) {
            refresh.addEventListener('click', function () {
                createQr();
            });
        }
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', bind);
    } else {
        bind();
    }
})();
