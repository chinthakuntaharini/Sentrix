/**
 * Sentrix PWA support: service worker registration and updates, app installation,
 * and the alert tone / vibration used for notifications.
 *
 * Exposes window.SentrixPWA; the rest of the app decides when to call it.
 */
(function () {
  'use strict';

  var listeners = [];
  var deferredPrompt = null;
  var registration = null;
  var updateReady = false;
  var reloading = false;
  var audioContext = null;

  var standalone = (window.matchMedia && window.matchMedia('(display-mode: standalone)').matches)
    || window.navigator.standalone === true;

  function notify() {
    listeners.forEach(function (fn) {
      try { fn(); } catch (e) { /* a listener must not break the others */ }
    });
  }

  // ---------------------------------------------------------------- service worker

  function watch(worker) {
    if (!worker) { return; }
    worker.addEventListener('statechange', function () {
      // "installed" while another worker controls the page means: a new version is waiting.
      if (worker.state === 'installed' && navigator.serviceWorker.controller) {
        updateReady = true;
        notify();
      }
    });
  }

  function register() {
    if (!('serviceWorker' in navigator)) { return; }
    navigator.serviceWorker.register('/sw.js').then(function (reg) {
      registration = reg;
      if (reg.waiting && navigator.serviceWorker.controller) {
        updateReady = true;
        notify();
      }
      watch(reg.installing);
      reg.addEventListener('updatefound', function () { watch(reg.installing); });
      // A dashboard is often left open for days: look for a new version now and then.
      window.setInterval(function () { reg.update().catch(function () {}); }, 30 * 60 * 1000);
    }).catch(function (err) {
      console.warn('[PWA] Service worker registration failed:', err);
    });

    navigator.serviceWorker.addEventListener('controllerchange', function () {
      if (reloading || !updateReady) { return; }
      reloading = true;
      window.location.reload();
    });
  }

  // ---------------------------------------------------------------- installation

  window.addEventListener('beforeinstallprompt', function (event) {
    event.preventDefault();
    deferredPrompt = event;
    notify();
  });

  window.addEventListener('appinstalled', function () {
    deferredPrompt = null;
    standalone = true;
    notify();
  });

  var PWA = {
    /** Call fn whenever the install or update state changes. */
    onChange: function (fn) { listeners.push(fn); },

    isInstalled: function () { return standalone; },
    /** True when the browser can show its own install prompt. */
    canPrompt: function () { return !!deferredPrompt; },
    isIOS: function () { return /iPad|iPhone|iPod/.test(navigator.userAgent) && !window.MSStream; },

    /** Shows the browser's install prompt. Resolves 'accepted', 'dismissed' or 'manual' (no prompt available). */
    install: function () {
      if (!deferredPrompt) { return Promise.resolve('manual'); }
      var prompt = deferredPrompt;
      deferredPrompt = null;
      prompt.prompt();
      return prompt.userChoice.then(function (choice) { notify(); return choice.outcome; });
    },

    updateAvailable: function () { return updateReady; },
    /** Ask the browser to look for a new version. Resolves true when one is ready. */
    checkForUpdate: function () {
      if (!registration) { return Promise.resolve(false); }
      return registration.update().then(function () {
        return new Promise(function (resolve) {
          window.setTimeout(function () { resolve(updateReady || !!registration.waiting); }, 1500);
        });
      }).catch(function () { return false; });
    },
    /** Switch to the waiting version; the page reloads itself once it has taken over. */
    applyUpdate: function () {
      updateReady = true;
      if (registration && registration.waiting) {
        registration.waiting.postMessage({ type: 'SKIP_WAITING' });
      } else {
        window.location.reload();
      }
    },

    /** Short vibration on devices that support it. */
    vibrate: function (duration) {
      if ('vibrate' in navigator) {
        try { navigator.vibrate(duration || 15); } catch (e) { /* not allowed: ignore */ }
      }
    },

    /** A short synthesised tone; `alert` selects the more urgent falling tone. */
    chime: function (alert) {
      try {
        var Ctx = window.AudioContext || window.webkitAudioContext;
        if (!Ctx) { return; }
        audioContext = audioContext || new Ctx();
        // Browsers keep audio suspended until the page has been used once
        if (audioContext.state === 'suspended') { audioContext.resume().catch(function () {}); }
        var now = audioContext.currentTime;
        var osc = audioContext.createOscillator();
        var gain = audioContext.createGain();
        osc.type = alert ? 'sawtooth' : 'sine';
        osc.frequency.setValueAtTime(alert ? 600 : 880, now);
        osc.frequency.exponentialRampToValueAtTime(alert ? 380 : 1320, now + (alert ? 0.3 : 0.15));
        gain.gain.setValueAtTime(0.12, now);
        gain.gain.exponentialRampToValueAtTime(0.001, now + (alert ? 0.35 : 0.22));
        osc.connect(gain);
        gain.connect(audioContext.destination);
        osc.start();
        osc.stop(now + (alert ? 0.4 : 0.25));
      } catch (e) { /* audio is optional */ }
    }
  };

  window.SentrixPWA = PWA;
  window.addEventListener('load', register);
})();
