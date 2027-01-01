/* Live bid pad on display_auction — survives Next / Sell / Unsold player swaps */
(function () {
    'use strict';
    if (window.__acLiveBidBooted) {
        if (typeof window.acInitLiveBidPad === 'function') window.acInitLiveBidPad();
        return;
    }
    window.__acLiveBidBooted = true;
    if (window.AuctionConnectivity) {
        window.AuctionConnectivity.start({ staleMs: 8000 });
    }

    var DATA_URL = '/auction/auctioneer/data';
    var BID_URL = '/auction/auctioneer/place-bid';
    var STORE_CLOSED = 'acLiveBidClosed';
    var STORE_EXPANDED = 'acLiveBidExpanded';
    var lastHtml = '';
    var busyId = 0;
    var allowed = false;
    var accessDenied = false;
    var teamsCache = [];
    var playerCache = null;
    var selectedTeam = null;
    var pollTimer = null;
    var boundPad = null;
    var lastHeroKey = '';
    var heroResultHold = null;

    function padEl() { return document.getElementById('acLiveBidPad'); }
    function launchEl() { return document.getElementById('acLiveBidLaunch'); }
    function gridEl() { return document.getElementById('acLiveBidGrid'); }
    function metaEl() { return document.getElementById('acLiveBidMeta'); }
    function toastEl() { return document.getElementById('acLiveBidToast'); }
    function modalEl() { return document.getElementById('acLiveBidModal'); }
    function infoEl() { return document.getElementById('acLiveBidInfo'); }

    function tournamentId() {
        var pad = padEl();
        return (pad && pad.getAttribute('data-tournament-id')) || '';
    }
    function dataUrl() {
        var id = tournamentId();
        var url = DATA_URL + (id ? ('?tournament_id=' + encodeURIComponent(id)) : '');
        return url + (url.indexOf('?') >= 0 ? '&' : '?') + '_ts=' + Date.now();
    }
    function stagePlayerId() {
        var raw = document.body && document.body.getAttribute('data-player-id');
        var n = parseInt(raw || '0', 10);
        return n > 0 ? n : 0;
    }
    function remaining(team) {
        return team.remaining_points != null ? team.remaining_points : team.remaining_points;
    }
    function totalPts(team) {
        return team.total_points != null ? team.total_points : team.total_points;
    }
    function maxCall(team) {
        return team.max_call != null ? team.max_call : team.max_call;
    }
    function actionsLocked() {
        return !!window._acAuctionActionsLocked;
    }
    function canBid(team) {
        if (actionsLocked()) return false;
        return !!(team.can_bid || team.can_bid);
    }
    function bidReason(team) {
        return team.can_bid_reason || team.can_bid_reason || '';
    }
    function logoUrl(team) {
        return team.logo_url || team.logo_url || '';
    }
    function fmt(n) {
        if (n === null || n === undefined) return '—';
        if (window.fmtUnit) return window.fmtUnit(n);
        return Number(n).toLocaleString();
    }
    function esc(s) {
        return String(s || '').replace(/[&<>"']/g, function (c) {
            return ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c];
        });
    }
    function toast(msg, err) {
        /* Mobile already shows the live points in the hero. A bottom
           confirmation covers Unsold / Sell / Next. Keep errors only. */
        if (!err && isMobileLiveBid()) return;
        var el = toastEl();
        if (!el) return;
        el.textContent = msg;
        el.className = 'ac-livebid-toast is-on' + (err ? ' is-err' : '');
        clearTimeout(el._t);
        el._t = setTimeout(function () { el.className = 'ac-livebid-toast'; }, 2800);
    }
    function csrfToken() {
        var pad = padEl();
        var csrf = pad && pad.getAttribute('data-csrf');
        if (csrf) return csrf;
        var m = document.cookie.match(/(?:^|; )csrf_token=([^;]+)/);
        return m ? decodeURIComponent(m[1]) : '';
    }
    function isClosed() {
        /* Roll Call mobile: keep pad open so all teams are reachable while scrolling. */
        try {
            if (document.getElementById('playerDrawer') && isMobileLiveBid()) return false;
        } catch (e) { /* ignore */ }
        try { return sessionStorage.getItem(STORE_CLOSED) === '1'; } catch (e) { return false; }
    }
    function isMobileLiveBid() {
        try {
            return !!(window.matchMedia && window.matchMedia('(max-width: 1024px)').matches);
        } catch (e) {
            return false;
        }
    }
    function isExpanded() {
        // Small screens: always show the full team list (page scroll, sticky actions).
        if (isMobileLiveBid()) return true;
        try {
            var v = sessionStorage.getItem(STORE_EXPANDED);
            if (v === null) return true;
            return v === '1';
        } catch (e) { return true; }
    }
    function setClosed(v) {
        try { sessionStorage.setItem(STORE_CLOSED, v ? '1' : '0'); } catch (e) { /* ignore */ }
    }
    function setExpanded(v) {
        try { sessionStorage.setItem(STORE_EXPANDED, v ? '1' : '0'); } catch (e) { /* ignore */ }
    }
    function applyChrome() {
        var pad = padEl();
        var launch = launchEl();
        var hero = document.getElementById('acBidHero');
        var toggleBtn = document.getElementById('acLiveBidToggle');
        if (!pad) return;
        // Confirmed no Auctioneer access: drop Current Bid + Live Bid so layouts
        // (especially mobile) reclaim the empty chrome instead of scrolling past it.
        var hideBidChrome = !!accessDenied || !allowed;
        var isRollCall = !!document.getElementById('playerDrawer');
        if (document.body) {
            /* ac-showcase styles the Auctioneer Console strip — never apply to
               Roll Call body or the number-slot layout breaks. */
            if (!isRollCall) {
                document.body.classList.toggle('ac-showcase', !!allowed && !accessDenied);
            } else {
                document.body.classList.remove('ac-showcase');
            }
            document.body.classList.toggle('ac-livebid-allowed', !!allowed && !accessDenied);
            document.body.classList.toggle('ac-livebid-off', !!accessDenied || !allowed);
        }
        if (hero) {
            hero.hidden = hideBidChrome;
            hero.style.display = hideBidChrome ? 'none' : '';
        }
        pad.classList.toggle('is-on', allowed && !accessDenied);
        var closed = hideBidChrome || isClosed();
        var expanded = allowed && !accessDenied && !closed && isExpanded();
        pad.classList.toggle('is-open', allowed && !accessDenied && !closed);
        pad.classList.toggle('is-expanded', expanded);
        pad.hidden = hideBidChrome;
        if (launch) {
            launch.classList.toggle('is-on', allowed && !accessDenied && closed);
            launch.hidden = hideBidChrome;
            launch.style.display = (allowed && !accessDenied && closed) ? '' : 'none';
        }
        if (toggleBtn) {
            toggleBtn.setAttribute('aria-expanded', expanded ? 'true' : 'false');
            toggleBtn.textContent = expanded ? 'Show less' : 'View all teams';
        }
    }
    function jsonRpc(url, params, cb) {
        var xhr = new XMLHttpRequest();
        xhr.open('POST', url, true);
        xhr.withCredentials = true;
        xhr.setRequestHeader('Content-Type', 'application/json');
        xhr.setRequestHeader('X-CSRFToken', csrfToken());
        xhr.onload = function () {
            try {
                var res = JSON.parse(xhr.responseText);
                cb(null, res.result);
            } catch (e) { cb(e, null); }
        };
        xhr.onerror = function () { cb(new Error('network'), null); };
        xhr.send(JSON.stringify({ jsonrpc: '2.0', method: 'call', id: Date.now(), params: params || {} }));
    }
    function getJson(url, cb) {
        var xhr = new XMLHttpRequest();
        xhr.open('GET', url, true);
        xhr.withCredentials = true;
        xhr.onload = function () {
            if (xhr.status === 401 || xhr.status === 403) {
                cb('denied', null);
                return;
            }
            if (xhr.status < 200 || xhr.status >= 300) {
                cb(new Error('http'), null);
                return;
            }
            try { cb(null, JSON.parse(xhr.responseText)); }
            catch (e) { cb(e, null); }
        };
        xhr.onerror = function () { cb(new Error('network'), null); };
        xhr.send();
    }
    function slabsOf(team) {
        if (!team) return [];
        return team['slabs'] || team.slabs || [];
    }
    function slabFrom(s) {
        if (s.from_amount != null) return s.from_amount;
        if (s.from_amount != null) return s.from_amount;
        return 0;
    }
    function slabIncAmt(s) {
        if (s.increment != null) return s.increment;
        if (s.increment != null) return s.increment;
        return 1;
    }
    function slabInc(amount, slabs) {
        for (var i = 0; i < slabs.length; i++) {
            var from = slabFrom(slabs[i]);
            var inc = slabIncAmt(slabs[i]);
            if (amount >= from) return inc || 1;
        }
        return 1;
    }
    function presetBids(team) {
        var start = Number(team.next_bid || team.effective_base || 0);
        var max = maxCall(team) || 0;
        var sl = slabsOf(team);
        var out = [];
        var v = start;
        for (var i = 0; i < 6; i++) {
            if (max && v > max) break;
            if (v > 0 && out.indexOf(v) === -1) out.push(v);
            v = v + (slabInc(v, sl) || 1);
        }
        return out;
    }
    function snapDown(amount, slabs) {
        for (var i = 0; i < slabs.length; i++) {
            var from = slabs[i].from_amount != null ? slabs[i].from_amount : slabs[i].from_amount;
            var inc = slabs[i].increment != null ? slabs[i].increment : slabs[i].increment;
            if (amount >= from) {
                return from + Math.floor((amount - from) / (inc || 1)) * (inc || 1);
            }
        }
        return amount;
    }
    function leadTeam(player) {
        if (!player) return null;
        if (player.state === 'sold') return player.current_bid_team || null;
        if (!player.current_bid) return null;
        return player.current_bid_team || null;
    }
    function squadSlotsLeft(team) {
        if (team.remaining_players != null) return Number(team.remaining_players);
        if (team.remaining_players != null) return Number(team.remaining_players);
        return null;
    }
    /* Phone scrolling must win over bid-pad refreshes. A poll that calls
       scrollTo mid-swipe pulls the page back up before a team can be tapped. */
    var touchActive = false;
    var userScrollAt = 0;
    var pendingRender = null;
    var pendingRenderTimer = null;
    function noteUserScroll() {
        userScrollAt = Date.now();
    }
    function userIsScrolling(since) {
        return touchActive || (userScrollAt >= since);
    }
    document.addEventListener('touchstart', function () {
        touchActive = true;
        noteUserScroll();
    }, true);
    document.addEventListener('touchmove', noteUserScroll, true);
    document.addEventListener('touchend', function () {
        touchActive = false;
        noteUserScroll();
        schedulePendingRender();
    }, true);
    document.addEventListener('touchcancel', function () {
        touchActive = false;
        noteUserScroll();
        schedulePendingRender();
    }, true);
    document.addEventListener('wheel', noteUserScroll, true);

    function scrollPos() {
        var sc = document.getElementById('pcScroll');
        var se = document.scrollingElement;
        return {
            x: window.scrollX || window.pageXOffset || 0,
            y: window.scrollY || window.pageYOffset
                || (se && se.scrollTop)
                || document.documentElement.scrollTop
                || document.body.scrollTop
                || 0,
            sx: sc ? sc.scrollLeft : 0,
            sy: sc ? sc.scrollTop : 0,
        };
    }
    function restoreScroll(pos, since) {
        if (!pos) return;
        if (since != null && userIsScrolling(since)) return;
        var apply = function () {
            if (since != null && userIsScrolling(since)) return;
            try { window.scrollTo(pos.x, pos.y); } catch (e) { /* ignore */ }
            var sc = document.getElementById('pcScroll');
            if (sc && pos.sy != null) {
                try {
                    sc.scrollLeft = pos.sx || 0;
                    sc.scrollTop = pos.sy;
                } catch (e2) { /* ignore */ }
            }
        };
        apply();
        requestAnimationFrame(function () {
            apply();
            requestAnimationFrame(apply);
        });
    }
    function withPreservedScroll(fn) {
        var pos = scrollPos();
        var since = Date.now();
        var active = document.activeElement;
        var teamId = active && active.getAttribute
            ? active.getAttribute('data-team-id')
            : null;
        try {
            fn();
        } finally {
            restoreScroll(pos, since);
            if (teamId) {
                var btn = document.querySelector(
                    '#acLiveBidGrid .ac-livebid-tile[data-team-id="' + teamId + '"]'
                );
                if (btn && typeof btn.focus === 'function') {
                    try { btn.focus({ preventScroll: true }); }
                    catch (e) { /* ignore */ }
                }
            }
            restoreScroll(pos, since);
        }
    }
    function schedulePendingRender() {
        clearTimeout(pendingRenderTimer);
        pendingRenderTimer = setTimeout(function () {
            pendingRenderTimer = null;
            if (!pendingRender || touchActive) return;
            var data = pendingRender;
            pendingRender = null;
            render(data);
        }, 280);
    }
    function ensureHeroBadge(hero) {
        var head = hero && hero.querySelector('.ac-bid-hero-head');
        var pulse = hero && hero.querySelector('.ac-bid-hero-pulse');
        var lbl = hero && hero.querySelector('.ac-bid-hero-lbl');
        if (!head || !pulse || !lbl || lbl.closest('.ac-bid-hero-badge')) return;
        var badge = document.createElement('div');
        badge.className = 'ac-bid-hero-badge';
        head.insertBefore(badge, pulse);
        badge.appendChild(pulse);
        badge.appendChild(lbl);
    }

    function setHeroHold(kind, info, playerId) {
        info = info || {};
        var team = info.current_bid_team || null;
        if (!team && kind === 'sold' && (info.team_name || info.team_logo_url || info.team_id)) {
            team = {
                id: info.team_id || 0,
                name: info.team_name || '',
                logo_url: info.team_logo_url || (info.team_id ? ('/web/image/auction.team/' + info.team_id + '/logo') : '')
            };
        }
        heroResultHold = {
            playerId: playerId || (playerCache && playerCache.id) || 0,
            kind: kind,
            sold_points: Number(info.sold_points || info.final_point || info.amount || 0) || 0,
            team: team
        };
    }
    function playerFromHold() {
        if (!heroResultHold) return null;
        return {
            id: heroResultHold.playerId,
            state: heroResultHold.kind,
            sold_points: heroResultHold.sold_points,
            current_bid: heroResultHold.sold_points,
            current_bid_team: heroResultHold.team
        };
    }
    function clearStaleSoldReason() {
        var grid = gridEl();
        if (!grid) return;
        var nodes = grid.querySelectorAll('.ac-livebid-off');
        for (var i = 0; i < nodes.length; i++) {
            var text = (nodes[i].textContent || '').toLowerCase();
            if (text.indexOf('already sold') !== -1 || text.indexOf('unsold') !== -1) {
                nodes[i].textContent = '';
            }
        }
    }
    function mergeHeroHold(player) {
        var stageId = stagePlayerId();
        if (heroResultHold && stageId && Number(heroResultHold.playerId) !== stageId) {
            heroResultHold = null;
        }
        if (player && player.state === 'auction') {
            heroResultHold = null;
            return player;
        }
        if (player && (player.state === 'sold' || player.state === 'unsold')) {
            var team = player.current_bid_team || null;
            if (!team && player.team_name) {
                team = { id: 0, name: player.team_name, logo_url: player.team_logo_url || '' };
            }
            setHeroHold(player.state, {
                sold_points: player.sold_points || player.current_bid,
                current_bid_team: team,
                team_name: player.team_name,
                team_logo_url: player.team_logo_url,
                amount: player.sold_points
            }, player.id);
            if (player.state === 'sold' && !player.current_bid_team && team) {
                player = Object.assign({}, player, {
                    current_bid_team: team,
                    sold_points: heroResultHold.sold_points || player.sold_points
                });
            }
            return player;
        }
        if (!player && heroResultHold) return playerFromHold();
        return player;
    }
    var pollSoonTimer = null;
    function pollSoon() {
        clearTimeout(pollSoonTimer);
        pollSoonTimer = setTimeout(function () {
            pollSoonTimer = null;
            poll();
        }, 60);
    }
    function applyProjectorSnapshot(payload) {
        if (!payload) return;
        var p = payload.player || payload.current_player || null;
        var soldInfo = payload.sold_info || null;
        var stamp = (p && (p.state === 'sold' || p.state === 'unsold'))
            ? p.state
            : ((p && p.state === 'auction') ? '' : (payload.stamp_state || ''));
        var stageId = stagePlayerId();
        var snapSold = stamp === 'sold' || stamp === 'unsold';
        if (snapSold && p && stageId && Number(p.id) !== stageId) {
            if (!heroResultHold || Number(heroResultHold.playerId) !== stageId) {
                heroResultHold = null;
                if (playerCache && Number(playerCache.id) !== stageId) playerCache = null;
                lastHeroKey = '';
                paintBidHero(null, '', 0);
            }
            clearStaleSoldReason();
            pollSoon();
            return;
        }
        if (p && (stamp === 'sold' || stamp === 'unsold' || p.state === 'sold' || p.state === 'unsold')) {
            var kind = (stamp === 'unsold' || p.state === 'unsold') ? 'unsold' : 'sold';
            var team = p.current_bid_team || null;
            if (kind === 'sold' && !team && (p.team_name || p.team_logo_url || (soldInfo && soldInfo.team_name))) {
                team = {
                    id: 0,
                    name: (soldInfo && soldInfo.team_name) || p.team_name || '',
                    logo_url: (soldInfo && soldInfo.team_logo_url) || p.team_logo_url || ''
                };
            }
            setHeroHold(kind, {
                sold_points: p.sold_points || (soldInfo && soldInfo.amount) || p.current_bid,
                current_bid_team: team,
                team_name: team && team.name,
                team_logo_url: team && team.logo_url,
                amount: p.sold_points || (soldInfo && soldInfo.amount)
            }, p.id);
            playerCache = playerFromHold();
            var soldLead = leadTeam(playerCache);
            paintBidHero(
                soldLead,
                soldLead ? logoUrl(soldLead) : '',
                kind === 'sold' ? Number(playerCache.sold_points || 0) : 0
            );
            return;
        }
        if (p && p.state === 'auction') {
            var leavingSale = !playerCache || playerCache.state !== 'auction' || Number(playerCache.id) !== Number(p.id);
            // Capture before merge — owner/SSE bids update Current Bid via paintBidHero
            // but team tiles need a fresh /auction/auctioneer/data poll for next_bid.
            var prevBid = playerCache ? Number(playerCache.current_bid || 0) : 0;
            var prevLeadId = 0;
            if (playerCache && playerCache.current_bid_team) {
                prevLeadId = Number(playerCache.current_bid_team.id || 0);
            } else if (playerCache && playerCache.current_bid_team_id) {
                prevLeadId = Number(playerCache.current_bid_team_id.id || playerCache.current_bid_team_id || 0);
            }
            heroResultHold = null;
            playerCache = Object.assign({}, playerCache || {}, p);
            var live = playerCache;
            var liveLead = leadTeam(live);
            var liveAmt = live && live.state === 'sold'
                ? Number(live.sold_points || live.current_bid || 0)
                : Number((live && live.current_bid) || 0);
            var nextBid = Number((live && live.current_bid) || 0);
            var nextLeadId = liveLead ? Number(liveLead.id || 0) : 0;
            paintBidHero(liveLead, liveLead ? logoUrl(liveLead) : '', liveAmt);
            // Always refresh tiles on live auction SSE: next_bid is not in the
            // projector payload, and SSE stops the HTTP interval poll.
            if (leavingSale || nextBid !== prevBid || nextLeadId !== prevLeadId || nextBid > 0) {
                pollSoon();
            }
        }
    }

    function paintHudBid(lead, amount) {
        var bar = document.getElementById('hudBidBar');
        if (!bar) return;
        var lbl = document.getElementById('hudBidLabel');
        var val = document.getElementById('hudBidVal');
        var wait = document.getElementById('hudBidWait');
        var state = playerCache && playerCache.state;
        var stageId = stagePlayerId();
        if (stageId && playerCache && Number(playerCache.id) !== stageId
                && (state === 'sold' || state === 'unsold')) {
            state = '';
        }
        var sold = state === 'sold';
        var unsold = state === 'unsold';
        var on = !unsold && !!(sold || (amount > 0 && lead));
        var base = playerCache ? Number(playerCache.base_price || 0) : 0;
        if (!base) base = Number(bar.getAttribute('data-base') || 0);
        bar.classList.toggle('is-on', on);
        bar.classList.toggle('is-sold', sold);
        bar.classList.toggle('is-unsold', unsold);
        if (lbl) lbl.textContent = unsold ? 'Status' : (sold ? 'Sold' : 'Current Bid');
        if (val) {
            if (unsold) val.textContent = 'UNSOLD';
            else if (amount) val.textContent = fmt(amount);
            else val.textContent = base ? fmt(base) : '—';
        }
        if (wait) {
            var nameEl = document.getElementById('hudBidTeam') || wait;
            var logo = document.getElementById('hudBidLogo');
            var teamText = 'Waiting for opening bid';
            var logoSrc = '';
            if (unsold) teamText = 'No bids were placed';
            else if (on && lead && lead.name) {
                teamText = lead.name;
                logoSrc = (lead.logo_url || '');
            }
            if (nameEl) nameEl.textContent = teamText;
            if (logo) {
                if (logoSrc) {
                    logo.src = logoSrc;
                    logo.hidden = false;
                } else {
                    logo.removeAttribute('src');
                    logo.hidden = true;
                }
            }
        }
    }
    function paintBidHero(lead, logoSrc, amount) {
        paintHudBid(lead, amount);
        var hero = document.getElementById('acBidHero');
        var logo = document.getElementById('acBidHeroLogo');
        var teamEl = document.getElementById('acBidHeroTeam');
        var ptsEl = document.getElementById('acBidHeroPts');
        var waitEl = document.getElementById('acBidHeroWait');
        var lbl = hero && hero.querySelector('.ac-bid-hero-lbl');
        if (!hero) return;
        ensureHeroBadge(hero);
        var pos = scrollPos();
        pos.since = Date.now();
        var state = playerCache && playerCache.state;
        var stageId = stagePlayerId();
        if (stageId && playerCache && Number(playerCache.id) !== stageId
                && (state === 'sold' || state === 'unsold')) {
            state = '';
        }
        var sold = state === 'sold';
        var unsold = state === 'unsold';
        var on = !unsold && !!(sold || (amount > 0 && lead));
        hero.classList.toggle('is-on', on);
        hero.classList.toggle('is-sold', sold);
        hero.classList.toggle('is-unsold', unsold);
        if (lbl) {
            lbl.textContent = unsold ? 'STATUS' : (sold ? 'SOLD' : 'Current Bid');
        }
        if (ptsEl) {
            if (unsold) ptsEl.textContent = 'UNSOLD';
            else ptsEl.textContent = amount ? fmt(amount) : '—';
        }
        if (waitEl) {
            waitEl.textContent = unsold
                ? 'No bids were placed'
                : 'Waiting for opening bid';
        }
        if (teamEl) teamEl.textContent = (on && lead && lead.name) ? lead.name : '';
        if (logo) {
            if (on && logoSrc) {
                logo.src = logoSrc;
                logo.style.display = '';
            } else {
                logo.removeAttribute('src');
                logo.style.display = 'none';
            }
        }
        var key = unsold ? 'unsold' : (on ? (String((lead && lead.id) || '') + ':' + amount + (sold ? ':s' : '')) : '');
        if (key && key !== lastHeroKey) {
            hero.classList.remove('is-flash');
            void hero.offsetWidth;
            hero.classList.add('is-flash');
        }
        lastHeroKey = key;
        restoreScroll(pos, pos.since);
    }
    window.acPaintBidHeroResult = function (kind, info) {
        info = info || {};
        setHeroHold(kind === 'sold' ? 'sold' : 'unsold', info, (playerCache && playerCache.id) || info.player_id);
        playerCache = playerFromHold();
        var lead = leadTeam(playerCache);
        var amt = kind === 'sold' ? Number(playerCache.sold_points || 0) : 0;
        paintBidHero(lead, lead ? logoUrl(lead) : '', amt);
    };
    window.acClearBidHeroResult = function () {
        heroResultHold = null;
        if (playerCache && (playerCache.state === 'sold' || playerCache.state === 'unsold')) {
            playerCache = null;
        }
        lastHeroKey = '';
        paintBidHero(null, '', 0);
    };
    window.acLiveBidStageMoved = function (playerId) {
        playerId = parseInt(playerId || '0', 10) || 0;
        if (!heroResultHold || Number(heroResultHold.playerId) !== playerId) {
            heroResultHold = null;
            if (playerCache && Number(playerCache.id) !== playerId) playerCache = null;
            lastHeroKey = '';
            paintBidHero(null, '', 0);
        }
        clearStaleSoldReason();
    };
    window.acRefreshLiveBidPad = function () { poll(); };
    function isSquadFull(team) {
        var left = squadSlotsLeft(team);
        if (left != null && left <= 0) return true;
        var reason = (bidReason(team) || '').toLowerCase();
        return reason.indexOf('squad full') !== -1;
    }
    function render(data) {
        var pad = padEl();
        var grid = gridEl();
        var meta = metaEl();
        if (!pad || !grid) return;
        if (touchActive || (Date.now() - userScrollAt < 280)) {
            pendingRender = data;
            schedulePendingRender();
            return;
        }
        var player = data.current_player || null;
        var stageId = stagePlayerId();
        if (player && stageId && Number(player.id) !== stageId
                && (player.state === 'sold' || player.state === 'unsold')) {
            if (!heroResultHold || Number(heroResultHold.playerId) !== stageId) {
                heroResultHold = null;
                lastHeroKey = '';
                paintBidHero(null, '', 0);
            }
            clearStaleSoldReason();
            return;
        }
        var teams = (data.teams || []).filter(function (t) { return !isSquadFull(t); });
        teams.sort(function (a, b) {
            return String(a.name || '').localeCompare(String(b.name || ''), undefined, { sensitivity: 'base' });
        });
        teamsCache = teams;
        player = mergeHeroHold(player);
        playerCache = player;
        if (!teams.length) {
            allowed = false;
            applyChrome();
            return;
        }
        withPreservedScroll(function () {
            allowed = true;
            applyChrome();
            var lead = leadTeam(player);
            var leadLogoSrc = lead ? logoUrl(lead) : '';
            var leadAmt = player && player.state === 'sold'
                ? Number(player.sold_points || player.current_bid || 0)
                : (player && player.current_bid ? Number(player.current_bid) : 0);
            paintBidHero(lead, leadLogoSrc, leadAmt);
            var html = teams.map(function (team) {
                var leadOn = !!(lead && Number(lead.id) === Number(team.id));
                var locked = actionsLocked();
                var off = locked || !player || !canBid(team);
                var rem = remaining(team) || 0;
                var tot = totalPts(team) || 0;
                var pct = tot > 0 ? Math.max(0, Math.min(100, (rem / tot) * 100)) : 0;
                var barMod = pct > 50 ? '' : pct > 25 ? ' is-mid' : ' is-low';
                var cls = 'ac-livebid-tile'
                    + (off ? ' is-off' : '')
                    + (locked ? ' is-action-locked' : '')
                    + (leadOn ? ' is-lead' : '')
                    + (busyId === team.id ? ' is-busy' : '');
                var logo = logoUrl(team)
                    ? '<img class="ac-livebid-logo" src="' + esc(logoUrl(team)) + '" alt=""/>'
                    : '<span class="ac-livebid-ph">' + esc((team.name || '?').charAt(0)) + '</span>';
                var left = squadSlotsLeft(team);
                var squadMax = team.max_players != null ? Number(team.max_players) : 0;
                var recruited = (left != null && squadMax) ? Math.max(0, squadMax - left) : null;
                var squadTxt = (recruited != null && squadMax)
                    ? (recruited + '/' + squadMax)
                    : (squadMax ? ('—/' + squadMax) : '');
                var maxBid = maxCall(team);
                var foot;
                if (off && !leadOn) {
                    foot = '<div class="ac-livebid-off" title="' + esc(bidReason(team)) + '">' + esc(bidReason(team) || 'Off') + '</div>';
                } else if (leadOn) {
                    /* Leading team: show current bid — tap opens custom points editor
                       (same as other teams' chip), not a dead display-only amount. */
                    var leadPts = player.current_bid || team.next_bid || 0;
                    foot = '<span class="ac-livebid-chip ac-livebid-chip--lead" data-custom="'
                        + team.id + '" data-lead-custom="1" title="Edit custom points">'
                        + fmt(leadPts) + '</span>';
                } else if (isMobileLiveBid()) {
                    foot = '<span class="ac-livebid-chip" title="Tap team to bid">' + fmt(team.next_bid) + '</span>';
                } else {
                    foot = '<span class="ac-livebid-chip" data-custom="' + team.id + '" title="Enter custom points">' + fmt(team.next_bid) + '</span>';
                }
                return '<button type="button" class="' + cls + '" data-team-id="' + team.id + '"'
                    + (locked ? ' disabled="disabled"' : '')
                    + ' title="' + esc(team.name) + '">'
                    + '<div class="ac-livebid-head">'
                    + logo
                    + '<span class="ac-livebid-name" title="' + esc(team.name) + '">'
                    + esc(team.name) + '</span>'
                    + foot
                    + '</div>'
                    + '<div class="ac-livebid-purse-bar"><div class="ac-livebid-purse-fill' + barMod + '" style="width:' + pct.toFixed(1) + '%"></div></div>'
                    + '<div class="ac-livebid-meta">'
                    + '<span class="ac-livebid-purse" title="Purse">' + fmt(rem) + '</span>'
                    + (squadTxt ? '<span class="ac-livebid-squad" title="Squad">' + esc(squadTxt) + '</span>' : '')
                    + '<span class="ac-livebid-max" title="Max bid">Max ' + fmt(maxBid) + '</span>'
                    + '</div>'
                    + '</button>';
            }).join('');
            if (html !== lastHtml) {
                grid.innerHTML = html;
                lastHtml = html;
            }
        });
    }

    var zoneRecovering = false;
    function preloadZonePhoto(src) {
        return new Promise(function (resolve) {
            if (!src) { resolve(); return; }
            var pre = new Image();
            var done = false;
            function finish() { if (done) return; done = true; resolve(); }
            pre.onload = finish;
            pre.onerror = finish;
            setTimeout(finish, 1500);
            pre.src = src;
        });
    }
    function installPlayerZone(zone, newZone, doc, newId) {
        var scripts = newZone.querySelectorAll('script');
        var s;
        for (s = scripts.length - 1; s >= 0; s--) {
            if (scripts[s].parentNode) scripts[s].parentNode.removeChild(scripts[s]);
        }
        document.body.setAttribute('data-player-id', newId);
        var mystery = (doc.body && doc.body.getAttribute('data-is-mystery')) || '0';
        document.body.setAttribute('data-is-mystery', mystery);
        document.body.removeAttribute('data-mystery-revealed');
        var nodes = Array.prototype.slice.call(newZone.childNodes);
        if (typeof zone.replaceChildren === 'function') {
            zone.replaceChildren.apply(zone, nodes);
        } else {
            while (zone.firstChild) zone.removeChild(zone.firstChild);
            for (s = 0; s < nodes.length; s++) zone.appendChild(nodes[s]);
        }
        var nextLeft = doc.querySelector('[data-players-left]');
        var curLeft = document.querySelector('[data-players-left]');
        if (nextLeft && curLeft) curLeft.textContent = nextLeft.textContent;
        if (typeof window.acMysteryApplyFromBody === 'function') window.acMysteryApplyFromBody();
        if (typeof window.acStampPlayerZone === 'function') window.acStampPlayerZone(zone);
        if (typeof window.acLiveBidStageMoved === 'function') window.acLiveBidStageMoved(newId);
    }
    /* After a connectivity gap, paint the server's current player card.
       Do not call changeImage or acCommitPlayerOnStage — those write stage. */
    function recoverPlayerZoneIfStale(snapshotPlayerId) {
        if (zoneRecovering) return;
        var snapId = parseInt(snapshotPlayerId || '0', 10) || 0;
        var stageId = stagePlayerId();
        if (!snapId || !stageId || snapId === stageId) return;
        var zone = document.querySelector('.hud-arena[data-player-zone]');
        if (!zone) return;
        var overlay = document.getElementById('ac-next-overlay');
        if (overlay && overlay.style.display === 'flex') return;
        zoneRecovering = true;
        fetch(window.location.pathname, { cache: 'no-store', credentials: 'same-origin' })
            .then(function (r) {
                if (!r.ok) throw new Error('http');
                return r.text();
            })
            .then(function (html) {
                var doc = new DOMParser().parseFromString(html, 'text/html');
                var newId = doc.body && doc.body.getAttribute('data-player-id');
                if (!newId || String(newId) === String(document.body.getAttribute('data-player-id'))) return;
                var newZone = doc.querySelector('.hud-arena[data-player-zone]');
                if (!newZone) return;
                var img = doc.getElementById('loadImage');
                var src = img && img.getAttribute('src');
                return preloadZonePhoto(src).then(function () {
                    installPlayerZone(zone, newZone, doc, newId);
                });
            })
            .catch(function () { /* keep the card already on screen */ })
            .then(function () { zoneRecovering = false; });
    }

    function goQueueEmpty(url) {
        if (!url || window.__acLbRedirectingQueueEmpty) return;
        window.__acLbRedirectingQueueEmpty = true;
        clearInterval(pollTimer);
        pollTimer = null;
        clearTimeout(pollSoonTimer);
        pollSoonTimer = null;
        toast('No team can bid under tier min/max — opening Auction Queue Empty…', true);
        setTimeout(function () { window.location.replace(url); }, 400);
    }

    function poll() {
        if (!padEl()) return;
        getJson(dataUrl(), function (err, data) {
            if (err === 'denied' || (data && data.error === 'not_auctioneer')) {
                allowed = false;
                accessDenied = true;
                applyChrome();
                return;
            }
            if (err || !data) {
                if (window.AuctionConnectivity) window.AuctionConnectivity.noteFailure();
                return;
            }
            var emptyUrl = data.queue_empty_url || data.call_players_url;
            if ((data.force_queue_empty || data.force_call_players) && emptyUrl) {
                goQueueEmpty(emptyUrl);
                return;
            }
            var recovered = window.AuctionConnectivity ? window.AuctionConnectivity.noteSuccess() : false;
            accessDenied = false;
            render(data);
            if (recovered && data.current_player) recoverPlayerZoneIfStale(data.current_player.id);
        });
    }

    function placeBid(team, amount, done) {
        if (actionsLocked()) { done('Wait for Next Player'); return; }
        var player = playerCache;
        if (!player || !team) { done('No player on stage'); return; }
        jsonRpc(BID_URL, {
            player_id: player.id,
            team_id: team.id,
            bid_amount: amount,
        }, function (rpcErr, result) {
            if (rpcErr || !result) { done('Network error'); return; }
            if (!result.success) { done(result.error || 'Bid failed'); return; }
            done(null, result);
        });
    }

    function validateCustom(team, value) {
        var hint = document.getElementById('acLbHint');
        var btn = document.getElementById('acLbPlace');
        if (!hint || !btn) return;
        var base = team.effective_base || 0;
        var max = maxCall(team) || 0;
        if (value < base) {
            hint.textContent = 'Below base (' + fmt(base) + ')';
            btn.disabled = true;
        } else if (max && value > max) {
            hint.textContent = 'Exceeds max call (' + fmt(max) + ')';
            btn.disabled = true;
        } else {
            hint.textContent = '';
            btn.disabled = false;
        }
        var incBtn = document.getElementById('acLbInc');
        if (incBtn) incBtn.disabled = !!(max && value >= max);
    }

    function setBidInput(value) {
        var input = document.getElementById('acLbBidInput');
        if (input) input.value = value;
        if (selectedTeam) validateCustom(selectedTeam, value);
        var wrap = document.getElementById('acLbPresets');
        if (!wrap) return;
        var btns = wrap.querySelectorAll('.ac-livebid-preset');
        for (var b = 0; b < btns.length; b++) {
            var pv = parseInt(btns[b].getAttribute('data-preset'), 10) || 0;
            btns[b].classList.toggle('is-on', pv === value);
        }
    }

    function openCustom(teamId) {
        if (actionsLocked()) return;
        var modal = modalEl();
        var team = teamsCache.filter(function (t) { return t.id === teamId; })[0];
        var player = playerCache;
        if (!modal || !team || !player) return;
        var lead = leadTeam(player);
        var isLead = !!(lead && Number(lead.id) === Number(team.id));
        /* Leading team may edit its own current bid even if can_bid is false
           (e.g. next slab would exceed max — they can still lower/correct). */
        if (!canBid(team) && !isLead) return;
        selectedTeam = team;
        var logo = document.getElementById('acLbModalLogo');
        if (logo) {
            logo.src = logoUrl(team);
            logo.style.display = logoUrl(team) ? '' : 'none';
        }
        var teamEl = document.getElementById('acLbModalTeam');
        var meta = document.getElementById('acLbModalMeta');
        var baseEl = document.getElementById('acLbModalBase');
        var maxEl = document.getElementById('acLbModalMax');
        var input = document.getElementById('acLbBidInput');
        if (teamEl) teamEl.textContent = team.name || '';
        if (meta) meta.textContent = 'Remaining ' + fmt(remaining(team)) + ' · Max ' + fmt(maxCall(team));
        if (baseEl) baseEl.textContent = fmt(team.effective_base);
        if (maxEl) maxEl.textContent = fmt(maxCall(team));
        var initial = isLead && player.current_bid
            ? Number(player.current_bid)
            : Number(team.next_bid || 0);
        if (input) {
            input.value = initial || '';
            var capAttr = Number(maxCall(team) || 0);
            if (capAttr > 0) input.max = String(capAttr);
            else input.removeAttribute('max');
        }
        validateCustom(team, initial || 0);
        var presets = document.getElementById('acLbPresets');
        if (presets) {
            var vals = presetBids(team);
            if (isLead && initial && vals.indexOf(initial) === -1) {
                vals = [initial].concat(vals);
            }
            var cur = initial || Number(team.next_bid || 0);
            presets.innerHTML = vals.map(function (v) {
                return '<button type="button" class="ac-livebid-preset' + (v === cur ? ' is-on' : '') + '" data-preset="' + v + '">' + fmt(v) + '</button>';
            }).join('');
        }
        modal.hidden = false;
        modal.classList.add('is-on');
    }
    function closeCustom() {
        selectedTeam = null;
        var modal = modalEl();
        if (!modal) return;
        modal.classList.remove('is-on');
        modal.hidden = true;
    }

    function squadRecruited(team) {
        var left = squadSlotsLeft(team);
        var maxP = Number(team.max_players || 0) || 0;
        if (!maxP) return '—';
        if (left == null || isNaN(left)) return '— / ' + maxP;
        return Math.max(0, maxP - left) + ' / ' + maxP;
    }

    function closeTeamInfo() {
        var el = infoEl();
        if (!el) return;
        el.classList.remove('is-on');
        el.hidden = true;
    }

    function openTeamInfo(teamId) {
        var team = teamsCache.filter(function (t) { return Number(t.id) === Number(teamId); })[0];
        var el = infoEl();
        if (!el || !team) return;
        closeCustom();
        var logo = document.getElementById('acLbInfoLogo');
        var nameEl = document.getElementById('acLbInfoName');
        var mgrEl = document.getElementById('acLbInfoMgr');
        var leadEl = document.getElementById('acLbInfoLead');
        var rows = document.getElementById('acLbInfoRows');
        var note = document.getElementById('acLbInfoNote');
        var src = logoUrl(team);
        if (logo) {
            if (src) {
                logo.src = src;
                logo.style.display = '';
            } else {
                logo.removeAttribute('src');
                logo.style.display = 'none';
            }
        }
        if (nameEl) nameEl.textContent = team.name || '';
        if (mgrEl) {
            mgrEl.textContent = team.manager || '';
            mgrEl.style.display = team.manager ? '' : 'none';
        }
        var lead = leadTeam(playerCache);
        var isLead = !!(lead && Number(lead.id) === Number(team.id));
        if (leadEl) leadEl.hidden = !isLead;
        var rem = remaining(team) || 0;
        var tot = totalPts(team) || 0;
        var nextBid = team.next_bid || team.effective_base || 0;
        var rowsHtml = [
            ['Purse left / max purse', fmt(rem) + ' / ' + fmt(tot)],
            ['Squad / full squad', squadRecruited(team)],
            ['Next bid', fmt(nextBid)],
            ['Next max point', fmt(maxCall(team))],
            ['Base', fmt(team.effective_base)],
        ].map(function (row) {
            return '<div class="ac-livebid-info-row"><span>' + esc(row[0]) + '</span><strong>' + esc(row[1]) + '</strong></div>';
        }).join('');
        if (rows) rows.innerHTML = rowsHtml;
        if (note) {
            if (!canBid(team) && bidReason(team)) {
                note.textContent = bidReason(team);
                note.style.display = '';
            } else {
                note.textContent = '';
            }
        }
        el.hidden = false;
        el.classList.add('is-on');
    }

    var holdTimer = null;
    var holdFired = false;
    var holdStartX = 0;
    var holdStartY = 0;

    function liveBidTileFrom(ev) {
        return ev.target && ev.target.closest && ev.target.closest('#acLiveBidGrid .ac-livebid-tile');
    }
    function clearHoldTimer() {
        if (holdTimer) { clearTimeout(holdTimer); holdTimer = null; }
    }
    /* Long press / right click on a team tile.
       Mobile: open the custom points editor straight away (the small points
       chip is hard to hit). If this team cannot be edited (cannot bid and is
       not the leader) fall back to the team info card. Desktop: team info. */
    function openHoldAction(teamId) {
        if (isMobileLiveBid()) {
            var team = teamsCache.filter(function (t) { return Number(t.id) === Number(teamId); })[0];
            if (team) {
                var lead = leadTeam(playerCache);
                var isLead = !!(lead && Number(lead.id) === Number(team.id));
                if (playerCache && (canBid(team) || isLead)) {
                    closeTeamInfo();
                    openCustom(team.id);
                    return;
                }
            }
        }
        openTeamInfo(teamId);
    }
    function startHold(teamId) {
        clearHoldTimer();
        holdTimer = setTimeout(function () {
            holdTimer = null;
            holdFired = true;
            openHoldAction(teamId);
            setTimeout(function () { holdFired = false; }, 700);
        }, 480);
    }

    function refreshPad() {
        var pad = padEl();
        if (!pad) return;
        if (boundPad !== pad) {
            boundPad = pad;
            lastHtml = '';
        }
        applyChrome();
        poll();
    }
    window.acInitLiveBidPad = refreshPad;

    document.addEventListener('pointerdown', function (ev) {
        var tile = liveBidTileFrom(ev);
        if (!tile) return;
        if (ev.pointerType === 'mouse' && ev.button !== 0) return;
        holdStartX = ev.clientX;
        holdStartY = ev.clientY;
        startHold(parseInt(tile.getAttribute('data-team-id'), 10));
    });
    document.addEventListener('pointermove', function (ev) {
        if (!holdTimer) return;
        if (Math.abs(ev.clientX - holdStartX) > 12 || Math.abs(ev.clientY - holdStartY) > 12) {
            clearHoldTimer();
        }
    });
    document.addEventListener('pointerup', clearHoldTimer);
    document.addEventListener('pointercancel', clearHoldTimer);
    document.addEventListener('contextmenu', function (ev) {
        var tile = liveBidTileFrom(ev);
        if (!tile) return;
        ev.preventDefault();
        holdFired = true;
        openHoldAction(parseInt(tile.getAttribute('data-team-id'), 10));
        setTimeout(function () { holdFired = false; }, 700);
    });

    document.addEventListener('click', function (ev) {
        if (ev.target.closest('#acLbInfoClose') || ev.target.id === 'acLiveBidInfo') {
            closeTeamInfo();
            holdFired = false;
            return;
        }
        if (holdFired) {
            holdFired = false;
            ev.preventDefault();
            ev.stopPropagation();
            return;
        }
        if (actionsLocked() && ev.target.closest('#acLiveBidGrid, #acLbPlace, #acLiveBidModal')) {
            if (!ev.target.closest('#acLbModalClose')) {
                ev.preventDefault();
                ev.stopPropagation();
                closeCustom();
                return;
            }
        }
        if (ev.target.closest('#acLiveBidToggle')) {
            setExpanded(!isExpanded());
            applyChrome();
            return;
        }
        if (ev.target.closest('#acLiveBidClose')) {
            setClosed(true);
            setExpanded(false);
            applyChrome();
            return;
        }
        if (ev.target.closest('#acLiveBidLaunch')) {
            setClosed(false);
            setExpanded(true);
            applyChrome();
            return;
        }
        if (ev.target.closest('#acLbModalClose')) {
            closeCustom();
            return;
        }
        if (ev.target.closest('#acLbModalMaxBtn') && selectedTeam) {
            var maxPts = Number(maxCall(selectedTeam) || 0);
            if (maxPts > 0) setBidInput(maxPts);
            return;
        }
        var presetBtn = ev.target.closest('#acLbPresets [data-preset]');
        if (presetBtn && selectedTeam) {
            var pv = parseInt(presetBtn.getAttribute('data-preset'), 10) || 0;
            setBidInput(pv);
            return;
        }
        var modal = modalEl();
        if (modal && ev.target === modal) {
            closeCustom();
            return;
        }
        if (ev.target.closest('#acLbDec')) {
            if (!selectedTeam) return;
            var input = document.getElementById('acLbBidInput');
            if (!input) return;
            var cur = parseInt(input.value, 10) || 0;
            var sl = slabsOf(selectedTeam);
            var base = selectedTeam.effective_base || 1;
            var step = slabInc(cur, sl);
            cur = Math.max(base, snapDown(Math.max(0, cur - step), sl));
            input.value = cur;
            validateCustom(selectedTeam, cur);
            return;
        }
        if (ev.target.closest('#acLbInc')) {
            if (!selectedTeam) return;
            var incInput = document.getElementById('acLbBidInput');
            if (!incInput) return;
            var curBid = parseInt(incInput.value, 10) || 0;
            var cap = Number(maxCall(selectedTeam) || 0);
            if (cap > 0 && curBid >= cap) {
                validateCustom(selectedTeam, curBid);
                return;
            }
            var live = playerCache ? (playerCache.current_bid || 0) : 0;
            var nextBid;
            if (curBid <= live) nextBid = Number(selectedTeam.next_bid || 0);
            else nextBid = curBid + slabInc(curBid, slabsOf(selectedTeam));
            if (cap > 0 && nextBid > cap) nextBid = cap;
            incInput.value = nextBid;
            validateCustom(selectedTeam, nextBid);
            return;
        }
        if (ev.target.closest('#acLbPlace')) {
            if (!selectedTeam) return;
            var amount = parseInt((document.getElementById('acLbBidInput') || {}).value, 10);
            var btn = document.getElementById('acLbPlace');
            if (btn) btn.disabled = true;
            placeBid(selectedTeam, amount, function (err, result) {
                if (btn) btn.disabled = false;
                if (err || !result) { toast(err || 'Bid failed', true); return; }
                toast(fmt(result.current_bid) + ' — ' + (result.team_name || ''));
                closeCustom();
                poll();
            });
            return;
        }
        var chip = ev.target.closest('#acLiveBidGrid [data-custom]');
        if (chip) {
            var leadCustom = chip.getAttribute('data-lead-custom') === '1';
            if (isMobileLiveBid() && !leadCustom) {
                ev.preventDefault();
                ev.stopPropagation();
                var chipTeamId = parseInt(chip.getAttribute('data-custom'), 10);
                var chipTeam = teamsCache.filter(function (t) { return t.id === chipTeamId; })[0];
                if (chipTeam && canBid(chipTeam)) {
                    busyId = chipTeamId;
                    placeBid(chipTeam, chipTeam.next_bid, function (err, result) {
                        busyId = 0;
                        if (err || !result) { toast(err || 'Bid failed', true); poll(); return; }
                        toast(fmt(result.current_bid) + ' — ' + (result.team_name || ''));
                        poll();
                    });
                }
                return;
            }
            ev.preventDefault();
            ev.stopPropagation();
            openCustom(parseInt(chip.getAttribute('data-custom'), 10));
            return;
        }
        var tile = ev.target.closest('#acLiveBidGrid .ac-livebid-tile');
        if (!tile || tile.disabled || tile.classList.contains('is-off')) return;
        var teamId = parseInt(tile.getAttribute('data-team-id'), 10);
        var team = teamsCache.filter(function (t) { return t.id === teamId; })[0];
        if (!team || !canBid(team)) return;
        busyId = teamId;
        var grid = gridEl();
        if (grid) {
            var tiles = grid.querySelectorAll('.ac-livebid-tile.is-lead');
            for (var i = 0; i < tiles.length; i++) tiles[i].classList.remove('is-lead');
        }
        tile.classList.add('is-busy', 'is-lead');
        placeBid(team, team.next_bid, function (err, result) {
            busyId = 0;
            if (err || !result) { toast(err || 'Bid failed', true); poll(); return; }
            toast(fmt(result.current_bid) + ' — ' + (result.team_name || ''));
            poll();
        });
    });
    document.addEventListener('input', function (ev) {
        if (ev.target && ev.target.id === 'acLbBidInput' && selectedTeam) {
            validateCustom(selectedTeam, parseInt(ev.target.value, 10) || 0);
        }
    });
    document.addEventListener('keydown', function (e) {
        if (e.key === 'Escape') {
            closeCustom();
            closeTeamInfo();
        }
    });

    var obsTimer = null;
    var observer = new MutationObserver(function () {
        if (!padEl()) return;
        if (boundPad === padEl()) return;
        clearTimeout(obsTimer);
        obsTimer = setTimeout(refreshPad, 30);
    });
    function watchZone() {
        var zone = document.querySelector('[data-player-zone]') || document.body;
        observer.observe(zone, { childList: true, subtree: true });
    }

    function wrapChangeImage() {
        if (typeof window.changeImage !== 'function' || window.changeImage._acLiveBid) return;
        var orig = window.changeImage;
        window.changeImage = function () {
            var ret = orig.apply(this, arguments);
            Promise.resolve(ret).then(function () { setTimeout(refreshPad, 50); });
            return ret;
        };
        window.changeImage._acLiveBid = true;
    }

    /* Roll Call: refresh after a number-slot opens (player_quick_data sets on stage). */
    function wrapOpenPlayerDrawer() {
        if (typeof window.openPlayerDrawer !== 'function' || window.openPlayerDrawer._acLiveBid) return;
        var orig = window.openPlayerDrawer;
        window.openPlayerDrawer = function () {
            var ret = orig.apply(this, arguments);
            Promise.resolve(ret).then(function () {
                setTimeout(refreshPad, 120);
                setTimeout(refreshPad, 450);
            });
            return ret;
        };
        window.openPlayerDrawer._acLiveBid = true;
    }

    function projectorSseUrl() {
        var path = location.pathname || '';
        var m = path.match(/^\/([^/]+)\/auction\/display_auction\/([^/]+)/);
        if (!m) return '';
        return '/' + m[1] + '/auction/projector/' + m[2] + '/events';
    }
    function startHttpPoll() {
        if (!pollTimer) {
            pollTimer = setInterval(function () {
                wrapChangeImage();
                wrapOpenPlayerDrawer();
                poll();
            }, 2500);
        }
    }
    function stopHttpPoll() {
        if (pollTimer) {
            clearInterval(pollTimer);
            pollTimer = null;
        }
    }
    function startBidSse() {
        var url = projectorSseUrl();
        if (!url || typeof EventSource === 'undefined') {
            startHttpPoll();
            return;
        }
        var es;
        try {
            es = new EventSource(url);
        } catch (e) {
            startHttpPoll();
            return;
        }
        function onEvt(ev) {
            stopHttpPoll();
            wrapChangeImage();
            var payload = null;
            try { payload = ev && ev.data ? JSON.parse(ev.data) : null; } catch (e1) { payload = null; }
            if (!payload) return;
            applyProjectorSnapshot(payload);
            // Belt-and-suspenders: any projector update while a player is in
            // auction must refresh team next_bid tiles (owner bids especially).
            var livePlayer = payload.player || payload.current_player;
            if (livePlayer && livePlayer.state === 'auction') {
                pollSoon();
            }
            var recovered = window.AuctionConnectivity ? window.AuctionConnectivity.noteSuccess() : false;
            if (recovered) {
                recoverPlayerZoneIfStale(livePlayer && livePlayer.id);
            }
        }
        es.addEventListener('snapshot', onEvt);
        es.addEventListener('auction.update', onEvt);
        es.onopen = function () {
            stopHttpPoll();
            if (window.AuctionConnectivity) window.AuctionConnectivity.noteStreamOpen();
        };
        es.onerror = function () {
            if (window.AuctionConnectivity) window.AuctionConnectivity.noteFailure();
            startHttpPoll();
        };
    }

    refreshPad();
    watchZone();
    wrapChangeImage();
    wrapOpenPlayerDrawer();
    /* openPlayerDrawer is defined later in the Roll Call page script */
    var drawerWrapTries = 0;
    (function retryWrapDrawer() {
        wrapOpenPlayerDrawer();
        if (window.openPlayerDrawer && window.openPlayerDrawer._acLiveBid) return;
        if (drawerWrapTries++ > 40) return;
        setTimeout(retryWrapDrawer, 150);
    })();
    startBidSse();
})();
