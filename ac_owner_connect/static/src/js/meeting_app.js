/* LiveKit audio meeting rooms for the owner console and Player Showcase.
   The SDK is loaded only when a meeting UI is present. Camera access is never requested. */
(function () {
    var root = document.getElementById('acMeet');
    if (!root) return;

    var launchEl = document.getElementById('acMeetLaunch');
    var closeEl = document.getElementById('acMeetClose');
    function placeDisplayDock() {
        if (!root.classList.contains('ac-meet--display')) return;
        var header = document.querySelector('.hud-header, .mq-header, .ar-head, .ty-header, header');
        var top = header ? Math.round(header.getBoundingClientRect().bottom + 8) : 96;
        root.style.top = top + 'px';
        if (miniEl) miniEl.style.top = top + 'px';
    }
    function setDockOpen(open) {
        if (!root.classList.contains('ac-meet--display')) return;
        root.classList.toggle('is-open', !!open);
        if (launchEl) launchEl.setAttribute('aria-expanded', open ? 'true' : 'false');
        placeDisplayDock();
        if (miniEl && state && state.joined) miniEl.hidden = !!open;
    }
    if (launchEl) {
        launchEl.addEventListener('click', function () {
            setDockOpen(!root.classList.contains('is-open'));
        });
    }
    if (closeEl) {
        closeEl.addEventListener('click', function () { setDockOpen(false); });
    }
    window.addEventListener('resize', placeDisplayDock);

    var tournamentId = parseInt(root.getAttribute('data-tournament-id') || '0', 10);
    var variant = root.getAttribute('data-variant') || 'owner';
    var dashEl = document.getElementById('acMeetDash');
    var liveEl = document.getElementById('acMeetLive');
    var statusEl = document.getElementById('acMeetStatus');
    var miniEl = document.getElementById('acMeetMini');
    var SDK_URL = '/ac_owner_connect/static/src/lib/livekit-client.umd.min.js?v=7';
    placeDisplayDock();

    var state = {
        role: '',
        configured: false,
        meetings: [],
        displayName: '',
        meeting: null,
        participants: [],
        owners: [],
        ownersMeetingId: 0,
        joined: false,
        muted: true,
        handRaised: false,
        canPublish: false,
        connection: 'idle',
        startedAt: 0,
        speakerIds: {},
        notice: '',
    };
    var room = null;
    var durationTimer = null;
    var dashTimer = null;
    var localAudio = [];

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
        if (statusEl) statusEl.textContent = text;
    }

    function friendlyError(err, fallback) {
        if (err && err.status === 404) return 'This meeting is not available for this login.';
        return fallback;
    }

    function loadSdk() {
        if (window.LivekitClient) return Promise.resolve();
        return new Promise(function (resolve, reject) {
            var script = document.createElement('script');
            script.src = SDK_URL;
            script.async = true;
            script.onload = function () { resolve(); };
            script.onerror = function () { reject(new Error('sdk')); };
            document.head.appendChild(script);
        });
    }

    function parseMeta(participant) {
        try {
            return JSON.parse((participant && participant.metadata) || '{}') || {};
        } catch (err) {
            return {};
        }
    }

    function microphoneBlockReason() {
        if (!window.isSecureContext) {
            return 'This phone needs HTTPS to use the microphone. Open the auction with https:// and try again.';
        }
        if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
            return 'This browser cannot use the microphone.';
        }
        return '';
    }

    function micErrorMessage(err) {
        var name = (err && (err.name || err.message)) || '';
        if (/HTTPS|secure page|cannot use the microphone/i.test(name)) {
            return err.message || name;
        }
        if (/NotAllowed|Permission/i.test(name)) {
            return 'Microphone permission was denied. Allow the microphone to speak.';
        }
        if (/NotFound|DevicesNotFound|no microphone/i.test(name)) {
            return 'No microphone device is available.';
        }
        if (/NotReadable|TrackStart|AbortError/i.test(name)) {
            return 'The microphone is busy. Close other apps using it and try again.';
        }
        return 'The microphone could not be started.';
    }

    function prepareMicrophone() {
        var blocked = microphoneBlockReason();
        if (blocked) return Promise.resolve(blocked);
        return navigator.mediaDevices.getUserMedia({audio: true, video: false}).then(function (stream) {
            stream.getTracks().forEach(function (track) { track.stop(); });
            return '';
        }).catch(function (err) {
            return micErrorMessage(err);
        });
    }

    function unlockPlayback() {
        localAudio.forEach(function (node) {
            if (node && node.play) {
                var playing = node.play();
                if (playing && playing.catch) playing.catch(function () {});
            }
        });
        if (room && typeof room.startAudio === 'function') {
            return room.startAudio().catch(function () {});
        }
        return Promise.resolve();
    }

    function setLocalMicrophone(enabled) {
        if (!room) return Promise.resolve();
        return room.localParticipant.setMicrophoneEnabled(enabled).catch(function (err) {
            if (!enabled) throw err;
            return room.localParticipant.setMicrophoneEnabled(true, {
                echoCancellation: false,
                noiseSuppression: false,
                autoGainControl: false,
            });
        });
    }

    function clearAudio() {
        localAudio.forEach(function (node) {
            try { node.remove(); } catch (err) {}
        });
        localAudio = [];
    }

    function attachTrack(track) {
        if (!track || track.kind !== 'audio') return;
        var el = track.attach();
        el.autoplay = true;
        el.playsInline = true;
        el.setAttribute('playsinline', 'true');
        if (el.play) {
            var playing = el.play();
            if (playing && playing.catch) playing.catch(function () {});
        }
        var sink = document.getElementById('acMeetAudio');
        if (!sink) {
            sink = document.createElement('div');
            sink.id = 'acMeetAudio';
            sink.hidden = true;
            root.appendChild(sink);
        }
        sink.appendChild(el);
        localAudio.push(el);
    }

    function stopDuration() {
        if (durationTimer) {
            clearInterval(durationTimer);
            durationTimer = null;
        }
    }

    function formatDuration() {
        if (!state.startedAt) return '00:00';
        var seconds = Math.max(0, Math.floor((Date.now() - state.startedAt) / 1000));
        var mm = String(Math.floor(seconds / 60)).padStart(2, '0');
        var ss = String(seconds % 60).padStart(2, '0');
        return mm + ':' + ss;
    }

    function rememberJoin(meetingId) {
        try { sessionStorage.setItem('acMeetJoin', String(meetingId || '')); } catch (err) {}
    }

    function rememberedJoin() {
        try { return parseInt(sessionStorage.getItem('acMeetJoin') || '0', 10); } catch (err) { return 0; }
    }

    function meetIcon(name) {
        var paths = {
            mic: '<path d="M12 14a3 3 0 0 0 3-3V6a3 3 0 1 0-6 0v5a3 3 0 0 0 3 3zm5.2-3a5.2 5.2 0 0 1-10.4 0H5a7 7 0 0 0 6 6.92V21h2v-3.08A7 7 0 0 0 19 11h-1.8z"/>',
            micOff: '<path d="M19 11h-1.8a5.2 5.2 0 0 1-.7 2.6l1.3 1.3A7 7 0 0 0 19 11zM4.3 3 3 4.3 8.2 9.5V11a3.8 3.8 0 0 0 5.1 3.55l1.5 1.5A5.1 5.1 0 0 1 6.8 11H5a7 7 0 0 0 6 6.92V21h2v-3.08c.7-.1 1.36-.3 1.97-.58L19.7 21 21 19.7 4.3 3zM12 4a2 2 0 0 1 2 2v.17l-4-4A2 2 0 0 1 12 4z"/>',
            hand: '<path d="M8.2 11.2V6.4a1.4 1.4 0 0 1 2.8 0v3.3h.4V5.2a1.4 1.4 0 1 1 2.8 0v4.5h.4V6.1a1.4 1.4 0 1 1 2.8 0v6.3c0 3.5-2.3 6.1-5.7 6.1-2.4 0-4.2-1-5.5-2.8L4.4 13a1.35 1.35 0 0 1 2.2-1.55l1.6 1.7z"/>',
            leave: '<path d="M12 9c-1.6 0-3.15.25-4.6.72v3.1c0 .4-.23.74-.56.9-1.04.5-1.98 1.16-2.8 1.94a.99.99 0 0 1-1.4-.02L.29 13.3a.98.98 0 0 1-.03-1.4C3.34 8.86 7.46 7 12 7s8.66 1.86 11.74 4.9c.4.38.38 1.02-.03 1.4l-2.35 2.34a.99.99 0 0 1-1.4.02 12.2 12.2 0 0 0-2.8-1.94.98.98 0 0 1-.56-.9v-3.1C15.15 9.25 13.6 9 12 9z"/>',
        };
        return '<svg class="ac-meet-ico" viewBox="0 0 24 24" aria-hidden="true" focusable="false">' +
            (paths[name] || '') + '</svg>';
    }

    function iconButton(opts) {
        return '<button type="button" class="ac-meet-icon-btn' + (opts.cls ? ' ' + opts.cls : '') + '"' +
            (opts.id ? ' id="' + opts.id + '"' : '') +
            (opts.mini ? ' data-mini="' + opts.mini + '"' : '') +
            ' title="' + opts.label + '" aria-label="' + opts.label + '"' +
            (opts.pressed == null ? '' : ' aria-pressed="' + (opts.pressed ? 'true' : 'false') + '"') +
            '>' + meetIcon(opts.icon) + '</button>';
    }

    function paintMini() {
        if (!miniEl) return;
        if (!state.joined) {
            miniEl.hidden = true;
            miniEl.innerHTML = '';
            return;
        }
        miniEl.hidden = root.classList.contains('ac-meet--display') && root.classList.contains('is-open');
        miniEl.innerHTML =
            iconButton({
                mini: 'mute',
                icon: state.muted ? 'micOff' : 'mic',
                label: state.muted ? 'Unmute' : 'Mute',
                pressed: !state.muted,
                cls: state.muted ? 'is-muted' : 'is-live',
            }) +
            iconButton({
                mini: 'leave',
                icon: 'leave',
                label: 'Leave meeting',
                cls: 'is-leave',
            });
        restoreOwnerMiniPos();
    }

    var MINI_POS_KEY = 'acMeetMiniPos';

    function ownerMiniLimits() {
        var tab = document.querySelector('nav.oc-tab-bar');
        var tabH = 0;
        if (tab && getComputedStyle(tab).position === 'fixed' && getComputedStyle(tab).display !== 'none') {
            tabH = Math.round(tab.getBoundingClientRect().height);
        }
        var pad = 8;
        var rect = miniEl.getBoundingClientRect();
        return {
            minLeft: pad,
            minTop: pad,
            maxLeft: Math.max(pad, window.innerWidth - rect.width - pad),
            maxTop: Math.max(pad, window.innerHeight - rect.height - pad - tabH),
        };
    }

    function placeOwnerMini(left, top) {
        if (!miniEl) return;
        var limits = ownerMiniLimits();
        left = Math.min(limits.maxLeft, Math.max(limits.minLeft, left));
        top = Math.min(limits.maxTop, Math.max(limits.minTop, top));
        miniEl.style.left = Math.round(left) + 'px';
        miniEl.style.top = Math.round(top) + 'px';
        miniEl.style.right = 'auto';
        miniEl.style.bottom = 'auto';
        miniEl.classList.add('is-placed');
    }

    function restoreOwnerMiniPos() {
        if (!miniEl || !root.classList.contains('ac-meet--owner') || miniEl.hidden) return;
        var saved = null;
        try { saved = JSON.parse(sessionStorage.getItem(MINI_POS_KEY) || 'null'); } catch (err) { saved = null; }
        if (!saved || typeof saved.left !== 'number' || typeof saved.top !== 'number') return;
        placeOwnerMini(saved.left, saved.top);
    }

    function saveOwnerMiniPos() {
        if (!miniEl) return;
        var rect = miniEl.getBoundingClientRect();
        try {
            sessionStorage.setItem(MINI_POS_KEY, JSON.stringify({
                left: Math.round(rect.left),
                top: Math.round(rect.top),
            }));
        } catch (err) {}
    }

    function enableOwnerMiniDrag() {
        if (!miniEl || !root.classList.contains('ac-meet--owner') || miniEl.getAttribute('data-drag-ready')) return;
        miniEl.setAttribute('data-drag-ready', '1');
        miniEl.setAttribute('title', 'Drag to move');
        var dragging = false;
        var moved = false;
        var startX = 0;
        var startY = 0;
        var originLeft = 0;
        var originTop = 0;

        miniEl.addEventListener('pointerdown', function (event) {
            if (event.pointerType === 'mouse' && event.button !== 0) return;
            var rect = miniEl.getBoundingClientRect();
            dragging = true;
            moved = false;
            startX = event.clientX;
            startY = event.clientY;
            originLeft = rect.left;
            originTop = rect.top;
            miniEl.classList.add('is-dragging');
            try { miniEl.setPointerCapture(event.pointerId); } catch (err) {}
        });

        miniEl.addEventListener('pointermove', function (event) {
            if (!dragging) return;
            var dx = event.clientX - startX;
            var dy = event.clientY - startY;
            if (!moved && (Math.abs(dx) > 5 || Math.abs(dy) > 5)) moved = true;
            if (!moved) return;
            event.preventDefault();
            placeOwnerMini(originLeft + dx, originTop + dy);
        });

        function endDrag() {
            if (!dragging) return;
            dragging = false;
            miniEl.classList.remove('is-dragging');
            if (moved) {
                saveOwnerMiniPos();
                miniEl.setAttribute('data-drag-moved', '1');
                window.setTimeout(function () {
                    miniEl.removeAttribute('data-drag-moved');
                }, 0);
            }
        }

        miniEl.addEventListener('pointerup', endDrag);
        miniEl.addEventListener('pointercancel', endDrag);
        miniEl.addEventListener('click', function (event) {
            if (miniEl.getAttribute('data-drag-moved') !== '1') return;
            miniEl.removeAttribute('data-drag-moved');
            event.preventDefault();
            event.stopPropagation();
        }, true);
        window.addEventListener('resize', function () {
            if (!miniEl || miniEl.hidden || !miniEl.classList.contains('is-placed')) return;
            var rect = miniEl.getBoundingClientRect();
            placeOwnerMini(rect.left, rect.top);
            saveOwnerMiniPos();
        });
    }

    function liveParticipantsFromRoom() {
        if (!room) return [];
        var rows = [];
        var local = room.localParticipant;
        function push(participant, isLocal) {
            var meta = parseMeta(participant);
            var muted = true;
            participant.audioTrackPublications.forEach(function (pub) {
                if (pub && pub.track && !pub.isMuted) muted = false;
                if (pub && pub.isMuted === false && pub.track) muted = false;
                if (pub && !pub.isMuted) muted = false;
            });
            if (isLocal) muted = state.muted;
            rows.push({
                identity: participant.identity,
                name: meta.name || participant.name || participant.identity,
                team: meta.team || '',
                photo: meta.photo || '',
                role: meta.role || '',
                connection_status: 'connected',
                is_muted: muted,
                speaking_permission: !!meta.speaking_permission || !!(participant.permissions && participant.permissions.canPublish),
                hand_raised: !!meta.hand_raised,
                speaking: !!state.speakerIds[participant.identity],
            });
        }
        if (local) push(local, true);
        room.remoteParticipants.forEach(function (participant) {
            push(participant, false);
        });
        return rows;
    }

    function mergeParticipants() {
        var live = liveParticipantsFromRoom();
        if (!live.length) return state.participants;
        var byId = {};
        state.participants.forEach(function (row) { byId[row.identity] = row; });
        return live.map(function (row) {
            var stored = byId[row.identity] || {};
            return {
                identity: row.identity,
                name: row.name || stored.name,
                team: row.team || stored.team,
                photo: row.photo || stored.photo,
                role: row.role || stored.role,
                connection_status: 'connected',
                is_muted: row.is_muted,
                speaking_permission: stored.speaking_permission || row.speaking_permission,
                hand_raised: stored.hand_raised || row.hand_raised,
                speaking: row.speaking,
            };
        });
    }

    function personHtml(row, manage) {
        var photo = row.photo || '';
        var flags = [];
        flags.push(row.connection_status === 'connected' ? 'Connected' : 'Disconnected');
        flags.push(row.is_muted ? 'Muted' : 'Mic on');
        if (row.hand_raised) flags.push('Hand raised');
        if (row.speaking) flags.push('Speaking');
        var html = '<div class="ac-meet-person' + (row.speaking ? ' is-speaking' : '') + (row.hand_raised ? ' is-hand' : '') + '">';
        html += photo ? '<img class="ac-meet-avatar" src="' + photo + '" alt=""/>' : '<span class="ac-meet-avatar"></span>';
        html += '<div><strong>' + escapeHtml(row.name || 'Participant') + '</strong>';
        html += '<span>' + escapeHtml((row.team ? row.team + ' · ' : '') + flags.join(' · ')) + '</span></div>';
        if (manage && row.role !== 'organizer') {
            html += '<div class="ac-meet-person-actions">';
            html += '<button type="button" class="ac-meet-btn" data-act="mute" data-id="' + row.identity + '">Mute</button>';
            html += '<button type="button" class="ac-meet-btn" data-act="unmute" data-id="' + row.identity + '">Ask to unmute</button>';
            if (row.hand_raised) {
                html += '<button type="button" class="ac-meet-btn ac-meet-btn--ok" data-act="approve" data-id="' + row.identity + '">Approve speaking</button>';
                html += '<button type="button" class="ac-meet-btn" data-act="reject" data-id="' + row.identity + '">Reject</button>';
            }
            if (row.speaking_permission) {
                html += '<button type="button" class="ac-meet-btn" data-act="revoke" data-id="' + row.identity + '">Revoke speaking</button>';
            } else {
                html += '<button type="button" class="ac-meet-btn" data-act="grant" data-id="' + row.identity + '">Grant speaking</button>';
            }
            html += '<button type="button" class="ac-meet-btn ac-meet-btn--danger" data-act="remove" data-id="' + row.identity + '">Remove</button>';
            html += '</div>';
        }
        html += '</div>';
        return html;
    }

    function escapeHtml(text) {
        return String(text || '').replace(/[&<>"']/g, function (ch) {
            return ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'})[ch];
        });
    }

    function ownersOnlineCount() {
        return (state.owners || []).filter(function (row) { return row.online; }).length;
    }

    function paintLaunch() {
        if (!launchEl || variant !== 'auctioneer') return;
        var owners = state.owners || [];
        if (!owners.length) {
            launchEl.textContent = 'Meeting';
            return;
        }
        launchEl.innerHTML = 'Meeting <span class="ac-meet-launch-count">' +
            ownersOnlineCount() + '/' + owners.length + '</span>';
    }

    function ownersHtml() {
        if (variant !== 'auctioneer') return '';
        var owners = state.owners || [];
        var online = ownersOnlineCount();
        var html = '<section class="ac-meet-owners" aria-label="Owner attendance">';
        html += '<div class="ac-meet-owners-head"><strong>Owner attendance</strong>';
        html += '<span>' + online + ' of ' + owners.length + ' online</span></div>';
        if (!state.ownersMeetingId) {
            html += '<p class="ac-meet-note">Start a meeting. An owner turns Online after they join it.</p>';
        } else {
            html += '<p class="ac-meet-note">Online means this owner has joined the live meeting.</p>';
        }
        if (!owners.length) {
            html += '<p class="ac-meet-note">No tournament teams are set up yet.</p>';
        }
        owners.forEach(function (row) {
            var detail = row.has_login ? (row.name || 'Owner') : 'No owner login';
            html += '<div class="ac-meet-owner' + (row.online ? ' is-online' : ' is-offline') + '">';
            html += row.photo
                ? '<img class="ac-meet-avatar" src="' + escapeHtml(row.photo) + '" alt=""/>'
                : '<span class="ac-meet-avatar"></span>';
            html += '<div><strong>' + escapeHtml(row.team || row.name || 'Team') + '</strong>';
            html += '<span>' + escapeHtml(detail) + '</span></div>';
            html += '<em>' + (row.online ? 'Online' : 'Offline') + '</em>';
            html += '</div>';
        });
        html += '</section>';
        return html;
    }

    function readCreateForm() {
        var form = document.getElementById('acMeetCreateForm');
        if (!form || form.hidden) return null;
        return {
            name: form.name.value,
            description: form.description.value,
            meeting_type: form.meeting_type.value,
            meeting_mode: form.meeting_mode.value,
            access_mode: form.access_mode.value,
            maximum_participants: form.maximum_participants.value,
            availability: form.availability.value,
        };
    }

    function restoreCreateForm(saved) {
        var form = document.getElementById('acMeetCreateForm');
        if (!form || !saved) return;
        form.hidden = false;
        form.name.value = saved.name || '';
        form.description.value = saved.description || '';
        form.meeting_type.value = saved.meeting_type || 'owners';
        form.meeting_mode.value = saved.meeting_mode || 'open';
        form.access_mode.value = saved.access_mode || 'tournament_owners';
        form.maximum_participants.value = saved.maximum_participants || '25';
        form.availability.value = saved.availability || 'during_auction';
    }

    function paintDash() {
        if (!dashEl) return;
        if (state.joined) {
            dashEl.hidden = true;
            return;
        }
        dashEl.hidden = false;
        liveEl.hidden = true;
        var savedForm = readCreateForm();
        var html = '';
        if (variant === 'auctioneer') {
            html += ownersHtml();
            html += '<button type="button" class="ac-meet-btn" id="acMeetCreateToggle">Create meeting room</button>';
            html += '<form class="ac-meet-form" id="acMeetCreateForm" hidden="hidden">';
            html += '<label>Meeting name</label><input name="name" maxlength="128" required="required"/>';
            html += '<label>Description</label><textarea name="description" maxlength="2000"></textarea>';
            html += '<label>Meeting type</label><select name="meeting_type">';
            html += '<option value="general">General Auction Discussion</option>';
            html += '<option value="owners" selected="selected">Team Owners Meeting</option>';
            html += '<option value="custom">Custom Meeting</option></select>';
            html += '<label>Discussion mode</label><select name="meeting_mode">';
            html += '<option value="open">Open Discussion</option>';
            html += '<option value="controlled">Controlled Discussion</option></select>';
            html += '<label>Access mode</label><select name="access_mode">';
            html += '<option value="tournament_owners">Tournament owners</option>';
            html += '<option value="organizer_only">Organizer only</option></select>';
            html += '<label>Maximum participants</label><input name="maximum_participants" type="number" min="2" max="100" value="25"/>';
            html += '<label>Meeting availability</label><select name="availability">';
            html += '<option value="during_auction">During auction</option>';
            html += '<option value="anytime">Anytime</option></select>';
            html += '<div class="ac-meet-actions"><button type="submit" class="ac-meet-btn">Save meeting</button></div>';
            html += '</form>';
        }
        if (!state.meetings.length) {
            html += '<p class="ac-meet-note">' + (variant === 'auctioneer'
                ? 'No meeting rooms yet. Create one to start audio with the owners.'
                : 'No meeting rooms are available for your team yet.') + '</p>';
        }
        state.meetings.forEach(function (meeting) {
            html += '<article class="ac-meet-card">';
            html += '<h3>' + escapeHtml(meeting.name) + '</h3>';
            html += '<div class="ac-meet-meta">';
            html += '<span class="ac-meet-pill is-' + meeting.state + '">' + escapeHtml(meeting.status) + '</span>';
            html += '<span>' + escapeHtml(meeting.tournament_name) + '</span>';
            html += '<span>Organizer: ' + escapeHtml(meeting.organizer_name || 'Auctioneer') + '</span>';
            html += '<span>' + meeting.connected_participants + ' connected</span>';
            html += '</div>';
            html += '<div class="ac-meet-actions">';
            if (meeting.can_join) {
                html += '<button type="button" class="ac-meet-btn" data-join="' + meeting.id + '">Join meeting</button>';
            }
            if (variant === 'auctioneer') {
                if (meeting.state === 'draft') {
                    html += '<button type="button" class="ac-meet-btn ac-meet-btn--ok" data-start="' + meeting.id + '">Start meeting</button>';
                }
                if (meeting.state === 'live') {
                    html += '<button type="button" class="ac-meet-btn" data-manage="' + meeting.id + '">Manage participants</button>';
                    html += '<button type="button" class="ac-meet-btn ac-meet-btn--danger" data-end="' + meeting.id + '">End meeting</button>';
                }
                if (meeting.state !== 'live') {
                    html += '<button type="button" class="ac-meet-btn ac-meet-btn--danger" data-delete="' + meeting.id + '">Delete meeting</button>';
                }
            }
            html += '</div></article>';
        });
        dashEl.innerHTML = html;
        restoreCreateForm(savedForm);
        if (!state.configured) {
            setStatus('Meeting service is unavailable');
        } else if (variant === 'auctioneer') {
            setStatus('Create, start and control audio rooms');
        } else {
            setStatus(state.meetings.some(function (row) { return row.state === 'live'; })
                ? 'A meeting is live'
                : 'Waiting for the auctioneer to start a meeting');
        }
    }

    function paintLive() {
        if (!liveEl || !state.joined || !state.meeting) return;
        dashEl.hidden = true;
        liveEl.hidden = false;
        setDockOpen(true);
        var people = mergeParticipants();
        var html = '<div class="ac-meet-hero">';
        html += '<img class="ac-meet-avatar" src="' + escapeHtml((state.meeting && state.photo) || '') + '" alt=""/>';
        html += '<div><h3>' + escapeHtml(state.meeting.name) + '</h3>';
        html += '<div class="ac-meet-meta"><span>' + escapeHtml(state.meeting.tournament_name) + '</span>';
        html += '<span>' + escapeHtml(state.connection) + '</span>';
        html += '<span id="acMeetDuration">' + formatDuration() + '</span>';
        html += '<span>' + (state.muted ? 'Microphone muted' : 'Microphone on') + '</span></div></div></div>';
        if (state.notice) html += '<p class="ac-meet-note">' + escapeHtml(state.notice) + '</p>';
        html += '<div class="ac-meet-controls ac-meet-controls--call">';
        html += iconButton({
            id: 'acMeetMuteBtn',
            icon: state.muted ? 'micOff' : 'mic',
            label: state.muted ? 'Unmute' : 'Mute',
            pressed: !state.muted,
            cls: state.muted ? 'is-muted' : 'is-live',
        });
        if (variant === 'owner') {
            html += iconButton({
                id: 'acMeetHandBtn',
                icon: 'hand',
                label: state.handRaised ? 'Lower hand' : 'Raise hand',
                pressed: !!state.handRaised,
                cls: state.handRaised ? 'is-hand' : '',
            });
        }
        html += iconButton({
            id: 'acMeetLeaveBtn',
            icon: 'leave',
            label: 'Leave meeting',
            cls: 'is-leave',
        });
        html += '</div>';
        if (variant === 'auctioneer') {
            html += '<div class="ac-meet-controls">';
            html += '<button type="button" class="ac-meet-btn" id="acMeetMuteAll">Mute all</button>';
            html += '<button type="button" class="ac-meet-btn" id="acMeetModeBtn">' +
                (state.meeting.meeting_mode === 'controlled' ? 'Switch to open discussion' : 'Switch to controlled discussion') +
                '</button>';
            html += '<button type="button" class="ac-meet-btn ac-meet-btn--danger" id="acMeetEndBtn">End meeting</button>';
            html += '</div>';
            html += ownersHtml();
        }
        html += '<div class="ac-meet-people">';
        people.forEach(function (row) {
            html += personHtml(row, variant === 'auctioneer');
        });
        html += '</div>';
        liveEl.innerHTML = html;
        setStatus(state.connection === 'connected' ? 'In the meeting' : state.connection);
        paintMini();
    }

    function applyMeetingState(payload) {
        state.role = payload.role || '';
        state.configured = !!payload.configured;
        state.meetings = payload.meetings || [];
        state.displayName = payload.display_name || '';
        if (variant === 'auctioneer') {
            state.owners = payload.owners || [];
            state.ownersMeetingId = payload.owners_meeting_id || 0;
            paintLaunch();
        }
        if (state.joined && state.meeting) {
            var current = state.meetings.filter(function (row) { return row.id === state.meeting.id; })[0];
            if (!current || current.state !== 'live') {
                leaveMeeting(true);
                state.notice = 'This meeting has already ended.';
            } else {
                state.meeting = current;
            }
        }
        if (state.joined) paintLive();
        else paintDash();
    }

    function refreshMeetings() {
        if (!tournamentId) {
            setStatus('No auction is open on this console.');
            return Promise.resolve();
        }
        return rpc('/auction/connect/meetings', {tournament_id: tournamentId}).then(applyMeetingState).catch(function (err) {
            setStatus(friendlyError(err, 'Could not load meeting rooms.'));
        });
    }

    function refreshParticipants() {
        if (!state.meeting) return Promise.resolve();
        return rpc('/auction/connect/meeting/participants', {
            tournament_id: tournamentId,
            meeting_id: state.meeting.id,
        }).then(function (payload) {
            if (!payload.ok) return;
            state.participants = payload.participants || [];
            if (payload.meeting) state.meeting = payload.meeting;
            if (variant === 'auctioneer' && payload.owners) {
                state.owners = payload.owners;
                state.ownersMeetingId = payload.owners_meeting_id || 0;
                paintLaunch();
            }
            if (state.joined) paintLive();
        }).catch(function () {});
    }

    function bindRoom(nextRoom) {
        var LK = window.LivekitClient;
        nextRoom.on(LK.RoomEvent.TrackSubscribed, function (track) {
            attachTrack(track);
        });
        nextRoom.on(LK.RoomEvent.TrackUnsubscribed, function (track) {
            track.detach().forEach(function (el) { el.remove(); });
        });
        nextRoom.on(LK.RoomEvent.ParticipantConnected, function () {
            paintLive();
            if (variant === 'auctioneer') refreshParticipants();
        });
        nextRoom.on(LK.RoomEvent.ParticipantDisconnected, function () {
            paintLive();
            if (variant === 'auctioneer') refreshParticipants();
        });
        nextRoom.on(LK.RoomEvent.TrackMuted, function () { paintLive(); });
        nextRoom.on(LK.RoomEvent.TrackUnmuted, function () { paintLive(); });
        nextRoom.on(LK.RoomEvent.ActiveSpeakersChanged, function (speakers) {
            state.speakerIds = {};
            (speakers || []).forEach(function (speaker) {
                state.speakerIds[speaker.identity] = true;
            });
            paintLive();
        });
        nextRoom.on(LK.RoomEvent.ParticipantPermissionsChanged, function () {
            var local = nextRoom.localParticipant;
            state.canPublish = !!(local && local.permissions && local.permissions.canPublish);
            paintLive();
        });
        nextRoom.on(LK.RoomEvent.ParticipantMetadataChanged, function () {
            paintLive();
        });
        nextRoom.on(LK.RoomEvent.DataReceived, function (payload) {
            var text = '';
            try { text = new TextDecoder().decode(payload); } catch (err) { return; }
            var data = {};
            try { data = JSON.parse(text); } catch (err) { return; }
            if (data.message) state.notice = data.message;
            if (data.type === 'meeting_ended') {
                leaveMeeting(true);
                state.notice = 'The organiser ended the meeting.';
                refreshMeetings();
                return;
            }
            if (data.type === 'mute_all' || data.type === 'muted') {
                setMuted(true, true);
            }
            if (data.type === 'speak_granted') state.canPublish = true;
            if (data.type === 'speak_revoked') {
                state.canPublish = false;
                setMuted(true, true);
            }
            if (data.type === 'hand_raised' && variant === 'auctioneer') {
                state.notice = (data.name || 'An owner') + ' raised a hand.';
            }
            if (data.type === 'removed') {
                leaveMeeting(true);
                state.notice = 'You were removed from the meeting.';
            }
            paintLive();
        });
        nextRoom.on(LK.RoomEvent.ConnectionStateChanged, function (connectionState) {
            state.connection = String(connectionState || '');
            if (state.joined) paintLive();
        });
        nextRoom.on(LK.RoomEvent.Disconnected, function () {
            if (state.joined) {
                state.connection = 'disconnected';
                setStatus('Network connection lost. Reconnecting…');
            }
        });
        nextRoom.on(LK.RoomEvent.Reconnected, function () {
            state.connection = 'connected';
            setStatus('Reconnected');
            paintLive();
        });
        nextRoom.on(LK.RoomEvent.MediaDevicesError, function (err) {
            state.notice = micErrorMessage(err);
            paintLive();
        });
    }

    function setMuted(muted, skipPublishCheck) {
        state.muted = !!muted;
        if (!room) {
            paintLive();
            return Promise.resolve();
        }
        if (!muted && !skipPublishCheck && !state.canPublish && variant === 'owner') {
            state.notice = 'The organiser has not given speaking permission yet.';
            state.muted = true;
            paintLive();
            return Promise.resolve();
        }
        var ready = state.muted ? Promise.resolve('') : prepareMicrophone();
        return ready.then(function (reason) {
            if (reason && !state.muted) {
                state.muted = true;
                state.notice = reason;
                paintLive();
                return;
            }
            return setLocalMicrophone(!state.muted).then(function () {
                unlockPlayback();
                paintLive();
            }).catch(function (err) {
                state.muted = true;
                state.notice = micErrorMessage(err);
                paintLive();
            });
        });
    }

    function joinMeeting(meetingId) {
        state.notice = '';
        setStatus('Joining meeting…');
        var micReady = prepareMicrophone();
        return loadSdk().then(function () {
            return rpc('/ac_owner_connect/livekit/token', {
                tournament_id: tournamentId,
                meeting_id: meetingId,
            });
        }).then(function (payload) {
            if (!payload.ok) {
                throw new Error(payload.error || 'Meeting room unavailable');
            }
            if (room) {
                try { room.disconnect(); } catch (err) {}
            }
            var LK = window.LivekitClient;
            room = new LK.Room({
                adaptiveStream: false,
                dynacast: false,
                audioCaptureDefaults: {
                    echoCancellation: true,
                    noiseSuppression: true,
                    autoGainControl: true,
                },
            });
            bindRoom(room);
            state.meeting = payload.meeting;
            state.photo = payload.photo;
            state.canPublish = !!payload.can_publish;
            state.muted = true;
            state.handRaised = false;
            return room.connect(payload.url, payload.token, {autoSubscribe: true});
        }).then(function () {
            state.joined = true;
            state.connection = 'connected';
            state.startedAt = Date.now();
            rememberJoin(meetingId);
            stopDuration();
            durationTimer = setInterval(function () {
                var node = document.getElementById('acMeetDuration');
                if (node) node.textContent = formatDuration();
            }, 1000);
            return refreshParticipants();
        }).then(function () {
            paintLive();
            return micReady.then(function (reason) {
                if (reason) {
                    state.notice = reason;
                    paintLive();
                }
                return unlockPlayback();
            });
        }).catch(function (err) {
            state.joined = false;
            var message = (err && err.message) || '';
            if (/ended/i.test(message)) message = 'This meeting has already ended.';
            else if (/full/i.test(message)) message = 'This meeting is full.';
            else if (/unavailable|configured/i.test(message)) message = 'Meeting room unavailable.';
            else if (/sdk/i.test(message)) message = 'The meeting client could not be loaded.';
            else if (!message || message === 'rpc' || message === 'http') message = 'Network connection failure.';
            state.notice = message;
            setStatus(message);
            paintDash();
        });
    }

    function leaveMeeting(silent) {
        var meetingId = state.meeting && state.meeting.id;
        state.joined = false;
        state.handRaised = false;
        state.muted = true;
        stopDuration();
        rememberJoin(0);
        clearAudio();
        if (room) {
            try { room.localParticipant.setMicrophoneEnabled(false); } catch (err) {}
            try { room.disconnect(); } catch (err) {}
            room = null;
        }
        paintMini();
        if (meetingId && !silent) {
            rpc('/auction/connect/meeting/leave', {
                tournament_id: tournamentId,
                meeting_id: meetingId,
            }).catch(function () {});
        }
        refreshMeetings();
    }

    dashEl.addEventListener('click', function (event) {
        var btn = event.target.closest('button');
        if (!btn) return;
        if (btn.id === 'acMeetCreateToggle') {
            var form = document.getElementById('acMeetCreateForm');
            if (form) form.hidden = !form.hidden;
            return;
        }
        if (btn.getAttribute('data-join')) joinMeeting(parseInt(btn.getAttribute('data-join'), 10));
        if (btn.getAttribute('data-start')) {
            rpc('/auction/connect/meeting/start', {
                tournament_id: tournamentId,
                meeting_id: parseInt(btn.getAttribute('data-start'), 10),
            }).then(function (payload) {
                if (!payload.ok) setStatus(payload.error || 'Could not start the meeting.');
                else applyMeetingState(payload);
            }).catch(function () { setStatus('Could not start the meeting.'); });
        }
        if (btn.getAttribute('data-end')) {
            rpc('/auction/connect/meeting/end', {
                tournament_id: tournamentId,
                meeting_id: parseInt(btn.getAttribute('data-end'), 10),
            }).then(applyMeetingState).catch(function () { setStatus('Could not end the meeting.'); });
        }
        if (btn.getAttribute('data-delete')) {
            rpc('/auction/connect/meeting/delete', {
                tournament_id: tournamentId,
                meeting_id: parseInt(btn.getAttribute('data-delete'), 10),
            }).then(function (payload) {
                if (!payload.ok) setStatus(payload.error || 'Could not delete the meeting.');
                else applyMeetingState(payload);
            }).catch(function () { setStatus('Could not delete the meeting.'); });
        }
        if (btn.getAttribute('data-manage')) {
            joinMeeting(parseInt(btn.getAttribute('data-manage'), 10));
        }
    });

    dashEl.addEventListener('submit', function (event) {
        if (event.target.id !== 'acMeetCreateForm') return;
        event.preventDefault();
        var form = event.target;
        rpc('/auction/connect/meeting/create', {
            tournament_id: tournamentId,
            name: form.name.value,
            description: form.description.value,
            meeting_type: form.meeting_type.value,
            meeting_mode: form.meeting_mode.value,
            access_mode: form.access_mode.value,
            availability: form.availability.value,
            maximum_participants: form.maximum_participants.value,
        }).then(function (payload) {
            if (!payload.ok) setStatus(payload.error || 'Could not create the meeting.');
            else applyMeetingState(payload);
        }).catch(function () { setStatus('Could not create the meeting.'); });
    });

    liveEl.addEventListener('click', function (event) {
        var btn = event.target.closest('button');
        if (!btn) return;
        if (btn.id === 'acMeetMuteBtn') setMuted(!state.muted);
        if (btn.id === 'acMeetLeaveBtn') leaveMeeting(false);
        if (btn.id === 'acMeetHandBtn') {
            rpc('/auction/connect/meeting/hand', {
                tournament_id: tournamentId,
                meeting_id: state.meeting.id,
                raised: !state.handRaised,
            }).then(function (payload) {
                if (payload.ok) {
                    state.handRaised = !!payload.hand_raised;
                    paintLive();
                } else if (payload.error) {
                    state.notice = payload.error;
                    paintLive();
                }
            });
        }
        if (btn.id === 'acMeetMuteAll') {
            rpc('/auction/connect/meeting/mute_all', {
                tournament_id: tournamentId,
                meeting_id: state.meeting.id,
            }).then(function (payload) {
                if (payload.ok) {
                    state.participants = payload.participants || [];
                    paintLive();
                }
            });
        }
        if (btn.id === 'acMeetModeBtn') {
            var next = state.meeting.meeting_mode === 'controlled' ? 'open' : 'controlled';
            rpc('/auction/connect/meeting/mode', {
                tournament_id: tournamentId,
                meeting_id: state.meeting.id,
                meeting_mode: next,
            }).then(function (payload) {
                if (payload.ok) {
                    state.participants = payload.participants || [];
                    if (payload.meeting) state.meeting = payload.meeting;
                    paintLive();
                }
            });
        }
        if (btn.id === 'acMeetEndBtn') {
            rpc('/auction/connect/meeting/end', {
                tournament_id: tournamentId,
                meeting_id: state.meeting.id,
            }).then(function () { leaveMeeting(true); });
        }
        var act = btn.getAttribute('data-act');
        var identity = btn.getAttribute('data-id');
        if (!act || !identity) return;
        var path = '';
        var params = {tournament_id: tournamentId, meeting_id: state.meeting.id, identity: identity};
        if (act === 'mute') { path = '/auction/connect/meeting/mute'; params.muted = true; }
        if (act === 'unmute') { path = '/auction/connect/meeting/mute'; params.muted = false; }
        if (act === 'remove') path = '/auction/connect/meeting/remove';
        if (act === 'grant' || act === 'approve') { path = '/auction/connect/meeting/speak'; params.allowed = true; }
        if (act === 'revoke') { path = '/auction/connect/meeting/speak'; params.allowed = false; }
        if (act === 'reject') path = '/auction/connect/meeting/reject_hand';
        if (!path) return;
        rpc(path, params).then(function (payload) {
            if (payload.ok) {
                state.participants = payload.participants || [];
                paintLive();
            } else if (payload.error) {
                state.notice = payload.error;
                paintLive();
            }
        });
    });

    enableOwnerMiniDrag();

    if (miniEl) {
        miniEl.addEventListener('click', function (event) {
            var btn = event.target.closest('button');
            if (!btn) return;
            if (btn.getAttribute('data-mini') === 'mute') setMuted(!state.muted);
            if (btn.getAttribute('data-mini') === 'leave') leaveMeeting(false);
        });
    }

    window.addEventListener('beforeunload', function () {
        if (room) {
            try { room.disconnect(); } catch (err) {}
        }
    });

    refreshMeetings().then(function () {
        var resumeId = rememberedJoin();
        if (!resumeId) return;
        var live = state.meetings.filter(function (row) { return row.id === resumeId && row.state === 'live'; })[0];
        if (live) joinMeeting(resumeId);
    });
    dashTimer = setInterval(function () {
        if (variant === 'auctioneer') {
            if (state.joined) refreshParticipants();
            else refreshMeetings();
            return;
        }
        var form = document.getElementById('acMeetCreateForm');
        if (!state.joined && !(form && !form.hidden)) refreshMeetings();
    }, variant === 'auctioneer' ? 4000 : 10000);
})();
