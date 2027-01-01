/* Lucky Dip Player Drawer — Automatic vs Manual advance on display_auction */
(function (w, d) {
    'use strict';

    var SEAL_HTML =
        '<div class="hud-status-glow" aria-hidden="true"></div>' +
        '<div class="hud-status-seal" id="hudStatusSeal" aria-hidden="true">' +
          '<div class="hud-status-seal-ring"></div>' +
          '<div class="hud-status-seal-ring hud-status-seal-ring--inner"></div>' +
          '<svg class="hud-status-seal-svg" viewBox="0 0 200 200" aria-hidden="true"' +
               ' xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink">' +
            '<defs>' +
              '<path id="hudSealArcTop" d="M38,58 A80,80 0 0,1 162,58"/>' +
              '<path id="hudSealArcBot" d="M36,158 A80,80 0 0,0 164,158"/>' +
            '</defs>' +
            '<text id="hudSealArcTopText" fill="currentColor" font-size="18" font-weight="800" letter-spacing="3.8">' +
              '<textPath xlink:href="#hudSealArcTop" href="#hudSealArcTop" startOffset="50%" text-anchor="middle">SOLD TO</textPath>' +
            '</text>' +
            '<text id="hudSealArcBotText" fill="currentColor" font-size="16" font-weight="800" letter-spacing="1.4">' +
              '<textPath xlink:href="#hudSealArcBot" href="#hudSealArcBot" startOffset="50%" text-anchor="middle">TEAM</textPath>' +
            '</text>' +
          '</svg>' +
          '<div class="hud-status-seal-core">' +
            '<img class="hud-status-seal-mark" src="/auction_module/static/img/sold_overlay_gray.png" alt=""/>' +
          '</div>' +
        '</div>';

    function acIsManualPlayerDrawer() {
        return d.body && d.body.getAttribute('data-player-drawer') === 'manual';
    }

    function acPhotoStampHost() {
        return d.querySelector('.hud-photo-col') || (d.getElementById('loadImage') && d.getElementById('loadImage').parentElement);
    }

    function acEnsurePhotoStatus() {
        var overlay = d.getElementById('hudPhotoStatus');
        if (overlay) return overlay;
        var host = acPhotoStampHost();
        if (!host) return null;
        if (w.getComputedStyle(host).position === 'static') {
            host.style.position = 'relative';
        }
        overlay = d.createElement('div');
        overlay.id = 'hudPhotoStatus';
        overlay.className = 'hud-photo-status';
        overlay.setAttribute('data-kind', 'sold');
        overlay.setAttribute('aria-live', 'polite');
        overlay.innerHTML = SEAL_HTML;
        host.appendChild(overlay);
        return overlay;
    }

    function acSetSealArcText(textId, value) {
        var el = d.getElementById(textId);
        if (!el) return;
        var path = el.querySelector('textPath');
        if (path) path.textContent = value || '';
    }

    function acFitSealArcBot(teamNm) {
        var arcBot = d.getElementById('hudSealArcBotText');
        if (!arcBot) return;
        var bp = arcBot.querySelector('textPath');
        if (bp) {
            bp.textContent = teamNm;
            bp.removeAttribute('textLength');
        }
        var pathEl = d.getElementById('hudSealArcBot');
        var usable = 300;
        try {
            if (pathEl && pathEl.getTotalLength) usable = pathEl.getTotalLength() * 0.92;
        } catch (e1) {}
        var len = teamNm.length || 1;
        var fs = 15;
        if (len > 12) fs = 13;
        if (len > 16) fs = 11.5;
        if (len > 20) fs = 10;
        if (len > 26) fs = 8.5;
        if (len > 32) fs = 7.5;
        arcBot.setAttribute('font-size', String(fs));
        arcBot.setAttribute('letter-spacing', len > 18 ? '0' : '0.8');
        if (bp) {
            try {
                var tw = bp.getComputedTextLength ? bp.getComputedTextLength() : 0;
                if (tw > usable || len > 16) {
                    bp.setAttribute('textLength', String(Math.max(80, usable)));
                }
            } catch (e2) {}
        }
    }

    function acClearResultStampOnPhoto() {
        var overlay = d.getElementById('hudPhotoStatus');
        if (overlay) overlay.classList.remove('hud-status-show');
        var banners = d.querySelectorAll('.ac-drawer-result-stamp, .ac-mystery-sold-stamp');
        for (var i = 0; i < banners.length; i++) {
            if (banners[i].parentNode) banners[i].parentNode.removeChild(banners[i]);
        }
    }

    function acShowResultStampOnPhoto(kind, info) {
        var overlay = acEnsurePhotoStatus();
        if (!overlay) return;
        info = info || {};
        var isSold = kind === 'sold';
        overlay.setAttribute('data-kind', isSold ? 'sold' : 'unsold');
        acSetSealArcText('hudSealArcTopText', isSold ? 'SOLD TO' : 'NO BID');
        var teamNm = (isSold && info.team_name) ? String(info.team_name).toUpperCase() : 'UNSOLD';
        acFitSealArcBot(teamNm);
        var logoEl = d.getElementById('hudStatusSealLogo');
        if (logoEl && logoEl.parentNode) {
            logoEl.parentNode.removeChild(logoEl);
        }
        overlay.classList.remove('hud-status-show');
        void overlay.offsetWidth;
        overlay.classList.add('hud-status-show');
    }

    function acMarkWaitingNextPlayer(on) {
        if (!d.body) return;
        d.body.classList.toggle('is-waiting-next', !!on);
        var btns = d.querySelectorAll('.hud-next-btn, .next-player-btn');
        for (var i = 0; i < btns.length; i++) {
            btns[i].classList.toggle('is-waiting-next', !!on);
        }
        if (on) {
            if (typeof w.acLockAuctionActions === 'function') {
                w.acLockAuctionActions();
            }
        } else if (typeof w.acUnlockAuctionActions === 'function') {
            w.acUnlockAuctionActions();
        }
    }

    /* One Sold / Unsold screen per player in each window. The bid clock reports
       a sale again a moment after this window's own Sell / Unsold click; a
       second run restarted the countdown, loaded the next player twice and
       pushed other open windows ahead. */
    var resultShownFor = '';
    w.acResultShown = function (playerId) {
        return !!resultShownFor && resultShownFor === String(playerId || '');
    };
    w.acClaimResult = function (playerId) {
        if (w.acResultShown(playerId)) return false;
        resultShownFor = String(playerId || '');
        return true;
    };

    function wrapUnsoldStamp() {
        if (typeof w.showUnsoldStamp !== 'function' || w.showUnsoldStamp._drawerSeal) return;
        w.showUnsoldStamp = function (displaySeconds) {
            if (!w.acClaimResult(d.body && d.body.getAttribute('data-player-id'))) return;
            acShowResultStampOnPhoto('unsold');
            if (typeof w.acPaintBidHeroResult === 'function') {
                w.acPaintBidHeroResult('unsold');
            }
            if (typeof w.acLockAuctionActions === 'function') {
                w.acLockAuctionActions();
            }
            if (acIsManualPlayerDrawer()) {
                acMarkWaitingNextPlayer(true);
                return;
            }
            var secs = Math.max(1, parseInt(displaySeconds, 10) || 5);
            var prefetchId = d.body && d.body.getAttribute('data-player-id');
            var prefetchHtml = prefetchId
                ? w.fetch(w.location.href.split('?')[0] + '?exclude=' + encodeURIComponent(prefetchId) + '&preview=1', { cache: 'no-store' })
                    .then(function (r) { return r.ok ? r.text() : ''; })
                    .catch(function () { return ''; })
                : Promise.resolve('');
            setTimeout(function () {
                prefetchHtml.then(function (html) {
                    if (typeof w.changeImage === 'function') w.changeImage(true, html);
                });
            }, secs * 1000);
        };
        w.showUnsoldStamp._drawerSeal = true;
    }

    function wrapChangeImage() {
        if (typeof w.changeImage !== 'function' || w.changeImage._drawerWrapped) return;
        var original = w.changeImage;
        w.changeImage = function () {
            var result = original.apply(this, arguments);
            return Promise.resolve(result).then(function (value) {
                acClearResultStampOnPhoto();
                acMarkWaitingNextPlayer(false);
                return value;
            }, function (err) {
                acClearResultStampOnPhoto();
                acMarkWaitingNextPlayer(false);
                throw err;
            });
        };
        w.changeImage._drawerWrapped = true;
    }

    w.acIsManualPlayerDrawer = acIsManualPlayerDrawer;
    w.acShowResultStampOnPhoto = acShowResultStampOnPhoto;
    w.acClearResultStampOnPhoto = acClearResultStampOnPhoto;
    w.acMarkWaitingNextPlayer = acMarkWaitingNextPlayer;

    /* Fully automated auction: after bid window expiry the server marks
       Sold/Unsold. Reuse the same celebration → next player path as a
       manual Sell / Unsold click when Player Drawer is Automatic. */
    var autoHandledKey = '';
    w.acOnAutomaticSoldUnsold = function (result) {
        if (!result || !result.success) return;
        var kind = result.kind === 'sold' ? 'sold' : (result.kind === 'unsold' ? 'unsold' : '');
        if (!kind) return;
        var bodyPid = d.body && d.body.getAttribute('data-player-id');
        if (result.player_id && bodyPid && String(result.player_id) !== String(bodyPid)) {
            return;
        }
        if (w.acResultShown(result.player_id || bodyPid)) return;
        var key = String(result.player_id || bodyPid || '') + ':' + kind;
        if (key && key === autoHandledKey) return;
        autoHandledKey = key;

        var secs = Math.max(1, parseInt(result.display_seconds, 10) || 5);
        if (typeof w.acLockAuctionActions === 'function') {
            w.acLockAuctionActions();
        }

        if (typeof result.queue_remaining === 'number' && typeof w.hudSetPlayersLeft === 'function') {
            w.hudSetPlayersLeft(result.queue_remaining);
        } else if (typeof w.hudRefreshPlayersLeft === 'function') {
            w.hudRefreshPlayersLeft();
        }

        if (kind === 'sold') {
            try {
                localStorage.setItem('auction:player_sold', String(Date.now()) + ':' + (result.player_id || ''));
            } catch (e0) { /* ignore */ }

            var awaitingReveal = !!result.awaiting_reveal
                || ((d.body && d.body.getAttribute('data-is-mystery') === '1') && !w.AUCTION_MYSTERY_REVEALED);
            if (awaitingReveal) {
                w._acMysteryPendingSold = {
                    team_id: result.team_id,
                    team_name: result.team_name,
                    final_point: result.final_point,
                };
                if (typeof w.acMysteryMarkSold === 'function') {
                    w.AUCTION_IS_MYSTERY = true;
                    w.acMysteryMarkSold(w._acMysteryPendingSold);
                } else if (typeof w.acShowResultStampOnPhoto === 'function') {
                    w.acShowResultStampOnPhoto('sold', result);
                }
                return;
            }

            if (acIsManualPlayerDrawer()) {
                if (typeof w.acShowResultStampOnPhoto === 'function') {
                    w.acShowResultStampOnPhoto('sold', result);
                }
                if (typeof w.acPaintBidHeroResult === 'function') {
                    w.acPaintBidHeroResult('sold', result);
                }
                acMarkWaitingNextPlayer(true);
                return;
            }

            // Same path as clicking Sell: sold screen + countdown + smAdvance.
            if (typeof w.smShowSoldScreen === 'function') {
                w.smShowSoldScreen(result);
                return;
            }

            if (typeof w.acShowResultStampOnPhoto === 'function') {
                w.acShowResultStampOnPhoto('sold', result);
            }
            if (typeof w.acPaintBidHeroResult === 'function') {
                w.acPaintBidHeroResult('sold', result);
            }
            var soldPrefetchId = bodyPid;
            var soldPrefetch = soldPrefetchId
                ? w.fetch(w.location.href.split('?')[0] + '?exclude=' + encodeURIComponent(soldPrefetchId) + '&preview=1', {cache: 'no-store'})
                    .then(function (r) { return r.ok ? r.text() : ''; })
                    .catch(function () { return ''; })
                : Promise.resolve('');
            setTimeout(function () {
                soldPrefetch.then(function (html) {
                    if (typeof w.changeImage === 'function') w.changeImage(true, html);
                    else w.location.reload();
                });
            }, secs * 1000);
            return;
        }

        // Unsold — same path as Set Unsold confirm.
        if (typeof w.showUnsoldStamp === 'function') {
            w.showUnsoldStamp(secs);
            return;
        }
        if (typeof w.acShowResultStampOnPhoto === 'function') {
            w.acShowResultStampOnPhoto('unsold');
        }
        if (typeof w.acPaintBidHeroResult === 'function') {
            w.acPaintBidHeroResult('unsold');
        }
        if (acIsManualPlayerDrawer()) {
            acMarkWaitingNextPlayer(true);
            return;
        }
        var unsoldPrefetchId = bodyPid;
        var unsoldPrefetch = unsoldPrefetchId
            ? w.fetch(w.location.href.split('?')[0] + '?exclude=' + encodeURIComponent(unsoldPrefetchId) + '&preview=1', {cache: 'no-store'})
                .then(function (r) { return r.ok ? r.text() : ''; })
                .catch(function () { return ''; })
            : Promise.resolve('');
        setTimeout(function () {
            unsoldPrefetch.then(function (html) {
                if (typeof w.changeImage === 'function') w.changeImage(true, html);
                else w.location.reload();
            });
        }, secs * 1000);
    };

    function wrapCommitReset() {
        var _origCommit = w.acCommitPlayerOnStage;
        if (typeof _origCommit !== 'function' || _origCommit._autoSoldWrap) return;
        w.acCommitPlayerOnStage = function (playerId) {
            autoHandledKey = '';
            resultShownFor = '';
            return _origCommit.apply(this, arguments);
        };
        w.acCommitPlayerOnStage._autoSoldWrap = true;
    }

    function bootDrawerWraps() {
        wrapUnsoldStamp();
        wrapChangeImage();
        wrapCommitReset();
    }
    if (d.readyState === 'loading') {
        d.addEventListener('DOMContentLoaded', bootDrawerWraps);
    } else {
        bootDrawerWraps();
    }
    // sell_modal defines acCommitPlayerOnStage after this file — wrap again late.
    setTimeout(wrapCommitReset, 0);
    setTimeout(wrapCommitReset, 500);
})(window, document);
