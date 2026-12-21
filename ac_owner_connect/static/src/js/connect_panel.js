/* Auction floor chat. Audio meetings are handled by meeting_app.js. */
(function () {
    var root = document.getElementById('acConnect');
    if (!root) return;
    var tournamentId = parseInt(root.getAttribute('data-tournament-id') || '0', 10);
    var variant = root.getAttribute('data-variant') || 'dock';

    var statusEl = document.getElementById('acConnectStatus');
    var openBtn = document.getElementById('acConnectOpen');
    var endBtn = document.getElementById('acConnectEnd');
    var rosterEl = document.getElementById('acConnectRoster');
    var logEl = document.getElementById('acConnectLog');
    var formEl = document.getElementById('acConnectForm');
    var inputEl = document.getElementById('acConnectInput');
    if (!statusEl || !rosterEl || !logEl || !formEl || !inputEl) return;

    var state = {role: '', floor: 'none'};
    var lastMessageId = 0;
    var seenSig = '';

    function rpc(path, params) {
        return fetch(path, {
            method: 'POST',
            credentials: 'same-origin',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({
                jsonrpc: '2.0',
                method: 'call',
                id: 1,
                params: params || {},
            }),
        }).then(function (response) {
            if (!response.ok) {
                var error = new Error('http');
                error.status = response.status;
                throw error;
            }
            return response.json();
        }).then(function (payload) {
            if (!payload || payload.error) {
                throw new Error('rpc');
            }
            return payload.result || {};
        });
    }

    function setStatus(text) {
        statusEl.textContent = text;
    }

    function paintActions() {
        var open = state.floor === 'open';
        if (openBtn) openBtn.hidden = !(state.role === 'auctioneer' && !open);
        if (endBtn) endBtn.hidden = !(state.role === 'auctioneer' && open);
        inputEl.disabled = false;
        inputEl.readOnly = false;
    }

    function paintRoster(rows) {
        var sig = (rows || []).map(function (row) {
            return row.user_id + (row.online ? '1' : '0');
        }).join(',');
        if (sig === rosterEl.getAttribute('data-sig')) return;
        rosterEl.setAttribute('data-sig', sig);
        rosterEl.textContent = '';
        (rows || []).forEach(function (row) {
            var chip = document.createElement('span');
            chip.className = 'ac-connect-person' + (row.online ? ' is-on' : '');
            chip.textContent = row.name || 'User';
            rosterEl.appendChild(chip);
        });
    }

    function appendMessages(rows) {
        (rows || []).forEach(function (row) {
            if (!row || !row.id || row.id <= lastMessageId) return;
            var line = document.createElement('p');
            line.className = 'ac-connect-line';
            var who = document.createElement('strong');
            who.textContent = row.author || 'Floor';
            var body = document.createElement('span');
            body.textContent = row.body || '';
            line.appendChild(who);
            line.appendChild(body);
            logEl.appendChild(line);
            lastMessageId = row.id;
        });
        if (rows && rows.length) {
            logEl.scrollTop = logEl.scrollHeight;
        }
    }

    function ensureOpen() {
        if (state.floor === 'open') return Promise.resolve(true);
        if (!tournamentId) {
            setStatus('No auction is open on this console.');
            return Promise.resolve(false);
        }
        return rpc('/auction/connect/open', {tournament_id: tournamentId}).then(function (next) {
            applyState(next);
            if (next && next.error) setStatus(next.error);
            return state.floor === 'open';
        }).catch(function (err) {
            if (err && err.status === 404) {
                setStatus('Chat is not available for this login.');
            } else {
                setStatus('Could not open the chat.');
            }
            return false;
        });
    }

    function applyState(next) {
        var was = state.floor;
        state.role = next.role || '';
        state.floor = next.state || 'none';
        if (state.floor === 'open' && was !== 'open') {
            heartbeat();
        }
        paintRoster(next.roster || []);
        paintActions();
        if (state.floor === 'open') {
            setStatus('Chat is open');
            return;
        }
        if (state.floor === 'closed') {
            setStatus('Chat is closed');
            return;
        }
        setStatus(state.role === 'auctioneer' ? 'Chat is closed' : 'Waiting for the floor chat');
    }

    function pollState() {
        if (!tournamentId) return;
        rpc('/auction/connect/state', {tournament_id: tournamentId}).then(applyState).catch(function (err) {
            if (err && err.status === 404) {
                setStatus('Chat is not available for this login.');
            }
        });
    }

    function pollMessages() {
        if (state.floor !== 'open') return;
        rpc('/auction/connect/messages', {
            tournament_id: tournamentId,
            after_id: lastMessageId,
        }).then(function (result) {
            var rows = (result && result.messages) || [];
            var sig = rows.map(function (row) { return row.id; }).join(',');
            if (!sig || sig === seenSig) return;
            seenSig = sig;
            appendMessages(rows);
        }).catch(function () {});
    }

    function heartbeat() {
        if (state.floor !== 'open') return;
        rpc('/auction/connect/heartbeat', {tournament_id: tournamentId}).catch(function () {});
    }

    if (openBtn) {
        openBtn.addEventListener('click', function () {
            openBtn.disabled = true;
            rpc('/auction/connect/open', {tournament_id: tournamentId}).then(applyState).catch(function () {
                setStatus('Could not open the chat.');
            }).then(function () {
                openBtn.disabled = false;
            });
        });
    }

    if (endBtn) {
        endBtn.addEventListener('click', function () {
            rpc('/auction/connect/close', {tournament_id: tournamentId}).then(applyState).catch(function () {});
        });
    }

    formEl.addEventListener('submit', function (event) {
        event.preventDefault();
        var text = (inputEl.value || '').trim();
        if (!text) return;
        ensureOpen().then(function (ready) {
            if (!ready) return null;
            return rpc('/auction/connect/message', {
                tournament_id: tournamentId,
                body: text,
            });
        }).then(function (result) {
            if (!result) return;
            if (result.ok && result.message) {
                inputEl.value = '';
                appendMessages([result.message]);
            } else if (result.error) {
                setStatus(result.error);
            }
        }).catch(function () {
            setStatus('Message was not sent.');
        });
    });

    var launcher = document.getElementById('acConnectLauncher');
    if (launcher) {
        launcher.addEventListener('click', function () {
            root.classList.toggle('is-open');
        });
    }

    if (variant === 'tab' && window.ocSwitchTab) {
        var originalSwitch = window.ocSwitchTab;
        window.ocSwitchTab = function (tab, btn) {
            originalSwitch(tab, btn);
            var floorPane = document.getElementById('ocTabFloor');
            var floorBtn = document.getElementById('ocBtnFloor');
            if (tab === 'floor') {
                if (floorPane) floorPane.classList.add('oc-tab-active');
                if (floorBtn) floorBtn.classList.add('oc-tab-btn-active');
            } else if (floorPane) {
                floorPane.classList.remove('oc-tab-active');
                if (floorBtn) floorBtn.classList.remove('oc-tab-btn-active');
            }
        };
    }

    window.acConnectOpenFloor = function (btn) {
        var floorBtn = btn || document.getElementById('ocBtnFloor');
        if (window.ocSwitchTab) {
            window.ocSwitchTab('floor', floorBtn);
            return;
        }
        var floorPane = document.getElementById('ocTabFloor');
        document.querySelectorAll('.oc-tab-pane').forEach(function (pane) {
            pane.classList.remove('oc-tab-active');
        });
        document.querySelectorAll('.oc-tab-btn').forEach(function (tab) {
            tab.classList.remove('oc-tab-btn-active');
        });
        if (floorPane) floorPane.classList.add('oc-tab-active');
        if (floorBtn) floorBtn.classList.add('oc-tab-btn-active');
    };

    pollState();
    setInterval(pollState, 4000);
    setInterval(pollMessages, 3000);
    setInterval(heartbeat, 10000);
})();
