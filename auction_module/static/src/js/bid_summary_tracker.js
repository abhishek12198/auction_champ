/* Bid Summary Sold / Unsold / In-auction boards.
 * Player lists come from the Redis `bal` snapshot (SSE / balance/json).
 * Search, team filter, and paging run in the browser — no per-keystroke ORM.
 */
(function () {
  'use strict';

  var PAGE = 100;
  var state = {
    tab: 'teams',
    offset: 0,
    total: 0,
    teamId: '',
    teamName: '',
    q: '',
    counts: { sold: 0, unsold: 0, auction: 0 },
    snapPlayers: { sold: [], unsold: [], auction: [] },
    useSnap: false,
    listFp: '',
  };

  function $(id) { return document.getElementById(id); }

  function fmtPts(n) {
    if (window.fmtUnit) { return window.fmtUnit(n); }
    try { return Number(n || 0).toLocaleString(); } catch (e) { return String(n || 0); }
  }

  function esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;')
      .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }

  function pinTop() {
    var top = document.querySelector('.bs2-top');
    var main = document.querySelector('.bs2-main');
    if (!top || !main) { return; }
    var h = top.offsetHeight || 0;
    document.documentElement.style.setProperty('--bs2-top-h', h + 'px');
    main.style.paddingTop = (h + 10) + 'px';
  }

  function setCount(el, n) {
    if (el) { el.textContent = String(n || 0); }
  }

  function applyCounts(c) {
    if (!c) { return; }
    var next = {
      sold: Number(c.sold || 0),
      unsold: Number(c.unsold || 0),
      auction: Number(c.auction || 0),
    };
    state.counts = next;
    setCount($('pulse-sold-n'), next.sold);
    setCount($('pulse-unsold-n'), next.unsold);
    setCount($('pulse-auction-n'), next.auction);
  }

  function syncChips() {
    var tab = state.tab;
    ['teams', 'sold', 'unsold', 'auction'].forEach(function (id) {
      var btn = $('pulse-' + id);
      if (!btn) { return; }
      var on = tab === id;
      btn.classList.toggle('active', on);
      btn.setAttribute('aria-pressed', on ? 'true' : 'false');
    });
    var filt = $('pulse-filter');
    if (filt) {
      filt.classList.toggle('is-on', !!(state.teamId && tab === 'sold'));
      var nameEl = $('pulse-filter-name');
      if (nameEl) { nameEl.textContent = state.teamName || ''; }
    }
    document.body.classList.toggle('bs2-tab-teams', tab === 'teams');
    document.body.classList.toggle('bs2-tab-players', tab !== 'teams');
  }

  function attrsHtml(p) {
    var rows = p.attrs || [];
    if (!rows.length) { return ''; }
    return '<div class="bs2-pl-attrs">' + rows.map(function (a) {
      if (!a || !a.v) { return ''; }
      return '<div class="bs2-pl-attr">' +
        '<span class="bs2-pl-attr-k">' + esc(a.k || '') + '</span>' +
        '<span class="bs2-pl-attr-v">' + esc(a.v) + '</span>' +
      '</div>';
    }).join('') + '</div>';
  }

  function rowHtml(p, bucket) {
    var photo = p.photo_url
      ? '<img src="' + esc(p.photo_url) + '" alt="" loading="lazy" decoding="async" onerror="this.style.display=\'none\'"/>'
      : '<span class="bs2-sq-rph">&#128100;</span>';
    var meta = p.role || '';
    var extra = '';
    var pts = '';
    if (bucket === 'sold') {
      extra = '<div class="bs2-pl-team">' +
        (p.team_logo_url ? '<img src="' + esc(p.team_logo_url) + '" alt=""/>' : '') +
        esc(p.team_name || '') + '</div>';
      pts = fmtPts(p.points);
    } else if (bucket === 'unsold') {
      pts = 'UNSOLD';
    } else {
      if (p.on_stage) {
        extra = '<div class="bs2-pl-stage">On stage</div>';
      }
      if (p.base_price) { pts = fmtPts(p.base_price); }
    }
    var sl = p.sl_no ? '#' + p.sl_no + ' ' : '';
    var mystery = (p.name === '???');
    return '<article class="bs2-pl-card' + (p.on_stage ? ' is-stage' : '') + '"' +
      ' data-player-id="' + esc(p.id || '') + '"' +
      (mystery ? ' data-mystery="1"' : '') +
      ' title="' + (mystery ? '' : 'Double-click or long-press to view player card') + '">' +
      '<div class="bs2-pl-card-photo">' + photo + '</div>' +
      '<div class="bs2-pl-card-body">' +
        '<div class="bs2-pl-card-name">' + sl + esc(p.name || '—') + '</div>' +
        (meta ? '<div class="bs2-pl-card-role">' + esc(meta) + '</div>' : '') +
        attrsHtml(p) +
        extra +
        (pts ? '<div class="bs2-pl-card-pts">' + esc(pts) + '</div>' : '') +
      '</div>' +
    '</article>';
  }

  function matchesQuery(p, q) {
    if (!q) { return true; }
    var term = String(q).toLowerCase();
    var serial = term.replace(/^#/, '').trim();
    var digits = term.replace(/\D/g, '');
    var hay = [
      p.name, p.role, p.team_name, p.contact, p.sl_no
    ].map(function (v) { return String(v == null ? '' : v).toLowerCase(); }).join(' ');
    (p.attrs || []).forEach(function (a) {
      if (!a) { return; }
      hay += ' ' + String(a.k || '').toLowerCase() + ' ' + String(a.v || '').toLowerCase();
    });
    if (hay.indexOf(term) >= 0) { return true; }
    if (/^\d+$/.test(serial) && String(p.sl_no || '') === serial) { return true; }
    var contactDigits = String(p.contact || '').replace(/\D/g, '');
    if (digits.length >= 3 && contactDigits.indexOf(digits) >= 0) { return true; }
    return false;
  }

  function filteredRows() {
    var rows = state.snapPlayers[state.tab] || [];
    return rows.filter(function (p) {
      if (state.teamId && state.tab === 'sold' && String(p.team_id || '') !== String(state.teamId)) {
        return false;
      }
      return matchesQuery(p, state.q);
    });
  }

  function paintTitle() {
    var title = $('pl-title');
    if (!title || state.tab === 'teams') { return; }
    var labels = { sold: 'Sold', unsold: 'Unsold', auction: 'In auction remaining' };
    var label = labels[state.tab] || state.tab;
    if (state.teamId && state.teamName && state.tab === 'sold') {
      label = 'Sold · ' + state.teamName;
    }
    title.textContent = label + ' · ' + state.offset + ' / ' + state.total;
  }

  function renderFromSnap(append) {
    if (state.tab === 'teams') { return; }
    var list = $('pl-list');
    var more = $('pl-more');
    if (!list) { return; }
    var all = filteredRows();
    state.total = all.length;
    if (!append) { state.offset = 0; }
    var slice = all.slice(state.offset, state.offset + PAGE);
    if (!append) {
      if (!slice.length) {
        list.innerHTML = state.q
          ? '<div class="bs2-sq-empty bs2-pl-span">No players match “' + esc(state.q) + '”</div>'
          : '<div class="bs2-sq-empty bs2-pl-span">No players in this list</div>';
      } else {
        list.innerHTML = slice.map(function (p) { return rowHtml(p, state.tab); }).join('');
      }
    } else if (slice.length) {
      list.insertAdjacentHTML('beforeend', slice.map(function (p) {
        return rowHtml(p, state.tab);
      }).join(''));
    }
    state.offset += slice.length;
    if (more) { more.classList.toggle('is-on', state.offset < state.total); }
    paintTitle();
  }

  function listFingerprint(bags) {
    function fp(arr) {
      return (arr || []).map(function (p) {
        var av = (p.attrs || []).map(function (a) {
          return String(a.k || '') + '=' + String(a.v || '');
        }).join(',');
        return [
          p.id, p.photo_url, p.name, p.role, p.team_id,
          p.points, p.on_stage ? 1 : 0, av
        ].join('\x1f');
      }).join('\x1e');
    }
    return fp(bags.sold) + '#' + fp(bags.unsold) + '#' + fp(bags.auction);
  }

  function ingestSnapshot(payload) {
    if (!payload) { return false; }
    if (payload.player_counts) { applyCounts(payload.player_counts); }
    var bags = payload.players;
    if (!bags || typeof bags !== 'object' || Array.isArray(bags)) {
      return false;
    }
    var next = {
      sold: bags.sold || [],
      unsold: bags.unsold || [],
      auction: bags.auction || [],
    };
    var fp = listFingerprint(next);
    var changed = fp !== state.listFp;
    state.snapPlayers = next;
    state.listFp = fp;
    state.useSnap = true;
    return changed;
  }

  function loadPlayers(append) {
    if (state.tab === 'teams') { return; }
    if (state.useSnap) {
      renderFromSnap(append);
      return;
    }
    var list = $('pl-list');
    if (list && !append) {
      list.innerHTML = '<div class="bs2-sq-loading bs2-pl-span">Loading…</div>';
    }
  }

  function setTab(tab, opts) {
    opts = opts || {};
    if (!opts.keepFilter) {
      state.teamId = '';
      state.teamName = '';
    }
    state.tab = tab || 'teams';
    syncChips();
    pinTop();
    if (state.tab !== 'teams') {
      loadPlayers(false);
    }
  }

  function filterSoldByTeam(teamId, teamName) {
    state.teamId = String(teamId || '');
    state.teamName = teamName || '';
    setTab('sold', { keepFilter: true });
  }

  function teamLabel(el) {
    if (!el) { return ''; }
    var n = el.querySelector('.bs2-team-name, .bs2-card-name, .bs2-mob-name');
    return n ? n.textContent.trim() : '';
  }

  // "Now bidding" strip on the Summary tab. Fed by `payload.live` on the bal
  // snapshot, so it follows the same SSE / poll updates as the team purses.
  var liveFp = null;

  function setText(id, text) {
    var el = $(id);
    if (el && el.textContent !== text) { el.textContent = text; }
  }

  function setSealArc(textId, value) {
    var node = $(textId);
    if (!node) { return; }
    var path = node.querySelector('textPath');
    if (path) { path.textContent = value; }
  }

  function paintLive(live) {
    var box = $('live-bid');
    if (!box) { return; }
    if (!live) {
      liveFp = null;
      box.hidden = true;
      box.classList.remove('has-bid', 'is-sold', 'is-unsold');
      box.setAttribute('data-state', '');
      var sealHide = $('lb-seal');
      if (sealHide) { sealHide.hidden = true; sealHide.style.display = 'none'; }
      return;
    }
    var state = live.state || 'auction';
    var soldTeam = live.sold_team || null;
    var bidTeam = live.bid_team || null;
    var amount = state === 'sold'
      ? Number(live.sold_points || live.current_bid || 0)
      : Number(live.current_bid || 0);
    var fp = [
      live.id, state, live.name, live.role, live.sl_no, live.photo_url,
      live.base_price, amount,
      bidTeam ? bidTeam.id : '',
      soldTeam ? soldTeam.id : '',
      soldTeam ? soldTeam.logo_url : '',
      live.stamp_expires_at || '',
    ].join('\x1f');
    if (fp === liveFp) { return; }
    var prevBid = box.getAttribute('data-bid');
    var prevState = box.getAttribute('data-state') || '';
    liveFp = fp;
    box.hidden = false;
    box.setAttribute('data-state', state);
    box.classList.toggle('is-sold', state === 'sold');
    box.classList.toggle('is-unsold', state === 'unsold');
    box.classList.toggle('has-bid', state === 'auction' && !!amount);

    setText('lb-kicker',
      state === 'sold' ? 'Sold' : (state === 'unsold' ? 'Unsold' : 'Now bidding'));
    setText('lb-name', (live.sl_no ? '#' + live.sl_no + ' ' : '') + (live.name || '—'));
    setText('lb-role', [live.role, live.tier_name].filter(Boolean).join(' · '));
    setText('lb-base', live.base_price ? fmtPts(live.base_price) : '—');

    if (state === 'sold') {
      setText('lb-bid-label', 'Sold to');
      setText('lb-bid', amount ? fmtPts(amount) : '—');
    } else if (state === 'unsold') {
      setText('lb-bid-label', 'Result');
      setText('lb-bid', 'Unsold');
    } else {
      setText('lb-bid-label', 'Current bid');
      setText('lb-bid', amount ? fmtPts(amount) : 'No bid yet');
    }

    var team = $('lb-team');
    if (team) {
      var showTeam = state === 'sold' ? soldTeam : (state === 'auction' ? bidTeam : null);
      team.innerHTML = showTeam
        ? (showTeam.logo_url ? '<img src="' + esc(showTeam.logo_url) + '" alt=""/>' : '') +
          '<span>' + esc(showTeam.name || '') + '</span>'
        : '';
    }

    var photo = $('lb-photo');
    if (photo) {
      photo.innerHTML = live.photo_url
        ? '<img src="' + esc(live.photo_url) + '" alt="" decoding="async" onerror="this.style.display=\'none\'"/>'
        : '<span class="bs2-sq-rph">&#128100;</span>';
    }

    var seal = $('lb-seal');
    if (seal) {
      var showSeal = state === 'sold' || state === 'unsold';
      seal.hidden = !showSeal;
      seal.style.display = showSeal ? '' : 'none';
      seal.setAttribute('data-kind', state === 'unsold' ? 'unsold' : 'sold');
      seal.setAttribute('aria-hidden', showSeal ? 'false' : 'true');
      setSealArc('bs2SealArcTopText', state === 'sold' ? 'SOLD TO' : 'NO BID');
      setSealArc('bs2SealArcBotText', state === 'sold'
        ? ((soldTeam && soldTeam.name) || 'TEAM').slice(0, 18)
        : 'UNSOLD');
    }

    box.setAttribute('data-bid', String(amount));
    if (state === 'auction' && prevState === 'auction' && prevBid !== null && prevBid !== String(amount)) {
      var v = $('lb-bid');
      if (v) {
        v.classList.remove('is-bump');
        void v.offsetWidth;
        v.classList.add('is-bump');
      }
    }
  }

  window.__acTrackerOnBalance = function (payload) {
    if (payload && Object.prototype.hasOwnProperty.call(payload, 'live')) {
      paintLive(payload.live);
    }
    var changed = ingestSnapshot(payload);
    if (state.tab !== 'teams' && (changed || !$('pl-list') || !$('pl-list').children.length)) {
      loadPlayers(false);
    }
  };

  var cardModal = null;
  var lastPointerType = 'mouse';
  var pressTimer = null;
  var pressStart = null;
  var suppressClick = false;

  function findPlayer(playerId) {
    playerId = String(playerId || '');
    var bags = [state.tab, 'sold', 'unsold', 'auction'];
    var seen = {};
    for (var i = 0; i < bags.length; i++) {
      var bucket = bags[i];
      if (!bucket || bucket === 'teams' || seen[bucket]) { continue; }
      seen[bucket] = true;
      var rows = state.snapPlayers[bucket] || [];
      for (var j = 0; j < rows.length; j++) {
        if (String(rows[j].id || '') === playerId) {
          return { player: rows[j], bucket: bucket };
        }
      }
    }
    return null;
  }

  function statusTag(bucket) {
    if (bucket === 'sold') { return { label: 'SOLD', cls: 'is-sold' }; }
    if (bucket === 'unsold') { return { label: 'UNSOLD', cls: 'is-unsold' }; }
    return { label: 'IN AUCTION', cls: 'is-auction' };
  }

  function ensureCardModal() {
    if (cardModal) { return cardModal; }
    cardModal = document.createElement('div');
    cardModal.id = 'bs2-card-modal';
    cardModal.className = 'bs2-card-modal';
    cardModal.setAttribute('role', 'dialog');
    cardModal.setAttribute('aria-modal', 'true');
    cardModal.setAttribute('aria-hidden', 'true');
    cardModal.innerHTML =
      '<div class="bs2-card-modal-panel">' +
        '<button type="button" class="bs2-card-modal-close" aria-label="Close player details">&times;</button>' +
        '<div class="bs2-card-modal-photo" id="bs2-card-photo"></div>' +
        '<div class="bs2-card-modal-tag" id="bs2-card-tag"></div>' +
        '<div class="bs2-card-modal-name" id="bs2-card-name"></div>' +
        '<div class="bs2-card-modal-role" id="bs2-card-role"></div>' +
        '<div class="bs2-card-modal-attrs" id="bs2-card-attrs"></div>' +
      '</div>';
    document.body.appendChild(cardModal);
    cardModal.addEventListener('click', function (e) {
      if (e.target === cardModal) { closePlayerCard(); }
    });
    cardModal.querySelector('.bs2-card-modal-close').addEventListener('click', closePlayerCard);
    document.addEventListener('keydown', function (e) {
      if (e.key === 'Escape' && cardModal.classList.contains('is-on')) {
        closePlayerCard();
      }
    });
    return cardModal;
  }

  function closePlayerCard() {
    if (!cardModal) { return; }
    cardModal.classList.remove('is-on');
    cardModal.setAttribute('aria-hidden', 'true');
    document.body.classList.remove('bs2-card-open');
  }

  function openPlayerCard(playerId) {
    var found = findPlayer(playerId);
    var player = found && found.player;
    if (!player || player.name === '???') { return; }
    ensureCardModal();
    var photo = $('bs2-card-photo');
    var tag = $('bs2-card-tag');
    var name = $('bs2-card-name');
    var role = $('bs2-card-role');
    var attrs = $('bs2-card-attrs');
    var status = statusTag(found.bucket);
    if (photo) {
      var photoUrl = player.photo_url || '';
      if (photoUrl.indexOf('sz=bs') >= 0) {
        photoUrl = photoUrl.replace('sz=bs', 'sz=pj');
      }
      photo.innerHTML = photoUrl
        ? '<img src="' + esc(photoUrl) + '" alt="" decoding="async" onerror="this.style.display=\'none\'"/>'
        : '<span class="bs2-sq-rph">&#128100;</span>';
    }
    if (tag) {
      tag.textContent = status.label;
      tag.className = 'bs2-card-modal-tag ' + status.cls;
    }
    if (name) {
      name.textContent = (player.sl_no ? '#' + player.sl_no + ' ' : '') + (player.name || '—');
    }
    if (role) {
      role.textContent = player.role || '';
      role.hidden = !player.role;
    }
    if (attrs) {
      var rows = player.attrs || [];
      attrs.innerHTML = rows.map(function (a) {
        if (!a || !a.v) { return ''; }
        return '<div class="bs2-card-modal-attr">' +
          '<span class="bs2-card-modal-attr-k">' + esc(a.k || '') + '</span>' +
          '<span class="bs2-card-modal-attr-v">' + esc(a.v) + '</span>' +
        '</div>';
      }).join('');
      attrs.hidden = !attrs.innerHTML;
    }
    cardModal.classList.add('is-on');
    cardModal.setAttribute('aria-hidden', 'false');
    document.body.classList.add('bs2-card-open');
  }

  function cardFromEvent(e) {
    var card = e.target && e.target.closest ? e.target.closest('.bs2-pl-card') : null;
    if (!card || card.getAttribute('data-mystery') === '1') { return null; }
    if (!card.getAttribute('data-player-id')) { return null; }
    return card;
  }

  function clearPress() {
    if (pressTimer) {
      clearTimeout(pressTimer);
      pressTimer = null;
    }
    pressStart = null;
  }

  function bindPlayerCardGestures(list) {
    if (!list || list._bs2CardBound) { return; }
    list._bs2CardBound = true;

    list.addEventListener('pointerdown', function (e) {
      lastPointerType = e.pointerType || lastPointerType;
    }, { passive: true });

    list.addEventListener('dblclick', function (e) {
      if (lastPointerType === 'touch') { return; }
      var card = cardFromEvent(e);
      if (!card) { return; }
      e.preventDefault();
      openPlayerCard(card.getAttribute('data-player-id'));
    });

    list.addEventListener('touchstart', function (e) {
      var card = cardFromEvent(e);
      if (!card || !e.touches || e.touches.length !== 1) {
        clearPress();
        return;
      }
      var t = e.touches[0];
      pressStart = { x: t.clientX, y: t.clientY, id: card.getAttribute('data-player-id') };
      if (pressTimer) { clearTimeout(pressTimer); }
      pressTimer = setTimeout(function () {
        pressTimer = null;
        if (!pressStart) { return; }
        suppressClick = true;
        openPlayerCard(pressStart.id);
        pressStart = null;
      }, 480);
    }, { passive: true });

    list.addEventListener('touchmove', function (e) {
      if (!pressStart || !e.touches || !e.touches.length) { return; }
      var t = e.touches[0];
      var dx = t.clientX - pressStart.x;
      var dy = t.clientY - pressStart.y;
      if ((dx * dx + dy * dy) > 100) { clearPress(); }
    }, { passive: true });

    list.addEventListener('touchend', clearPress, { passive: true });
    list.addEventListener('touchcancel', clearPress, { passive: true });
    list.addEventListener('contextmenu', function (e) {
      if (cardFromEvent(e) && (lastPointerType === 'touch' || suppressClick)) {
        e.preventDefault();
      }
    });
  }

  function boot() {
    var seal0 = $('lb-seal');
    if (seal0) { seal0.hidden = true; seal0.style.display = 'none'; }
    pinTop();
    window.addEventListener('resize', pinTop);

    ['teams', 'sold', 'unsold', 'auction'].forEach(function (id) {
      var btn = $('pulse-' + id);
      if (btn) {
        btn.addEventListener('click', function () { setTab(id); });
      }
    });
    var more = $('pl-more');
    if (more) {
      more.addEventListener('click', function () { loadPlayers(true); });
    }
    var list = $('pl-list');
    if (list) {
      bindPlayerCardGestures(list);
      list.addEventListener('scroll', function () {
        if (state.tab === 'teams' || state.offset >= state.total) { return; }
        if (list.scrollTop + list.clientHeight >= list.scrollHeight - 96) {
          loadPlayers(true);
        }
      });
    }
    var clear = $('pulse-clear');
    if (clear) {
      clear.addEventListener('click', function () {
        state.teamId = '';
        state.teamName = '';
        setTab('sold');
      });
    }

    var search = $('pl-search');
    if (search) {
      var onSearch = function () {
        state.q = (search.value || '').trim();
        if (state.tab !== 'teams') { loadPlayers(false); }
      };
      search.addEventListener('input', onSearch);
      search.addEventListener('search', onSearch);
    }

    var teams = $('tracker-teams');
    if (teams) {
      teams.addEventListener('click', function (e) {
        if (e.target.closest && (e.target.closest('.bs2-eye-btn') || e.target.closest('.bs2-tiers-btn'))) { return; }
        var row = e.target.closest ? e.target.closest('[data-team-id]') : null;
        if (!row) { return; }
        var tid = row.getAttribute('data-team-id');
        if (!tid) { return; }
        filterSoldByTeam(tid, teamLabel(row));
      });
    }

    setTab('teams');
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }
})();
