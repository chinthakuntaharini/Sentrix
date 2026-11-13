/**
 * Site Map view: the site plan with its camera points and paths, speed alarms,
 * history by location and journey replay.
 *
 * The map itself (picture, points, cameras, paths, speed limit) is set up in the
 * Sentrix desktop app; this page only shows it. Sightings, journeys and alarms are
 * worked out by the server from the recorded detections (see web/map_api.py).
 *
 * Also announces new speed alarms on every page, like watchlist alerts.
 */
(function () {
  'use strict';

  var S = window.Sentrix;
  var el = S.el;

  var view = {
    bound: false, active: false, requestId: 0, map: null, ratio: 1, revision: null,
    selected: '', replay: null, timer: null, last: 0, plateDebounce: null
  };

  function formatDistance(m) {
    if (m === null || m === undefined) { return '—'; }
    return m >= 1000 ? (m / 1000).toFixed(2) + ' km' : Math.round(m) + ' m';
  }

  function formatDuration(seconds) {
    if (seconds === null || seconds === undefined) { return '—'; }
    var s = Math.max(0, Math.round(seconds));
    if (s < 60) { return s + ' s'; }
    if (s < 3600) { return Math.floor(s / 60) + ' min ' + (s % 60) + ' s'; }
    return Math.floor(s / 3600) + ' h ' + Math.floor((s % 3600) / 60) + ' min';
  }

  /** Map coordinates: x 0..1000 across, y in proportion (so lengths compare across the picture). */
  function unit(x, y) { return [x * 1000, y * 1000 * view.ratio]; }
  function pointById(id) { return (view.map.points || []).filter(function (p) { return p.point_id === id; })[0]; }

  function pathLine(path, start) {
    var a = pointById(path.from), b = pointById(path.to);
    if (!a || !b) { return []; }
    var line = [unit(a.x, a.y)].concat((path.waypoints || []).map(function (w) { return unit(w[0], w[1]); }), [unit(b.x, b.y)]);
    return start === path.to ? line.reverse() : line;
  }

  function length(line) {
    var total = 0;
    for (var i = 1; i < line.length; i++) { total += Math.hypot(line[i][0] - line[i - 1][0], line[i][1] - line[i - 1][1]); }
    return total;
  }

  /** The point `fraction` along a line, and the line up to there. */
  function along(line, fraction) {
    if (line.length < 2) { return { at: line[0], done: line.slice() }; }
    var target = length(line) * Math.max(0, Math.min(1, fraction));
    var done = [line[0]];
    for (var i = 1; i < line.length; i++) {
      var a = line[i - 1], b = line[i];
      var step = Math.hypot(b[0] - a[0], b[1] - a[1]);
      if (step >= target && step > 0) {
        var t = target / step;
        var here = [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t];
        done.push(here);
        return { at: here, done: done };
      }
      target -= step;
      done.push(b);
    }
    return { at: line[line.length - 1], done: done };
  }

  function svgLine(line, cls) {
    return S.svg('polyline', { 'class': cls, points: line.map(function (p) { return p[0] + ',' + p[1]; }).join(' ') });
  }

  function place(node, p) {
    node.style.left = (p[0] / 10) + '%';
    node.style.top = (p[1] / (10 * view.ratio)) + '%';
    return node;
  }

  // ------------------------------------------------------------------ map drawing

  function drawMap() {
    var overlay = S.$('mapOverlay');
    overlay.setAttribute('viewBox', '0 0 1000 ' + (1000 * view.ratio));
    S.clear(overlay);
    var markers = S.clear(S.$('mapMarkers'));
    (view.map.paths || []).forEach(function (path) {
      var line = pathLine(path);
      if (line.length < 2) { return; }
      overlay.appendChild(svgLine(line, 'map-path'));
      markers.appendChild(place(el('span', { 'class': 'map-distance', text: formatDistance(path.distance_m) }), along(line, 0.5).at));
    });
    view.routeLayer = S.svg('g');
    overlay.appendChild(view.routeLayer);
    (view.map.points || []).forEach(function (point) {
      var camera = point.camera ? point.camera.name : 'no camera yet';
      var button = el('button', {
        type: 'button', 'class': 'map-point' + (point.point_id === view.selected ? ' is-selected' : ''),
        title: point.name + ' · ' + camera + ' · show the sightings here',
        dataset: { point: point.point_id, camera: point.camera ? 'yes' : 'none' },
        on: { click: function () { selectLocation(view.selected === point.point_id ? '' : point.point_id); } }
      }, el('span', { text: point.name }));
      markers.appendChild(place(button, unit(point.x, point.y)));
    });
    view.vehicle = el('div', { 'class': 'map-vehicle', hidden: true }, el('span'));
    markers.appendChild(view.vehicle);
    var select = S.$('locationSelect');
    var current = view.selected;
    S.clear(select).appendChild(el('option', { value: '', text: 'All locations' }));
    (view.map.points || []).forEach(function (point) {
      select.appendChild(el('option', { value: point.point_id, text: point.name }));
    });
    select.value = current;
    if (view.replay) { buildSegments(); drawReplay(); }
  }

  function selectLocation(pointId) {
    view.selected = pointId || '';
    S.$('locationSelect').value = view.selected;
    document.querySelectorAll('#mapMarkers .map-point').forEach(function (node) {
      node.classList.toggle('is-selected', node.dataset.point === view.selected);
    });
    loadSightings();
  }

  // ------------------------------------------------------------------ lists

  function renderAlarms(body) {
    var list = S.clear(S.$('mapAlarms'));
    S.$('mapLimit').textContent = 'Speed limit ' + body.limit_kmh + ' km/h';
    S.$('mapAckAll').hidden = !body.alarms.length || body.demo;
    body.alarms.forEach(function (alarm) {
      var actions = el('span', { 'class': 'alarm-actions' },
        el('button', { type: 'button', 'class': 'btn btn-secondary btn-sm', text: 'Replay',
          on: { click: function () { showJourney(alarm.plate_norm, alarm.trip_index, alarm.departed); } } }));
      if (!alarm.is_demo) {
        actions.appendChild(el('button', { type: 'button', 'class': 'btn btn-quiet btn-sm', text: 'Acknowledge',
          on: { click: function () { acknowledge([alarm.alarm_id]); } } }));
      }
      list.appendChild(el('li', {},
        S.plate(alarm.plate),
        el('span', { 'class': 'list-main' },
          alarm.from_name + ' → ' + alarm.to_name + ': ' + formatDistance(alarm.distance_m) + ' in ' +
            formatDuration(alarm.seconds) + ' ≈ ' + alarm.speed_kmh + ' km/h',
          el('span', { 'class': 'sub', text: S.fmt.dateTime(alarm.arrived) + ' · at least ' +
            formatDuration(alarm.min_seconds) + ' at ' + alarm.limit_kmh + ' km/h' })),
        alarm.is_demo ? S.badge('Demo', 'warning') : null,
        actions));
    });
    if (body.alarms.length) { S.state(S.$('mapAlarmsState')); }
    else { S.state(S.$('mapAlarmsState'), 'empty', 'No open speed alarms', 'Vehicles stayed within ' + body.limit_kmh + ' km/h between the cameras.'); }
  }

  function renderVehicles(body) {
    var list = S.clear(S.$('mapVehicles'));
    body.vehicles.slice(0, 30).forEach(function (vehicle) {
      list.appendChild(el('li', {},
        el('a', { 'class': 'row-link', href: '#', on: { click: function (event) { event.preventDefault(); showJourney(vehicle.plate_norm); } } },
          S.plate(vehicle.plate),
          el('span', { 'class': 'list-main' }, vehicle.points.join(', '),
            el('span', { 'class': 'sub', text: vehicle.sightings + ' sighting' + (vehicle.sightings === 1 ? '' : 's') +
              ' · last ' + S.fmt.relative(vehicle.last_seen) }))),
        vehicle.overspeed ? S.badge('Over limit', 'danger') : null));
    });
    if (body.vehicles.length) { S.state(S.$('mapVehiclesState')); }
    else { S.state(S.$('mapVehiclesState'), 'empty', 'No vehicles yet', 'Vehicles appear here once a camera on the map records a number plate.'); }
  }

  function loadSightings() {
    var id = view.requestId;
    var params = { point: view.selected, plate: S.normalisePlate(S.$('locationPlate').value), limit: 200 };
    S.api('/api/map/sightings', { params: params }).then(function (body) {
      if (id !== view.requestId || !view.active) { return; }
      var rows = S.clear(S.$('sightingTable').tBodies[0]);
      body.sightings.forEach(function (s) {
        var row = el('tr', {},
          el('td', { 'class': 'nowrap', text: S.fmt.date(s.timestamp) }),
          el('td', { 'class': 'nowrap', text: S.fmt.time(s.timestamp) }),
          el('td', {}, S.plate(s.plate)),
          el('td', { 'class': 'cell-text', text: s.location }));
        S.rowLink(row, function () { showJourney(s.plate_norm, null, s.timestamp); });
        row.title = 'Replay this vehicle\'s journey';
        rows.appendChild(row);
      });
      var place = view.selected ? (pointById(view.selected) || {}).name : 'all locations';
      S.$('locationNote').textContent = body.total + ' sighting' + (body.total === 1 ? '' : 's') + ' at ' + place;
      S.$('sightingTable').hidden = !body.sightings.length;
      if (body.sightings.length) { S.state(S.$('sightingState')); }
      else { S.state(S.$('sightingState'), 'empty', 'No sightings', 'Nothing was recorded here' + (params.plate ? ' for this plate.' : '.')); }
    }).catch(function (error) {
      if (id === view.requestId) { S.showError(S.$('sightingState'), error, loadSightings); }
    });
  }

  function acknowledge(ids, all) {
    S.api('/api/map/alarms/ack', { method: 'POST', body: all ? { all: true } : { ids: ids } }).then(function (body) {
      S.toast(body.acknowledged + ' alarm' + (body.acknowledged === 1 ? '' : 's') + ' acknowledged.', 'success');
      loadLists();
      notifier.check();
    }).catch(function (error) { S.toast('Could not acknowledge: ' + error.message, 'alert'); });
  }

  function loadLists() {
    var id = view.requestId;
    S.api('/api/map/alarms', { params: { limit: 50 } }).then(function (body) {
      if (id === view.requestId && view.active) { renderAlarms(body); }
    }).catch(function (error) {
      if (id === view.requestId) { S.showError(S.$('mapAlarmsState'), error, loadLists); }
    });
    S.api('/api/map/journeys', { params: { limit: 100 } }).then(function (body) {
      if (id === view.requestId && view.active) { renderVehicles(body); }
    }).catch(function () { /* the alarms list already reports connection problems */ });
    loadSightings();
  }

  // ------------------------------------------------------------------ replay

  function showJourney(plateNorm, tripIndex, at) {
    S.api('/api/map/journeys', { params: { plate: plateNorm } }).then(function (body) {
      var journey = body.journey;
      if (!journey.trips.length) { return; }
      stop();
      view.replay = { journey: journey, trip: null, t: 0, duration: 0, segments: [] };
      S.$('replayPlate').textContent = S.formatPlate(journey.plate) + (journey.is_demo ? ' (sample)' : '');
      var select = S.clear(S.$('replayTrip'));
      journey.trips.forEach(function (trip, index) {
        var places = trip.stops.map(function (s) { return s.point_name; }).join(' → ');
        select.appendChild(el('option', { value: String(index),
          text: S.fmt.dateTime(trip.start) + '  ' + places + (trip.overspeed ? '  ⚠' : '') }));
      });
      var chosen = tripIndex !== null && tripIndex !== undefined ? tripIndex : journey.trips.length - 1;
      if (at && (tripIndex === null || tripIndex === undefined)) {
        var moment = Date.parse(at);
        journey.trips.forEach(function (trip, index) {
          if (Date.parse(trip.start) <= moment && moment <= Date.parse(trip.end)) { chosen = index; }
        });
      }
      select.value = String(chosen);
      ['replayTrip', 'replayPlay', 'replaySlider'].forEach(function (key) { S.$(key).disabled = false; });
      chooseTrip(chosen);
      if (at) { view.replay.t = Math.max(0, (Date.parse(at) - view.replay.start) / 1000 - 5); }
      play();
      S.$('replayPanel').scrollIntoView({ block: 'nearest', behavior: 'smooth' });
    }).catch(function (error) { S.toast(error.message, 'alert'); });
  }

  function chooseTrip(index) {
    var replay = view.replay;
    replay.trip = replay.journey.trips[index];
    replay.t = 0;
    buildSegments();
    var hops = S.clear(S.$('replayHops'));
    replay.trip.hops.forEach(function (hop) {
      var text = S.fmt.time(hop.departed) + '  ' + hop.from_name + ' → ' + hop.to_name + '  ' + S.fmt.time(hop.arrived) + ' · ';
      if (hop.status === 'no_path') { text += formatDuration(hop.seconds) + ' · no path drawn between these points'; }
      else {
        text += formatDistance(hop.distance_m) + ' in ' + formatDuration(hop.seconds);
        if (hop.speed_kmh !== null) { text += ' · ' + hop.speed_kmh + ' km/h'; }
        if (hop.overspeed) { text += ' · over the ' + hop.limit_kmh + ' km/h limit'; }
      }
      hops.appendChild(el('li', { 'class': hop.overspeed ? 'is-over' : '', text: text }));
    });
    if (!replay.trip.hops.length) {
      hops.appendChild(el('li', { text: 'Seen only at ' + replay.trip.stops[0].point_name + ' on this trip.' }));
    }
    drawReplay();
  }

  function buildSegments() {
    var replay = view.replay;
    var trip = replay.trip;
    var start = Date.parse(trip.start);
    var paths = {};
    (view.map.paths || []).forEach(function (p) { paths[p.path_id] = p; });
    function at(id) { var p = pointById(id); return p ? unit(p.x, p.y) : null; }
    function offset(iso) { return (Date.parse(iso) - start) / 1000; }
    var segments = [];
    trip.stops.forEach(function (stop, index) {
      var here = at(stop.point_id);
      if (here) { segments.push({ kind: 'stop', t0: offset(stop.arrived), t1: offset(stop.departed), at: here }); }
      var hop = trip.hops[index];
      if (!hop) { return; }
      var line = [];
      hop.route_paths.forEach(function (pathId, k) {
        var piece = paths[pathId] ? pathLine(paths[pathId], hop.route_points[k]) : [];
        line = line.length ? line.concat(piece.slice(1)) : piece;
      });
      var dashed = !line.length;
      if (dashed) { line = [at(hop.from_point), at(hop.to_point)].filter(Boolean); }
      segments.push({ kind: 'hop', t0: offset(hop.departed), t1: offset(hop.arrived), line: line, dashed: dashed, hop: hop, index: index });
    });
    replay.segments = segments;
    replay.start = start;
    replay.duration = segments.reduce(function (m, s) { return Math.max(m, s.t1); }, 0);
  }

  function drawReplay() {
    var replay = view.replay;
    if (!replay || !view.routeLayer) { return; }
    var t = replay.t, trail = [], vehicle = null, current = null;
    var layer = S.clear(view.routeLayer);
    replay.segments.forEach(function (segment) {
      if (segment.kind === 'hop' && segment.line.length > 1) {
        layer.appendChild(svgLine(segment.line, 'map-route' + (segment.hop.overspeed ? ' is-over' : '') + (segment.dashed ? ' is-dashed' : '')));
      }
      if (t < segment.t0) { return; }
      if (segment.kind === 'stop') { vehicle = segment.at; if (!trail.length) { trail = [vehicle]; } return; }
      var span = segment.t1 - segment.t0;
      var fraction = span <= 0 ? 1 : (t - segment.t0) / span;
      var step = along(segment.line, fraction);
      vehicle = step.at;
      trail = trail.length ? trail.concat(step.done.slice(1)) : step.done;
      if (fraction < 1) { current = segment; }
    });
    var over = !!(current && current.hop.overspeed);
    if (trail.length > 1) { layer.appendChild(svgLine(trail, 'map-trail' + (over ? ' is-over' : ''))); }
    var marker = view.vehicle;
    marker.hidden = !vehicle;
    if (vehicle) {
      place(marker, vehicle);
      marker.classList.toggle('is-over', over);
      marker.firstChild.textContent = S.formatPlate(replay.journey.plate) +
        (current && current.hop.speed_kmh !== null ? '  ' + current.hop.speed_kmh + ' km/h' : '');
    }
    S.$('replayClock').textContent = S.fmt.dateTime(new Date(replay.start + t * 1000).toISOString());
    S.$('replaySlider').value = String(replay.duration > 0 ? Math.round(1000 * t / replay.duration) : 1000);
    Array.prototype.forEach.call(S.$('replayHops').children, function (item, index) {
      item.classList.toggle('is-current', !!current && current.index === index);
    });
  }

  function rate() {
    var value = Number(S.$('replaySpeed').value);
    return value || Math.max(1, (view.replay ? view.replay.duration : 20) / 20);
  }

  function frame(now) {
    var replay = view.replay;
    if (!replay || view.timer === null) { return; }
    var elapsed = view.last ? (now - view.last) / 1000 : 0;
    view.last = now;
    replay.t = Math.min(replay.duration, replay.t + elapsed * rate());
    drawReplay();
    if (replay.t >= replay.duration) { stop(); return; }
    view.timer = window.requestAnimationFrame(frame);
  }

  function play() {
    if (!view.replay) { return; }
    if (view.replay.t >= view.replay.duration) { view.replay.t = 0; }
    view.last = 0;
    if (view.timer === null) { view.timer = window.requestAnimationFrame(frame); }
    playButton(true);
  }

  function stop() {
    if (view.timer !== null) { window.cancelAnimationFrame(view.timer); }
    view.timer = null;
    playButton(false);
  }

  function playButton(playing) {
    S.$('replayPlayIcon').setAttribute('href', playing ? '#i-pause' : '#i-play');
    S.$('replayPlayText').textContent = playing ? 'Pause' : 'Play';
  }

  // ------------------------------------------------------------------ view

  function loadMap() {
    var id = ++view.requestId;
    S.api('/api/map').then(function (body) {
      if (id !== view.requestId || !view.active) { return; }
      if (!body.configured) {
        S.$('mapLayout').hidden = true;
        S.state(S.$('mapState'), 'empty', 'No site map yet',
          'The site map is set up in the Sentrix desktop app on the monitoring computer: open Site Map, ' +
          'upload a picture of the site, place the cameras on it and connect them with paths. It appears here by itself.');
        view.revision = null;
        return;
      }
      S.state(S.$('mapState'));
      S.$('mapLayout').hidden = false;
      var points = body.points.length, paths = body.paths.length;
      S.$('mapNote').textContent = points + ' camera point' + (points === 1 ? '' : 's') + ' · ' + paths + ' path' +
        (paths === 1 ? '' : 's') + ' · set up in the desktop app';
      S.$('mapLimit').textContent = 'Speed limit ' + body.settings.speed_limit_kmh + ' km/h';
      var changed = body.revision !== view.revision;
      view.map = body;
      view.revision = body.revision;
      var image = S.$('mapImage');
      if (image.getAttribute('src') !== body.image.url) {
        image.onload = function () {
          view.ratio = image.naturalHeight / image.naturalWidth || 1;
          drawMap();
        };
        image.src = body.image.url;
      } else if (changed) {
        drawMap();
      }
      loadLists();
    }).catch(function (error) {
      if (id !== view.requestId) { return; }
      S.$('mapLayout').hidden = true;
      S.showError(S.$('mapState'), error, loadMap);
    });
  }

  function bind() {
    if (view.bound) { return; }
    view.bound = true;
    S.$('locationSelect').addEventListener('change', function (event) { selectLocation(event.target.value); });
    S.$('locationPlate').addEventListener('input', function () {
      window.clearTimeout(view.plateDebounce);
      view.plateDebounce = window.setTimeout(loadSightings, 300);
    });
    S.$('replayTrip').addEventListener('change', function (event) {
      if (view.replay) { stop(); chooseTrip(Number(event.target.value)); }
    });
    S.$('replayPlay').addEventListener('click', function () { if (view.timer === null) { play(); } else { stop(); } });
    S.$('replaySlider').addEventListener('input', function (event) {
      if (!view.replay) { return; }
      stop();
      view.replay.t = view.replay.duration * Number(event.target.value) / 1000;
      drawReplay();
    });
    S.$('mapAckAll').addEventListener('click', function () {
      S.dialog.confirm({ title: 'Acknowledge speed alarms', message: 'Mark every open speed alarm as seen?',
        confirmLabel: 'Acknowledge all' }).then(function (ok) { if (ok) { acknowledge(null, true); } });
    });
  }

  S.views.map = {
    show: function (params, fresh) {
      bind();
      view.active = true;
      if (fresh) {
        S.$('mapLayout').hidden = true;
        S.loading(S.$('mapState'), 'Loading the site map…');
        view.revision = null;
        S.poll.every(10000, loadMap);
      }
      loadMap();
    },
    hide: function () {
      view.active = false;
      view.requestId++;
      stop();
    },
    refresh: function () { if (view.active) { loadLists(); } }
  };

  // =================================================================== speed alarms on every page

  var notifier = {
    seen: null, demo: null,
    check: function () {
      if (document.hidden || S.auth.blocked() || S.router.current === 'signin') { return; }
      S.api('/api/map/alarms', { params: { limit: 20 } }).then(function (body) {
        if (!body.configured || body.demo) {               // sample alarms are never announced
          S.banner.clear('speed');
          notifier.seen = null;
          return;
        }
        var fresh = body.alarms.filter(function (a) { return notifier.seen && !notifier.seen[a.alarm_id]; });
        notifier.seen = notifier.seen || {};
        body.alarms.forEach(function (a) { notifier.seen[a.alarm_id] = true; });
        fresh.slice(0, 2).forEach(function (a) {
          S.toast('Speed alarm: ' + S.formatPlate(a.plate) + ' – ' + a.speed_kmh + ' km/h between ' + a.from_name +
            ' and ' + a.to_name + ' (limit ' + a.limit_kmh + ' km/h)', 'alert');
        });
        if (fresh.length && S.prefs.get('sound', true) !== false) { PWA.chime(true); }
        if (fresh.length) { PWA.vibrate(200); }
        if (body.open_count) {
          S.banner.set('speed', 'danger', body.open_count + ' speed alarm' + (body.open_count === 1 ? ' is' : 's are') +
            ' waiting to be acknowledged.', S.router.current === 'map' ? null :
            { label: 'Review', run: function () { S.router.go('map'); } });
        } else {
          S.banner.clear('speed');
        }
        if (fresh.length && S.router.current === 'map') { S.views.map.refresh(); }
      }).catch(function () { /* the offline banner already reports connection problems */ });
    }
  };

  window.setTimeout(function () {
    notifier.check();
    window.setInterval(notifier.check, 10000);
  }, 1500);
})();
