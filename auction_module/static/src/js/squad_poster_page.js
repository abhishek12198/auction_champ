(function () {
  try {
    if (window.self !== window.top && document.body) {
      document.body.classList.add('is-embed');
    }
  } catch (eEmbed) {}

  // Nuke any leftover full-screen editor overlays that steal clicks
  (function killClickBlockers() {
    var nodes = document.querySelectorAll('.sp-peditor, #spPhotoEditor');
    for (var i = 0; i < nodes.length; i++) {
      var n = nodes[i];
      n.classList.remove('is-open');
      n.style.setProperty('position', 'relative', 'important');
      n.style.setProperty('inset', 'auto', 'important');
      n.style.setProperty('display', 'none', 'important');
      n.style.setProperty('pointer-events', 'none', 'important');
      n.style.setProperty('z-index', '2', 'important');
    }
    var preview = document.querySelector('.sp-preview-wrap');
    if (preview) preview.style.setProperty('pointer-events', 'auto', 'important');
    var scale = document.getElementById('spScaleBox');
    if (scale) scale.style.setProperty('pointer-events', 'auto', 'important');
    var canvasEl = document.getElementById('spCanvas');
    if (canvasEl) canvasEl.style.setProperty('pointer-events', 'auto', 'important');
  })();

  // Match .sp-canvas (1024×1536). A 1080×1350 capture crops the footer.
  var CANVAS_W = 1024, CANVAS_H = 1536;
  var shell = document.getElementById('spShell');
  var canvas = document.getElementById('spCanvas');
  var scaleBox = document.getElementById('spScaleBox');
  var zoomSel = document.getElementById('spZoom');
  var scaleSel = document.getElementById('spScale');
  var statusEl = document.getElementById('spStatus');
  var btnPng = document.getElementById('spDlPng');
  var btnJpg = document.getElementById('spDlJpg');
  var btnShare = document.getElementById('spShare');
  var btnPrint = document.getElementById('spPrint');
  var lastBlob = null;
  var lastName = '';
  var lastMime = 'image/png';

  function isMobile() {
    return window.matchMedia('(max-width: 820px)').matches
      || /Android|iPhone|iPad|iPod|Mobile/i.test(navigator.userAgent || '');
  }

  function isIOS() {
    return /iPad|iPhone|iPod/.test(navigator.userAgent || '')
      || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
  }

  function setStatus(msg, kind) {
    if (!statusEl) return;
    statusEl.textContent = msg || '';
    statusEl.className = 'sp-status' + (kind ? ' is-' + kind : '');
  }

  function fitZoomValue() {
    var embed = document.body && document.body.classList.contains('is-embed');
    var pad = embed ? 10 : 28;
    var chrome = 0;
    if (embed) {
      var tb = document.getElementById('spToolbar');
      chrome = (tb ? tb.offsetHeight : 0) + 8;
    }
    var availW = Math.max(160, (window.innerWidth || 360) - pad);
    var availH = Math.max(160, (window.innerHeight || 500) - (embed ? chrome : 40));
    var z = embed ? Math.min(availW / CANVAS_W, availH / CANVAS_H) : (availW / CANVAS_W);
    return Math.max(0.12, Math.min(0.92, Math.round(z * 100) / 100));
  }

  function currentZoom() {
    var v = zoomSel && zoomSel.value;
    if (!v || v === 'auto') return fitZoomValue();
    return parseFloat(v) || fitZoomValue();
  }

  function applyZoom() {
    var z = currentZoom();
    if (!scaleBox) return;
    // Prefer CSS zoom: hit-testing matches what you see (transform:scale often breaks clicks)
    var useCssZoom = true;
    try {
      if (typeof CSS !== 'undefined' && CSS.supports && !CSS.supports('zoom', '1')) useCssZoom = false;
    } catch (eZ) {}
    // Firefox historically weak on zoom
    if (/firefox/i.test(navigator.userAgent || '')) useCssZoom = false;
    if (useCssZoom) {
      scaleBox.style.zoom = String(z);
      scaleBox.style.transform = 'none';
      scaleBox.style.transformOrigin = 'top center';
      scaleBox.style.marginBottom = '0';
    } else {
      scaleBox.style.zoom = '';
      scaleBox.style.transform = 'scale(' + z + ')';
      scaleBox.style.transformOrigin = 'top center';
      scaleBox.style.marginBottom = ((CANVAS_H * z) - CANVAS_H) + 'px';
    }
  }

  var BG_KEY = 'acSquadPosterBg';
  var BG_OPTS = ['stadium-fire','inferno','night-flood','pitch-green','gold-arena','ice-night','royal','carbon'];

  function currentBg() {
    var bg = (shell && shell.getAttribute('data-bg')) || 'stadium-fire';
    try {
      var saved = window.localStorage.getItem(BG_KEY);
      if (saved && BG_OPTS.indexOf(saved) !== -1) bg = saved;
    } catch (e) {}
    return bg;
  }

  function applyBg(bg) {
    if (!bg || BG_OPTS.indexOf(bg) === -1) bg = 'stadium-fire';
    if (shell) shell.setAttribute('data-bg', bg);
    document.querySelectorAll('.sp-bg-chip').forEach(function (b) {
      b.classList.toggle('is-active', b.getAttribute('data-bg') === bg);
    });
    try { window.localStorage.setItem(BG_KEY, bg); } catch (e2) {}
  }

  document.querySelectorAll('.sp-bg-chip').forEach(function (btn) {
    btn.addEventListener('click', function () {
      applyBg(btn.getAttribute('data-bg'));
    });
  });
  applyBg(currentBg());

  if (zoomSel) zoomSel.addEventListener('change', applyZoom);
  window.addEventListener('resize', function () {
    if (!zoomSel || zoomSel.value === 'auto') applyZoom();
    sizeSquareCards();
  });
  applyZoom();

  // Desktop export is 2× the 1024×1536 poster. Phones stay at 1× to avoid OOM.
  if (scaleSel) scaleSel.value = isMobile() ? '1' : '2';
  // On phones, JPG is the fast path — nudge the primary label
  if (isMobile() && btnJpg) {
    btnJpg.textContent = 'Save JPG (fast)';
  }
  if (isMobile() && btnPng) {
    btnPng.textContent = 'Save image';
  }

  function fitTeamName() {
    var left = canvas && canvas.querySelector('.sp-team-left');
    var name = canvas && canvas.querySelector('.sp-team-name');
    if (!left || !name) return;
    // Reset scale before measuring
    name.style.transform = 'none';
    name.style.transformOrigin = 'left bottom';
    var maxW = Math.max(40, left.clientWidth - 8);
    var widest = 0;
    name.querySelectorAll('.sp-team-word-face').forEach(function (el) {
      widest = Math.max(widest, el.scrollWidth || el.offsetWidth || 0);
    });
    if (widest < 8) return;
    var scale = Math.min(1, maxW / widest);
    scale = Math.max(0.42, scale);
    name.style.transform = scale < 0.999 ? ('scale(' + scale + ')') : 'none';
  }

  function fitTournamentName() {
    var wrap = canvas && canvas.querySelector('.sp-tourn-titles');
    var title = canvas && (canvas.querySelector('#spTournTitle') || canvas.querySelector('.sp-type--single'));
    if (!wrap || !title) return;
    title.style.transform = 'none';
    title.style.fontSize = '42px';
    var face = title.querySelector('.sp-type-face') || title;
    var maxW = Math.max(80, wrap.clientWidth - 12);
    var textW = face.scrollWidth || face.offsetWidth || title.scrollWidth || 0;
    if (textW < 8) return;
    // Prefer shrinking font-size (keeps one visual size) over multi-line wrap
    var scale = Math.min(1, maxW / textW);
    var px = Math.max(18, Math.floor(42 * scale));
    title.style.fontSize = px + 'px';
    // If still slightly wide after integer px, nudge with scale
    textW = face.scrollWidth || face.offsetWidth || 0;
    if (textW > maxW + 2) {
      var s2 = Math.max(0.55, maxW / textW);
      title.style.transform = 'scale(' + s2 + ')';
    }
  }

  function applyCardBox(cards, w, h) {
    Array.prototype.forEach.call(cards, function (card) {
      card.style.width = w + 'px';
      card.style.height = h + 'px';
      card.style.maxWidth = w + 'px';
      card.style.flex = '0 0 ' + w + 'px';
      card.style.aspectRatio = 'auto';
    });
  }

  function sizeSquareCards() {
    var layer = canvas && canvas.querySelector('.sp-layer');
    var grid = canvas && canvas.querySelector('.sp-grid-sym');
    var squad = canvas && canvas.querySelector('.sp-squad');
    if (!layer || !squad || !grid) {
      fitTeamName();
      fitTournamentName();
      return;
    }

    var cols = parseInt(getComputedStyle(grid).getPropertyValue('--sp-cols'), 10) || 5;
    var gap = parseFloat(getComputedStyle(grid).getPropertyValue('--sp-card-gap')) || 8;
    var rowGap = parseFloat(getComputedStyle(grid).getPropertyValue('--sp-row-gap')) || 8;
    var rowsEls = grid.querySelectorAll('.sp-grid-row');
    var rows = rowsEls.length || 1;

    var kids = layer.children;
    var layerGap = parseFloat(getComputedStyle(layer).gap) || 3;
    var usedOutside = 0;
    for (var i = 0; i < kids.length; i++) {
      if (kids[i] === squad) continue;
      usedOutside += kids[i].offsetHeight || 0;
    }
    usedOutside += Math.max(0, kids.length - 1) * layerGap;
    var bandH = 0;
    squad.querySelectorAll('.sp-band, .sp-cat-bar').forEach(function (b) {
      bandH += b.offsetHeight || 0;
    });
    var availH = Math.max(120, (layer.clientHeight || 0) - usedOutside - bandH - 8);
    var availW = grid.clientWidth || squad.clientWidth || 1000;
    var colW = Math.max(48, Math.floor((availW - (cols - 1) * gap) / cols));

    // Icon / key players sit above the squad, centered and larger.
    // They are not in .sp-grid-row, so they need their own box — otherwise
    // min-height:0 collapses the photo to nothing and the grid covers their space.
    var hero = squad.querySelector('.sp-icon-hero-row');
    var heroCards = hero ? hero.querySelectorAll('.sp-card') : [];
    var heroCount = heroCards.length;
    var heroGap = 14;
    var heroExtra = 12;
    var fitW = colW;
    if (hero && heroCount) {
      var hs = getComputedStyle(hero);
      heroGap = parseFloat(hs.columnGap || hs.gap) || 14;
      heroExtra = (parseFloat(hs.paddingTop) || 0) + (parseFloat(hs.paddingBottom) || 0)
        + (parseFloat(hs.marginTop) || 0) + (parseFloat(hs.marginBottom) || 0);
      var heroAvailW = Math.max(80, (hero.clientWidth || availW) - 8);
      fitW = Math.floor((heroAvailW - Math.max(0, heroCount - 1) * heroGap) / heroCount);
    }

    // When icons are present, squad photos stay at 90% of the icon side
    // (icon = 100 → squad = 90). Size both from the same fit so leftover
    // height does not shrink the grid cards into tiny squares.
    // One squad row: drop the hard 300px cap and size from the real card
    // count so the photos grow into the empty poster space.
    var ICON_TO_SQUAD = 0.9;
    var heroSide = 0;
    var cardW;
    var cardH;
    var heroBlock = 0;
    if (heroCount) {
      var gridGaps = Math.max(0, rows - 1) * rowGap;
      var heightBudget = Math.max(120, availH - heroExtra - gridGaps);
      var squadColW = colW;
      if (rows === 1 && rowsEls[0]) {
        var oneRowCount = rowsEls[0].querySelectorAll('.sp-card').length || cols;
        oneRowCount = Math.max(1, oneRowCount);
        squadColW = Math.max(
          48,
          Math.floor((availW - (oneRowCount - 1) * gap) / oneRowCount)
        );
      }
      // heroSide + rows * (0.9 * heroSide) <= heightBudget
      var byHeight = Math.floor(heightBudget / (1 + ICON_TO_SQUAD * rows));
      var widthCap = rows === 1 ? 480 : 300;
      var byWidth = Math.min(fitW, Math.floor(squadColW / ICON_TO_SQUAD), widthCap);
      heroSide = Math.max(96, Math.min(byHeight, byWidth));
      cardW = Math.max(48, Math.floor(heroSide * ICON_TO_SQUAD));
      if (cardW > squadColW) {
        cardW = squadColW;
        heroSide = Math.min(fitW, Math.floor(cardW / ICON_TO_SQUAD), widthCap);
        cardW = Math.max(48, Math.floor(heroSide * ICON_TO_SQUAD));
      }
      cardH = cardW;
      heroBlock = heroSide + heroExtra;
      applyCardBox(heroCards, heroSide, heroSide);
    } else {
      var rowH = Math.max(56, Math.floor((availH - (rows - 1) * rowGap) / rows));
      cardW = Math.min(colW, rowH);
      cardH = cardW;
      if (cardW < 48) cardW = Math.max(40, colW);
      // No icons and only one squad row: grow squares into leftover height.
      if (rows === 1 && rowsEls[0]) {
        var aloneCount = rowsEls[0].querySelectorAll('.sp-card').length || cols;
        aloneCount = Math.max(1, aloneCount);
        var aloneColW = Math.max(
          48,
          Math.floor((availW - (aloneCount - 1) * gap) / aloneCount)
        );
        var aloneByH = Math.max(56, Math.floor(availH - 4));
        cardW = Math.min(aloneColW, aloneByH, 480);
        cardH = cardW;
      }
    }

    rowsEls.forEach(function (row) {
      var cards = row.querySelectorAll('.sp-card');
      applyCardBox(cards, cardW, cardH);
    });
    squad.style.setProperty('--sp-card-side', cardW + 'px');
    squad.style.setProperty('--sp-row-gap', rowGap + 'px');
    squad.style.setProperty('--sp-icon-hero-side', heroSide + 'px');
    squad.style.setProperty('--sp-icon-hero-h', heroBlock + 'px');

    var srow = canvas && canvas.querySelector('.sp-sponsors-row');
    if (srow) {
      var sGap = parseFloat(getComputedStyle(srow).getPropertyValue('--sp-card-gap')) || 6;
      var sCols = parseInt(getComputedStyle(srow).getPropertyValue('--sp-cols'), 10) || 10;
      var sw = srow.clientWidth;
      var sSide = Math.max(36, Math.floor((sw - (sCols - 1) * sGap) / sCols));
      srow.querySelectorAll('.sp-sponsor').forEach(function (box) {
        box.style.width = sSide + 'px';
        box.style.height = sSide + 'px';
        box.style.maxWidth = sSide + 'px';
        box.style.flex = '0 0 ' + sSide + 'px';
      });
    }
    fitTeamName();
    fitTournamentName();
    if (typeof reapplyAllPhotoStates === 'function') reapplyAllPhotoStates();
  }

  sizeSquareCards();
  setTimeout(sizeSquareCards, 50);
  setTimeout(sizeSquareCards, 300);
  setTimeout(applyZoom, 60);

  function safeName(s, fallback) {
    var out = String(s || '')
      .trim()
      .replace(/[^\w\-]+/g, '_')
      .replace(/_+/g, '_')
      .replace(/^_|_$/g, '')
      .slice(0, 40);
    return out || (fallback || '');
  }

  function posterTeamName() {
    var fromAttr = shell && shell.getAttribute('data-team-name');
    if (fromAttr) return fromAttr;
    // title: "Squad Poster — TEAM NAME | AuctionChamp"
    var t = document.title || '';
    var m = t.match(/—\s*(.+?)\s*\|/);
    if (m && m[1]) return m[1].trim();
    var parts = t.split('—');
    if (parts.length > 1) return parts[1].split('|')[0].trim();
    return 'Team';
  }

  function posterTournamentName() {
    return (shell && shell.getAttribute('data-tournament-name')) || '';
  }

  function posterFileName(fmt) {
    var team = safeName(posterTeamName(), 'Team');
    var tourn = safeName(posterTournamentName(), '');
    var base = tourn ? (team + '_' + tourn) : team;
    if (base.length > 72) base = base.slice(0, 72).replace(/_+$/, '');
    return base + '_Squad_poster.' + (fmt === 'jpg' ? 'jpg' : 'png');
  }

  function showShareBtn(show) {
    if (!btnShare) return;
    btnShare.style.display = show ? '' : 'none';
  }

  function openImagePreview(blob, filename) {
    var url = URL.createObjectURL(blob);
    var w = window.open('', '_blank');
    if (w) {
      w.document.write(
        '<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1"/>'
        + '<title>' + filename + '</title>'
        + '<style>html,body{margin:0;background:#111;color:#fff;font-family:sans-serif;text-align:center}'
        + 'p{padding:12px;font-size:14px}img{max-width:100%;height:auto;display:block;margin:0 auto}</style></head><body>'
        + '<p>Long-press the image → <b>Save Image</b> / Share</p>'
        + '<img src="' + url + '" alt="Squad poster"/>'
        + '</body></html>'
      );
      w.document.close();
      setStatus('Long-press the image to save it to your phone', 'ok');
      return true;
    }
    // Popup blocked — navigate same tab
    window.location.href = url;
    return false;
  }

  function downloadBlob(blob, filename) {
    lastBlob = blob;
    lastName = filename;
    lastMime = blob.type || 'image/png';
    showShareBtn(true);
    // Share must run inside the tap. After html2canvas it is no longer a
    // user gesture, so phones ignore navigator.share and window.open.
    if (isIOS()) {
      showSaveSheet(blob, filename);
      return;
    }
    legacyDownload(blob, filename);
  }

  function showSaveSheet(blob, filename) {
    var url = URL.createObjectURL(blob);
    var old = document.getElementById('spSaveSheet');
    if (old && old.parentNode) old.parentNode.removeChild(old);
    var sheet = document.createElement('div');
    sheet.id = 'spSaveSheet';
    sheet.setAttribute('style',
      'position:fixed;inset:0;z-index:2147483646;background:rgba(0,0,0,.92);'
      + 'display:flex;flex-direction:column;align-items:center;padding:16px 12px 24px;'
      + 'overflow:auto;-webkit-overflow-scrolling:touch');
    sheet.innerHTML =
      '<p style="color:#fff;font:700 15px/1.35 sans-serif;text-align:center;margin:4px 0 12px">'
      + 'Long-press the image, then choose Save Image</p>'
      + '<img alt="Squad poster" style="max-width:100%;height:auto;border-radius:8px" src="' + url + '"/>'
      + '<button type="button" id="spSaveSheetClose" style="margin-top:16px;min-height:46px;'
      + 'padding:10px 22px;border:0;border-radius:999px;font-weight:700;background:#e8c547;color:#111">'
      + 'Close</button>';
    document.body.appendChild(sheet);
    var closeBtn = document.getElementById('spSaveSheetClose');
    if (closeBtn) {
      closeBtn.addEventListener('click', function () {
        if (sheet.parentNode) sheet.parentNode.removeChild(sheet);
        URL.revokeObjectURL(url);
      });
    }
    setStatus('Long-press the image to save it', 'ok');
  }

  function legacyDownload(blob, filename) {
    var url = URL.createObjectURL(blob);
    var a = document.createElement('a');
    a.href = url;
    a.download = filename;
    a.rel = 'noopener';
    document.body.appendChild(a);
    a.click();
    setTimeout(function () { URL.revokeObjectURL(url); a.remove(); }, 4000);
    setStatus('Downloaded · ' + filename, 'ok');
    // Some mobile browsers ignore the download attribute. Keep a visible copy.
    if (isMobile()) showSaveSheet(blob, filename);
  }

  if (btnShare) {
    btnShare.addEventListener('click', function () {
      if (!lastBlob) {
        setStatus('Save the poster first, then Share', 'err');
        return;
      }
      if (!(navigator.share && navigator.canShare)) {
        openImagePreview(lastBlob, lastName || 'squad_poster.png');
        return;
      }
      try {
        var file = new File([lastBlob], lastName || 'squad_poster.png', { type: lastMime });
        if (!navigator.canShare({ files: [file] })) {
          openImagePreview(lastBlob, lastName || 'squad_poster.png');
          return;
        }
        navigator.share({ files: [file], title: 'Squad Poster' }).catch(function () {});
      } catch (e) {
        openImagePreview(lastBlob, lastName || 'squad_poster.png');
      }
    });
  }

  function exportPoster(fmt) {
    if (!window.html2canvas) {
      setStatus('Export library missing. Hard-refresh the page.', 'err');
      return;
    }
    var mobile = isMobile();
    var scale = parseInt(scaleSel && scaleSel.value, 10) || 1;
    if (mobile) scale = 1;
    var buttons = [btnPng, btnJpg, btnShare];
    buttons.forEach(function (b) { if (b) b.disabled = true; });
    setStatus(mobile ? 'Saving…' : 'Preparing poster…', '');

    var hitLayer = document.getElementById('spCardHitLayer');
    var hitPrev = hitLayer ? hitLayer.style.display : '';
    if (hitLayer) hitLayer.style.display = 'none';

    var prev = scaleBox ? scaleBox.style.transform : '';
    var prevOrigin = scaleBox ? scaleBox.style.transformOrigin : '';
    var prevZoom = scaleBox ? scaleBox.style.zoom : '';
    var prevCanvasW = canvas ? canvas.style.width : '';
    var prevCanvasH = canvas ? canvas.style.height : '';
    var photoBackups = [];
    var softBackups = [];

    // Capture the poster the editor is showing. Forcing 4:5 (1080×1350)
    // clipped the slogan and the bottom of the last row.
    if (scaleBox) {
      scaleBox.style.zoom = '1';
      scaleBox.style.transform = 'none';
      scaleBox.style.transformOrigin = 'top left';
      scaleBox.style.marginBottom = '0';
    }
    if (canvas) {
      canvas.style.width = '';
      canvas.style.height = '';
    }
    var captureW = CANVAS_W;
    var captureH = CANVAS_H;

  function restoreExportUi() {
    // Restore baked photos
    photoBackups.forEach(function (b) {
      try {
        if (b.wrap && b.html != null) b.wrap.innerHTML = b.html;
      } catch (e) {}
    });
    photoBackups = [];
    softBackups.forEach(function (k) {
      k.el.style.visibility = k.v || '';
      k.el.style.display = k.d || '';
      k.el.style.filter = k.f || '';
      k.el.style.mixBlendMode = k.m || '';
    });
    softBackups = [];
    if (canvas) {
      canvas.classList.remove('is-exporting');
      canvas.style.width = prevCanvasW || '';
      canvas.style.height = prevCanvasH || '';
    }
    if (hitLayer) hitLayer.style.display = hitPrev || '';
    if (scaleBox) {
      scaleBox.style.zoom = prevZoom || '';
      scaleBox.style.transform = prev || '';
      scaleBox.style.transformOrigin = prevOrigin || 'top center';
    }
    sizeSquareCards();
    applyZoom();
    restoreSloganLogoSrc();
  }

  function restoreSloganLogoSrc() {
    var logo = canvas && canvas.querySelector('.sp-slogan-logo');
    if (!logo) return;
    var prevSrc = logo.getAttribute('data-sp-export-prev');
    if (prevSrc) {
      logo.setAttribute('src', prevSrc);
      logo.removeAttribute('data-sp-export-prev');
    }
    logo.style.filter = '';
    logo.style.opacity = '';
  }

  function softHide(sel) {
    if (!canvas) return;
    canvas.querySelectorAll(sel).forEach(function (el) {
      softBackups.push({
        el: el,
        v: el.style.visibility,
        d: el.style.display,
        f: el.style.filter,
        m: el.style.mixBlendMode
      });
      el.style.visibility = 'hidden';
      el.style.display = 'none';
      el.style.filter = 'none';
      el.style.mixBlendMode = 'normal';
    });
  }

  /** Draw each card photo into its square so the export is not shifted by CSS transform. */
  function bakeCardPhotos(done) {
    if (!canvas) { done(); return; }
    var wraps = canvas.querySelectorAll('.sp-card-photo-wrap');
    if (!wraps.length) { done(); return; }
    var i = 0;
    function next() {
      if (i >= wraps.length) { done(); return; }
      var wrap = wraps[i++];
      var img = wrap.querySelector('.sp-card-photo');
      if (!img || !img.naturalWidth) { next(); return; }
      var w = Math.max(32, wrap.clientWidth || 120);
      var h = Math.max(32, wrap.clientHeight || 120);
      var side = Math.min(640, Math.max(220, Math.round(Math.max(w, h) * 2)));
      try {
        var c = document.createElement('canvas');
        c.width = side;
        c.height = side;
        var ctx = c.getContext('2d', { alpha: false });
        ctx.fillStyle = '#0a0604';
        ctx.fillRect(0, 0, side, side);
        var manual = img.style.width && img.style.left !== '' && img.style.position === 'absolute'
          && img.style.transform === 'none';
        if (manual) {
          var iw = parseFloat(img.style.width) || img.offsetWidth || img.naturalWidth;
          var ih = parseFloat(img.style.height) || img.offsetHeight || img.naturalHeight;
          var il = parseFloat(img.style.left) || 0;
          var it = parseFloat(img.style.top) || 0;
          var sx = side / w;
          ctx.drawImage(img, il * sx, it * sx, iw * sx, ih * sx);
        } else {
          var nw = img.naturalWidth || side;
          var nh = img.naturalHeight || side;
          var sc = Math.max(side / nw, side / nh);
          var dw = nw * sc;
          var dh = nh * sc;
          ctx.drawImage(img, (side - dw) / 2, (side - dh) / 2, dw, dh);
        }
        var data = c.toDataURL('image/jpeg', 0.92);
        photoBackups.push({ wrap: wrap, html: wrap.innerHTML });
        wrap.innerHTML = '<img class="sp-card-photo" alt="" draggable="false" src="' + data + '" style="position:absolute;left:0;top:0;width:100%;height:100%;max-width:none;max-height:none;object-fit:fill;transform:none;"/>';
      } catch (eBake) {}
      if (i % 2 === 0) setTimeout(next, 0);
      else next();
    }
    next();
  }

  function prepareSloganLogoForExport(done) {
    var logo = canvas && canvas.querySelector('.sp-slogan-logo');
    if (!logo) { done(); return; }
    var prevSrc = logo.getAttribute('src') || '';
    if (!logo.getAttribute('data-sp-export-prev')) {
      logo.setAttribute('data-sp-export-prev', prevSrc);
    }
    if (prevSrc.indexOf('data:image/') === 0) { done(); return; }
    if (window.__spSloganPng) {
      logo.setAttribute('src', window.__spSloganPng);
      logo.style.filter = 'none';
      logo.style.opacity = '0.42';
      done();
      return;
    }
    // Skip SVG raster on mobile — hide slogan logo
    if (mobile) {
      softBackups.push({
        el: logo, v: logo.style.visibility, d: logo.style.display,
        f: logo.style.filter, m: logo.style.mixBlendMode
      });
      logo.style.visibility = 'hidden';
      done();
      return;
    }
    function usePngFallback() {
      logo.setAttribute('src', '/auction_module/static/description/icon.png');
      logo.style.filter = 'none';
      logo.style.opacity = '0.42';
      done();
    }
    if (prevSrc.indexOf('.svg') !== -1 && window.__spSloganPng) {
      logo.setAttribute('src', window.__spSloganPng);
      done();
      return;
    }
    usePngFallback();
  }

  function posterBox() {
    var top = 0;
    var left = 0;
    var n = canvas;
    while (n) {
      top += n.offsetTop || 0;
      left += n.offsetLeft || 0;
      n = n.offsetParent;
    }
    return {
      w: Math.ceil((canvas && canvas.offsetWidth) || CANVAS_W),
      h: Math.ceil((canvas && canvas.offsetHeight) || CANVAS_H),
      left: left,
      top: top
    };
  }

  function runCapture() {
    // The poster sits below the toolbar. A capture window that is only the
    // poster height paints from the top of the page and cuts the strike
    // line and footer off the bottom.
    var box = posterBox();
    captureW = box.w;
    captureH = box.h;
    if (canvas) canvas.classList.add('is-exporting');
    if (window.__spClosePhotoEditor) {
      try { window.__spClosePhotoEditor(false); } catch (eClose) {}
    }

    // Strip heavy textures (lava on every card + stadium FX) — biggest mobile win
    softHide('.sp-fx-smoke, .sp-fx-fire, .sp-fx-sparks, .sp-fx-flare, .sp-brand-logo, .sp-type-glow, .sp-card-lava');
    if (mobile) softHide('.sp-card-spotlight');

    canvas.querySelectorAll('img').forEach(function (img) {
      img.style.filter = 'none';
      img.style.mixBlendMode = 'normal';
    });
    canvas.querySelectorAll('.sp-team-logo-wrap, .sp-tourn-logo, .sp-sponsor').forEach(function (el) {
      el.style.filter = 'none';
    });

    setStatus(mobile ? 'Rendering…' : 'Capturing…', '');

    var opts = {
      scale: scale,
      width: captureW,
      height: captureH,
      windowWidth: Math.max(captureW + 8, box.left + captureW + 8),
      windowHeight: Math.max(captureH + 8, box.top + captureH + 8),
      x: 0,
      y: 0,
      scrollX: 0,
      scrollY: 0,
      backgroundColor: '#050506',
      useCORS: true,
      allowTaint: true,
      logging: false,
      imageTimeout: mobile ? 1500 : 10000,
      foreignObjectRendering: false,
      removeContainer: true,
      ignoreElements: function (el) {
        if (!el || !el.tagName) return false;
        var tag = el.tagName.toLowerCase();
        if (tag === 'svg') return true;
        if (el.classList) {
          if (el.classList.contains('sp-brand-logo')) return true;
          if (el.classList.contains('sp-fx-smoke')) return true;
          if (el.classList.contains('sp-fx-fire')) return true;
          if (el.classList.contains('sp-fx-sparks')) return true;
          if (el.classList.contains('sp-fx-flare')) return true;
          if (el.classList.contains('sp-type-glow')) return true;
          if (el.classList.contains('sp-card-lava')) return true;
          if (el.classList.contains('sp-photo-edit-btn')) return true;
          if (el.classList.contains('sp-peditor')) return true;
          if (el.classList.contains('sp-hint')) return true;
        }
        if (tag === 'img' && el.complete && el.naturalWidth === 0) return true;
        return false;
      },
      onclone: function (doc, cloned) {
        var root = doc.getElementById('spCanvas') || cloned;
        if (root) {
          root.classList.add('is-exporting');
          root.style.width = captureW + 'px';
          root.style.height = captureH + 'px';
          root.style.transform = 'none';
          root.style.overflow = 'hidden';
          root.style.background = '#050506';
        }
        var st = doc.createElement('style');
        st.textContent = [
          '#spCanvas.is-exporting,#spCanvas.is-exporting *{',
          'mix-blend-mode:normal!important;filter:none!important;',
          'backdrop-filter:none!important;-webkit-backdrop-filter:none!important;',
          'text-shadow:none!important}',
          '#spCanvas.is-exporting .sp-card,#spCanvas.is-exporting .sp-card-frame,#spCanvas.is-exporting .sp-grid-row,',
          '#spCanvas.is-exporting .sp-icon-hero-row,#spCanvas.is-exporting .sp-squad{',
          'transform:none!important;perspective:none!important}',
          '.sp-card-lava,.sp-fx-smoke,.sp-fx-fire,.sp-fx-sparks,.sp-fx-flare,',
          '.sp-type-glow,.sp-brand-logo,.sp-card-spotlight{display:none!important}',
          '.sp-bg{background:#06101f!important}',
          '.sp-strike-rule,.sp-sponsors-rule,.sp-season-rule{',
          'background:#e8c547!important;background-image:none!important;height:2px!important;opacity:.85}',
          '.sp-slogan-word{color:rgba(255,255,255,.45)!important;-webkit-text-fill-color:rgba(255,255,255,.45)!important}',
          '.sp-slogan-dot{color:rgba(232,197,71,.5)!important;-webkit-text-fill-color:rgba(232,197,71,.5)!important}'
        ].join('');
        (doc.head || doc.documentElement).appendChild(st);

        var nodes = doc.querySelectorAll('.sp-type-face, .sp-team-word-face, .sp-season, .sp-strike-title, .sp-strike-num');
        for (var i = 0; i < nodes.length; i++) {
          var el = nodes[i];
          var fill = '#f0c24a';
          if (el.classList.contains('sp-season')) fill = '#ffe7a8';
          else if (el.classList.contains('sp-strike-num')) fill = '#ffffff';
          else if (el.classList.contains('sp-strike-title')) fill = '#f0c24a';
          else if (el.closest('.sp-type--silver')) fill = '#e8eef5';
          else if (el.closest('.sp-type--single')) fill = '#f0c24a';
          else if (el.closest('.sp-type--hero')) fill = '#ffd060';
          else if (el.classList.contains('sp-team-word-face')) {
            var word = el.closest('.sp-team-word');
            var parent = word && word.parentElement;
            var sibs = parent ? parent.children : [];
            var wordList = [];
            for (var w = 0; w < sibs.length; w++) {
              if (sibs[w].classList && sibs[w].classList.contains('sp-team-word')) wordList.push(sibs[w]);
            }
            if (wordList.length === 1) fill = '#ff8a8a';
            else if (wordList.length && word === wordList[0]) fill = '#f2f5fa';
            else fill = '#ff8a8a';
          }
          el.style.setProperty('background-image', 'none', 'important');
          el.style.setProperty('background', 'transparent', 'important');
          el.style.setProperty('color', fill, 'important');
          el.style.setProperty('-webkit-text-fill-color', fill, 'important');
          el.style.setProperty('-webkit-text-stroke', '0', 'important');
        }
        var srow = doc.querySelector('.sp-sponsors-row');
        if (srow) {
          var sCols = 10, sGap = 6, sw = captureW - 40;
          var sSide = Math.max(28, Math.floor((sw - (sCols - 1) * sGap) / sCols));
          Array.prototype.forEach.call(srow.querySelectorAll('.sp-sponsor'), function (box) {
            box.style.width = sSide + 'px';
            box.style.height = sSide + 'px';
            box.style.flex = '0 0 ' + sSide + 'px';
          });
        }
      }
    };

    var exportDone = false;
    function releaseButtons() {
      buttons.forEach(function (b) { if (b) b.disabled = false; });
    }
    function finishBlob(blob, w, h) {
      if (exportDone) return;
      exportDone = true;
      releaseButtons();
      if (!blob) { setStatus('Export failed — try again.', 'err'); return; }
      var outFmt = mobile ? 'jpg' : fmt;
      var filename = posterFileName(outFmt);
      downloadBlob(blob, filename);
      if (!isIOS()) setStatus('Ready · ' + w + '×' + h, 'ok');
    }

    // Phones often leave document.fonts.ready pending, and html2canvas waits
    // on it forever — the Save button stays disabled and nothing downloads.
    var restoreFonts = function () {};
    try {
      if (document.fonts && document.fonts.ready) {
        var fontGate = Promise.race([
          document.fonts.ready.catch(function () {}),
          new Promise(function (resolve) { setTimeout(resolve, 1200); })
        ]);
        Object.defineProperty(document.fonts, 'ready', {
          configurable: true,
          get: function () { return fontGate; }
        });
        restoreFonts = function () {
          try { delete document.fonts.ready; } catch (eFont) {}
        };
      }
    } catch (eFontDef) {}

    var t0 = Date.now();
    var hangTimer = setTimeout(function () {
      if (exportDone) return;
      exportDone = true;
      restoreFonts();
      restoreExportUi();
      releaseButtons();
      setStatus('Save stalled on this phone. Close other apps and try Save JPG again.', 'err');
    }, 22000);

    window.html2canvas(canvas, opts).then(function (off) {
      clearTimeout(hangTimer);
      restoreFonts();
      restoreExportUi();
      if (exportDone) return;
      if (!off.width || !off.height) {
        exportDone = true;
        releaseButtons();
        setStatus('Export failed — empty canvas. Try Save JPG.', 'err');
        return;
      }
      setStatus('Encoding… (' + Math.round((Date.now() - t0) / 100) / 10 + 's)', '');

      var mime = 'image/jpeg';
      var q = mobile ? 0.82 : (fmt === 'jpg' ? 0.92 : 0.92);
      if (!mobile && fmt === 'png') mime = 'image/png';

      function blobFromDataUrl(source) {
        var dataUrl = source.toDataURL(mime, q);
        var arr = dataUrl.split(','), bstr = atob(arr[1]), n = bstr.length, u8 = new Uint8Array(n);
        while (n--) u8[n] = bstr.charCodeAt(n);
        return new Blob([u8], { type: mime });
      }

      function encodeFrom(source) {
        // Mobile Safari often never calls toBlob, which leaves Save disabled.
        if (mobile || !source.toBlob) {
          try {
            finishBlob(blobFromDataUrl(source), source.width, source.height);
          } catch (eEnc) {
            if (!exportDone) {
              exportDone = true;
              releaseButtons();
              setStatus('Could not encode the image on this phone.', 'err');
            }
          }
          return;
        }
        var blobTimer = setTimeout(function () {
          try {
            finishBlob(blobFromDataUrl(source), source.width, source.height);
          } catch (eLate) {
            if (!exportDone) {
              exportDone = true;
              releaseButtons();
              setStatus('Could not encode the image.', 'err');
            }
          }
        }, 2500);
        try {
          source.toBlob(function (blob) {
            clearTimeout(blobTimer);
            if (blob) finishBlob(blob, source.width, source.height);
            else {
              try { finishBlob(blobFromDataUrl(source), source.width, source.height); }
              catch (eNull) {
                if (!exportDone) {
                  exportDone = true;
                  releaseButtons();
                  setStatus('Could not encode the image.', 'err');
                }
              }
            }
          }, mime, q);
        } catch (eBlob) {
          clearTimeout(blobTimer);
          try { finishBlob(blobFromDataUrl(source), source.width, source.height); }
          catch (eFall) {
            if (!exportDone) {
              exportDone = true;
              releaseButtons();
              setStatus('Could not encode the image.', 'err');
            }
          }
        }
      }

      if (mime === 'image/png') {
        encodeFrom(off);
        return;
      }
      var out = document.createElement('canvas');
      out.width = off.width;
      out.height = off.height;
      var ctx = out.getContext('2d', { alpha: false });
      ctx.fillStyle = '#050506';
      ctx.fillRect(0, 0, out.width, out.height);
      ctx.drawImage(off, 0, 0);
      try { off.width = 0; off.height = 0; } catch (eFree) {}
      encodeFrom(out);
    }).catch(function (err) {
      clearTimeout(hangTimer);
      restoreFonts();
      restoreExportUi();
      if (exportDone) return;
      exportDone = true;
      releaseButtons();
      setStatus('Export error: ' + (err && err.message ? err.message : err), 'err');
    });
  }

  try {
    if (typeof window.__spPersistPhotoCrops === 'function') window.__spPersistPhotoCrops();
  } catch (ePersist) {}

  prepareSloganLogoForExport(function () {
    setStatus(mobile ? 'Preparing photos…' : 'Preparing…', '');
    bakeCardPhotos(function () {
      requestAnimationFrame(function () { runCapture(); });
    });
  });
}

  if (btnPng) btnPng.addEventListener('click', function () { exportPoster('png'); });
  if (btnJpg) btnJpg.addEventListener('click', function () { exportPoster('jpg'); });
  if (btnPrint) btnPrint.addEventListener('click', function () { window.print(); });

  // Photo editing handled by squad_poster_editor.js (injected by controller)
  window.__spClosePhotoEditor = window.__spClosePhotoEditor || function () {};
  window.spEditPlayer = window.spEditPlayer || function () { return false; };

  // Warm slogan PNG so first Save is faster
  if (canvas && canvas.querySelector('.sp-slogan-logo') && !window.__spSloganPng) {
    setTimeout(function () {
      try {
        var logo = canvas.querySelector('.sp-slogan-logo');
        if (!logo) return;
        var src = logo.getAttribute('src') || '';
        if (src.indexOf('.svg') === -1) return;
        fetch(src, { credentials: 'same-origin' }).then(function (r) { return r.text(); }).then(function (svgText) {
          var patched = svgText;
          if (!/\swidth\s*=/.test(patched)) {
            patched = patched.replace(/<svg\b/, '<svg width="482" height="74"');
          }
          var blob = new Blob([patched], { type: 'image/svg+xml;charset=utf-8' });
          var url = URL.createObjectURL(blob);
          var im = new Image();
          im.onload = function () {
            try {
              var c = document.createElement('canvas');
              c.width = Math.max(2, im.naturalWidth);
              c.height = Math.max(2, im.naturalHeight);
              var x = c.getContext('2d');
              x.drawImage(im, 0, 0);
              window.__spSloganPng = c.toDataURL('image/png');
            } catch (e) {}
            URL.revokeObjectURL(url);
          };
          im.onerror = function () { URL.revokeObjectURL(url); };
          im.src = url;
        }).catch(function () {});
      } catch (e) {}
    }, 1200);
  }
})();
