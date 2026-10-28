/**
 * Sentrix dashboard pages: Overview, Vehicle Records, Vehicle History,
 * Watchlist & Alerts, the system part of Cameras & System, sign-in, notices for
 * new detections, and start-up.
 *
 * Everything shown comes from the backend. Searching, sorting, paging, the
 * known-vehicle rule and all figures are computed there; this file only asks
 * for them and puts the answers on the page (as text, never as HTML).
 */
(function () {
  'use strict';

  var S = window.Sentrix;
  var el = S.el;
  var PWA = window.SentrixPWA;
  var DASH = '—';

  // ------------------------------------------------------------------ small shared pieces

  function hasPlate(row) {
    return !!S.normalisePlate(row.plate_number) && row.plate_number !== 'NO PLATE';
  }
  function goHistory(plate) { S.router.go('history', { plate: S.normalisePlate(plate) }); }
  function cameraText(row) {
    return row.has_camera === false ? DASH : (row.camera_source || DASH);
  }
  function confidenceText(row) {
    return row.has_plate_confidence === false ? DASH : S.fmt.percent(row.plate_confidence);
  }
  function stateText(row) {
    return !row.state_code || row.state_code === 'OTHER' || row.state_code === 'UNKNOWN' ? DASH : row.state_name;
  }
  function stampCell(value) {
    if (!value) { return el('td', { text: DASH }); }
    return el('td', { 'class': 'nowrap' }, S.fmt.time(value), el('span', { 'class': 'sub', text: S.fmt.date(value) }));
  }
  function facts(node, pairs) {
    S.clear(node);
    pairs.forEach(function (pair) {
      if (pair[1] === null || pair[1] === undefined || pair[1] === '') { return; }
      node.appendChild(el('dt', { text: pair[0] }));
      node.appendChild(el('dd', {}, pair[1]));
    });
  }
  function limitNote() {
    return S.data.limitReached
      ? 'The load limit of ' + S.data.recordLimit + ' records is reached, so more may be stored than are shown.'
      : '';
  }

  function fillSelect(select, options, current, emptyLabel) {
    if (!select) { return; }
    S.clear(select);
    if (emptyLabel !== undefined && emptyLabel !== null) {
      select.appendChild(el('option', { value: '', text: emptyLabel }));
    }
    (options || []).forEach(function (opt) {
      var val = (opt && typeof opt === 'object') ? opt.value : opt;
      var lbl = (opt && typeof opt === 'object') ? (opt.label !== undefined ? opt.label : opt.value) : opt;
      select.appendChild(el('option', { value: String(val), text: String(lbl) }));
    });
    if (current) {
      var hasCurrent = Array.prototype.some.call(select.options, function (o) { return o.value === String(current); });
      if (!hasCurrent) {
        select.appendChild(el('option', { value: String(current), text: String(current) }));
      }
      select.value = String(current);
    } else {
      select.value = '';
    }
  }

  var VERIFICATION = {
    match: 'Verified - video and snapshot agree',
    snapshot: 'Read from the vehicle snapshot',
    video: 'Read from video (snapshot unreadable)',
    none: 'No readable plate'
  };

  function durationText(from, to) {
    var a = Date.parse(from), b = Date.parse(to);
    if (isNaN(a) || isNaN(b) || b < a) { return ''; }
    var s = Math.round((b - a) / 1000);
    if (s < 60) { return s + ' s'; }
    if (s < 3600) { return Math.floor(s / 60) + ' min ' + (s % 60) + ' s'; }
    return Math.floor(s / 3600) + ' h ' + Math.floor((s % 3600) / 60) + ' min';
  }

  /** Large snapshot of one record with what is known about the vehicle beside it. */
  function openSnapshot(item) {
    if (!item || !item.snapshot_url) { return; }
    var plateText = item.plate_number || item.plate_candidate || '';
    var entered = item.timestamp || item.first_seen;
    var left = item.record_last_seen || (item.timestamp ? null : item.last_seen);
    var cameras = item.cameras && item.cameras.length > 1 ? item.cameras.join(' → ') : '';
    var details = el('dl', { 'class': 'facts' });
    facts(details, [
      ['Number plate', hasPlate(item) ? S.plate(plateText) : null],
      ['Vehicle', S.vehicleText(item)],
      ['State', item.state_name && item.state_code !== 'UNKNOWN' ? item.state_name : ''],
      ['Entered', entered ? S.fmt.dateTime(entered) : ''],
      ['Left view', left ? S.fmt.dateTime(left) : ''],
      ['Time in view', left ? durationText(entered, left) : ''],
      [item.timestamp ? 'Vehicle first seen' : '', item.timestamp && item.first_seen && item.first_seen !== item.timestamp
        ? S.fmt.dateTime(item.first_seen) : ''],
      [item.timestamp ? 'Vehicle last seen' : 'Last seen', !item.timestamp && item.last_seen ? S.fmt.dateTime(item.last_seen)
        : (item.timestamp && item.last_seen && item.last_seen !== item.timestamp ? S.fmt.dateTime(item.last_seen) : '')],
      ['Camera', item.camera_source || item.last_camera || ''],
      ['Camera sequence', cameras],
      ['Detections', item.sightings ? S.fmt.number(item.sightings) : ''],
      ['Plate confidence', item.plate_confidence !== undefined ? confidenceText(item)
        : (item.best_confidence ? S.fmt.percent(item.best_confidence) : '')],
      ['Plate check', VERIFICATION[item.plate_verification] || ''],
      ['Status', S.statusBadges(item)],
      ['Vehicle ID', item.vehicle_id || '']
    ]);
    var picture = el('img', { 'class': 'snapshot-full', src: item.snapshot_url,
      alt: 'Snapshot of ' + (plateText || 'the vehicle') });
    var figure = el('figure', {}, picture,
      item.has_photo === false ? el('figcaption', { 'class': 'muted', text: 'No photo was uploaded for this record; its plate is shown instead.' }) : null);
    var actions = [{ label: 'Close', run: S.dialog.close }];
    if (hasPlate(item)) {
      actions.unshift({ label: 'Vehicle history', run: function () { S.dialog.close(); goHistory(plateText); } });
    }
    S.dialog.open({ title: 'Vehicle snapshot', wide: true,
      body: el('div', { 'class': 'snapshot-preview' }, figure, details), actions: actions });
  }

  function snapshotThumb(item) {
    if (!item || !item.snapshot_url) { return null; }
    var caption = S.formatPlate(item.plate_number || '') || 'vehicle';
    return el('button', {
      type: 'button',
      'class': 'thumb-snapshot-btn',
      attrs: { 'aria-label': 'Open snapshot and details of ' + caption, title: 'View snapshot and details' },
      on: {
        click: function (e) {
          e.stopPropagation();
          e.preventDefault();
          openSnapshot(item);
        }
      }
    }, el('img', { 'class': 'thumb-snapshot', src: item.snapshot_url, alt: '', loading: 'lazy' }));
  }

  // ------------------------------------------------------------------ watchlist requests (used on two pages)

  function removeFromWatchlist(entry) {
    return S.api('/api/watchlist', { method: 'DELETE', params: { entry_id: entry.entry_id, plate: entry.plate_number } });
  }

  /** Ask for a reason, then add the plate. Resolves true when it was added. */
  function askAndAddToWatchlist(plate) {
    return new Promise(function (resolve) {
      var reason = el('input', { type: 'text', 'class': 'input', maxLength: 200, autocomplete: 'off',
        placeholder: 'Why is this vehicle flagged?' });
      var error = el('p', { 'class': 'field-error', hidden: true, attrs: { role: 'alert' } });
      var done = false;
      function finish(value) { if (!done) { done = true; resolve(value); } }
      S.dialog.open({
        title: 'Add ' + plate + ' to the watchlist',
        body: el('div', { 'class': 'form' },
          el('label', { 'class': 'field' }, el('span', { 'class': 'field-label', text: 'Reason' }), reason,
            el('span', { 'class': 'field-hint', text: 'Shown with every alert for this vehicle.' })),
          error),
        onClose: function () { finish(false); },
        actions: [
          { label: 'Cancel', run: S.dialog.close },
          { label: 'Add to watchlist', kind: 'primary', submit: true, run: function () {
            S.dialog.busy(true);
            S.api('/api/watchlist', { method: 'POST', body: { plate_number: plate, reason: reason.value.trim() || 'Manual addition' } })
              .then(function () {
                finish(true);
                S.dialog.close();
                S.toast(plate + ' was added to the watchlist.', 'success');
              }).catch(function (problem) {
                S.dialog.busy(false);
                error.textContent = problem.message;
                error.hidden = false;
              });
          } }
        ]
      });
      reason.focus();
    });
  }

  // =================================================================== Sign in

  S.views.signin = {
    show: function () {
      S.$('signinError').hidden = true;
      S.$('signinToken').value = '';
      S.$('signinToken').focus();
    }
  };

  function bindSignin() {
    S.$('signinForm').addEventListener('submit', function (event) {
      event.preventDefault();
      var input = S.$('signinToken');
      var error = S.$('signinError');
      var button = event.target.querySelector('button[type="submit"]');
      if (!input.value) { error.textContent = 'Enter the access token.'; error.hidden = false; return; }
      button.disabled = true;
      S.api('/api/session', { method: 'POST', body: { token: input.value } }).then(function (body) {
        input.value = '';
        error.hidden = true;
        S.access = body.access;
        S.router.apply(true);
      }).catch(function (problem) {
        error.textContent = problem.message;
        error.hidden = false;
        input.select();
      }).then(function () { button.disabled = false; });
    });
  }

  // =================================================================== 1. Overview

  var overview = { requestId: 0, signature: null };

  function setKpi(id, value, text) {
    var node = S.$(id);
    var known = value !== null && value !== undefined;
    node.textContent = known ? (text || S.fmt.number(value)) : (text || 'Unavailable');
    node.classList.toggle('is-unknown', !known);
  }

  function renderCameraKpi(cameras) {
    var note = S.$('kpiCamerasNote');
    note.title = '';
    if (!cameras || !cameras.available) {
      setKpi('kpiCameras', null);
      note.textContent = 'Only on the monitoring computer';
      note.title = (cameras && cameras.reason) || '';
    } else if (!cameras.total) {
      setKpi('kpiCameras', 0);
      note.textContent = 'No cameras configured';
    } else if (!cameras.status_known) {
      setKpi('kpiCameras', null, 'Unknown');
      note.textContent = cameras.enabled + ' enabled · desktop app not running';
      note.title = cameras.reason || '';
    } else {
      setKpi('kpiCameras', cameras.online, cameras.online + ' / ' + cameras.enabled);
      note.textContent = cameras.offline ? cameras.offline + ' disconnected' : 'All connected';
    }
  }

  function renderOverview(body) {
    var signature = JSON.stringify([body.summary, body.recent, body.recent_alerts, body.hourly_density,
      body.state_distribution, body.vehicle_types, body.cameras, body.database, body.demo]);
    if (signature === overview.signature) { return; }
    overview.signature = signature;

    var summary = body.summary || {};
    var unavailable = body.database.state === 'unavailable';
    setKpi('kpiTotal', unavailable ? null : summary.total_detections);
    setKpi('kpiPlates', unavailable ? null : summary.unique_plates);
    setKpi('kpiKnown', unavailable ? null : summary.known_residents);
    setKpi('kpiVisitors', unavailable ? null : summary.visitors);
    setKpi('kpiAlerts', unavailable ? null : summary.watchlist_alerts);
    var note = S.$('kpiTotalNote');
    note.textContent = unavailable ? 'Database unavailable'
      : body.demo ? 'Sample records'
        : S.data.limitReached ? 'Load limit of ' + S.data.recordLimit + ' reached' : 'Records loaded';
    note.title = limitNote();
    renderCameraKpi(body.cameras);

    // Recent activity
    var table = S.$('recentTable');
    var rows = S.clear(table.tBodies[0]);
    (body.recent || []).forEach(function (record) {
      var thumb = snapshotThumb(record);
      var plateCell = el('td', { 'class': 'cell-plate-snapshot' },
        thumb,
        S.plate(record.plate_number)
      );
      var row = el('tr', {},
        stampCell(record.timestamp),
        plateCell,
        el('td', { 'class': 'cell-text', text: S.vehicleText(record) }),
        el('td', { 'class': 'cell-text', text: cameraText(record) }),
        el('td', { 'class': 'num', text: confidenceText(record) }),
        el('td', {}, S.statusBadges(record)));
      if (hasPlate(record)) { S.rowLink(row, function () { goHistory(record.plate_number); }); }
      rows.appendChild(row);
    });
    var any = !!(body.recent && body.recent.length);
    table.hidden = !any;
    if (any) { S.state(S.$('recentState')); }
    else if (unavailable) {
      S.state(S.$('recentState'), 'error', 'No records to show', 'The database cannot be reached.');
    } else {
      S.state(S.$('recentState'), 'empty', 'No detections yet', 'Vehicles appear here as soon as they are recorded.');
    }

    // Recent watchlist alerts
    var alerts = S.clear(S.$('overviewAlerts'));
    (body.recent_alerts || []).forEach(function (record) {
      alerts.appendChild(el('li', {},
        el('a', { 'class': 'row-link', href: S.router.href('history', { plate: S.normalisePlate(record.plate_number) }) },
          S.plate(record.plate_number),
          el('span', { 'class': 'list-main' }, cameraText(record),
            el('span', { 'class': 'sub', text: S.fmt.dateTime(record.timestamp) }))),
        record.is_demo ? S.badge('Demo', 'warning') : null));
    });
    if (body.recent_alerts && body.recent_alerts.length) { S.state(S.$('overviewAlertsState')); }
    else {
      S.state(S.$('overviewAlertsState'), 'empty', unavailable ? 'Unavailable' : 'No watchlist alerts',
        unavailable ? 'The database cannot be reached.' : 'No flagged vehicle appears in the loaded records.');
    }

    S.$('overviewPeak').textContent = summary.has_peak ? 'Busiest hour ' + summary.peak_hour : '';
    S.charts.hourly(S.$('overviewHourly'), body.hourly_density);
    S.charts.states(S.$('overviewStates'), body.state_distribution);
    S.charts.types(S.$('overviewTypes'), body.vehicle_types);
  }

  function loadOverview() {
    var id = ++overview.requestId;
    S.api('/api/overview').then(function (body) {
      if (id !== overview.requestId) { return; }
      renderOverview(body);
      // When the feed last came from the server (it keeps its time while the server is unreachable)
      S.$('overviewUpdated').textContent = 'Updated ' + S.fmt.time(new Date());
    }).catch(function (error) {
      if (id !== overview.requestId || overview.signature !== null) { return; }   // keep what is shown
      S.$('recentTable').hidden = true;
      S.showError(S.$('recentState'), error, loadOverview);
    });
  }

  S.views.overview = {
    show: function (params, fresh) {
      if (fresh) {
        overview.signature = null;
        S.$('overviewUpdated').textContent = '';
        S.$('recentTable').hidden = true;
        S.loading(S.$('recentState'), 'Loading activity…');
        S.state(S.$('overviewAlertsState'));
        S.poll.every(10000, loadOverview);
      }
      loadOverview();
    },
    hide: function () { overview.requestId++; },
    refresh: loadOverview
  };

  // =================================================================== 3. Vehicle Records

  var COLUMNS = {
    vehicles: [
      { key: 'select', label: 'Select' },
      { key: 'plate_number', label: 'Plate', sort: 'asc' },
      { key: 'vehicle_type', label: 'Vehicle', sort: 'asc' },
      { key: 'state_name', label: 'State', sort: 'asc' },
      { key: 'first_seen', label: 'First seen', sort: 'desc' },
      { key: 'last_seen', label: 'Last seen', sort: 'desc' },
      { key: 'last_camera', label: 'Last camera', sort: 'asc' },
      { key: 'sightings', label: 'Detections', sort: 'desc', num: true },
      { key: 'best_confidence', label: 'Best OCR confidence', sort: 'desc', num: true },
      { key: 'status', label: 'Status' },
      { key: 'actions', label: 'Actions' }
    ],
    detections: [
      { key: 'select', label: 'Select' },
      { key: 'timestamp', label: 'Time', sort: 'desc' },
      { key: 'plate_number', label: 'Plate', sort: 'asc' },
      { key: 'vehicle_type', label: 'Vehicle', sort: 'asc' },
      { key: 'state_name', label: 'State', sort: 'asc' },
      { key: 'camera_source', label: 'Camera', sort: 'asc' },
      { key: 'plate_confidence', label: 'OCR confidence', sort: 'desc', num: true },
      { key: 'status', label: 'Status' },
      { key: 'actions', label: 'Actions' }
    ]
  };
  var RECORD_FILTERS = ['q', 'type', 'state', 'camera', 'status'];
  var records = { bound: false, requestId: 0, params: {}, rendered: false, debounce: null, facets: '',
                  selected: {}, selectedView: null, pageItems: [] };

  // ------------------------------------------------------------------ selecting several records

  function selectionKey(view, item) {
    return view === 'detections' ? 'd:' + (item.detection_id || item.id) : 'v:' + (item.plate_norm || item.plate_number);
  }
  /** The stored detections a row stands for (a vehicle row stands for all its detections). */
  function rowTargets(view, item) {
    if (view === 'detections') {
      return [{ detection_id: item.detection_id || item.id, timestamp: item.timestamp, plate_number: item.plate_number }];
    }
    if (item.members && item.members.length) { return item.members; }
    return [{ plate_number: item.plate_number }];
  }
  function selectedCount() { return Object.keys(records.selected).length; }
  function updateSelectionBar() {
    var n = selectedCount();
    S.$('recordDeleteSelected').hidden = n === 0;
    S.$('recordClearSelection').hidden = n === 0;
    S.$('recordSelectedCount').textContent = String(n);
    var all = S.$('recordSelectAll');
    if (all) {
      var onPage = records.pageItems.filter(function (k) { return records.selected[k]; }).length;
      all.checked = onPage > 0 && onPage === records.pageItems.length;
      all.indeterminate = onPage > 0 && onPage < records.pageItems.length;
    }
  }
  function setSelected(view, item, on) {
    var key = selectionKey(view, item);
    if (on) { records.selected[key] = { label: item.plate_number || '', targets: rowTargets(view, item) }; }
    else { delete records.selected[key]; }
  }
  function clearSelection() {
    records.selected = {};
    document.querySelectorAll('#recordsTable .row-select').forEach(function (box) { box.checked = false; });
    updateSelectionBar();
  }
  function selectCell(view, item) {
    var box = el('input', { type: 'checkbox', 'class': 'row-select',
      attrs: { 'aria-label': 'Select ' + (S.formatPlate(item.plate_number || '') || 'record') } });
    box.checked = !!records.selected[selectionKey(view, item)];
    box.addEventListener('click', function (e) { e.stopPropagation(); });
    box.addEventListener('change', function () { setSelected(view, item, box.checked); updateSelectionBar(); });
    return el('td', { 'class': 'cell-select', on: { click: function (e) { e.stopPropagation(); } } }, box);
  }

  function openBulkDeleteDialog() {
    var chosen = Object.keys(records.selected).map(function (k) { return records.selected[k]; });
    if (!chosen.length) { return; }
    var targets = [];
    chosen.forEach(function (c) { targets = targets.concat(c.targets); });
    var errorEl = el('p', { 'class': 'field-error', role: 'alert', hidden: true });
    var passInput = el('input', { type: 'password', 'class': 'input', placeholder: 'Enter passcode (9933)',
      required: true, maxlength: 10, autocomplete: 'off' });
    var names = chosen.slice(0, 8).map(function (c) { return S.formatPlate(c.label) || 'No plate'; }).join(', ') +
      (chosen.length > 8 ? ' and ' + (chosen.length - 8) + ' more' : '');
    var body = el('div', { 'class': 'form' },
      el('p', {}, 'Delete ', el('strong', { text: chosen.length + (chosen.length === 1 ? ' row' : ' rows') }),
        ' (' + targets.length + (targets.length === 1 ? ' stored detection' : ' stored detections') + ', with their snapshots)?'),
      el('p', { 'class': 'muted', text: names }),
      el('label', { 'class': 'field' }, el('span', { 'class': 'field-label' }, 'Security Passcode *'), passInput),
      errorEl);

    function doDelete() {
      var code = passInput.value.trim();
      if (code !== '9933') {
        errorEl.textContent = 'Incorrect passcode! Passcode must be 9933.';
        errorEl.hidden = false;
        passInput.focus();
        return;
      }
      errorEl.hidden = true;
      S.dialog.busy(true);
      S.api('/api/records', { method: 'DELETE', body: { passcode: code, items: targets } }).then(function (res) {
        S.dialog.close();
        S.toast(res.message || 'Records deleted', res.failed_count ? 'warning' : 'success');
        clearSelection();
        loadRecords();
      }).catch(function (err) {
        S.dialog.busy(false);
        errorEl.textContent = err.message || 'Failed to delete records';
        errorEl.hidden = false;
      });
    }

    S.dialog.open({ title: 'Delete selected records', body: body, actions: [
      { label: 'Cancel', run: S.dialog.close },
      { label: 'Delete ' + chosen.length, kind: 'danger', submit: true, run: doDelete }
    ] });
    setTimeout(function () { passInput.focus(); }, 50);
  }

  function recordRoute(change, replace) {
    var next = {};
    Object.keys(records.params || {}).forEach(function (k) {
      if (records.params[k] !== undefined && records.params[k] !== null && records.params[k] !== '') {
        next[k] = records.params[k];
      }
    });
    Object.keys(change || {}).forEach(function (k) {
      if (change[k] !== undefined && change[k] !== null && change[k] !== '') {
        next[k] = change[k];
      } else {
        delete next[k];
      }
    });
    if (!change || change.page === undefined) {
      delete next.page;
    }
    var targetHref = S.router.href('records', next);
    if (replace || window.location.hash === targetHref) {
      S.router.replace('records', next);
    } else {
      S.router.go('records', next);
    }
  }

  function openDeleteRecordDialog(view, item) {
    var plate = item.plate_number || 'this record';
    var errorEl = el('p', { 'class': 'field-error', role: 'alert', hidden: true });
    var passInput = el('input', {
      type: 'password',
      'class': 'input',
      placeholder: 'Enter passcode (9933)',
      required: true,
      maxlength: 10,
      autocomplete: 'off'
    });

    var body = el('div', { 'class': 'form' },
      el('p', {}, 'Are you sure you want to delete ', el('strong', { text: plate }), '?'),
      el('p', { 'class': 'muted' }, 'Passcode 9933 is required to delete this vehicle record.'),
      el('label', { 'class': 'field' },
        el('span', { 'class': 'field-label' }, 'Security Passcode *'),
        passInput),
      errorEl
    );

    function doDelete() {
      var code = passInput.value.trim();
      if (code !== '9933') {
        errorEl.textContent = 'Incorrect passcode! Passcode must be 9933.';
        errorEl.hidden = false;
        passInput.focus();
        return;
      }
      errorEl.hidden = true;
      S.dialog.busy(true);
      S.api('/api/records', {
        method: 'DELETE',
        body: {
          passcode: code,
          detection_id: item.detection_id || item.id,
          timestamp: item.timestamp,
          plate_number: item.plate_number
        }
      }).then(function () {
        S.dialog.close();
        S.toast('Record deleted successfully', 'success');
        recordRoute({});
      }).catch(function (err) {
        S.dialog.busy(false);
        errorEl.textContent = err.message || 'Failed to delete record';
        errorEl.hidden = false;
      });
    }

    S.dialog.open({
      title: 'Delete Vehicle Record',
      body: body,
      actions: [
        { label: 'Cancel', run: S.dialog.close },
        { label: 'Delete Record', kind: 'danger', submit: true, run: doDelete }
      ]
    });
    setTimeout(function () { passInput.focus(); }, 50);
  }

  function openAddRecordDialog() {
    var errorEl = el('p', { 'class': 'field-error', role: 'alert', hidden: true });
    var passInput = el('input', {
      type: 'password',
      'class': 'input',
      placeholder: 'Enter passcode (9933)',
      required: true,
      maxlength: 10,
      autocomplete: 'off'
    });
    var plateInput = el('input', {
      type: 'text',
      'class': 'input input-plate',
      placeholder: 'e.g. TS09AB1234',
      required: true,
      maxlength: 16,
      autocomplete: 'off'
    });
    var typeSelect = el('select', { 'class': 'input' },
      el('option', { value: 'car', text: 'Car' }),
      el('option', { value: 'truck', text: 'Truck' }),
      el('option', { value: 'bus', text: 'Bus' }),
      el('option', { value: 'motorcycle', text: 'Motorcycle' })
    );
    var colorInput = el('input', { type: 'text', 'class': 'input', placeholder: 'e.g. White, Black, Red', maxlength: 30 });
    var makeInput = el('input', { type: 'text', 'class': 'input', placeholder: 'e.g. Toyota Innova', maxlength: 50 });
    var cameraInput = el('input', { type: 'text', 'class': 'input', placeholder: 'e.g. Webcam 0, Gate 1', maxlength: 50, value: 'Manual Entry' });

    var body = el('div', { 'class': 'form' },
      el('label', { 'class': 'field' },
        el('span', { 'class': 'field-label' }, 'Security Passcode (Required) *'),
        passInput),
      el('label', { 'class': 'field' },
        el('span', { 'class': 'field-label' }, 'Number Plate *'),
        plateInput),
      el('div', { 'class': 'grid grid-2' },
        el('label', { 'class': 'field' },
          el('span', { 'class': 'field-label' }, 'Vehicle Type'),
          typeSelect),
        el('label', { 'class': 'field' },
          el('span', { 'class': 'field-label' }, 'Color'),
          colorInput)),
      el('div', { 'class': 'grid grid-2' },
        el('label', { 'class': 'field' },
          el('span', { 'class': 'field-label' }, 'Make / Model'),
          makeInput),
        el('label', { 'class': 'field' },
          el('span', { 'class': 'field-label' }, 'Camera Source'),
          cameraInput)),
      errorEl
    );

    function doAdd() {
      var code = passInput.value.trim();
      if (code !== '9933') {
        errorEl.textContent = 'Incorrect passcode! Passcode must be 9933.';
        errorEl.hidden = false;
        passInput.focus();
        return;
      }
      var plate = plateInput.value.trim().toUpperCase();
      if (!plate) {
        errorEl.textContent = 'Please enter a valid number plate.';
        errorEl.hidden = false;
        plateInput.focus();
        return;
      }
      errorEl.hidden = true;
      S.dialog.busy(true);
      S.api('/api/records', {
        method: 'POST',
        body: {
          passcode: code,
          plate_number: plate,
          vehicle_type: typeSelect.value,
          color: colorInput.value.trim() || 'Unknown',
          make: makeInput.value.trim(),
          camera_source: cameraInput.value.trim() || 'Manual Entry',
          plate_confidence: 0.95,
          vehicle_confidence: 0.90
        }
      }).then(function () {
        S.dialog.close();
        S.toast('Vehicle record added successfully', 'success');
        recordRoute({});
      }).catch(function (err) {
        S.dialog.busy(false);
        errorEl.textContent = err.message || 'Failed to add record';
        errorEl.hidden = false;
      });
    }

    S.dialog.open({
      title: 'Add Vehicle Record',
      body: body,
      actions: [
        { label: 'Cancel', run: S.dialog.close },
        { label: 'Save Record', kind: 'primary', submit: true, run: doAdd }
      ]
    });
    setTimeout(function () { passInput.focus(); }, 50);
  }

  function recordRow(view, item) {
    var deleteBtn = el('button', {
      type: 'button',
      'class': 'icon-btn',
      title: 'Delete record (Passcode 9933)',
      attrs: { 'aria-label': 'Delete record' },
      on: {
        click: function (e) {
          e.stopPropagation();
          openDeleteRecordDialog(view, item);
        }
      }
    }, S.icon('trash'));

    var thumb = snapshotThumb(item);
    var plateCell = el('td', { 'class': 'cell-plate-snapshot' },
      thumb,
      S.plate(item.plate_number)
    );

    var row;
    if (view === 'detections') {
      row = el('tr', {},
        selectCell(view, item),
        stampCell(item.timestamp),
        plateCell,
        el('td', { 'class': 'cell-text', text: S.vehicleText(item) }),
        el('td', { text: stateText(item) }),
        el('td', { 'class': 'cell-text', text: cameraText(item) }),
        el('td', { 'class': 'num', text: confidenceText(item) }),
        el('td', {}, S.statusBadges(item)),
        el('td', { 'class': 'actions' }, deleteBtn));
    } else {
      var others = (item.cameras || []).length - 1;
      row = el('tr', {},
        selectCell(view, item),
        plateCell,
        el('td', { 'class': 'cell-text', text: S.vehicleText(item) }),
        el('td', { text: stateText(item) }),
        stampCell(item.first_seen),
        stampCell(item.last_seen),
        el('td', { 'class': 'cell-text' }, item.last_camera || DASH, others > 0 ? el('span', { 'class': 'sub', text: '+' + others + ' more' }) : null),
        el('td', { 'class': 'num', text: S.fmt.number(item.sightings) }),
        el('td', { 'class': 'num', text: S.fmt.percent(item.best_confidence) }),
        el('td', {}, S.statusBadges(item)),
        el('td', { 'class': 'actions' }, deleteBtn));
    }
    if (hasPlate(item)) { S.rowLink(row, function () { goHistory(item.plate_number); }); }
    return row;
  }

  function renderRecordHead(body) {
    var table = S.$('recordsTable');
    var thead = table.tHead || table.createTHead();
    S.clear(thead);
    var tr = el('tr');
    var cols = COLUMNS[body.view] || COLUMNS.vehicles;
    cols.forEach(function (col) {
      var thProps = { attrs: { scope: 'col' } };
      if (col.num) { thProps.class = 'num'; }
      if (col.key === 'actions') {
        tr.appendChild(el('th', thProps, el('span', { 'class': 'sr-only', text: col.label || 'Actions' })));
        return;
      }
      if (col.key === 'select') {
        var all = el('input', { type: 'checkbox', 'class': 'row-select', id: 'recordSelectAll',
          attrs: { 'aria-label': 'Select every row on this page' } });
        all.addEventListener('change', function () {
          body.items.forEach(function (item) { setSelected(body.view, item, all.checked); });
          document.querySelectorAll('#recordsTable tbody .row-select').forEach(function (box) { box.checked = all.checked; });
          updateSelectionBar();
        });
        thProps['class'] = 'cell-select';
        tr.appendChild(el('th', thProps, all));
        return;
      }
      if (col.sort) {
        var isCurrentSort = body.sort === col.key;
        if (isCurrentSort) {
          thProps.attrs['aria-sort'] = body.order === 'asc' ? 'ascending' : 'descending';
        }
        var btn = el('button', {
          type: 'button',
          'class': 'th-sort',
          text: col.label,
          on: {
            click: function () {
              var nextOrder = isCurrentSort && body.order === 'asc' ? 'desc' : (isCurrentSort ? 'asc' : col.sort);
              recordRoute({ sort: col.key, order: nextOrder, page: 1 }, true);
            }
          }
        });
        tr.appendChild(el('th', thProps, btn));
      } else {
        tr.appendChild(el('th', thProps, col.label));
      }
    });
    thead.appendChild(tr);
  }

  function renderRecords(body) {
    records.rendered = true;
    var facetSignature = JSON.stringify(body.facets) + '|' + ['type', 'state', 'camera'].map(function (key) {
      return records.params[key] || '';
    }).join('|');
    if (facetSignature !== records.facets) {
      records.facets = facetSignature;
      fillSelect(S.$('recordType'), body.facets.types.map(function (type) {
        return { value: type, label: S.fmt.title(type) };
      }), records.params.type, 'All types');
      fillSelect(S.$('recordState'), body.facets.states.map(function (state) {
        return { value: state.code, label: state.name };
      }), records.params.state, 'All states');
      fillSelect(S.$('recordCamera'), body.facets.cameras.map(function (camera) {
        return { value: camera, label: camera };
      }), records.params.camera, 'All cameras');
    }

    if (records.selectedView !== body.view) { records.selected = {}; records.selectedView = body.view; }
    records.pageItems = body.items.map(function (item) { return selectionKey(body.view, item); });
    renderRecordHead(body);
    var table = S.$('recordsTable');
    var rows = S.clear(table.tBodies[0]);
    body.items.forEach(function (item) { rows.appendChild(recordRow(body.view, item)); });
    table.hidden = !body.items.length;
    updateSelectionBar();

    var noun = body.view === 'detections' ? 'detections' : 'vehicles';
    var filtered = RECORD_FILTERS.some(function (key) { return !!records.params[key]; });
    if (body.items.length) {
      S.state(S.$('recordsState'));
    } else if (filtered) {
      S.state(S.$('recordsState'), 'empty', 'No matching ' + noun, 'Try a different search, or clear the filters.',
        { label: 'Clear filters', run: function () { S.router.replace('records', { view: records.params.view }); } });
    } else if (body.database.state === 'unavailable') {
      S.state(S.$('recordsState'), 'error', 'No records to show', 'The database cannot be reached.');
    } else {
      S.state(S.$('recordsState'), 'empty', 'No vehicles recorded yet', 'Records appear here as soon as vehicles are detected.');
    }

    var start = (body.page - 1) * body.page_size;
    var count = S.$('recordsCount');
    count.textContent = body.total
      ? (start + 1) + '–' + (start + body.items.length) + ' of ' + S.fmt.number(body.total) + ' ' + noun
      : '';
    count.title = limitNote();
    if (S.data.limitReached && body.total) { count.textContent += ' · load limit reached'; }

    var pager = S.clear(S.$('recordsPager'));
    if (body.pages > 1) {
      pager.append(
        el('button', { type: 'button', 'class': 'icon-btn', disabled: body.page <= 1, attrs: { 'aria-label': 'Previous page' },
          on: { click: function () { recordRoute({ page: body.page - 1 }, true); } } }, S.icon('prev')),
        el('span', { text: 'Page ' + body.page + ' of ' + body.pages }),
        el('button', { type: 'button', 'class': 'icon-btn', disabled: body.page >= body.pages, attrs: { 'aria-label': 'Next page' },
          on: { click: function () { recordRoute({ page: body.page + 1 }, true); } } }, S.icon('next')));
    }
  }

  function loadRecords() {
    var id = ++records.requestId;
    var p = records.params;
    S.api('/api/records', { params: {
      view: p.view === 'detections' ? 'detections' : 'vehicles', q: p.q, type: p.type, state: p.state, camera: p.camera,
      status: p.status, sort: p.sort, order: p.order, page: p.page, page_size: 25
    } }).then(function (body) {
      if (id === records.requestId) { renderRecords(body); }
    }).catch(function (error) {
      if (id !== records.requestId) { return; }  // stale request: ignore silently
      S.$('recordsTable').hidden = true;
      S.showError(S.$('recordsState'), error, loadRecords);  // always show error, even after first render
    });
  }

  function syncRecordControls() {
    var p = records.params;
    var search = S.$('recordSearch');
    if (document.activeElement !== search) { search.value = p.q || ''; }
    S.$('recordStatus').value = p.status || '';
    ['recordType', 'recordState', 'recordCamera'].forEach(function (id, index) {
      var value = p[['type', 'state', 'camera'][index]] || '';
      var select = S.$(id);
      if (select.value !== value) {
        if (!Array.prototype.some.call(select.options, function (option) { return option.value === value; })) {
          select.appendChild(el('option', { value: value, text: value }));
        }
        select.value = value;
      }
    });
    var view = p.view === 'detections' ? 'detections' : 'vehicles';
    document.querySelectorAll('#recordView button').forEach(function (button) {
      button.setAttribute('aria-pressed', String(button.dataset.view === view));
    });
  }

  function bindRecords() {
    if (records.bound) { return; }
    records.bound = true;
    S.$('recordSearch').addEventListener('input', function (event) {
      window.clearTimeout(records.debounce);
      var value = event.target.value.trim();
      records.debounce = window.setTimeout(function () { recordRoute({ q: value }); }, 300);
    });
    S.$('recordFilters').addEventListener('submit', function (event) {
      event.preventDefault();
      window.clearTimeout(records.debounce);
      recordRoute({ q: S.$('recordSearch').value.trim() });
    });
    [['recordType', 'type'], ['recordState', 'state'], ['recordCamera', 'camera'], ['recordStatus', 'status']].forEach(function (pair) {
      S.$(pair[0]).addEventListener('change', function (event) {
        var change = {};
        change[pair[1]] = event.target.value;
        recordRoute(change);
      });
    });
    S.$('recordView').addEventListener('click', function (event) {
      var button = event.target.closest('button[data-view]');
      if (button) { recordRoute({ view: button.dataset.view, sort: '', order: '' }); }     // sort keys differ per view
    });
    S.$('recordReset').addEventListener('click', function () {
      window.clearTimeout(records.debounce);
      S.$('recordSearch').value = '';
      S.router.replace('records', {});
    });
    S.$('recordsAuto').addEventListener('change', function (event) { S.prefs.set('recordsAuto', event.target.checked); });
    S.$('recordDeleteSelected').addEventListener('click', openBulkDeleteDialog);
    S.$('recordClearSelection').addEventListener('click', clearSelection);
    var addBtn = S.$('recordAddBtn');
    if (addBtn) { addBtn.addEventListener('click', openAddRecordDialog); }
  }


  S.views.records = {
    show: function (params, fresh) {
      bindRecords();
      records.params = params;
      if (fresh) {
        records.rendered = false;
        records.facets = '';
        S.$('recordsAuto').checked = S.prefs.get('recordsAuto', true) !== false;
        S.$('recordsTable').hidden = true;
        S.loading(S.$('recordsState'), 'Loading records…');
        S.poll.every(15000, function () { if (S.$('recordsAuto').checked) { loadRecords(); } });
      } else {
        // On filter changes etc., reset rendered so errors surface if request fails
        records.rendered = false;
        S.$('recordsTable').hidden = true;
        S.loading(S.$('recordsState'), 'Loading records…');
      }
      syncRecordControls();
      loadRecords();
    },
    hide: function () { records.requestId++; window.clearTimeout(records.debounce); },
    refresh: function () { if (S.$('recordsAuto').checked) { loadRecords(); } }
  };

  // =================================================================== 4. Vehicle History

  var IDENTITY = {
    confirmed: { label: 'Confirmed plate', kind: 'success', css: 'tl-confirmed',
      title: 'The number plate was read reliably on this sighting.' },
    plate_match: { label: 'Plate text match', kind: 'neutral', css: '',
      title: 'A detection record with this plate text. How reliably the plate was read is not recorded.' },
    probable: { label: 'Not confirmed', kind: 'warning', css: 'tl-unconfirmed',
      title: 'Linked to this vehicle by appearance and timing, not by a reliable plate reading.' },
    unresolved: { label: 'Not confirmed', kind: 'warning', css: 'tl-unconfirmed',
      title: 'The vehicle could not be identified with confidence on this sighting.' }
  };
  var BASIS = {
    line: 'the vehicle crossed the line configured for this camera',
    polygon: 'the vehicle moved into the zone configured for this camera',
    camera_role: 'the role of this camera only (no line or zone is configured), so confidence is lower'
  };
  var history = { bound: false, requestId: 0, params: {}, cameras: '' };

  function openEvidence(url, caption) {
    var picture = el('img', { src: url, alt: caption, style: 'max-height:70vh; object-fit:contain; border-radius:var(--radius); width:100%;' });
    S.dialog.open({ title: 'Snapshot', wide: true, body: el('figure', {}, picture, el('figcaption', { 'class': 'muted', text: caption })),
      actions: [{ label: 'Close', run: S.dialog.close }] });
  }

  function evidenceNode(entry, access) {
    var url = entry.snapshot_url || (access && entry.evidence_url ? entry.evidence_url : null);
    if (url) {
      var caption = (entry.camera_name || 'Camera') + ' · ' + S.fmt.dateTime(entry.timestamp);
      return el('button', { type: 'button', 'class': 'tl-evidence', attrs: { 'aria-label': 'Open snapshot from ' + caption },
        on: { click: function () { openEvidence(url, caption); } } },
        el('img', { src: url, alt: '', loading: 'lazy' }));
    }
    if (entry.evidence_url || entry.evidence_stored_locally) {
      return el('div', { 'class': 'tl-meta muted', text: 'A snapshot is kept on the monitoring computer.' });
    }
    return null;
  }

  function timelineItem(entry, access) {
    var body = el('div', { 'class': 'tl-body' });
    var title = el('div', { 'class': 'tl-title' }, entry.label,
      entry.camera_name ? el('span', { 'class': 'camera', text: entry.camera_name }) : null);
    var css = '';

    if (entry.kind === 'event') {
      css = 'tl-event';
      title.appendChild(S.badge('Recorded event', 'accent'));
      body.appendChild(title);
      var why = [];
      if (BASIS[entry.basis]) { why.push('Based on ' + BASIS[entry.basis] + '.'); }
      if (entry.confidence !== null && entry.confidence !== undefined) { why.push('Confidence ' + S.fmt.percent(entry.confidence) + '.'); }
      if (entry.message) { body.appendChild(el('div', { 'class': 'tl-meta', text: entry.message })); }
      if (why.length) { body.appendChild(el('div', { 'class': 'tl-meta', text: why.join(' ') })); }
    } else {
      var identity = IDENTITY[entry.identity] || IDENTITY.unresolved;
      css = identity.css;
      var badge = S.badge(identity.label, identity.kind);
      badge.title = identity.title;
      title.appendChild(badge);
      body.appendChild(title);

      var read = [];
      if (entry.plate_display) { read.push('Plate ' + entry.plate_display); }
      if (entry.plate_raw && S.normalisePlate(entry.plate_raw) !== S.normalisePlate(entry.plate_display)) {
        read.push('read by OCR as “' + entry.plate_raw + '”');
      }
      if (entry.ocr_confidence !== null && entry.ocr_confidence !== undefined) {
        read.push('OCR confidence ' + S.fmt.percent(entry.ocr_confidence));
      }
      if (entry.ocr_engine) { read.push(entry.ocr_engine); }
      if (read.length) { body.appendChild(el('div', { 'class': 'tl-meta', text: read.join(' · ') })); }

      var vehicle = S.vehicleText(entry);
      var seen = [];
      if (vehicle !== DASH) { seen.push(vehicle); }
      if (entry.detection_confidence) { seen.push('vehicle detection ' + S.fmt.percent(entry.detection_confidence)); }
      if (entry.identity_confidence && entry.identity !== 'plate_match') {
        seen.push('identity match ' + S.fmt.percent(entry.identity_confidence));
      }
      if (seen.length) { body.appendChild(el('div', { 'class': 'tl-meta', text: seen.join(' · ') })); }

      if (entry.readings && entry.readings.length) {
        body.appendChild(el('details', { 'class': 'readings' },
          el('summary', { text: entry.readings.length + ' original OCR reading' + (entry.readings.length === 1 ? '' : 's') }),
          el('ul', {}, entry.readings.map(function (reading) {
            return el('li', { text: (reading.text || DASH) + '  ' + S.fmt.percent(reading.confidence) +
              (reading.engine ? '  ' + reading.engine : '') });
          }))));
      }
    }
    if (entry.is_demo) { title.appendChild(S.badge('Demo', 'warning')); }
    var evidence = evidenceNode(entry, access);
    if (evidence) { body.appendChild(evidence); }

    return el('li', { 'class': css },
      el('div', { 'class': 'tl-time' }, S.fmt.time(entry.timestamp), el('span', { 'class': 'sub', text: S.fmt.date(entry.timestamp) })),
      el('div', { 'class': 'tl-rail' }, el('span', { 'class': 'tl-dot' })),
      body);
  }

  function fact(label, value) {
    return el('div', {}, el('div', { 'class': 'fact-label', text: label }), el('div', { 'class': 'fact-value', text: value }));
  }

  function renderHistorySummary(body) {
    var summary = body.summary;
    var analysis = body.analysis || {};
    var state = body.state || {};
    var panel = S.clear(S.$('historySummary'));
    var plate = body.plate_display || body.plate_number;

    var head = el('div', { 'class': 'summary-head' }, S.plate(plate, true));
    if (state.code && state.code !== 'OTHER' && state.code !== 'UNKNOWN') { head.appendChild(S.badge(state.code + ' · ' + state.name, 'neutral')); }
    head.appendChild(analysis.is_known ? S.badge('Known vehicle', 'success') : S.badge('Visitor', 'neutral'));
    if (summary.on_watchlist) { head.appendChild(S.badge('On the watchlist', 'danger')); }
    if (body.demo) { head.appendChild(S.badge('Demonstration data', 'warning')); }
    head.appendChild(el('span', { 'class': 'spacer' }));

    var action = el('button', { type: 'button', 'class': 'btn btn-sm ' + (summary.on_watchlist ? 'btn-danger' : 'btn-secondary'),
      text: summary.on_watchlist ? 'Remove from watchlist' : 'Add to watchlist', disabled: !!body.demo,
      title: body.demo ? 'Demonstration data cannot be changed.' : null });
    action.addEventListener('click', function () {
      if (summary.on_watchlist) {
        S.dialog.confirm({ title: 'Remove from watchlist', message: 'Stop flagging ' + plate + '? No further alerts are raised for it.',
          confirmLabel: 'Remove', danger: true }).then(function (confirmed) {
          if (!confirmed) { return; }
          removeFromWatchlist({ plate_number: body.plate_number }).then(function () {
            S.toast(plate + ' was removed from the watchlist.', 'success');
            loadHistory();
          }).catch(function (problem) { S.toast('Could not remove ' + plate + ': ' + problem.message, 'alert'); });
        });
      } else {
        askAndAddToWatchlist(body.plate_number).then(function (added) { if (added) { loadHistory(); } });
      }
    });
    head.appendChild(action);
    panel.appendChild(head);

    if (summary.on_watchlist && summary.watchlist_reason) {
      panel.appendChild(el('p', { 'class': 'tl-meta', text: 'Watchlist reason: ' + summary.watchlist_reason }));
    }

    panel.appendChild(el('div', { 'class': 'summary-facts' },
      fact('First seen', S.fmt.dateTime(summary.first_seen)),
      fact('Last seen', S.fmt.dateTime(summary.last_seen)),
      fact('Days recorded', S.fmt.number(analysis.total_distinct_days)),
      fact('Longest run of days', S.fmt.number(analysis.streak_days)),
      fact('Classification', analysis.tier || DASH),
      fact('Shown below', summary.observations + (summary.observations === 1 ? ' sighting' : ' sightings') +
        (summary.events ? ', ' + summary.events + (summary.events === 1 ? ' event' : ' events') : ''))));

    if (summary.camera_sequence && summary.camera_sequence.length) {
      var sequence = el('div', { 'class': 'sequence' }, el('span', { 'class': 'muted', text: 'Seen by' }));
      summary.camera_sequence.forEach(function (name, index) {
        if (index) { sequence.appendChild(S.icon('next')); }
        sequence.appendChild(el('strong', { text: name }));
      });
      sequence.appendChild(el('span', { 'class': 'sequence-note', text:
        'The order in which cameras recorded this vehicle. It is not the route the vehicle drove: ' +
        'what happened between two sightings is not known.' }));
      panel.appendChild(sequence);
    }

    var sources = [];
    if (body.sources.local) { sources.push('the local history of the monitoring computer'); }
    if (body.sources.cloud) { sources.push('cloud copies of camera observations'); }
    if (body.sources.detections) { sources.push(body.demo ? 'demonstration records' : 'detection records'); }
    var notes = [];
    if (sources.length) { notes.push('Sources: ' + sources.join(', ') + '.'); }
    if (summary.filtered) {
      notes.push('Filters are applied: ' + (summary.observations + summary.events) + ' of ' +
        summary.matching_before_filters + ' entries are shown.');
    }
    if (limitNote() && body.sources.detections) { notes.push(limitNote()); }
    if (notes.length) { panel.appendChild(el('p', { 'class': 'sequence-note', text: notes.join(' ') })); }
  }

  function renderHistory(body) {
    var signature = JSON.stringify(body.cameras);
    if (signature !== history.cameras) {
      history.cameras = signature;
      fillSelect(S.$('historyCamera'), body.cameras.map(function (camera) { return { value: camera, label: camera }; }),
        history.params.camera, 'All cameras');
    }

    var result = S.$('historyResult');
    var state = S.$('historyState');
    if (!body.found) {
      result.hidden = true;
      var unavailable = body.database.state === 'unavailable';
      S.state(state, unavailable ? 'error' : 'empty',
        unavailable ? 'The database cannot be reached' : 'No records for ' + body.plate_number,
        unavailable ? 'This vehicle cannot be looked up right now.'
          : 'This number plate does not appear in the loaded records.' + (limitNote() ? ' ' + limitNote() : ''));
      if (body.suggestions && body.suggestions.length) {
        state.appendChild(el('span', { text: 'Similar plates that were recorded:' }));
        state.appendChild(el('div', { 'class': 'suggestions' }, body.suggestions.map(function (plate) {
          return el('button', { type: 'button', 'class': 'btn btn-secondary btn-sm', text: plate,
            on: { click: function () { goHistory(plate); } } });
        })));
      }
      return;
    }

    S.state(state);
    result.hidden = false;
    renderHistorySummary(body);

    var timeline = S.clear(S.$('historyTimeline'));
    if (body.timeline.length) {
      body.timeline.forEach(function (entry) { timeline.appendChild(timelineItem(entry, body.evidence_access)); });
    } else {
      timeline.appendChild(el('li', {}, el('div'), el('div'), el('div', { 'class': 'muted',
        text: 'Nothing was recorded for this vehicle in the selected period or on the selected camera.' })));
    }

    var inferred = S.clear(S.$('historyInferredList'));
    S.$('historyInferred').hidden = !body.inferred_matches.length;
    body.inferred_matches.forEach(function (match) {
      var places = match.observations.map(function (observation) {
        return el('li', { 'class': 'tl-meta', text: S.fmt.dateTime(observation.timestamp) + ' · ' +
          (observation.camera_name || 'Unknown camera') +
          (observation.vehicle_type ? ' · ' + observation.vehicle_type : '') +
          (observation.color ? ' · ' + observation.color : '') });
      });
      inferred.appendChild(el('div', { 'class': 'match' },
        el('div', { 'class': 'match-head' },
          match.other_plate ? S.plate(match.other_plate) : el('span', { 'class': 'plate plate-none', text: 'Plate not read' }),
          S.badge('Possible match · ' + S.fmt.percent(match.confidence), 'warning'),
          match.other_plate ? el('a', { 'class': 'link', href: S.router.href('history', { plate: S.normalisePlate(match.other_plate) }),
            text: 'Open its history' }) : null),
        el('ul', {}, places)));
    });
  }

  function loadHistory() {
    var p = history.params;
    var plate = S.normalisePlate(p.plate);
    var state = S.$('historyState');
    if (!plate) {
      history.requestId++;
      S.$('historyResult').hidden = true;
      S.state(state, 'empty', 'Look up a vehicle', 'Enter a number plate to see where and when it was recorded.');
      return;
    }
    var id = ++history.requestId;
    if (S.$('historyResult').hidden) { S.loading(state, 'Loading history…'); }
    S.api('/api/history', { params: { plate: plate, from: S.fmt.fromLocalInput(p.from), to: S.fmt.fromLocalInput(p.to), camera: p.camera } })
      .then(function (body) {
        if (id === history.requestId) { renderHistory(body); }
      }).catch(function (error) {
        if (id !== history.requestId) { return; }
        S.$('historyResult').hidden = true;
        if (error.code === 'invalid_plate') { S.state(state, 'error', 'Check the number plate', error.message); }
        else { S.showError(state, error, loadHistory); }
      });
  }

  function plateHint() {
    var value = S.$('historyPlate').value;
    var hint = S.$('historyPlateHint');
    var info = S.normalisePlate(value).length >= 2 && typeof window.parseLicensePlate === 'function'
      ? window.parseLicensePlate(value) : null;
    hint.textContent = info && info.code !== 'OTH' && info.code !== 'UNK' ? 'Registration: ' + info.name : '';
  }

  function historyRoute(replace) {
    var params = { plate: S.normalisePlate(S.$('historyPlate').value), from: S.$('historyFrom').value,
      to: S.$('historyTo').value, camera: S.$('historyCamera').value };
    if (replace) { S.router.replace('history', params); } else { S.router.go('history', params); }
  }

  function bindHistory() {
    if (history.bound) { return; }
    history.bound = true;
    S.$('historyForm').addEventListener('submit', function (event) {
      event.preventDefault();
      var plate = S.normalisePlate(S.$('historyPlate').value);
      if (plate.length < 2) {
        S.$('historyResult').hidden = true;
        S.state(S.$('historyState'), 'error', 'Check the number plate', 'Enter at least 2 letters or digits.');
        S.$('historyPlate').focus();
        return;
      }
      if (plate !== S.normalisePlate(history.params.plate)) {       // another vehicle: its own cameras and period
        S.$('historyCamera').value = '';
        historyRoute(false);
      } else {
        historyRoute(true);
      }
    });
    S.$('historyPlate').addEventListener('input', plateHint);
    ['historyFrom', 'historyTo', 'historyCamera'].forEach(function (id) {
      S.$(id).addEventListener('change', function () {
        if (S.normalisePlate(history.params.plate)) { historyRoute(true); }
      });
    });
  }

  S.views.history = {
    show: function (params, fresh) {
      bindHistory();
      var changedPlate = S.normalisePlate(params.plate) !== S.normalisePlate(history.params.plate);
      history.params = params;
      if (fresh || changedPlate) {
        history.cameras = '';
        S.$('historyResult').hidden = true;
      }
      var input = S.$('historyPlate');
      if (fresh || changedPlate) { input.value = S.normalisePlate(params.plate); }
      S.$('historyFrom').value = params.from || '';
      S.$('historyTo').value = params.to || '';
      var camera = S.$('historyCamera');
      if (params.camera && !Array.prototype.some.call(camera.options, function (option) { return option.value === params.camera; })) {
        camera.appendChild(el('option', { value: params.camera, text: params.camera }));
      }
      camera.value = params.camera || '';
      plateHint();
      loadHistory();
      if (fresh && !params.plate) { input.focus(); }
    },
    hide: function () { history.requestId++; }
  };

  // =================================================================== 6. Watchlist and Alerts

  var watch = { bound: false, requestId: 0, rendered: false, demo: false, demoNotice: false };

  function renderWatchlist(body) {
    watch.rendered = true;
    watch.demo = !!body.demo;
    var unavailable = body.database && body.database.state === 'unavailable';
    var table = S.$('watchTable');
    var rows = S.clear(table.tBodies[0]);
    var list = body.watchlist || [];

    list.forEach(function (entry) {
      var remove = el('button', { type: 'button', 'class': 'btn btn-danger btn-sm', text: 'Remove', disabled: watch.demo,
        title: watch.demo ? 'Demonstration data cannot be changed.' : null,
        attrs: { 'aria-label': 'Remove ' + entry.plate_number + ' from the watchlist' } });
      remove.addEventListener('click', function () {
        S.dialog.confirm({ title: 'Remove from watchlist',
          message: 'Stop flagging ' + entry.plate_number + '? No further alerts are raised for it.',
          confirmLabel: 'Remove', danger: true }).then(function (confirmed) {
          if (!confirmed) { return; }
          remove.disabled = true;
          removeFromWatchlist(entry).then(function () {
            S.toast(entry.plate_number + ' was removed from the watchlist.', 'success');
            loadWatchlist();
          }).catch(function (problem) {
            remove.disabled = false;
            S.toast('Could not remove ' + entry.plate_number + ': ' + problem.message, 'alert');
            loadWatchlist();
          });
        });
      });
      rows.appendChild(el('tr', {},
        el('td', {}, el('a', { href: S.router.href('history', { plate: S.normalisePlate(entry.plate_number) }),
          title: 'Open the history of ' + entry.plate_number }, S.plate(entry.plate_number)),
          entry.is_demo ? [' ', S.badge('Demo', 'warning')] : null),
        el('td', { 'class': 'cell-text', text: entry.reason || DASH }),
        el('td', { 'class': 'nowrap', text: S.fmt.date(entry.created_at) }),
        el('td', { 'class': 'num', text: S.fmt.number(entry.sightings) }),
        el('td', {}, entry.last_seen ? [S.fmt.dateTime(entry.last_seen),
          entry.last_camera ? el('span', { 'class': 'sub', text: entry.last_camera }) : null] : 'Not seen'),
        el('td', { 'class': 'actions' }, remove)));
    });

    table.hidden = !list.length;
    S.$('watchlistCount').textContent = unavailable ? '' : list.length + (list.length === 1 ? ' vehicle' : ' vehicles');
    if (unavailable) {
      S.state(S.$('watchState'), 'error', 'The watchlist cannot be read',
        'The database is unavailable. ' + (body.database.message || ''), { label: 'Try again', run: loadWatchlist });
    } else if (!list.length) {
      S.state(S.$('watchState'), 'empty', 'No vehicles on the watchlist',
        'Add a number plate above to be alerted when it is recorded.');
    } else {
      S.state(S.$('watchState'));
    }

    S.$('watchAdd').disabled = watch.demo;
    S.$('watchPlate').disabled = watch.demo;
    S.$('watchReason').disabled = watch.demo;
    if (watch.demo) {
      S.$('watchError').textContent = 'Demonstration data is shown. Switch it off to change the real watchlist.';
      S.$('watchError').hidden = false;
      watch.demoNotice = true;
    } else if (watch.demoNotice) {
      S.$('watchError').hidden = true;
      watch.demoNotice = false;
    }
  }

  function renderAlerts(body) {
    var list = S.clear(S.$('alertList'));
    body.items.forEach(function (item) {
      list.appendChild(el('li', {},
        el('a', { 'class': 'row-link', href: S.router.href('history', { plate: S.normalisePlate(item.plate_number) }) },
          S.plate(item.plate_number),
          el('span', { 'class': 'list-main' }, cameraText(item),
            el('span', { 'class': 'sub', text: S.fmt.dateTime(item.timestamp) }))),
        item.watchlist_hit
          ? S.badge('Alert raised', 'danger')
          : el('span', { 'class': 'badge', text: 'No alert recorded',
            title: 'This plate is on the watchlist now, but no alert was recorded for this sighting (for example because it was listed later).' })));
    });
    if (body.items.length) { S.state(S.$('alertState')); }
    else if (body.database.state === 'unavailable') {
      S.state(S.$('alertState'), 'error', 'Unavailable', 'The database cannot be reached.');
    } else {
      S.state(S.$('alertState'), 'empty', 'No sightings', 'No flagged vehicle appears in the loaded records.');
    }
  }

  function loadWatchlist() {
    var id = ++watch.requestId;
    S.api('/api/watchlist').then(function (body) {
      if (id === watch.requestId) { renderWatchlist(body); }
    }).catch(function (error) {
      if (id !== watch.requestId || watch.rendered) { return; }
      S.$('watchTable').hidden = true;
      S.showError(S.$('watchState'), error, loadWatchlist);
    });
    S.api('/api/records', { params: { view: 'detections', status: 'watchlist', page_size: 20 } }).then(function (body) {
      if (id === watch.requestId) { renderAlerts(body); }
    }).catch(function (error) {
      if (id !== watch.requestId || S.$('alertList').children.length) { return; }
      S.showError(S.$('alertState'), error, loadWatchlist);
    });
  }

  function bindWatchlist() {
    if (watch.bound) { return; }
    watch.bound = true;
    S.$('watchlistForm').addEventListener('submit', function (event) {
      event.preventDefault();
      var plateInput = S.$('watchPlate');
      var error = S.$('watchError');
      var plate = S.normalisePlate(plateInput.value);
      var reason = S.$('watchReason').value.trim();
      function fail(message) {
        error.textContent = message;
        error.hidden = false;
        watch.demoNotice = false;
      }
      if (plate.length < 2 || plate.length > 12) {
        fail('Enter a number plate of 2 to 12 letters and digits.');
        plateInput.focus();
        return;
      }
      error.hidden = true;
      S.$('watchAdd').disabled = true;
      S.api('/api/watchlist', { method: 'POST', body: { plate_number: plate, reason: reason || 'Manual addition' } }).then(function () {
        plateInput.value = '';
        S.$('watchReason').value = '';
        S.toast(plate + ' was added to the watchlist.', 'success');
        loadWatchlist();
      }).catch(function (problem) {
        fail(problem.message);
      }).then(function () { S.$('watchAdd').disabled = watch.demo; });
    });
  }

  S.views.watchlist = {
    show: function (params, fresh) {
      bindWatchlist();
      if (fresh) {
        watch.rendered = false;
        S.$('watchTable').hidden = true;
        S.$('watchError').hidden = true;
        S.clear(S.$('alertList'));
        S.loading(S.$('watchState'), 'Loading watchlist…');
        S.loading(S.$('alertState'), 'Loading alerts…');
        S.poll.every(20000, loadWatchlist);
      }
      loadWatchlist();
    },
    hide: function () { watch.requestId++; },
    refresh: loadWatchlist
  };

  // =================================================================== 7. Cameras and System (system part)

  var SOURCE_LABEL = { dynamodb: 'Amazon DynamoDB', local: 'Local history of this computer', demo: 'Demonstration data', none: 'None reachable' };
  var STATE_BADGES = { connected: ['Connected', 'success'], local: ['Local fallback', 'warning'], unavailable: ['Unavailable', 'danger'] };
  var system = { requestId: 0 };

  function renderAccess() {
    var access = S.access || {};
    facts(S.$('systemAccess'), [
      ['Access token', access.auth_required ? 'Required to open this dashboard' : 'Not set'],
      ['Signed in', access.auth_required ? (access.authenticated ? 'Yes' : 'No') : 'Not needed'],
      ['This device', access.local ? 'The monitoring computer' : 'Another device'],
      ['Cameras and snapshots', access.can_use_cameras ? 'Available' : 'Not available on this device'],
      [access.auth_required ? '' : 'Note', access.auth_required ? '' :
        'Without a token, anyone who can reach this address can read the vehicle data and edit the watchlist. ' +
        'Set SENTRIX_WEB_TOKEN on the server to require signing in.']
    ]);
    S.$('signOut').hidden = !access.authenticated;
  }

  function renderApp(version, cameras) {
    var worker = 'serviceWorker' in navigator;
    var engine = cameras && cameras.engine;
    facts(S.$('systemApp'), [
      ['Version', version || document.body.dataset.version],
      ['Installed', PWA.isInstalled() ? 'Yes' : 'No, running in the browser'],
      ['Works offline', worker ? (navigator.serviceWorker.controller ? 'The app opens offline; live data needs a connection'
        : 'Ready after the next visit') : 'Not supported by this browser'],
      ['Update', PWA.updateAvailable() ? 'A new version is ready' : 'Up to date'],
      ['Camera engine', !cameras || !cameras.available ? 'Not available in this deployment'
        : cameras.engine_running && engine
          ? engine.cameras_online + ' of ' + engine.cameras_enabled + ' cameras online · ' +
            Number(engine.ai_fps_total || 0).toFixed(1) + ' AI passes per second · CPU ' + Math.round(engine.cpu_percent || 0) + '%'
          : 'Not running on this computer']
    ]);
    var install = S.$('installButton2');
    install.disabled = PWA.isInstalled();
    install.textContent = PWA.isInstalled() ? 'Installed' : 'Install app';
  }

  function loadSystem() {
    var id = ++system.requestId;
    S.api('/api/system').then(function (body) {
      if (id !== system.requestId) { return; }
      var db = body.database;
      var badge = STATE_BADGES[db.state] || [db.state, 'neutral'];
      var local = body.local_history;
      facts(S.$('systemData'), [
        ['Showing', S.prefs.get('demo', false) ? 'Demonstration data (sample vehicles)' : SOURCE_LABEL[db.source] || db.source],
        ['Database', el('span', {}, S.badge(badge[0], badge[1]), db.message ? el('span', { 'class': 'sub muted', text: db.message }) : null)],
        ['Cloud tables', db.mode === 'cloud' || db.source === 'dynamodb'
          ? db.detections_table + ', ' + db.watchlist_table + ' (' + db.region + ')' : ''],
        ['Records per load', db.record_limit ? 'Up to ' + db.record_limit + ' detections' : 'All stored detections'],
        ['Local history', local.available && local.stats
          ? S.fmt.number(local.stats.vehicles) + ' vehicles · ' + S.fmt.number(local.stats.observations) +
            ' observations · ' + S.fmt.number(local.stats.events) + ' events'
          : 'Not present on this server'],
        ['Runs on', body.deployment]
      ]);
      S.access = body.access;
      renderAccess();
      renderApp(body.version, body.cameras);
    }).catch(function (error) {
      if (id !== system.requestId) { return; }
      facts(S.$('systemData'), [['Status', error.message]]);
      renderAccess();
      renderApp(null, null);
    });
  }

  function syncPreferences() {
    var sound = S.prefs.get('sound', true) !== false;
    S.$('demoToggle').checked = !!S.prefs.get('demo', false);
    S.$('prefSound').checked = sound;
    S.$('prefKnown').checked = S.prefs.get('announceKnown', true) !== false;
    S.$('prefAll').checked = S.prefs.get('announceAll', true) !== false;
    var button = S.$('soundButton');
    button.setAttribute('aria-pressed', String(sound));
    button.setAttribute('aria-label', sound ? 'Alert sound is on' : 'Alert sound is off');
    button.title = sound ? 'Alert sound is on' : 'Alert sound is off';
    S.$('soundIcon').setAttribute('href', sound ? '#i-bell' : '#i-bell-off');
  }

  S.views.settings = {
    show: function (params, fresh) {
      syncPreferences();
      S.cameraAdmin.show(fresh);
      if (fresh) { loadSystem(); }
    },
    hide: function () {
      system.requestId++;
      S.cameraAdmin.hide();
    }
  };

  // =================================================================== notices for new detections

  var notifier = { seen: null, key: '', newest: 0, skipped: 0 };

  function announce(fresh) {
    if (!fresh.length) { return; }
    var alerts = fresh.filter(function (v) { return v.watchlist_hit; });
    var known = S.prefs.get('announceKnown', true) !== false
      ? fresh.filter(function (v) { return !v.watchlist_hit && v.is_known; }) : [];
    var others = S.prefs.get('announceAll', true) !== false
      ? fresh.filter(function (v) { return !v.watchlist_hit && !v.is_known; }) : [];

    function tell(list, prefix, kind, more) {
      list.slice(0, 2).forEach(function (v) {
        S.toast(prefix + ': ' + v.plate_number + (cameraText(v) !== DASH ? ' at ' + cameraText(v) : ''), kind);
      });
      if (list.length > 2) { S.toast((list.length - 2) + ' more ' + more + '.', kind); }
    }
    tell(alerts, 'Watchlist alert', 'alert', 'watchlist alerts');
    tell(known, 'Known vehicle', 'success', 'known vehicles');
    tell(others, 'New vehicle', '', 'new vehicles');

    if ((alerts.length || known.length || others.length) && S.prefs.get('sound', true) !== false) {
      PWA.chime(alerts.length > 0);
    }
    if (alerts.length) { PWA.vibrate(200); }
  }

  function checkForNewDetections() {
    if (document.hidden || S.auth.blocked() || S.router.current === 'signin') { return; }
    // While the server is unreachable keep looking (this is what notices that it is back), but less often
    if (S.isOffline() && ++notifier.skipped % 3 !== 0) { return; }
    S.api('/api/live-feed', { params: { limit: 30 } }).then(function (body) {
      var vehicles = body.vehicles || [];
      var key = (body.demo ? 'demo' : 'real') + ':' + body.database.source;
      var newest = vehicles.reduce(function (latest, v) {
        var time = Date.parse(v.timestamp);
        return isNaN(time) ? latest : Math.max(latest, time);
      }, 0);
      // First look, or the data now comes from somewhere else: nothing counts as "new"
      if (notifier.seen === null || notifier.key !== key) {
        notifier.seen = {};
        notifier.key = key;
        notifier.newest = newest;
        vehicles.forEach(function (v) { notifier.seen[v.detection_id] = true; });
        return;
      }
      var fresh = vehicles.filter(function (v) {
        return v.detection_id && !notifier.seen[v.detection_id] && hasPlate(v) && Date.parse(v.timestamp) > notifier.newest;
      });
      vehicles.forEach(function (v) { notifier.seen[v.detection_id] = true; });
      notifier.newest = Math.max(notifier.newest, newest);
      if (!fresh.length) { return; }
      if (!body.demo) { announce(fresh.reverse()); }          // sample data is never announced as an event
      var view = S.views[S.router.current];
      if (view && view.refresh) { view.refresh(); }
    }).catch(function () { /* the offline banner already reports connection problems */ });
  }

  // =================================================================== installation and updates

  function showInstallHelp() {
    var steps = PWA.isIOS()
      ? ['Open this page in Safari.', 'Tap the Share button.', 'Choose “Add to Home Screen”, then “Add”.']
      : ['Open the browser menu (or the install icon in the address bar).', 'Choose “Install app” or “Add to Home screen”.',
        'Confirm. Sentrix then opens in its own window.'];
    S.dialog.open({
      title: 'Install Sentrix',
      body: el('div', { 'class': 'form' },
        el('ol', { 'class': 'steps' }, steps.map(function (step) { return el('li', {}, el('span', { text: step })); })),
        el('p', { 'class': 'muted', text: 'Browsers only offer installation on a secure address (https) or on localhost.' })),
      actions: [{ label: 'Close', kind: 'primary', run: S.dialog.close }]
    });
  }

  function install() {
    PWA.vibrate(15);
    PWA.install().then(function (outcome) {
      if (outcome === 'accepted') { S.toast('Sentrix was installed.', 'success'); }
      else if (outcome === 'manual') { showInstallHelp(); }
    });
  }

  function updatePwaUi() {
    S.$('installButton').hidden = PWA.isInstalled() || !(PWA.canPrompt() || PWA.isIOS());
    if (PWA.updateAvailable()) {
      S.banner.set('update', 'info', 'A new version of Sentrix is ready.',
        { label: 'Update now', run: function () { PWA.applyUpdate(); } });
    }
    if (S.router.current === 'settings') { renderApp(null, null); loadSystem(); }
  }

  // =================================================================== start-up

  function bindShell() {
    bindSignin();
    S.$('soundButton').addEventListener('click', function () {
      var on = S.prefs.get('sound', true) === false;
      S.prefs.set('sound', on);
      syncPreferences();
      if (on) { PWA.chime(false); }
      S.toast(on ? 'Alert sound is on.' : 'Alert sound is off.', '');
    });
    S.$('prefSound').addEventListener('change', function (event) { S.prefs.set('sound', event.target.checked); syncPreferences(); });
    S.$('prefKnown').addEventListener('change', function (event) { S.prefs.set('announceKnown', event.target.checked); });
    S.$('prefAll').addEventListener('change', function (event) { S.prefs.set('announceAll', event.target.checked); });
    S.$('demoToggle').addEventListener('change', function (event) {
      notifier.seen = null;
      S.setDemo(event.target.checked);
    });
    S.$('installButton').addEventListener('click', install);
    S.$('installButton2').addEventListener('click', install);
    S.$('updateCheck').addEventListener('click', function (event) {
      var button = event.currentTarget;
      button.disabled = true;
      PWA.checkForUpdate().then(function (ready) {
        button.disabled = false;
        if (ready) { updatePwaUi(); S.toast('A new version is ready. Choose “Update now” to switch to it.', ''); }
        else { S.toast('This is the latest version.', 'success'); }
      });
    });
    S.$('signOut').addEventListener('click', function () {
      S.api('/api/session', { method: 'DELETE' }).then(function (body) {
        S.access = body.access;
        notifier.seen = null;
        S.router.apply(true);
      }).catch(function (error) { S.toast('Could not sign out: ' + error.message, 'alert'); });
    });
  }

  function start() {
    S.initShell();
    bindShell();
    syncPreferences();
    PWA.onChange(updatePwaUi);
    updatePwaUi();
    S.auth.load().catch(function () { /* unreachable: each page reports it and offers a retry */ }).then(function () {
      S.router.apply();
      checkForNewDetections();
      window.setInterval(checkForNewDetections, 5000);
    });
  }

  start();
})();
