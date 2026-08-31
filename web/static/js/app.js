/**
 * Sentrix PWA Main Application Controller - Mobile Optimized
 */

let allVehicles = [];
let previousPlatesSet = new Set();
let activeFilter = 'ALL';
let activeSearchQuery = '';
let isFirstLoad = true;

document.addEventListener('DOMContentLoaded', () => {
  initNavigation();
  initSearch();
  initFilterChips();
  initSoundToggle();
  startLiveFeedPolling();
  loadAnalyticsData();
  loadWatchlistData();
});

// Mobile Bottom Nav & Desktop Tabs
function initNavigation() {
  const navItems = document.querySelectorAll('.bottom-nav .nav-item, .desktop-nav .tab-btn');

  navItems.forEach(btn => {
    btn.addEventListener('click', () => {
      triggerHaptic(15);
      const targetTab = btn.dataset.tab;
      switchTab(targetTab);
    });
  });
}

function switchTab(targetTab) {
  document.querySelectorAll('.tab-content').forEach(el => el.classList.remove('active'));
  document.querySelectorAll('.bottom-nav .nav-item, .desktop-nav .tab-btn').forEach(btn => {
    btn.classList.toggle('active', btn.dataset.tab === targetTab);
  });

  const targetContent = document.getElementById(`tab-${targetTab}`);
  if (targetContent) {
    targetContent.classList.add('active');
    window.scrollTo({ top: 0, behavior: 'smooth' });
  }

  if (targetTab === 'analytics') {
    loadAnalyticsData();
  } else if (targetTab === 'watchlist') {
    loadWatchlistData();
  }
}

// Search Input
function initSearch() {
  const searchInput = document.getElementById('searchInput');
  if (searchInput) {
    searchInput.addEventListener('input', (e) => {
      activeSearchQuery = e.target.value.trim().toUpperCase();
      renderFeedCards();
    });
  }
}

// Horizontal Filter Chips
function initFilterChips() {
  const chips = document.querySelectorAll('.filter-chip');
  chips.forEach(chip => {
    chip.addEventListener('click', () => {
      triggerHaptic(15);
      chips.forEach(c => c.classList.remove('active'));
      chip.classList.add('active');
      activeFilter = chip.dataset.filter;
      renderFeedCards();
    });
  });
}

// Sound Mute Toggle
function initSoundToggle() {
  const soundBtn = document.getElementById('soundToggleBtn');
  if (soundBtn) {
    soundBtn.addEventListener('click', () => {
      triggerHaptic(15);
      soundEnabled = !soundEnabled;
      soundBtn.innerHTML = soundEnabled ? '🔊' : '🔇';
      showToast(soundEnabled ? 'Audio alerts turned ON' : 'Audio alerts muted', 'info');
    });
  }
}

// Live Feed Polling
function startLiveFeedPolling() {
  fetchLiveFeed();
  setInterval(fetchLiveFeed, 3500);
}

async function fetchLiveFeed() {
  try {
    const res = await fetch('/api/live-feed');
    const data = await res.json();

    if (data.status === 'success' && data.vehicles) {
      allVehicles = data.vehicles;
      
      // Newly arrived cars
      if (!isFirstLoad) {
        data.vehicles.forEach(v => {
          if (!previousPlatesSet.has(v.plate_number)) {
            if (v.watchlist_hit) {
              playVehicleChime(true);
              showToast(`🚨 Watchlist Hit: ${v.plate_number}`, 'alert');
            } else if (v.is_known) {
              playVehicleChime(false);
              showToast(`⭐️ 3-Day Known Regular: ${v.plate_number}`, 'known');
            } else {
              playVehicleChime(false);
              showToast(`🚗 New Inbound: ${v.plate_number} (${v.state_name})`, 'info');
            }
          }
        });
      }

      previousPlatesSet = new Set(data.vehicles.map(v => v.plate_number));
      isFirstLoad = false;

      renderFeedCards();
      populateDynamicStateChips();
    }
  } catch (err) {
    console.warn('Live feed notice:', err);
  }
}

// Dynamically add state filter chips
function populateDynamicStateChips() {
  const container = document.getElementById('filterChipsBar');
  if (!container) return;

  const states = new Map();
  allVehicles.forEach(v => {
    if (v.state_code && v.state_code !== 'UNKNOWN' && v.state_code !== 'OTHER') {
      states.set(v.state_code, v.state_name);
    }
  });

  // Keep default chips and append state chips
  const defaultChips = `
    <button class="filter-chip ${activeFilter === 'ALL' ? 'active' : ''}" data-filter="ALL">All Vehicles</button>
    <button class="filter-chip ${activeFilter === 'KNOWN' ? 'active' : ''}" data-filter="KNOWN">⭐️ Known Cars (3+ Days)</button>
    <button class="filter-chip ${activeFilter === 'VISITOR' ? 'active' : ''}" data-filter="VISITOR">🚗 Visitors</button>
    <button class="filter-chip ${activeFilter === 'WATCHLIST' ? 'active' : ''}" data-filter="WATCHLIST">🚨 Watchlist</button>
  `;

  let stateChipsHtml = '';
  states.forEach((name, code) => {
    const isAct = activeFilter === code ? 'active' : '';
    stateChipsHtml += `<button class="filter-chip ${isAct}" data-filter="${code}">${code} · ${name}</button>`;
  });

  container.innerHTML = defaultChips + stateChipsHtml;

  // Re-bind click events
  initFilterChips();
}

// Render Feed Cards
function renderFeedCards() {
  const container = document.getElementById('liveFeedGrid');
  if (!container) return;

  let filtered = allVehicles;

  // Filter chips logic
  if (activeFilter === 'KNOWN') {
    filtered = filtered.filter(v => v.is_known);
  } else if (activeFilter === 'VISITOR') {
    filtered = filtered.filter(v => !v.is_known);
  } else if (activeFilter === 'WATCHLIST') {
    filtered = filtered.filter(v => v.watchlist_hit);
  } else if (activeFilter !== 'ALL') {
    // Specific state code
    filtered = filtered.filter(v => v.state_code === activeFilter);
  }

  // Search filter
  if (activeSearchQuery) {
    filtered = filtered.filter(v => 
      v.plate_number.toUpperCase().includes(activeSearchQuery) ||
      (v.make && v.make.toUpperCase().includes(activeSearchQuery)) ||
      (v.model && v.model.toUpperCase().includes(activeSearchQuery)) ||
      (v.state_name && v.state_name.toUpperCase().includes(activeSearchQuery)) ||
      (v.vehicle_type && v.vehicle_type.toUpperCase().includes(activeSearchQuery))
    );
  }

  if (filtered.length === 0) {
    container.innerHTML = `
      <div class="empty-state">
        <div class="empty-icon">🚗</div>
        <p>No vehicles match the selected filter.</p>
      </div>
    `;
    return;
  }

  let html = '';
  filtered.forEach(v => {
    const relativeTime = getRelativeTime(v.timestamp);
    const knownClass = v.is_known ? 'is-known-car' : '';
    const alertClass = v.watchlist_hit ? 'is-watchlist-hit' : '';

    html += `
      <div class="vehicle-card ${knownClass} ${alertClass}" onclick="openVehicleModal('${v.plate_number}')">
        <div class="card-top">
          <div class="plate-box">${v.plate_number}</div>
          <div class="card-badges">
            ${v.watchlist_hit ? '<span class="known-car-tag" style="background: #f43f5e; color: white;">🚨 Alert</span>' : ''}
            ${v.is_known ? `<span class="known-car-tag">⭐️ ${v.streak_days}-Day Streak</span>` : '<span class="state-pill" style="color: #94a3b8;">Visitor</span>'}
            <span class="state-pill" style="--state-color: ${v.state_color};">${v.state_code} · ${v.state_name}</span>
          </div>
        </div>

        <div class="card-details">
          <div class="detail-item">
            <span class="detail-label">Vehicle</span>
            <span class="detail-value">${v.make} ${v.model}</span>
          </div>
          <div class="detail-item">
            <span class="detail-label">Type & Colour</span>
            <span class="detail-value">${v.vehicle_type} (${v.color})</span>
          </div>
          <div class="detail-item">
            <span class="detail-label">AI Match</span>
            <span class="detail-value" style="color: #10b981;">${Math.round(v.plate_confidence * 100)}% Match</span>
          </div>
          <div class="detail-item">
            <span class="detail-label">Gate / Source</span>
            <span class="detail-value">${v.camera_source}</span>
          </div>
        </div>

        <div class="card-footer">
          <span>🕒 ${relativeTime}</span>
          ${v.is_known ? `<span class="streak-indicator">🔥 ${v.streak_days} Days Regular</span>` : '<span style="color: var(--accent-cyan); font-weight: 600;">Details & Log →</span>'}
        </div>
      </div>
    `;
  });

  container.innerHTML = html;
}

// Relative time formatting
function getRelativeTime(isoStr) {
  if (!isoStr) return 'Just now';
  try {
    const dt = new Date(isoStr);
    const now = new Date();
    const diffSec = Math.floor((now - dt) / 1000);

    if (diffSec < 60) return 'Just now';
    if (diffSec < 3600) return `${Math.floor(diffSec / 60)}m ago`;
    if (diffSec < 86400) return `${Math.floor(diffSec / 3600)}h ago`;
    return dt.toLocaleDateString([], { month: 'short', day: 'numeric' });
  } catch (e) {
    return 'Recent';
  }
}

// Open Bottom Sheet Modal
async function openVehicleModal(plate) {
  triggerHaptic(15);
  const modal = document.getElementById('vehicleModal');
  const content = document.getElementById('modalContent');
  if (!modal || !content) return;

  content.innerHTML = '<div class="empty-state"><p>Loading vehicle profile & streak history...</p></div>';
  modal.classList.add('active');

  try {
    const res = await fetch(`/api/vehicle/${plate}`);
    const data = await res.json();

    if (data.status === 'success') {
      const v = data;
      const state = v.state || {};
      const analysis = v.analysis || {};
      const history = v.history || [];

      let historyHtml = '';
      if (history.length > 0) {
        historyHtml = `
          <div style="margin-top: 14px;">
            <h4 style="font-size: 0.78rem; color: #94a3b8; margin-bottom: 8px; text-transform: uppercase; letter-spacing: 0.5px;">Recent Entry History</h4>
            <div style="display: flex; flex-direction: column; gap: 6px; max-height: 160px; overflow-y: auto;">
        `;
        history.forEach(h => {
          historyHtml += `
            <div style="background: rgba(255, 255, 255, 0.04); padding: 8px 12px; border-radius: 8px; display: flex; justify-content: space-between; font-size: 0.78rem;">
              <span>🕒 ${new Date(h.timestamp).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })} · ${new Date(h.timestamp).toLocaleDateString([], { month: 'short', day: 'numeric' })}</span>
              <span style="color: var(--accent-cyan); font-weight: 600;">${h.camera_source || 'Gate Cam'}</span>
            </div>
          `;
        });
        historyHtml += '</div></div>';
      }

      content.innerHTML = `
        <div style="margin-bottom: 12px; text-align: center;">
          <div class="plate-box" style="font-size: 1.35rem; padding: 5px 12px 5px 36px;">${v.plate_number}</div>
        </div>

        <div style="display: flex; gap: 6px; justify-content: center; flex-wrap: wrap; margin-bottom: 14px;">
          <span class="state-pill" style="--state-color: ${state.color || '#00f2fe'}; font-size: 0.75rem; padding: 3px 9px;">
            ${state.code} · ${state.name}
          </span>
          ${analysis.is_known ? '<span class="known-car-tag" style="font-size: 0.75rem;">⭐️ 3-Day Consecutive Known Regular</span>' : '<span class="state-pill" style="color: #94a3b8;">Visitor Entry</span>'}
        </div>

        <div class="card-details" style="grid-template-columns: 1fr 1fr; gap: 8px; padding: 12px;">
          <div class="detail-item">
            <span class="detail-label">Active Streak</span>
            <span class="detail-value" style="color: #f59e0b; font-size: 0.95rem;">🔥 ${analysis.streak_days || 1} Consecutive Days</span>
          </div>
          <div class="detail-item">
            <span class="detail-label">Distinct Days Visited</span>
            <span class="detail-value">${analysis.total_distinct_days || 1} Days</span>
          </div>
          <div class="detail-item">
            <span class="detail-label">Total Entries Recorded</span>
            <span class="detail-value">${analysis.total_visits || 1} Times</span>
          </div>
          <div class="detail-item">
            <span class="detail-label">Loyalty Status</span>
            <span class="detail-value" style="color: ${analysis.is_known ? '#10b981' : '#94a3b8'};">${analysis.tier || 'Visitor'}</span>
          </div>
        </div>

        ${historyHtml}

        <div style="margin-top: 18px; display: flex; gap: 8px;">
          <button onclick="addPlateToWatchlist('${v.plate_number}')" style="flex: 1; background: rgba(244, 63, 94, 0.15); border: 1px solid rgba(244, 63, 94, 0.4); color: #f43f5e; font-weight: 700; padding: 11px; border-radius: 10px; cursor: pointer;">
            🚨 Flag in Watchlist
          </button>
        </div>
      `;
    }
  } catch (e) {
    content.innerHTML = '<div class="empty-state"><p>Error loading details.</p></div>';
  }
}

function closeVehicleModal() {
  triggerHaptic(10);
  const modal = document.getElementById('vehicleModal');
  if (modal) modal.classList.remove('active');
}

// Watchlist API
async function loadWatchlistData() {
  const container = document.getElementById('watchlistContainer');
  if (!container) return;

  try {
    const res = await fetch('/api/watchlist');
    const data = await res.json();
    const list = data.watchlist || [];

    if (list.length === 0) {
      container.innerHTML = '<div class="empty-state"><p>No vehicles flagged in watchlist.</p></div>';
      return;
    }

    let html = '';
    list.forEach(w => {
      html += `
        <div class="stat-card" style="margin-bottom: 10px; --card-accent: #f43f5e;">
          <div style="display: flex; justify-content: space-between; align-items: center;">
            <div class="plate-box">${w.plate_number}</div>
            <span class="state-pill" style="color: #f43f5e; border-color: rgba(244, 63, 94, 0.3);">🚨 Flagged</span>
          </div>
          <p style="margin-top: 8px; font-size: 0.8rem; color: #f87171;">Reason: ${w.reason || 'Security Restriction'}</p>
        </div>
      `;
    });
    container.innerHTML = html;
  } catch (e) {}
}

async function addPlateToWatchlist(plate) {
  triggerHaptic(20);
  const reason = prompt(`Enter reason for flagging vehicle ${plate}:`, 'Security / Parking Rule');
  if (!reason) return;

  try {
    const res = await fetch('/api/watchlist', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ plate_number: plate, reason })
    });
    const data = await res.json();
    if (data.status === 'success') {
      showToast(`Flagged ${plate} in Watchlist!`, 'alert');
      closeVehicleModal();
      loadWatchlistData();
      fetchLiveFeed();
    }
  } catch (e) {
    alert('Failed to add to watchlist');
  }
}
