/* Bid Summary purse updates are silent — no coin / sale SFX on this page. */
(function (w) {
  'use strict';
  w.acPurseTick = function (el, value, finalText) {
    if (!el) { return; }
    el.textContent = finalText != null ? finalText : String(value);
  };
})(window);
