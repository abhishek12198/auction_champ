/* Squad View — paged board over the balance Redis snapshot. */
(function () {
  'use strict';

  var PAGE = 12;
  var AUTO_MS = 12000;
  var HOLD_MS = 8000;
  var GAP = 8;
  var ACCENTS = ['#7c3aed', '#f59e0b', '#ef4444', '#22c55e', '#3b82f6', '#06b6d4', '#eab308', '#a855f7', '#14b8a6', '#f97316'];
  var root = document.documentElement;
  var app = document.getElementById('sqApp');
  var rowsEl = document.getElementById('sqRows');
  var jsonUrl = root.getAttribute('data-json-url') || '';
  var pollTimer = null;
  var state = {
    teams: [],
    byTeam: {},
    page: 0,
    pageKey: '',
    visible: 5,
    saleId: 0,
    flashUntil: 0,
    holdUntil: 0,
    primed: false,
    autoTimer: null,
    flashTimer: null
  };

  function fmt(n) {
    n = Math.round(Number(n) || 0);
    return String(n).replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  }
  function safeSrc(url) {
    url = String(url || '');
    if (url.indexOf('/') === 0 || url.indexOf('https://') === 0 || url.indexOf('http://') === 0) return url;
    return '';
  }
  function facePhoto(url) {
    url = safeSrc(url);
    if (!url || url.indexOf('/auction/public/image/') < 0) return url;
    if (url.indexOf('sz=bs') >= 0) return url.replace('sz=bs', 'sz=sq');
    if (url.indexOf('sz=') < 0) return url + (url.indexOf('?') >= 0 ? '&' : '?') + 'sz=sq';
    return url;
  }
  function initials(name) {
    var parts = String(name || '').trim().split(/\s+/).filter(Boolean);
    if (!parts.length) return 'TM';
    if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
    return (parts[0].charAt(0) + parts[1].charAt(0)).toUpperCase();
  }
  function shortName(name) {
    var parts = String(name || '').trim().split(/\s+/).filter(Boolean);
    if (!parts.length) return '';
    if (parts.length === 1) return parts[0].toUpperCase();
    return (parts[0].charAt(0) + '. ' + parts[parts.length - 1]).toUpperCase();
  }
  function cardName(name) {
    var full = String(name || '').trim();
    if (!full) return '';
    if (full.length <= 12) return full.toUpperCase();
    return shortName(full);
  }
  function roleLabel(role) {
    return String(role || '').trim();
  }
  function setText(el, text) {
    if (el && el.textContent !== text) el.textContent = text;
  }
  function setLive(kind) {
    var pill = document.getElementById('sqLive');
    if (!pill) return;
    var label = pill.querySelector('.sq-live-label');
    pill.classList.remove('is-wait', 'is-down');
    var text = 'LIVE';
    if (kind === 'wait') { text = 'RECONNECTING'; pill.classList.add('is-wait'); }
    else if (kind === 'down') { text = 'CONNECTION LOST'; pill.classList.add('is-down'); }
    setText(label, text);
  }

  function ensureChrome() {
    var head = document.querySelector('.sq-head');
    if (!head || document.getElementById('sqPager')) return;
    var pager = document.createElement('div');
    pager.className = 'sq-pager';
    pager.id = 'sqPager';
    pager.hidden = true;
    var label = document.createElement('span');
    label.className = 'sq-page-label';
    label.id = 'sqPageLabel';
    var pages = document.createElement('div');
    pages.className = 'sq-pages';
    pages.id = 'sqPages';
    pager.appendChild(label);
    pager.appendChild(pages);
    var live = document.getElementById('sqLive');
    head.insertBefore(pager, live || null);
  }

  function indexSold(payload) {
    var map = {};
    var sold = ((payload && payload.players) || {}).sold || [];
    var i;
    for (i = 0; i < sold.length; i++) {
      var row = sold[i];
      var tid = Number(row.team_id) || 0;
      if (!tid) continue;
      if (!map[tid]) map[tid] = [];
      map[tid].push(row);
    }
    Object.keys(map).forEach(function (key) {
      map[key].sort(function (a, b) {
        var seqA = Number(a.sold_seq) || 0;
        var seqB = Number(b.sold_seq) || 0;
        if (seqA !== seqB) return seqB - seqA;
        return (Number(b.id) || 0) - (Number(a.id) || 0);
      });
    });
    return map;
  }

  function newestSale(byTeam, teams) {
    var best = null;
    var i;
    for (i = 0; i < teams.length; i++) {
      var list = byTeam[Number(teams[i].team_id) || 0] || [];
      if (!list.length) continue;
      var player = list[0];
      var seq = Number(player.sold_seq) || 0;
      var id = Number(player.id) || 0;
      if (!best || seq > best.seq || (seq === best.seq && id > best.id)) {
        best = { seq: seq, id: id, auctionId: teams[i].id, index: i };
      }
    }
    return best;
  }

  function pageSize() {
    var n = state.teams.length;
    if (n <= PAGE) return n || 1;
    return PAGE;
  }
  function pageCount() {
    var n = state.teams.length;
    if (n <= PAGE) return 1;
    return Math.ceil(n / PAGE);
  }
  function geometry(count) {
    if (count <= 6) return { cols: 1, rows: Math.max(count, 1) };
    return { cols: 2, rows: Math.ceil(count / 2) };
  }
  function pageSlice() {
    var size = state.teams.length > PAGE ? PAGE : state.teams.length;
    var start = state.teams.length > PAGE ? state.page * PAGE : 0;
    return { start: start, teams: state.teams.slice(start, start + size) };
  }

  function photoNode(url, label) {
    url = facePhoto(url);
    if (url) {
      var img = document.createElement('img');
      img.className = 'sq-photo';
      img.alt = '';
      img.src = url;
      return img;
    }
    var ph = document.createElement('span');
    ph.className = 'sq-ph';
    ph.textContent = (label || '?').slice(0, 2).toUpperCase();
    return ph;
  }

  function markCard(card, player) {
    var hot = Number(player.id) === state.saleId && state.saleId;
    card.classList.toggle('is-new', !!hot);
    card.classList.toggle('is-hot', !!(hot && Date.now() < state.flashUntil));
  }

  function buildCard(player) {
    var card = document.createElement('article');
    card.className = 'sq-card';
    card.setAttribute('data-pid', String(player.id));
    card.title = player.name || '';
    var frame = document.createElement('div');
    frame.className = 'sq-frame';
    frame.appendChild(photoNode(player.photo_url, shortName(player.name) || player.name));
    card.appendChild(frame);
    var meta = document.createElement('div');
    meta.className = 'sq-meta';
    var name = document.createElement('div');
    name.className = 'sq-name';
    name.textContent = cardName(player.name);
    var role = document.createElement('div');
    role.className = 'sq-role';
    role.textContent = roleLabel(player.role);
    var pts = document.createElement('div');
    pts.className = 'sq-pts';
    pts.textContent = fmt(player.points);
    meta.appendChild(name);
    meta.appendChild(role);
    meta.appendChild(pts);
    card.appendChild(meta);
    markCard(card, player);
    return card;
  }

  function updateCard(card, player) {
    var name = cardName(player.name);
    setText(card.querySelector('.sq-name'), name);
    if (card.title !== (player.name || '')) card.title = player.name || '';
    setText(card.querySelector('.sq-pts'), fmt(player.points));
    setText(card.querySelector('.sq-role'), roleLabel(player.role));
    var want = facePhoto(player.photo_url);
    var frame = card.querySelector('.sq-frame') || card;
    var img = frame.querySelector('.sq-photo');
    var ph = frame.querySelector('.sq-ph');
    if (want) {
      if (!img) {
        if (ph) ph.remove();
        frame.insertBefore(photoNode(want, player.name), frame.firstChild);
      } else if (img.getAttribute('src') !== want) {
        img.src = want;
      }
    } else if (!ph) {
      if (img) img.remove();
      frame.insertBefore(photoNode('', player.name), frame.firstChild);
    }
    markCard(card, player);
  }

  function reconcile(strip, players) {
    if (!strip) return;
    var shown = players.slice(0, Math.max(0, state.visible));
    var extra = Math.max(0, players.length - shown.length);
    var byId = {};
    var cards = strip.querySelectorAll('.sq-card');
    var i;
    for (i = 0; i < cards.length; i++) byId[cards[i].getAttribute('data-pid')] = cards[i];
    var frag = document.createDocumentFragment();
    var keep = {};
    for (i = 0; i < shown.length; i++) {
      var player = shown[i];
      var id = String(player.id);
      keep[id] = 1;
      var node = byId[id];
      if (!node) node = buildCard(player);
      else updateCard(node, player);
      frag.appendChild(node);
    }
    for (i = 0; i < cards.length; i++) {
      if (!keep[cards[i].getAttribute('data-pid')]) cards[i].remove();
    }
    var chip = strip.querySelector('.sq-more');
    strip.insertBefore(frag, chip);
    if (extra > 0) {
      if (!chip) {
        chip = document.createElement('div');
        chip.className = 'sq-more';
        strip.appendChild(chip);
      }
      setText(chip, '+' + extra);
      chip.title = extra === 1 ? '1 more player' : (extra + ' more players');
    } else if (chip) {
      chip.remove();
    }
  }

  function fillStats(row, team) {
    var maxPlayers = Math.max(0, Math.round(Number(team.max_players) || 0));
    var remaining = Math.max(0, Math.round(Number(team.remaining_players_count) || 0));
    var added = Math.max(0, maxPlayers - remaining);
    setText(row.querySelector('[data-k="pts"]'), fmt(team.remaining_points));
    setText(row.querySelector('[data-k="left"]'), added + ' / ' + maxPlayers);
  }

  function rowIsSale(players) {
    if (!state.saleId || Date.now() >= state.flashUntil) return false;
    var i;
    for (i = 0; i < players.length; i++) {
      if (Number(players[i].id) === state.saleId) return true;
    }
    return false;
  }

  function buildRow(team, players, index) {
    var row = document.createElement('section');
    row.className = 'sq-row';
    if (rowIsSale(players)) row.classList.add('is-sale');
    row.setAttribute('data-auction', String(team.id || ''));
    row.style.setProperty('--accent', ACCENTS[index % ACCENTS.length]);
    var teamBox = document.createElement('div');
    teamBox.className = 'sq-team';
    var logo = safeSrc(team.logo_url);
    var mark = document.createElement(logo ? 'img' : 'span');
    if (logo) {
      mark.className = 'sq-logo';
      mark.alt = '';
      mark.src = logo;
      mark.addEventListener('error', function () {
        var ph = document.createElement('span');
        ph.className = 'sq-logo-ph';
        ph.textContent = initials(team.name);
        mark.replaceWith(ph);
      });
    } else {
      mark.className = 'sq-logo-ph';
      mark.textContent = initials(team.name);
    }
    var copy = document.createElement('div');
    copy.className = 'sq-team-copy';
    var name = document.createElement('div');
    name.className = 'sq-tname';
    name.textContent = String(team.name || 'Team').toUpperCase();
    var pts = document.createElement('div');
    pts.className = 'sq-statline';
    pts.innerHTML = '<b data-k="pts"></b><span>left</span>';
    var left = document.createElement('div');
    left.className = 'sq-statline';
    left.innerHTML = '<span>Squad</span><b data-k="left"></b>';
    copy.appendChild(name);
    copy.appendChild(pts);
    copy.appendChild(left);
    teamBox.appendChild(mark);
    teamBox.appendChild(copy);
    var strip = document.createElement('div');
    strip.className = 'sq-players';
    row.appendChild(teamBox);
    row.appendChild(strip);
    fillStats(row, team);
    reconcile(strip, players);
    return row;
  }

  function paintHeader(meta) {
    meta = meta || {};
    var name = meta.name || (app && app.getAttribute('data-name')) || '';
    var edition = meta.edition || (app && app.getAttribute('data-edition')) || '';
    var logo = safeSrc(meta.logo_url || (app && app.getAttribute('data-logo')) || '');
    setText(document.getElementById('sqTourName'), name);
    var chip = document.getElementById('sqEdition');
    if (chip) {
      setText(chip, edition);
      chip.hidden = !edition;
    }
    var img = document.querySelector('.sq-tour-logo');
    if (img) {
      if (logo) {
        if (img.getAttribute('src') !== logo) img.src = logo;
        img.hidden = false;
      } else {
        img.hidden = true;
      }
    }
    if (name) document.title = name + ' — Squad View';
  }

  function estimateVisible(cols, roomy) {
    var colW = (window.innerWidth || 1280) / Math.max(1, cols);
    var team = window.innerWidth < 720 ? 140 : 210;
    var strip = Math.max(80, colW - team - 36);
    var card = roomy ? 116 : 86;
    var chip = 56;
    var n = Math.floor((strip - chip) / card);
    if (n < 1) n = 1;
    return n;
  }

  function measuredVisible(playerCount) {
    var strip = rowsEl && rowsEl.querySelector('.sq-players');
    var width = strip ? strip.clientWidth : 0;
    if (!playerCount || !width) return state.visible || 4;
    var card = rowsEl.querySelector('.sq-card');
    var cardW = card ? card.getBoundingClientRect().width : (rowsEl.classList.contains('is-roomy') ? 108 : 78);
    var step = (cardW || 78) + GAP;
    var fitAll = Math.floor((width + GAP) / step);
    if (playerCount <= fitAll) return playerCount;
    var chip = 56;
    var fit = Math.floor((width - chip) / step);
    if (fit < 1) fit = 1;
    return fit;
  }

  function maxRoster(teams) {
    var max = 0;
    var i;
    for (i = 0; i < teams.length; i++) {
      var list = state.byTeam[Number(teams[i].team_id) || 0] || [];
      if (list.length > max) max = list.length;
    }
    return max;
  }

  function paintPager() {
    var pager = document.getElementById('sqPager');
    var label = document.getElementById('sqPageLabel');
    var box = document.getElementById('sqPages');
    if (!pager || !box) return;
    var pages = pageCount();
    pager.hidden = pages < 2;
    setText(label, (state.page + 1) + ' / ' + pages);
    var size = state.teams.length > PAGE ? PAGE : state.teams.length;
    var labels = [];
    var i;
    for (i = 0; i < pages; i++) {
      var from = i * size + 1;
      var to = Math.min(state.teams.length, from + size - 1);
      labels.push(from === to ? String(from) : (from + '\u2013' + to));
    }
    var buttons = box.querySelectorAll('.sq-page');
    if (buttons.length !== labels.length) {
      box.innerHTML = '';
      for (i = 0; i < labels.length; i++) {
        var btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'sq-page';
        btn.textContent = labels[i];
        btn.setAttribute('data-page', String(i));
        btn.addEventListener('click', function (ev) {
          goTo(Number(ev.currentTarget.getAttribute('data-page')) || 0);
        });
        box.appendChild(btn);
      }
      buttons = box.querySelectorAll('.sq-page');
    } else {
      for (i = 0; i < buttons.length; i++) setText(buttons[i], labels[i]);
    }
    for (i = 0; i < buttons.length; i++) {
      var on = i === state.page;
      buttons[i].classList.toggle('is-on', on);
      buttons[i].setAttribute('aria-pressed', on ? 'true' : 'false');
    }
  }

  function applyRows(slice, rebuild) {
    var geo = geometry(slice.teams.length);
    rowsEl.classList.toggle('is-cols-2', geo.cols === 2);
    rowsEl.classList.toggle('is-roomy', geo.rows > 0 && geo.rows <= 4);
    rowsEl.classList.toggle('is-solo', geo.rows > 0 && geo.rows <= 2);
    rowsEl.style.setProperty('--rows', String(geo.rows || 1));
    if (!slice.teams.length) {
      rowsEl.innerHTML = '<div class="sq-empty">No teams on this tournament yet</div>';
      state.pageKey = '';
      return;
    }
    var key = slice.teams.map(function (team) { return team.id; }).join(',');
    var i;
    if (rebuild || key !== state.pageKey) {
      var frag = document.createDocumentFragment();
      for (i = 0; i < slice.teams.length; i++) {
        var built = state.byTeam[Number(slice.teams[i].team_id) || 0] || [];
        frag.appendChild(buildRow(slice.teams[i], built, slice.start + i));
      }
      rowsEl.innerHTML = '';
      rowsEl.appendChild(frag);
      state.pageKey = key;
      return;
    }
    for (i = 0; i < slice.teams.length; i++) {
      var team = slice.teams[i];
      var players = state.byTeam[Number(team.team_id) || 0] || [];
      var row = rowsEl.querySelector('[data-auction="' + String(team.id) + '"]');
      if (!row) continue;
      fillStats(row, team);
      setText(row.querySelector('.sq-tname'), String(team.name || 'Team').toUpperCase());
      row.classList.toggle('is-sale', rowIsSale(players));
      reconcile(row.querySelector('.sq-players'), players);
    }
  }

  function paintBoard() {
    if (!rowsEl || !state.primed) return;
    var slice = pageSlice();
    var geo = geometry(slice.teams.length);
    var key = slice.teams.map(function (team) { return team.id; }).join(',');
    if (key !== state.pageKey) {
      state.visible = estimateVisible(geo.cols, geo.rows > 0 && geo.rows <= 4);
    }
    paintPager();
    applyRows(slice, false);
    var next = measuredVisible(maxRoster(slice.teams));
    if (next !== state.visible) {
      state.visible = next;
      applyRows(slice, false);
    }
  }

  function armFlash() {
    if (state.flashTimer) clearTimeout(state.flashTimer);
    state.flashTimer = null;
    var wait = state.flashUntil - Date.now();
    if (wait <= 0) return;
    state.flashTimer = setTimeout(function () {
      state.flashTimer = null;
      var hot = rowsEl ? rowsEl.querySelectorAll('.sq-card.is-hot, .sq-row.is-sale') : [];
      var i;
      for (i = 0; i < hot.length; i++) hot[i].classList.remove('is-hot', 'is-sale');
    }, wait + 40);
  }

  function scheduleAuto(delay) {
    if (state.autoTimer) {
      clearTimeout(state.autoTimer);
      state.autoTimer = null;
    }
    if (pageCount() < 2) return;
    state.autoTimer = setTimeout(function () {
      state.autoTimer = null;
      if (Date.now() < state.holdUntil) {
        scheduleAuto(Math.max(200, state.holdUntil - Date.now()));
        return;
      }
      state.page = (state.page + 1) % pageCount();
      paintBoard();
      scheduleAuto(AUTO_MS);
    }, delay);
  }

  function goTo(page) {
    var pages = pageCount();
    if (pages < 2) return;
    var next = ((page % pages) + pages) % pages;
    if (next === state.page) return;
    state.page = next;
    state.holdUntil = 0;
    paintBoard();
    scheduleAuto(AUTO_MS);
  }

  function applySquad(payload) {
    if (!payload || !Array.isArray(payload.teams) || !rowsEl) return;
    paintHeader(payload.squad_meta || {});
    var byTeam = indexSold(payload);
    var teams = payload.teams.slice().sort(function (a, b) {
      return (Number(a.id) || 0) - (Number(b.id) || 0);
    });
    var sale = newestSale(byTeam, teams);
    state.byTeam = byTeam;
    state.teams = teams;
    if (state.page >= pageCount()) state.page = 0;
    if (state.primed && sale && sale.id !== state.saleId) {
      state.flashUntil = Date.now() + HOLD_MS;
      state.holdUntil = state.flashUntil;
      var size = teams.length > PAGE ? PAGE : teams.length || 1;
      state.page = Math.floor(sale.index / size);
      scheduleAuto(HOLD_MS);
      armFlash();
    }
    if (sale) state.saleId = sale.id;
    state.primed = true;
    paintBoard();
    var purse = 0;
    var squad = 0;
    var i;
    for (i = 0; i < teams.length; i++) {
      purse = Math.max(purse, Number(teams[i].total_point) || 0);
      squad = Math.max(squad, Number(teams[i].max_players) || 0);
    }
    setText(document.getElementById('sqTeams'), teams.length + ' teams');
    setText(document.getElementById('sqSize'), 'Squad  ' + squad);
    setText(document.getElementById('sqPurse'), 'Max points  ' + fmt(purse));
    if (pageCount() < 2) {
      if (state.autoTimer) {
        clearTimeout(state.autoTimer);
        state.autoTimer = null;
      }
    } else if (!state.autoTimer) {
      scheduleAuto(AUTO_MS);
    }
  }

  ensureChrome();
  paintHeader({});
  var fs = document.getElementById('sqFs');
  function syncFs() {
    document.body.classList.toggle('is-fs', !!document.fullscreenElement);
  }
  if (fs) {
    fs.addEventListener('click', function () {
      if (document.fullscreenElement) {
        if (document.exitFullscreen) document.exitFullscreen();
      } else if (root.requestFullscreen) {
        root.requestFullscreen();
      }
    });
  }
  document.addEventListener('fullscreenchange', syncFs);
  if (app) {
    app.addEventListener('dblclick', function () {
      if (fs) fs.click();
    });
  }
  document.addEventListener('keydown', function (ev) {
    if (ev.altKey || ev.ctrlKey || ev.metaKey) return;
    if (ev.key === 'ArrowRight' || ev.key === 'ArrowDown' || ev.key === 'PageDown') {
      ev.preventDefault();
      goTo(state.page + 1);
    } else if (ev.key === 'ArrowLeft' || ev.key === 'ArrowUp' || ev.key === 'PageUp') {
      ev.preventDefault();
      goTo(state.page - 1);
    }
  });
  window.addEventListener('resize', function () { paintBoard(); });
  window.addEventListener('offline', function () { setLive('down'); });
  window.addEventListener('online', function () { setLive('wait'); refresh(); });

  function refresh() {
    if (!jsonUrl) return Promise.resolve();
    return fetch(jsonUrl, { cache: 'no-store', headers: { Accept: 'application/json' } })
      .then(function (res) {
        if (!res.ok) throw new Error('HTTP ' + res.status);
        return res.json();
      })
      .then(function (payload) {
        applySquad(payload);
        setLive('live');
      })
      .catch(function () {
        setLive('wait');
      });
  }
  function stopPoll() {
    if (pollTimer) {
      clearInterval(pollTimer);
      pollTimer = null;
    }
  }
  function startPoll() {
    stopPoll();
    refresh();
    pollTimer = setInterval(refresh, 8000);
  }

  if (window.AuctionChampSSE && window.AuctionChampSSE.enabled(root)) {
    window.AuctionChampSSE.bind({
      url: root.getAttribute('data-sse-url'),
      apply: function (payload) {
        applySquad(payload);
        setLive('live');
      },
      startPoll: startPoll,
      stopPoll: stopPoll,
      onError: function () { setLive('wait'); },
      onPing: function () { setLive('live'); }
    });
  } else {
    startPoll();
  }
})();
