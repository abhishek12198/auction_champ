/* global Html5Qrcode */
(function () {
    'use strict';

    var msg = document.getElementById('acQrScannerMsg');
    var holder = document.getElementById('acQrScanner');
    var startBtn = document.getElementById('acQrStartCamera');
    var fileInput = document.getElementById('acQrFile');

    function ensureControls() {
        if (!holder || !holder.parentNode) return;
        if (!startBtn) {
            startBtn = document.createElement('button');
            startBtn.type = 'button';
            startBtn.id = 'acQrStartCamera';
            startBtn.className = 'ac-login-submit';
            startBtn.textContent = 'Start camera';
            holder.parentNode.insertBefore(startBtn, msg ? msg.nextSibling : holder.nextSibling);
        }
        if (!fileInput) {
            var label = document.createElement('label');
            label.className = 'ac-qr-file-label';
            label.setAttribute('for', 'acQrFile');
            label.textContent = 'Or choose a QR photo';
            fileInput = document.createElement('input');
            fileInput.type = 'file';
            fileInput.id = 'acQrFile';
            fileInput.accept = 'image/*';
            fileInput.setAttribute('capture', 'environment');
            fileInput.className = 'ac-qr-file';
            startBtn.parentNode.insertBefore(label, startBtn.nextSibling);
            label.parentNode.insertBefore(fileInput, label.nextSibling);
        }
    }
    var scanned = false;
    var starting = false;
    var scanner = null;

    function setMsg(text, isError) {
        if (!msg) return;
        msg.textContent = text;
        msg.classList.toggle('ac-sec-error', !!isError);
    }

    function errName(err) {
        if (!err) return '';
        if (typeof err === 'string') return err;
        return err.name || err.message || String(err);
    }

    function explainError(err) {
        var name = errName(err);
        var text = (err && err.message) ? String(err.message) : name;
        var combined = (name + ' ' + text).toLowerCase();

        if (!window.isSecureContext) {
            return 'Camera needs a secure page. Open Auction Champ with HTTPS and try again.';
        }
        if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
            return 'This browser cannot open the camera. Use the phone camera app, or pick a QR photo below.';
        }
        if (combined.indexOf('notallowed') !== -1 || combined.indexOf('permission') !== -1) {
            return 'Camera access was blocked. Allow camera for this site in the browser settings, then tap Start camera.';
        }
        if (combined.indexOf('notfound') !== -1 || combined.indexOf('no camera') !== -1) {
            return 'No camera was found. Scan with the phone camera app, or pick a QR photo below.';
        }
        if (combined.indexOf('notreadable') !== -1 || combined.indexOf('trackstart') !== -1) {
            return 'The camera is busy in another app. Close it, then tap Start camera.';
        }
        if (combined.indexOf('overconstrained') !== -1 || combined.indexOf('facing') !== -1) {
            return 'Could not open the rear camera. Tap Start camera to try again.';
        }
        return 'Could not start the camera (' + (name || 'unknown') + '). Tap Start camera, or scan with the phone camera app.';
    }

    function loginConfirmUrl(decoded) {
        var raw = (decoded || '').trim();
        if (!raw) {
            return '';
        }
        try {
            // The laptop QR may encode www or the bare domain. Stay on the
            // origin where this phone is already signed in so the session
            // cookie is sent and the scan does not look like a logout.
            var parsed = new URL(raw, window.location.origin);
            if (parsed.pathname.indexOf('/auction/qr/auth/') !== 0) {
                return '';
            }
            return window.location.origin + parsed.pathname + parsed.search;
        } catch (e) {
            return '';
        }
    }

    function isLoginQr(decoded) {
        return !!loginConfirmUrl(decoded);
    }

    function openLoginUrl(decoded) {
        var url = loginConfirmUrl(decoded);
        if (!url) {
            setMsg('That QR code is not an Auction Champ login code.', true);
            return;
        }
        scanned = true;
        setMsg('QR code recognized. Opening confirmation…');
        var go = function () { window.location.href = url; };
        if (scanner && scanner.isScanning) {
            scanner.stop().then(go).catch(go);
        } else {
            go();
        }
    }

    function scanConfig() {
        return {
            fps: 10,
            qrbox: function (viewW, viewH) {
                var edge = Math.floor(Math.min(viewW, viewH) * 0.72);
                edge = Math.max(140, Math.min(edge, 280));
                return {width: edge, height: edge};
            },
            aspectRatio: 1.0,
            disableFlip: false,
        };
    }

    function ensureScanner() {
        if (!scanner) {
            scanner = new Html5Qrcode('acQrScanner');
        }
        return scanner;
    }

    function stopScanner() {
        if (!scanner || !scanner.isScanning) {
            return Promise.resolve();
        }
        return scanner.stop().catch(function () { /* already stopped */ });
    }

    function startWith(cameraIdOrConfig) {
        return stopScanner().then(function () {
            return ensureScanner().start(
                cameraIdOrConfig,
                scanConfig(),
                openLoginUrl,
                function () { /* ignore per-frame miss */ }
            );
        });
    }

    function pickRearCamera(cameras) {
        if (!cameras || !cameras.length) return null;
        var i;
        for (i = 0; i < cameras.length; i++) {
            var label = (cameras[i].label || '').toLowerCase();
            if (label.indexOf('back') !== -1 || label.indexOf('rear') !== -1 ||
                    label.indexOf('environment') !== -1) {
                return cameras[i].id;
            }
        }
        return cameras[cameras.length - 1].id;
    }

    function startCamera() {
        if (starting || scanned) return Promise.resolve();
        if (typeof Html5Qrcode === 'undefined') {
            setMsg('QR scanner library failed to load. Refresh the page.', true);
            return Promise.resolve();
        }
        if (!window.isSecureContext) {
            setMsg(explainError({name: 'InsecureContext'}), true);
            return Promise.resolve();
        }

        starting = true;
        if (startBtn) startBtn.disabled = true;
        setMsg('Starting camera… Allow camera access if the browser asks.');

        return startWith({facingMode: 'environment'})
            .catch(function () {
                return startWith({facingMode: 'user'});
            })
            .catch(function () {
                return Html5Qrcode.getCameras().then(function (cameras) {
                    var id = pickRearCamera(cameras);
                    if (!id) {
                        throw new Error('No camera found');
                    }
                    return startWith(id);
                });
            })
            .then(function () {
                setMsg('Align the QR code inside the frame.');
                if (startBtn) startBtn.hidden = true;
            })
            .catch(function (err) {
                setMsg(explainError(err), true);
                if (startBtn) {
                    startBtn.hidden = false;
                    startBtn.disabled = false;
                }
            })
            .then(function () {
                starting = false;
            });
    }

    function onFileChange(ev) {
        var file = ev.target.files && ev.target.files[0];
        if (!file) return;
        setMsg('Reading QR photo…');
        stopScanner().then(function () {
            return ensureScanner().scanFile(file, true);
        }).then(function (decoded) {
            openLoginUrl(decoded);
        }).catch(function () {
            setMsg('Could not read a login QR from that photo. Try a clearer picture.', true);
        });
    }

    if (!holder) {
        setMsg('Scanner area is missing. Refresh the page.', true);
        return;
    }

    ensureControls();

    if (startBtn) {
        startBtn.addEventListener('click', function () {
            startCamera();
        });
    }
    if (fileInput) {
        fileInput.addEventListener('change', onFileChange);
    }

    // Auto-start is blocked on many phones until a tap; try once, then wait.
    startCamera();
})();
