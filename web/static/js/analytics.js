/**
 * Sentrix Interactive Analytics Engine - Mobile Optimized
 */

let hourlyDensityChart = null;
let vehicleTypeChart = null;

async function loadAnalyticsData() {
  try {
    const res = await fetch('/api/analytics');
    const data = await res.json();
    if (data.status === 'success') {
      updateAnalyticsUI(data);
    }
  } catch (err) {
    console.error('Analytics load notice:', err);
  }
}

function updateAnalyticsUI(data) {
  const summary = data.summary || {};
  
  const totalDetEl = document.getElementById('statTotalDetections');
  const knownCarsEl = document.getElementById('statKnownCars');
  const peakHourEl = document.getElementById('statPeakHour');
  const visitorsEl = document.getElementById('statVisitors');

  if (totalDetEl) totalDetEl.innerText = summary.total_detections || 0;
  if (knownCarsEl) knownCarsEl.innerText = summary.known_residents || 0;
  if (peakHourEl) peakHourEl.innerText = summary.peak_hour || '--:--';
  if (visitorsEl) visitorsEl.innerText = summary.visitors || 0;

  renderHourlyDensityChart(data.hourly_density);
  renderStateDistribution(data.state_distribution);
  renderVehicleTypeChart(data.vehicle_types);
  renderKnownCarsList(data.frequent_vehicles);
}

function renderHourlyDensityChart(hourlyData) {
  const canvas = document.getElementById('hourlyDensityCanvas');
  if (!canvas || !hourlyData) return;

  const ctx = canvas.getContext('2d');
  const labels = hourlyData.labels || [];
  const counts = hourlyData.counts || [];

  const gradient = ctx.createLinearGradient(0, 0, 0, 240);
  gradient.addColorStop(0, 'rgba(0, 242, 254, 0.9)');
  gradient.addColorStop(0.6, 'rgba(99, 102, 241, 0.6)');
  gradient.addColorStop(1, 'rgba(15, 23, 42, 0.2)');

  const maxVal = Math.max(...counts, 1);
  const backgroundColors = counts.map(val => {
    if (val === maxVal && val > 0) return 'rgba(244, 63, 94, 0.95)';
    if (val >= maxVal * 0.75) return 'rgba(245, 158, 11, 0.85)';
    return gradient;
  });

  if (hourlyDensityChart) {
    hourlyDensityChart.data.labels = labels;
    hourlyDensityChart.data.datasets[0].data = counts;
    hourlyDensityChart.data.datasets[0].backgroundColor = backgroundColors;
    hourlyDensityChart.update();
    return;
  }

  hourlyDensityChart = new Chart(ctx, {
    type: 'bar',
    data: {
      labels: labels,
      datasets: [{
        label: 'Vehicles / Hour',
        data: counts,
        backgroundColor: backgroundColors,
        borderRadius: 5,
        borderWidth: 0,
        barPercentage: 0.8
      }]
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      onClick: (event, elements) => {
        if (elements.length > 0) {
          triggerHaptic(15);
          const idx = elements[0].index;
          const selectedHour = labels[idx];
          showToast(`Filtered by ${selectedHour} traffic volume`, 'info');
        }
      },
      plugins: {
        legend: { display: false },
        tooltip: {
          backgroundColor: 'rgba(12, 18, 32, 0.95)',
          titleColor: '#00f2fe',
          bodyColor: '#ffffff',
          borderColor: 'rgba(0, 242, 254, 0.3)',
          borderWidth: 1,
          padding: 8,
          callbacks: {
            label: (ctx) => ` Traffic Volume: ${ctx.parsed.y} vehicles`
          }
        }
      },
      scales: {
        x: {
          grid: { display: false },
          ticks: {
            color: '#94a3b8',
            font: { size: 10 },
            maxRotation: 0
          }
        },
        y: {
          grid: { color: 'rgba(255, 255, 255, 0.05)' },
          ticks: {
            color: '#94a3b8',
            font: { size: 10 },
            stepSize: 2
          }
        }
      }
    }
  });
}

function renderStateDistribution(states) {
  const container = document.getElementById('stateDistributionList');
  if (!container || !states) return;

  if (states.length === 0) {
    container.innerHTML = '<div class="empty-state"><p>No state records yet.</p></div>';
    return;
  }

  let html = '';
  states.forEach(s => {
    html += `
      <div class="state-row" onclick="filterByStateFromAnalytics('${s.code}')">
        <div class="state-meta">
          <span style="display: flex; align-items: center; gap: 6px;">
            <span class="state-pill" style="--state-color: ${s.color};">${s.code}</span>
            <span>${s.state}</span>
          </span>
          <span style="color: ${s.color}; font-weight: 700;">${s.count} <span style="color: #64748b; font-weight: 400;">(${s.percentage}%)</span></span>
        </div>
        <div class="state-progress-bg">
          <div class="state-progress-fill" style="width: ${s.percentage}%; background-color: ${s.color};"></div>
        </div>
      </div>
    `;
  });

  container.innerHTML = html;
}

// Quick filter by state from analytics click
function filterByStateFromAnalytics(stateCode) {
  triggerHaptic(20);
  activeFilter = stateCode;
  switchTab('feed');
  const chip = document.querySelector(`.filter-chip[data-filter="${stateCode}"]`);
  if (chip) {
    document.querySelectorAll('.filter-chip').forEach(c => c.classList.remove('active'));
    chip.classList.add('active');
  }
  renderFeedCards();
  showToast(`Filtering by State: ${stateCode}`, 'info');
}

function renderVehicleTypeChart(types) {
  const canvas = document.getElementById('vehicleTypeCanvas');
  if (!canvas || !types) return;

  const ctx = canvas.getContext('2d');
  const labels = types.map(t => t.type);
  const counts = types.map(t => t.count);

  const colors = ['#00f2fe', '#6366f1', '#10b981', '#f59e0b', '#f43f5e', '#a855f7'];

  if (vehicleTypeChart) {
    vehicleTypeChart.data.labels = labels;
    vehicleTypeChart.data.datasets[0].data = counts;
    vehicleTypeChart.update();
    return;
  }

  vehicleTypeChart = new Chart(ctx, {
    type: 'doughnut',
    data: {
      labels: labels,
      datasets: [{
        data: counts,
        backgroundColor: colors.slice(0, labels.length),
        borderWidth: 2,
        borderColor: '#0c1220'
      }]
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      plugins: {
        legend: {
          position: 'right',
          labels: {
            color: '#94a3b8',
            font: { size: 11 },
            padding: 8
          }
        }
      },
      cutout: '68%'
    }
  });
}

function renderKnownCarsList(knownCars) {
  const container = document.getElementById('knownCarsGrid');
  if (!container) return;

  if (!knownCars || knownCars.length === 0) {
    container.innerHTML = `
      <div class="empty-state">
        <div class="empty-icon">⭐</div>
        <p>No vehicles have reached the 3-day consecutive threshold yet.</p>
      </div>
    `;
    return;
  }

  let html = '';
  knownCars.forEach(v => {
    html += `
      <div class="vehicle-card is-known-car" onclick="openVehicleModal('${v.plate_number}')">
        <div class="card-top">
          <div class="plate-box">${v.plate_number}</div>
          <div class="card-badges">
            <span class="known-car-tag">⭐️ ${v.streak_days}-Day Streak</span>
            <span class="state-pill">${v.state_name}</span>
          </div>
        </div>
        <div class="card-details">
          <div class="detail-item">
            <span class="detail-label">Status</span>
            <span class="detail-value" style="color: #f59e0b;">⭐ ${v.tier}</span>
          </div>
          <div class="detail-item">
            <span class="detail-label">Total Visits</span>
            <span class="detail-value">${v.total_visits} Times</span>
          </div>
        </div>
        <div class="card-footer">
          <span class="streak-indicator">🔥 Active Streak: ${v.streak_days} Days</span>
          <span style="color: var(--accent-cyan);">View Log →</span>
        </div>
      </div>
    `;
  });

  container.innerHTML = html;
}
