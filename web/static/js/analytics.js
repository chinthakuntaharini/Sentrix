/**
 * Sentrix charts and the Analytics view.
 *
 * Charts are drawn as plain SVG and CSS bars (no chart library, nothing loaded
 * from another site). Every figure comes from /api/analytics and
 * /api/known-vehicles; nothing is computed or estimated in the browser.
 */
(function () {
  'use strict';

  var S = window.Sentrix;
  var el = S.el;
  var svg = S.svg;

  // ------------------------------------------------------------------ chart helpers

  function emptyNote(host, text) {
    S.clear(host).appendChild(el('div', { 'class': 'state state-inline', text: text || 'No data yet.' }));
  }

  /** A round top for the value scale (1, 1.5, 2, 2.5, 3, 4, 5, 6, 8 or 10 times a power of ten). */
  function niceMax(value) {
    var power = Math.pow(10, Math.floor(Math.log10(value)));
    var steps = [1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10];
    for (var i = 0; i < steps.length; i++) {
      if (value <= steps[i] * power) { return steps[i] * power; }
    }
    return 10 * power;
  }

  S.charts = {
    /**
     * Vertical bar chart. items: [{label, value, title}].
     * options: label (accessible name), labelEvery, emptyText.
     */
    bars: function (host, items, options) {
      options = options || {};
      var max = items.reduce(function (m, item) { return Math.max(m, item.value); }, 0);
      if (!items.length || max <= 0) { emptyNote(host, options.emptyText); return; }

      // Drawn at the width of its panel, so labels keep the same size on every screen
      var W = Math.max(280, Math.round(host.clientWidth || 480));
      var H = 200, top = 20, bottom = 24, left = 30, right = 4;
      var plotH = H - top - bottom;
      var scale = niceMax(max);
      var step = (W - left - right) / items.length;
      var barW = Math.max(2, Math.min(40, step * 0.62));
      var labelEvery = options.labelEvery || Math.max(1, Math.ceil(items.length / Math.max(4, Math.floor(W / 70))));
      var showValues = items.length <= 12;
      var yOf = function (value) { return top + plotH - (value / scale) * plotH; };

      var chart = svg('svg', { viewBox: '0 0 ' + W + ' ' + H, role: 'img', 'aria-label': options.label || 'Chart' });
      // Neutral guides at round values, labelled on the left; zero is the axis
      [scale / 2, scale].forEach(function (value) {
        if (value !== Math.round(value)) { return; }                 // counts: whole numbers only
        var y = yOf(value).toFixed(1);
        chart.appendChild(svg('line', { 'class': 'grid-line', x1: left, y1: y, x2: W - right, y2: y }));
        chart.appendChild(svg('text', { x: left - 6, y: (Number(y) + 4).toFixed(1), 'text-anchor': 'end' }, S.fmt.number(value)));
      });
      chart.appendChild(svg('line', { 'class': 'axis', x1: left, y1: H - bottom + 0.5, x2: W - right, y2: H - bottom + 0.5 }));
      chart.appendChild(svg('text', { x: left - 6, y: H - bottom + 4, 'text-anchor': 'end' }, '0'));
      items.forEach(function (item, index) {
        var height = item.value > 0 ? Math.max(2, Math.round((item.value / scale) * plotH)) : 0;
        var x = left + index * step + (step - barW) / 2;
        var y = H - bottom - height;
        var peak = item.value === max;
        if (height > 0) {
          chart.appendChild(svg('rect', {
            'class': 'bar' + (peak ? ' bar-peak' : ''), x: x.toFixed(1), y: y, width: barW.toFixed(1), height: height, rx: 2
          }, svg('title', {}, item.title || (item.label + ': ' + item.value))));
        }
        if (item.value > 0 && (peak || showValues)) {
          chart.appendChild(svg('text', { 'class': 'value-label' + (peak ? ' value-peak' : ''), x: (x + barW / 2).toFixed(1),
            y: y - 5, 'text-anchor': 'middle' }, String(item.value)));
        }
        if (index % labelEvery === 0) {
          chart.appendChild(svg('text', { x: (x + barW / 2).toFixed(1), y: H - 6, 'text-anchor': 'middle' }, item.label));
        }
      });
      S.clear(host).appendChild(chart);
    },

    /**
     * Horizontal bars with labels. rows: [{label, value, note, title, run}] - a row with
     * `run` is rendered as a button.
     */
    barList: function (host, rows, options) {
      options = options || {};
      if (!rows.length) { emptyNote(host, options.emptyText); return; }
      var max = rows.reduce(function (m, row) { return Math.max(m, row.value); }, 1);
      var list = el('div', { 'class': 'bars' });
      rows.forEach(function (row) {
        var fill = el('span', { 'class': 'bar-fill' });
        fill.style.width = Math.max(row.value > 0 ? 2 : 0, Math.round((row.value / max) * 100)) + '%';
        var children = [
          el('span', { 'class': 'bar-label', text: row.label, title: row.label }),
          el('span', { 'class': 'bar-track' }, fill),
          el('span', { 'class': 'bar-value', text: S.fmt.number(row.value) + (row.note ? ' · ' + row.note : '') })
        ];
        list.appendChild(row.run
          ? el('button', { type: 'button', 'class': 'bar-row', title: row.title, on: { click: row.run } }, children)
          : el('div', { 'class': 'bar-row' }, children));
      });
      S.clear(host).appendChild(list);
    },

    /** Two-part ring: a of (a + b), with a legend. */
    donut: function (host, a, b, labels) {
      var total = a.value + b.value;
      if (total <= 0) { emptyNote(host, labels.emptyText); return; }
      var radius = 46, around = 2 * Math.PI * radius;
      var first = (a.value / total) * around;
      var ring = svg('svg', { 'class': 'donut', viewBox: '0 0 120 120', role: 'img',
        'aria-label': a.label + ': ' + a.value + ', ' + b.label + ': ' + b.value });
      ring.appendChild(svg('circle', { 'class': 'track', cx: 60, cy: 60, r: radius }));
      if (b.value > 0) {
        ring.appendChild(svg('circle', { 'class': 'seg-b', cx: 60, cy: 60, r: radius, transform: 'rotate(-90 60 60)',
          'stroke-dasharray': (around - first).toFixed(2) + ' ' + around.toFixed(2), 'stroke-dashoffset': (-first).toFixed(2) }));
      }
      if (a.value > 0) {
        ring.appendChild(svg('circle', { 'class': 'seg-a', cx: 60, cy: 60, r: radius, transform: 'rotate(-90 60 60)',
          'stroke-dasharray': first.toFixed(2) + ' ' + around.toFixed(2) }));
      }
      ring.appendChild(svg('text', { x: 60, y: 67, 'text-anchor': 'middle' }, Math.round((a.value / total) * 100) + '%'));
      S.clear(host);
      host.appendChild(ring);
      host.appendChild(el('div', { 'class': 'legend' },
        el('span', { 'class': 'legend-item' }, el('span', { 'class': 'legend-swatch' }),
          a.label + ': ' + S.fmt.number(a.value)),
        el('span', { 'class': 'legend-item' }, el('span', { 'class': 'legend-swatch b' }),
          b.label + ': ' + S.fmt.number(b.value))));
      if (labels.note) { host.appendChild(el('p', { 'class': 'muted', text: labels.note })); }
    }
  };

  /** 24 bars, one per hour of the day (used on the Overview and Analytics pages). */
  S.charts.hourly = function (host, density) {
    var counts = (density && density.counts) || [];
    S.charts.bars(host, counts.map(function (count, hour) {
      var label = (hour < 10 ? '0' : '') + hour;
      return { label: label, value: count, title: label + ':00–' + label + ':59: ' + count + ' detections' };
    }), { label: 'Detections by hour of the day', labelEvery: 3, emptyText: 'No detections recorded yet.' });
  };

  S.charts.types = function (host, types) {
    var rows = (types || []).slice().sort(function (a, b) { return b.count - a.count; }).map(function (item) {
      return { label: S.fmt.title(item.type), value: item.count };
    });
    S.charts.barList(host, rows, { emptyText: 'No detections recorded yet.' });
  };

  S.charts.states = function (host, states) {
    var rows = (states || []).map(function (item) {
      return {
        label: item.state, value: item.count, note: item.percentage + '%',
        title: 'Show vehicles registered in ' + item.state,
        run: function () { S.router.go('records', { state: item.code }); }
      };
    });
    S.charts.barList(host, rows, { emptyText: 'No number plates recorded yet.' });
  };

  // ------------------------------------------------------------------ Analytics view

  var requestId = 0;
  var rendered = false;

  function renderKnown(list) {
    var body = S.clear(S.$('knownTable').tBodies[0]);
    (list || []).forEach(function (vehicle) {
      var state = vehicle.state || {};
      var row = el('tr', {},
        el('td', {}, S.plate(vehicle.plate_number), vehicle.is_demo ? [' ', S.badge('Demo', 'warning')] : null),
        el('td', { text: state.code && state.code !== 'OTHER' && state.code !== 'UNKNOWN' ? state.name : '—' }),
        el('td', { 'class': 'cell-text', text: S.vehicleText(vehicle) }),
        el('td', { 'class': 'num', text: vehicle.streak_days + (vehicle.streak_days === 1 ? ' day' : ' days') }),
        el('td', { 'class': 'num', text: S.fmt.number(vehicle.total_visits) }),
        el('td', { 'class': 'nowrap', text: S.fmt.dateTime(vehicle.last_seen) }));
      S.rowLink(row, function () { S.router.go('history', { plate: S.normalisePlate(vehicle.plate_number) }); });
      body.appendChild(row);
    });
    S.$('knownTable').hidden = !(list && list.length);
    if (list && list.length) { S.state(S.$('knownState')); }
    else {
      S.state(S.$('knownState'), 'empty', 'No known vehicles yet',
        'A vehicle becomes known once it has been recorded on three consecutive days.');
    }
  }

  function render(analytics, known) {
    var summary = analytics.summary || {};
    var grid = S.$('analyticsGrid');
    rendered = true;

    if (analytics.database && analytics.database.state === 'unavailable') {
      grid.hidden = true;
      S.state(S.$('analyticsState'), 'error', 'Analytics are unavailable',
        'The database cannot be reached, so there is nothing to analyse. ' + (analytics.database.message || ''));
      return;
    }
    if (!summary.total_detections) {
      grid.hidden = true;
      S.state(S.$('analyticsState'), 'empty', 'No detections yet',
        'Charts appear here once vehicles have been recorded.');
      return;
    }
    S.state(S.$('analyticsState'));
    grid.hidden = false;

    var days = analytics.daily_volume || [];

    // The figures behind the charts, in one line
    var strip = S.clear(S.$('analyticsSummary'));
    [['Detections', S.fmt.number(summary.total_detections)],
      ['Distinct plates', S.fmt.number(summary.unique_vehicles)],
      ['Known vehicles', S.fmt.number(summary.known_residents)],
      ['Visitors', S.fmt.number(summary.visitors)],
      ['Watchlist alerts', S.fmt.number(summary.watchlist_alerts)],
      ['Busiest hour', summary.has_peak ? summary.peak_hour : '—']
    ].forEach(function (pair) {
      strip.appendChild(el('div', {}, el('dt', { text: pair[0] }), el('dd', { text: pair[1] })));
    });
    S.charts.bars(S.$('chartDaily'), days.map(function (day) {
      var date = day.date + 'T00:00:00';
      return { label: S.fmt.shortDay(date), value: day.count, title: S.fmt.date(date) + ': ' + day.count + ' detections' };
    }), { label: 'Detections per day', emptyText: 'No dated detections.' });
    S.$('dailyNote').textContent = days.length + (days.length === 1 ? ' day' : ' days') + ' · ' +
      S.fmt.number(summary.total_detections) + ' detections';

    S.charts.hourly(S.$('chartHourly'), analytics.hourly_density);
    S.$('hourlyNote').textContent = summary.has_peak ? 'Busiest hour ' + summary.peak_hour + ' · your local time' : '';

    S.charts.types(S.$('chartTypes'), analytics.vehicle_types);

    S.charts.donut(S.$('chartKnown'),
      { label: 'Known vehicles', value: summary.known_residents || 0 },
      { label: 'Visitors', value: summary.visitors || 0 },
      { emptyText: 'No number plates recorded yet.',
        note: 'Share of the ' + S.fmt.number(summary.unique_vehicles) + ' distinct plates that were recorded on three or more consecutive days.' });

    S.charts.states(S.$('chartStates'), analytics.state_distribution);

    S.charts.barList(S.$('chartCameras'), (analytics.camera_activity || []).map(function (camera) {
      return {
        label: camera.camera, value: camera.count,
        note: camera.last_seen ? 'last ' + S.fmt.relative(camera.last_seen).toLowerCase() : '',
        title: 'Show detections from ' + camera.camera,
        run: function () { S.router.go('records', { view: 'detections', camera: camera.camera }); }
      };
    }), { emptyText: 'No detection names a camera.' });

    var colours = (analytics.vehicle_colors || []).slice().sort(function (a, b) { return b.count - a.count; }).slice(0, 8);
    S.charts.barList(S.$('chartColours'), colours.map(function (item) {
      return { label: item.color === 'Unknown' ? 'Not recorded' : S.fmt.title(item.color), value: item.count };
    }), { emptyText: 'No colours recorded yet.' });

    renderKnown(known.known_vehicles);
  }

  function load() {
    var id = ++requestId;
    Promise.all([S.api('/api/analytics'), S.api('/api/known-vehicles')]).then(function (results) {
      if (id !== requestId) { return; }
      render(results[0], results[1]);
    }).catch(function (error) {
      if (id !== requestId || rendered) { return; }       // keep what is on screen; the banner reports the outage
      S.$('analyticsGrid').hidden = true;
      S.showError(S.$('analyticsState'), error, load);
    });
  }

  S.views.analytics = {
    show: function (params, fresh) {
      if (fresh) {
        rendered = false;
        S.$('analyticsGrid').hidden = true;
        S.loading(S.$('analyticsState'), 'Loading analytics…');
        S.poll.every(30000, load);
      }
      load();
    },
    hide: function () { requestId++; }
  };
})();
