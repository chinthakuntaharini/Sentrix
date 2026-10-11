/**
 * Sentrix PWA, Mobile Install Manager & Audio Haptics
 */

let deferredInstallPrompt = null;
let soundEnabled = true;
let isAppInstalled = false;

// Check if running in standalone PWA mode
if (window.matchMedia('(display-mode: standalone)').matches || window.navigator.standalone === true) {
  isAppInstalled = true;
  console.log('[PWA] Running in installed standalone mode');
}

// Register Service Worker
if ('serviceWorker' in navigator) {
  window.addEventListener('load', () => {
    navigator.serviceWorker.register('/sw.js')
      .then((reg) => {
        console.log('[PWA] ServiceWorker registered:', reg.scope);
      })
      .catch((err) => {
        console.warn('[PWA] ServiceWorker registration notice:', err);
      });
  });
}

// Android / Desktop beforeinstallprompt capture
window.addEventListener('beforeinstallprompt', (e) => {
  e.preventDefault();
  deferredInstallPrompt = e;
  console.log('[PWA] Captured beforeinstallprompt event');
  updateInstallButtonState(true);
});

// App installed event
window.addEventListener('appinstalled', () => {
  console.log('[PWA] App successfully installed');
  isAppInstalled = true;
  deferredInstallPrompt = null;
  updateInstallButtonState(false);
  showToast('Sentrix App Installed Successfully! 🚀', 'success');
});

// Update button visibility
function updateInstallButtonState(canPrompt) {
  const installBtns = document.querySelectorAll('.btn-install-trigger');
  installBtns.forEach(btn => {
    if (isAppInstalled) {
      btn.style.display = 'none';
    } else {
      btn.style.display = 'inline-flex';
    }
  });
}

// Trigger installation or show mobile guide
function triggerPWAInstall() {
  triggerHaptic(20);

  // If native Android prompt available
  if (deferredInstallPrompt) {
    deferredInstallPrompt.prompt();
    deferredInstallPrompt.userChoice.then((choiceResult) => {
      if (choiceResult.outcome === 'accepted') {
        console.log('[PWA] User accepted install');
      }
      deferredInstallPrompt = null;
    });
    return;
  }

  // Otherwise show smart installation guide modal (for iOS Safari, Android Chrome, in-app webviews)
  openInstallGuideModal();
}

// Open smart step-by-step install guide modal
function openInstallGuideModal() {
  const modal = document.getElementById('installGuideModal');
  if (!modal) return;

  const isIOS = /iPad|iPhone|iPod/.test(navigator.userAgent) && !window.MSStream;
  const isAndroid = /Android/.test(navigator.userAgent);
  const guideContent = document.getElementById('installGuideContent');

  if (guideContent) {
    if (isIOS) {
      guideContent.innerHTML = `
        <div class="install-guide-step">
          <div class="step-num">1</div>
          <div class="step-text">Tap the <strong>Share</strong> button <span class="ios-icon">⎋</span> at the bottom of Safari.</div>
        </div>
        <div class="install-guide-step">
          <div class="step-num">2</div>
          <div class="step-text">Scroll down and tap <strong>"Add to Home Screen"</strong> <span class="ios-icon">＋</span>.</div>
        </div>
        <div class="install-guide-step">
          <div class="step-num">3</div>
          <div class="step-text">Tap <strong>"Add"</strong> in the top-right corner. Sentrix will appear as a native app on your phone!</div>
        </div>
      `;
    } else {
      guideContent.innerHTML = `
        <div class="install-guide-step">
          <div class="step-num">1</div>
          <div class="step-text">Tap the <strong>3 Dots Menu</strong> <span class="ios-icon">⋮</span> at the top-right corner of Chrome.</div>
        </div>
        <div class="install-guide-step">
          <div class="step-num">2</div>
          <div class="step-text">Tap <strong>"Install app"</strong> or <strong>"Add to Home Screen"</strong>.</div>
        </div>
        <div class="install-guide-step">
          <div class="step-num">3</div>
          <div class="step-text">Confirm <strong>"Install"</strong> to add Sentrix to your phone apps grid with full offline capability!</div>
        </div>
      `;
    }
  }

  modal.classList.add('active');
}

function closeInstallGuideModal() {
  const modal = document.getElementById('installGuideModal');
  if (modal) modal.classList.remove('active');
}

// Haptic feedback for touch interactions
function triggerHaptic(duration = 15) {
  if ('vibrate' in navigator) {
    try {
      navigator.vibrate(duration);
    } catch (e) {}
  }
}

// Synthesized audio feedback
function playVehicleChime(isAlert = false) {
  if (!soundEnabled) return;
  try {
    const audioCtx = new (window.AudioContext || window.webkitAudioContext)();
    const osc = audioCtx.createOscillator();
    const gain = audioCtx.createGain();

    osc.type = isAlert ? 'sawtooth' : 'sine';
    osc.frequency.setValueAtTime(isAlert ? 600 : 880, audioCtx.currentTime);
    if (isAlert) {
      osc.frequency.exponentialRampToValueAtTime(380, audioCtx.currentTime + 0.3);
    } else {
      osc.frequency.exponentialRampToValueAtTime(1320, audioCtx.currentTime + 0.15);
    }

    gain.gain.setValueAtTime(0.12, audioCtx.currentTime);
    gain.gain.exponentialRampToValueAtTime(0.001, audioCtx.currentTime + (isAlert ? 0.35 : 0.22));

    osc.connect(gain);
    gain.connect(audioCtx.destination);

    osc.start();
    osc.stop(audioCtx.currentTime + (isAlert ? 0.4 : 0.25));
  } catch (e) {}
}

// Toast notification
function showToast(message, type = 'info') {
  const container = document.getElementById('toastContainer');
  if (!container) return;

  const toast = document.createElement('div');
  toast.className = 'toast';
  
  let icon = '🚗';
  if (type === 'known') icon = '⭐️';
  if (type === 'alert') icon = '🚨';
  if (type === 'success') icon = '✅';

  toast.innerHTML = `<span style="font-size: 1.1rem;">${icon}</span><span>${message}</span>`;
  container.appendChild(toast);

  triggerHaptic(25);

  setTimeout(() => {
    toast.style.opacity = '0';
    toast.style.transform = 'translateY(-10px)';
    toast.style.transition = '0.3s ease';
    setTimeout(() => toast.remove(), 300);
  }, 3800);
}
