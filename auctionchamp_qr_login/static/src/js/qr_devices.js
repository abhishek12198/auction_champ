(function () {
    'use strict';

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
                throw new Error((payload.error.data && payload.error.data.message) || payload.error.message || 'failed');
            }
            return payload.result;
        });
    }

    function bindRevoke() {
        document.querySelectorAll('.ac-device-revoke').forEach(function (btn) {
            btn.addEventListener('click', function () {
                var id = parseInt(btn.getAttribute('data-device-id'), 10);
                if (!id) return;
                if (!window.confirm('Revoke this device and end its session?')) return;
                jsonRpc('/auction/security/devices/revoke', {device_id: id})
                    .then(function (res) {
                        if (res && res.error) {
                            window.alert(res.error);
                            return;
                        }
                        window.location.reload();
                    })
                    .catch(function () {
                        window.alert('Could not revoke device.');
                    });
            });
        });
    }

    var others = document.getElementById('acLogoutOthers');
    if (others) {
        others.addEventListener('click', function () {
            if (!window.confirm('Sign out all other devices?')) return;
            jsonRpc('/auction/security/devices/logout_others', {})
                .then(function () { window.location.reload(); })
                .catch(function () { window.alert('Could not logout other devices.'); });
        });
    }

    var all = document.getElementById('acLogoutAll');
    if (all) {
        all.addEventListener('click', function () {
            if (!window.confirm('Sign out all other devices and invalidate old sessions?')) return;
            jsonRpc('/auction/security/devices/logout_all', {})
                .then(function () { window.location.reload(); })
                .catch(function () { window.alert('Could not logout devices.'); });
        });
    }

    bindRevoke();
})();
