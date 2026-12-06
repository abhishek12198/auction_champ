/* Fit the auction screens into the laptop window at 100% browser zoom.
   A full HD window (about 1920×900) stays full size. A smaller window is
   drawn at the same scale as zooming the browser out, and the page shells
   are stretched so they still fill that window. Phones keep their own layout.

   Never apply zoom while the page is fullscreen — TV / projector browsers
   (e.g. O Browser) report odd innerHeight/dvh values and the layout collapses. */
(function () {
  if (window.__acScreenFit) return;
  window.__acScreenFit = true;

  var FIT_W = 1920;
  var FIT_H = 900;
  var MIN_Z = 0.62;

  function isFullscreen() {
    if (
      document.fullscreenElement ||
      document.webkitFullscreenElement ||
      document.mozFullScreenElement ||
      document.msFullscreenElement
    ) {
      return true;
    }
    /* Class set by the projector FULL button / sync — covers shells that
       expose a fullscreen chrome without a reliable Fullscreen API element. */
    try {
      if (document.documentElement.classList.contains('pj-is-fs')) return true;
    } catch (e) {}
    return false;
  }

  function fillViewportCss() {
    /* Stretch with inset — avoid rewriting px sizes on every resize (that
       forced expensive image reflows on TV / O Browser). */
    ensureStyle().textContent = [
      'html.pj-is-fs, html.pj-is-fs body {',
      '  width: 100% !important;',
      '  height: 100% !important;',
      '  min-height: 100% !important;',
      '}',
      'html.pj-is-fs #pj-root {',
      '  position: fixed !important;',
      '  inset: 0 !important;',
      '  width: auto !important;',
      '  height: auto !important;',
      '  max-height: none !important;',
      '}'
    ].join('\n');
  }

  function ensureStyle() {
    var tag = document.getElementById('ac-screen-fit-style');
    if (tag) return tag;
    tag = document.createElement('style');
    tag.id = 'ac-screen-fit-style';
    (document.head || document.documentElement).appendChild(tag);
    return tag;
  }

  function clearFit(root, tag) {
    root.style.zoom = '';
    root.style.removeProperty('--ac-z');
    root.classList.remove('ac-fitted');
    if (tag) tag.textContent = '';
  }

  function apply() {
    var root = document.documentElement;
    var tag = document.getElementById('ac-screen-fit-style');
    clearFit(root, tag);

    // Fullscreen (projector / TV / O Browser): fill the screen, no laptop zoom.
    if (isFullscreen()) {
      root.classList.add('pj-is-fs');
      fillViewportCss();
      return;
    }
    root.classList.remove('pj-is-fs');

    var w = window.innerWidth;
    var h = window.innerHeight;
    if (w < 1025) return;

    var z = Math.min(1, w / FIT_W, h / FIT_H);
    if (z > 0.985) return;
    z = Math.max(MIN_Z, Math.round(z * 1000) / 1000);

    root.style.zoom = String(z);
    root.style.setProperty('--ac-z', String(z));
    root.classList.add('ac-fitted');
    /* Use measured innerHeight — CSS vh/dvh are unreliable on TV browsers. */
    var shellH = Math.round(h / z);
    ensureStyle().textContent = [
      'html.ac-fitted, html.ac-fitted body {',
      '  height: ' + shellH + 'px !important;',
      '  min-height: ' + shellH + 'px !important;',
      '}',
      'html.ac-fitted #pj-root {',
      '  height: ' + shellH + 'px !important;',
      '}',
      'html.ac-fitted #pj-sponsors { display: block !important; }',
      'html.ac-fitted .hud-arena,',
      'html.ac-fitted body:has(#acLiveBidPad) .hud-arena,',
      'html.ac-fitted body:has(#acLiveBidPad) .bb-stage,',
      'html.ac-fitted body:has(#acLiveBidPad) .pt-stage,',
      'html.ac-fitted body:has(#acLiveBidPad) .lm-stage,',
      'html.ac-fitted body:has(#acLiveBidPad) .sw-stage,',
      'html.ac-fitted body:has(#acLiveBidPad) .cr-arena .cr-stage {',
      '  height: ' + (shellH - 84 - 42) + 'px !important;',
      '}',
      'html.ac-fitted .ac-layout {',
      '  height: ' + (shellH - 68 - 36) + 'px !important;',
      '  margin-top: 68px !important;',
      '}',
      'html.ac-fitted .ac-nav { height: 68px !important; }',
      'html.ac-fitted .ac-powered { height: 36px !important; }',
      'html.ac-fitted .pc-panel {',
      '  height: ' + shellH + 'px !important;',
      '  max-height: none !important;',
      '}'
    ].join('\n');
  }

  var timer = null;
  function schedule() {
    if (timer) window.clearTimeout(timer);
    timer = window.setTimeout(apply, 40);
  }

  apply();
  window.addEventListener('resize', schedule);
  document.addEventListener('fullscreenchange', apply);
  document.addEventListener('webkitfullscreenchange', apply);
  document.addEventListener('mozfullscreenchange', apply);
  document.addEventListener('MSFullscreenChange', apply);
})();
