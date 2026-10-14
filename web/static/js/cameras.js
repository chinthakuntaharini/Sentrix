/**
 * Live Cameras view and camera management.
 *
 * The browser never opens a camera and runs no detection. Pictures are JPEG
 * previews produced by the Sentrix desktop engine on the monitoring computer and
 * passed on by this site's backend; boxes and plate labels are drawn there too.
 * When that engine is not running the tiles say so: there is no placeholder
 * video and no invented status.
 *
 * Camera settings are saved by the backend into the same registry the desktop
 * app uses. Stream passwords are write-only here: they are sent once over the
 * form, stored in the system keychain of the monitoring computer and never
 * returned, shown or kept in this browser.
 */
(function () {
  'use strict';

  var S = window.Sentrix;
  var el = S.el;

  var STATE_LABEL = {
    online: 'Online', connecting: 'Connecting', reconnecting: 'Reconnecting', offline: 'Offline',
    stopped: 'Stopped', disabled: 'Disabled', unknown: 'Status unknown', unassigned: 'Not started'
  };
  var STATE_BADGE = { online: 'success', connecting: 'warning', reconnecting: 'warning', offline: 'danger' };
  var REFRESH_MS = { 2: 500, 4: 1000, 6: 2000 };      // preview refresh per tile, by grid size
  var SINGLE_REFRESH_MS = 250;
  var MAX_LOADS = 4;                                   // previews requested at the same time
  var DENIED_TEXT = 'Cameras, live previews and snapshots can only be used on the monitoring computer itself, ' +
    'or from other devices after signing in with an access token (set SENTRIX_WEB_TOKEN on the server).';

  function stateLabel(state) { return STATE_LABEL[state] || S.fmt.title(state || 'unknown'); }

  function statusBadge(status) {
    return el('span', { 'class': 'badge' + (STATE_BADGE[status.state] ? ' badge-' + STATE_BADGE[status.state] : '') },
      el('span', { 'class': 'dot' }), stateLabel(status.state));
  }

  function denied() { return !!(S.access && S.access.can_use_cameras === false); }

  function snapshotUrl(cameraId, width, overlay, stamp) {
    return '/api/cameras/' + encodeURIComponent(cameraId) + '/snapshot?w=' + width +
      '&overlay=' + (overlay ? 1 : 0) + '&t=' + stamp;
  }

  /** Preview width for a box of `pixels` CSS pixels, in steps the engine can share between viewers. */
  function snapshotWidth(pixels) {
    var wanted = Math.ceil((pixels || 320) * Math.min(window.devicePixelRatio || 1, 2) / 160) * 160;
    return Math.max(160, Math.min(1920, wanted));
  }

  // =================================================================== Live Cameras view

  var live = {
    bound: false, active: false, loaded: false, blocked: false,
    size: 2, page: 0, pages: 1, overlay: true,
    list: [], cameras: {}, layout: {}, statuses: {}, revision: null,
    engineRunning: false, engineMessage: '', serverSkew: 0,
    tiles: [], signature: '', single: null, singleId: null,
    requestId: 0, counter: 0, lastLive: 0, liveBusy: false, observer: null
  };

  function tileMenuButton(slot) {
    return el('button', {
      type: 'button', 'class': 'icon-btn tile-menu', title: 'Choose the camera for this tile',
      attrs: { 'aria-label': 'Choose the camera for tile ' + (slot + 1) },
      on: { click: function (event) { event.stopPropagation(); openTileDialog(slot); } }
    }, S.icon('more'));
  }

  function pictureParts(camera, interval) {
    var tile = {
      camera: camera, interval: interval, visible: true, disposed: false,
      loading: false, lastStart: 0, failed: 0, hasImage: false,
      state: null, seq: null, loadedSeq: undefined, seqChangedAt: 0
    };
    tile.img = el('img', { alt: '', hidden: true });
    tile.img.decoding = 'async';
    tile.img.addEventListener('load', function () { finishLoad(tile, true); });
    tile.img.addEventListener('error', function () { finishLoad(tile, false); });
    tile.title = el('strong');
    tile.detail = el('span');
    tile.message = el('div', { 'class': 'tile-message' }, tile.title, tile.detail);
    return tile;
  }

  function makeTile(slot, camera) {
    if (!camera) {
      return { slot: slot, camera: null, root: el('div', { 'class': 'tile tile-empty' },
        el('div', { 'class': 'tile-message' }, el('strong', { text: 'No camera' }), el('span', { text: 'Tile ' + (slot + 1) })),
        tileMenuButton(slot)) };
    }
    var tile = pictureParts(camera, REFRESH_MS[live.size] || 1000);
    tile.slot = slot;
    tile.time = el('time');
    tile.plate = el('span', { 'class': 'tile-plate' });
    tile.foot = el('div', { 'class': 'tile-foot', hidden: true }, tile.time, tile.plate);
    tile.open = el('button', { type: 'button', 'class': 'tile-open',
      on: { click: function () { S.router.go('cameras', { camera: camera.camera_id }); } } }, tile.img);
    tile.root = el('div', { 'class': 'tile', dataset: { state: 'unknown' } },
      tile.open,
      el('div', { 'class': 'tile-head' }, el('span', { 'class': 'tile-dot' }),
        el('span', { 'class': 'tile-name', text: camera.name }), el('span', { 'class': 'tile-role', text: camera.role_label })),
      tile.message, tile.foot, tileMenuButton(slot));
    tile.box = tile.root;
    return tile;
  }

  function disposeTile(tile) {
    if (!tile) { return; }
    tile.disposed = true;
    tile.loading = false;
    if (tile.img) { tile.img.removeAttribute('src'); }
    if (live.observer && tile.root && tile.slot !== undefined) { live.observer.unobserve(tile.root); }
  }

  function messageFor(tile, status) {
    switch (status.state) {
      case 'online':
        return tile.failed > 1 ? ['No picture available', 'Trying again'] : ['Waiting for picture', ''];
      case 'connecting': return ['Connecting\u2026', ''];
      case 'reconnecting': return ['Reconnecting\u2026', status.message];
      case 'offline': return ['Offline', status.message || 'The camera cannot be reached.'];
      case 'disabled': return ['Disabled', 'Switched off in the camera settings'];
      case 'stopped': return ['Stopped', ''];
      default: return ['No live status', status.stale ? status.message : 'The desktop app is not running'];
    }
  }

  /** Show either the picture or a message - a picture is only ever shown for an online camera. */
  function paint(tile, now) {
    var status = live.statuses[tile.camera.camera_id] || { state: 'unknown', message: '' };
    if (status.state !== tile.state) {
      tile.state = status.state;
      if (status.state !== 'online') { tile.hasImage = false; tile.failed = 0; }
    }
    if (status.frame_seq !== tile.seq) { tile.seq = status.frame_seq; tile.seqChangedAt = now; }

    var showPicture = status.state === 'online' && tile.hasImage;
    tile.img.hidden = !showPicture;
    tile.box.dataset.picture = showPicture ? '1' : '0';
    tile.message.hidden = showPicture;
    if (!showPicture) {
      var text = messageFor(tile, status);
      tile.title.textContent = text[0];
      tile.detail.textContent = text[1] || '';
    }
    return status;
  }

  function paintGridTile(tile, now) {
    var status = paint(tile, now);
    tile.root.dataset.state = status.state;
    tile.open.setAttribute('aria-label', tile.camera.name + ', ' + stateLabel(status.state).toLowerCase() + '. Enlarge');
    var time = status.last_frame_time ? S.fmt.time(status.last_frame_time) : '';
    tile.time.textContent = time;
    tile.plate.textContent = status.state === 'online' ? (status.last_plate || '') : '';
    tile.foot.hidden = !(status.state === 'online' && (time || status.last_plate));
  }

  function paintSingle(now) {
    var tile = live.single;
    if (!tile) { return; }
    var camera = tile.camera;
    var status = paint(tile, now);
    var badge = S.$('cameraSingleStatus');
    badge.className = 'badge' + (STATE_BADGE[status.state] ? ' badge-' + STATE_BADGE[status.state] : '');
    badge.textContent = stateLabel(status.state);
    var facts = [camera.role_label];
    if (camera.location) { facts.push(camera.location); }
    if (status.state === 'online') {
      facts.push(status.fps + ' fps');
      if (status.ai_fps) { facts.push('AI ' + status.ai_fps + ' fps'); }
      if (status.last_frame_time) { facts.push('frame ' + S.fmt.time(status.last_frame_time)); }
      if (status.last_plate) { facts.push('last plate ' + status.last_plate); }
    }
    S.$('cameraSingleMeta').textContent = facts.join(' \u00b7 ');
  }

  function applyStatuses() {
    var now = Date.now();
    live.tiles.forEach(function (tile) { if (tile.camera) { paintGridTile(tile, now); } });
    paintSingle(now);
  }

  // ------------------------------------------------------------------ preview loading

  function wantsPicture(tile, now) {
    if (tile.loading || tile.state !== 'online' || tile.seq === -1) { return false; }
    if (now - tile.lastStart < tile.interval * (1 + Math.min(tile.failed, 4))) { return false; }
    if (tile.seq === null || tile.seq === undefined) { return true; }
    // A new frame exists, or frames are still arriving (the status is only read once a second)
    return tile.seq !== tile.loadedSeq || now - tile.seqChangedAt < 2500;
  }

  function startLoad(tile, now) {
    tile.loading = true;
    tile.lastStart = now;
    tile.loadedSeq = tile.seq;
    var overlay = live.overlay && tile.camera.show_overlays !== false;
    tile.img.src = snapshotUrl(tile.camera.camera_id, snapshotWidth(tile.box.clientWidth), overlay, ++live.counter);
  }

  function finishLoad(tile, ok) {
    if (tile.disposed || !tile.loading) { return; }
    tile.loading = false;
    tile.hasImage = ok;
    tile.failed = ok ? 0 : tile.failed + 1;
    if (tile === live.single) { paintSingle(Date.now()); } else { paintGridTile(tile, Date.now()); }
    pump();
  }

  /** Request previews for the tiles that are due, a few at a time, longest-waiting first. */
  function pump() {
    if (!live.active || live.blocked || document.hidden) { return; }
    var now = Date.now();
    var shown = live.single ? [live.single] : live.tiles.filter(function (tile) { return tile.camera && tile.visible; });
    var loading = shown.filter(function (tile) { return tile.loading; }).length;
    var due = shown.filter(function (tile) { return wantsPicture(tile, now); })
      .sort(function (a, b) { return a.lastStart - b.lastStart; });
    for (var i = 0; i < due.length && loading < MAX_LOADS; i++, loading++) { startLoad(due[i], now); }
  }

  // ------------------------------------------------------------------ rendering

  function block(kind, title, detail, action) {
    live.blocked = true;
    live.recheck = false;
    S.banner.clear('cameras');
    S.state(S.$('cameraNotice'), kind, title, detail, action);
    S.$('cameraGrid').hidden = true;
    S.$('cameraSingle').hidden = true;
    S.$('cameraPager').hidden = true;
    S.$('cameraSummary').textContent = '';
  }

  function renderChrome() {
    var single = !!live.single;
    document.querySelectorAll('#gridLayout button').forEach(function (button) {
      button.setAttribute('aria-pressed', String(Number(button.dataset.grid) === live.size));
    });
    if (live.blocked) { return; }
    S.$('gridLayout').hidden = single;
    S.$('cameraPager').hidden = single || live.pages <= 1;
    S.$('cameraPageLabel').textContent = 'Page ' + (live.page + 1) + ' of ' + live.pages;
    S.$('cameraGrid').hidden = single;
    S.$('cameraSingle').hidden = !single;

    var enabled = live.list.filter(function (camera) { return camera.enabled; });
    var text = live.list.length + (live.list.length === 1 ? ' camera' : ' cameras');
    if (live.engineRunning) {
      var online = enabled.filter(function (camera) {
        return (live.statuses[camera.camera_id] || {}).state === 'online';
      }).length;
      text += ' \u00b7 ' + online + ' online';
      if (enabled.length - online) { text += ' \u00b7 ' + (enabled.length - online) + ' not connected'; }
    } else {
      text += ' \u00b7 status unknown';
    }
    if (live.list.length - enabled.length) { text += ' \u00b7 ' + (live.list.length - enabled.length) + ' disabled'; }
    S.$('cameraSummary').textContent = text;

    if (live.engineRunning) {
      S.banner.clear('cameras');
    } else {
      S.banner.set('cameras', 'info', (live.engineMessage || 'No live status or preview is available.') +
        ' Start the Sentrix desktop app and its camera feeds on this computer to see live pictures here.');
    }
  }

  function renderTiles() {
    var count = live.size * live.size;
    var offset = live.page * count;
    var parts = [live.size, live.page];
    for (var i = 0; i < count; i++) {
      var camera = live.cameras[live.layout[offset + i]];
      parts.push(camera ? [camera.camera_id, camera.name, camera.role_label, camera.show_overlays].join('|') : '');
    }
    var signature = parts.join(';');
    if (signature === live.signature) { return; }       // same cameras on the same tiles: keep the pictures
    live.signature = signature;

    var grid = S.$('cameraGrid');
    live.tiles.forEach(disposeTile);
    S.clear(grid);
    grid.dataset.size = String(live.size);
    live.tiles = [];
    for (var slot = offset; slot < offset + count; slot++) {
      var tile = makeTile(slot, live.cameras[live.layout[slot]] || null);
      grid.appendChild(tile.root);
      live.tiles.push(tile);
      if (live.observer && tile.camera) { live.observer.observe(tile.root); }
    }
  }

  function renderSingle() {
    var camera = live.singleId ? live.cameras[live.singleId] : null;
    if (!camera) {
      if (live.single) { disposeTile(live.single); live.single = null; S.clear(S.$('cameraStage')); }
      return;
    }
    if (live.single && live.single.camera.camera_id === camera.camera_id) {
      live.single.camera = camera;
    } else {
      disposeTile(live.single);
      var tile = pictureParts(camera, SINGLE_REFRESH_MS);
      tile.box = S.$('cameraStage');
      S.clear(tile.box).append(tile.img, tile.message);
      live.single = tile;
    }
    S.$('cameraSingleName').textContent = camera.name;
  }

  function render() {
    if (!live.list.length) {
      block('empty', 'No cameras configured',
        'Add your cameras under Cameras & System. They appear here as soon as they are saved.',
        { label: 'Add a camera', run: function () { S.router.go('settings'); } });
      live.recheck = true;                              // a camera added elsewhere should appear by itself
      return;
    }
    if (live.singleId && !live.cameras[live.singleId]) { S.router.replace('cameras'); return; }
    live.blocked = false;
    S.state(S.$('cameraNotice'));
    renderTiles();
    renderSingle();
    renderChrome();
    applyStatuses();
    pump();
  }

  // ------------------------------------------------------------------ data

  function loadConfig() {
    if (denied()) {
      block('error', 'Cameras are not available on this device', DENIED_TEXT);
      return;
    }
    var id = ++live.requestId;
    S.api('/api/cameras', { params: { tiles: live.size * live.size } }).then(function (body) {
      if (id !== live.requestId || !live.active) { return; }
      live.loaded = true;
      if (!body.available) {
        block('empty', 'Cameras are not available here', body.reason);
        return;
      }
      live.list = body.cameras;
      live.cameras = {};
      body.cameras.forEach(function (camera) {
        live.cameras[camera.camera_id] = camera;
        live.statuses[camera.camera_id] = camera.status;
      });
      live.layout = (body.grid && body.grid.tiles) || {};
      live.pages = (body.grid && body.grid.pages) || 1;
      live.page = Math.min(live.page, live.pages - 1);
      live.revision = body.revision;
      live.engineRunning = body.engine_running;
      live.engineMessage = body.engine_message || '';
      render();
    }).catch(function (error) {
      if (id !== live.requestId || !live.active || error.name === 'AbortError') { return; }
      if (error.code === 'local_only') { block('error', 'Cameras are not available on this device', error.message); }
      else if (error.code === 'auth_required') { return; }
      else if (!live.loaded) { block(); S.showError(S.$('cameraNotice'), error, loadConfig); }
    });
  }

  function markStale(message) {
    Object.keys(live.statuses).forEach(function (id) {
      live.statuses[id] = { state: 'unknown', message: message, stale: true };
    });
    live.engineRunning = false;
    applyStatuses();
  }

  function pollStatus() {
    if (!live.active || !live.loaded || live.liveBusy) { return; }
    var now = Date.now();
    if (live.blocked) {
      if (live.recheck && now - live.lastLive >= 5000) { live.lastLive = now; loadConfig(); }
      return;
    }
    if (!live.engineRunning && now - live.lastLive < 5000) { return; }     // nothing moves: look less often
    live.liveBusy = true;
    live.lastLive = now;
    S.api('/api/cameras/live').then(function (body) {
      live.liveBusy = false;
      if (!live.active) { return; }
      if (!body.available || body.revision !== live.revision) { loadConfig(); return; }   // configuration changed
      live.engineRunning = body.engine_running;
      live.engineMessage = body.engine_message || '';
      live.statuses = body.cameras;
      renderChrome();
      applyStatuses();
      pump();
    }, function (error) {
      live.liveBusy = false;
      if (!live.active) { return; }
      if (error.code === 'local_only') { loadConfig(); return; }
      // Never leave an old frame on screen as if it were live
      markStale('No connection to the server');
    });
  }

  // ------------------------------------------------------------------ tile assignment

  function openTileDialog(slot) {
    var pinned = live.list.filter(function (camera) { return camera.tile_index === slot; })[0] || null;
    var select = el('select', { 'class': 'input' }, el('option', { value: '', text: 'Automatic (no camera fixed to this tile)' }));
    live.list.forEach(function (camera) {
      var where = camera.tile_index === null || camera.tile_index === undefined ? '' :
        ' \u2013 fixed to tile ' + (camera.tile_index + 1);
      select.appendChild(el('option', { value: camera.camera_id, text: camera.name + where }));
    });
    select.value = pinned ? pinned.camera_id : '';
    var error = el('p', { 'class': 'field-error', hidden: true, attrs: { role: 'alert' } });

    function save() {
      var chosen = select.value;
      var request = null;
      if (chosen && (!pinned || pinned.camera_id !== chosen)) {
        request = S.api('/api/cameras/' + encodeURIComponent(chosen), { method: 'PUT', body: { tile_index: slot } });
      } else if (!chosen && pinned) {
        request = S.api('/api/cameras/' + encodeURIComponent(pinned.camera_id), { method: 'PUT', body: { tile_index: null } });
      }
      if (!request) { S.dialog.close(); return; }
      S.dialog.busy(true);
      request.then(function () {
        S.dialog.close();
        S.toast('Tile ' + (slot + 1) + ' updated.', 'success');
        loadConfig();
      }).catch(function (problem) {
        S.dialog.busy(false);
        error.textContent = problem.message;
        error.hidden = false;
      });
    }

    S.dialog.open({
      title: 'Tile ' + (slot + 1),
      body: el('div', { 'class': 'form' },
        el('label', { 'class': 'field' }, el('span', { 'class': 'field-label', text: 'Camera shown on this tile' }), select,
          el('span', { 'class': 'field-hint', text: 'A fixed camera keeps its tile here and in the desktop app. ' +
            'Cameras without a fixed tile fill the free tiles in the order they were added.' })),
        error),
      actions: [{ label: 'Cancel', run: S.dialog.close }, { label: 'Save', kind: 'primary', submit: true, run: save }]
    });
  }

  // ------------------------------------------------------------------ view

  function setSize(size) {
    if (size === live.size) { return; }
    live.size = size;
    live.page = 0;
    S.prefs.set('grid', size);
    renderChrome();
    if (!live.blocked) { loadConfig(); }
  }

  function changePage(step) {
    if (live.pages <= 1 || live.blocked) { return; }
    live.page = (live.page + step + live.pages) % live.pages;
    render();
  }

  function bindLive() {
    if (live.bound) { return; }
    live.bound = true;
    S.$('gridLayout').addEventListener('click', function (event) {
      var button = event.target.closest('button[data-grid]');
      if (button) { setSize(Number(button.dataset.grid)); }
    });
    S.$('cameraPrev').addEventListener('click', function () { changePage(-1); });
    S.$('cameraNext').addEventListener('click', function () { changePage(1); });
    S.$('cameraBack').addEventListener('click', function () { S.router.go('cameras'); });
    S.$('overlayToggle').addEventListener('change', function (event) {
      live.overlay = event.target.checked;
      S.prefs.set('overlay', live.overlay);
      live.tiles.concat(live.single || []).forEach(function (tile) { tile.lastStart = 0; tile.loadedSeq = undefined; });
      pump();
    });
    document.addEventListener('keydown', function (event) {
      if (event.key === 'Escape' && live.active && live.singleId && !S.$('dialog').open) { S.router.go('cameras'); }
    });
    if ('IntersectionObserver' in window) {
      // Tiles scrolled out of sight are not refreshed
      live.observer = new IntersectionObserver(function (entries) {
        entries.forEach(function (entry) {
          live.tiles.forEach(function (tile) { if (tile.root === entry.target) { tile.visible = entry.isIntersecting; } });
        });
        pump();
      }, { rootMargin: '120px' });
    }
  }

  S.views.cameras = {
    show: function (params, fresh) {
      bindLive();
      if (fresh) {
        var size = Number(S.prefs.get('grid', 2));
        live.active = true;
        live.loaded = false;
        live.blocked = false;
        live.size = REFRESH_MS[size] ? size : 2;
        live.overlay = S.prefs.get('overlay', true) !== false;
        live.signature = '';
        live.lastLive = 0;
        live.liveBusy = false;
        S.$('overlayToggle').checked = live.overlay;
        S.$('cameraGrid').hidden = true;
        S.$('cameraSingle').hidden = true;
        S.loading(S.$('cameraNotice'), 'Loading cameras\u2026');
        S.poll.every(1000, pollStatus);
        S.poll.every(250, pump);
      }
      live.singleId = params.camera || null;
      if (fresh) { loadConfig(); } else if (live.loaded && !live.blocked) { render(); }
    },
    hide: function () {
      live.active = false;
      live.requestId++;
      live.tiles.forEach(disposeTile);
      disposeTile(live.single);
      live.tiles = [];
      live.single = null;
      live.signature = '';
      S.clear(S.$('cameraGrid'));
      S.clear(S.$('cameraStage'));
      S.banner.clear('cameras');
    }
  };

  // =================================================================== Camera management

  var DIRECTION_LABEL = {
    any: 'Either direction',
    forward: 'Forward: from the left of A\u2192B to its right',
    reverse: 'Reverse: from the right of A\u2192B to its left'
  };
  var admin = { bound: false, active: false, loaded: false, data: null, signature: '', requestId: 0 };

  function zoneSummary(zone) {
    if (!zone) { return ''; }
    if (zone.type === 'line') {
      return 'Crossing line' + (zone.direction && zone.direction !== 'any' ? ' (' + zone.direction + ')' : '');
    }
    return 'Zone with ' + zone.points.length + ' corners';
  }

  function zoneHint(role, type) {
    if (!type) {
      if (role === 'entry' || role === 'exit') {
        return 'No zone: every tracked vehicle on this camera is logged as a low-confidence ' + role +
          ' (based on the camera role only). Draw a line for reliable events.';
      }
      if (role === 'gate') { return 'A gate camera needs a crossing line to tell entries from exits.'; }
      return 'No zone: this camera records observations only, never entry or exit events.';
    }
    if (type === 'line') {
      if (role === 'entry') { return 'A vehicle crossing the line is logged as an entry.'; }
      if (role === 'exit') { return 'A vehicle crossing the line is logged as an exit.'; }
      if (role === 'gate') { return 'Crossing forward is an entry, crossing back is an exit (choose Reverse to swap them).'; }
      return 'A vehicle crossing the line is logged as a zone crossing.';
    }
    return 'A vehicle moving from outside the zone to inside it raises the event.';
  }

  function formatPoints(points) {
    return points.map(function (point) { return point[0].toFixed(3) + ',' + point[1].toFixed(3); }).join('; ');
  }

  /** "0.1,0.6; 0.9,0.6" -> [[0.1, 0.6], [0.9, 0.6]], or null when it cannot be read. */
  function parsePoints(text) {
    var points = [];
    var chunks = String(text || '').split(';').map(function (chunk) { return chunk.trim(); }).filter(Boolean);
    for (var i = 0; i < chunks.length; i++) {
      var pair = chunks[i].split(',').map(function (value) { return Number(value.trim()); });
      if (pair.length !== 2 || pair.some(function (value) { return isNaN(value) || value < 0 || value > 1; })) { return null; }
      points.push(pair);
    }
    return points;
  }

  /** A camera snapshot (when there is one) on which the line or zone is placed by clicking. */
  function zonePicker(camera, zone, onChange) {
    var box = el('div', { 'class': 'zone-picker', title: 'Click to place a point' });
    var picture = el('img', { alt: '', hidden: true });
    var shape = S.svg('svg', { viewBox: '0 0 100 100', preserveAspectRatio: 'none', 'aria-hidden': 'true' });
    var dots = el('div');
    var note = el('p', { 'class': 'muted' });
    box.style.aspectRatio = '16 / 9';
    box.append(picture, shape, dots);

    function draw() {
      S.clear(shape);
      S.clear(dots);
      if (zone.points.length >= 2) {
        shape.appendChild(S.svg(zone.type === 'line' ? 'polyline' : 'polygon', { 'class': 'zone-line',
          points: zone.points.map(function (point) { return (point[0] * 100) + ',' + (point[1] * 100); }).join(' ') }));
      }
      zone.points.forEach(function (point, index) {
        var dot = el('span', { 'class': 'zone-dot', text: zone.type === 'line' ? 'AB'.charAt(index) : String(index + 1) });
        dot.style.left = (point[0] * 100) + '%';
        dot.style.top = (point[1] * 100) + '%';
        dots.appendChild(dot);
      });
    }

    box.addEventListener('click', function (event) {
      var rect = box.getBoundingClientRect();
      if (!rect.width || !rect.height) { return; }
      var point = [
        Math.round(Math.max(0, Math.min(1, (event.clientX - rect.left) / rect.width)) * 1000) / 1000,
        Math.round(Math.max(0, Math.min(1, (event.clientY - rect.top) / rect.height)) * 1000) / 1000
      ];
      if (zone.type === 'line' && zone.points.length >= 2) { zone.points = []; }     // third click starts a new line
      zone.points.push(point);
      draw();
      onChange();
    });

    picture.addEventListener('load', function () {
      picture.hidden = false;
      box.style.aspectRatio = picture.naturalWidth + ' / ' + picture.naturalHeight;
      note.textContent = 'Click on the picture to place the points.';
    });
    picture.addEventListener('error', function () {
      picture.hidden = true;
      note.textContent = 'No live picture is available for this camera right now. Points can still be placed: ' +
        'the frame stands for the whole picture.';
    });
    if (camera && camera.status && camera.status.state === 'online') {
      picture.src = snapshotUrl(camera.camera_id, 640, false, Date.now());
    } else {
      note.textContent = camera
        ? 'No live picture is available for this camera right now. Points can still be placed: the frame stands for the whole picture.'
        : 'A picture appears here once the camera is saved and online. Points can already be placed: the frame stands for the whole picture.';
    }
    draw();
    return { node: el('div', { 'class': 'form' }, box, note), draw: draw };
  }

  function openCameraDialog(camera) {
    var meta = admin.data || {};
    var roles = meta.roles || [{ value: 'observation', label: 'Observation only' }];
    var directions = meta.directions || ['any', 'forward', 'reverse'];
    var fields = {};

    function field(key, label, control, hint, wide) {
      var error = el('span', { 'class': 'field-error', hidden: true, attrs: { role: 'alert' } });
      fields[key] = { control: control, error: error };
      return el('label', { 'class': 'field' + (wide ? ' span-2' : '') },
        el('span', { 'class': 'field-label', text: label }), control,
        hint ? el('span', { 'class': 'field-hint', text: hint }) : null, error);
    }
    function check(label, checked) {
      var input = el('input', { type: 'checkbox', checked: checked });
      return { input: input, node: el('label', { 'class': 'check' }, input, el('span', { text: label })) };
    }

    var name = el('input', { type: 'text', 'class': 'input', maxLength: 60, autocomplete: 'off', value: camera ? camera.name : '' });
    var role = el('select', { 'class': 'input' }, roles.map(function (item) {
      return el('option', { value: item.value, text: item.label });
    }));
    role.value = camera ? camera.role : 'observation';
    var source = el('input', { type: 'text', 'class': 'input', maxLength: 500, autocomplete: 'off',
      placeholder: '0  \u00b7  rtsp://user@camera-address/stream  \u00b7  C:\\videos\\gate.mp4', value: camera ? camera.source : '' });
    source.spellcheck = false;
    var password = el('input', { type: 'password', 'class': 'input', maxLength: 200, autocomplete: 'new-password',
      placeholder: camera && camera.has_password ? 'Saved \u2013 leave empty to keep it' : 'Only for streams that need one' });
    var clearPassword = camera && camera.has_password ? check('Remove the saved password', false) : null;
    var location = el('input', { type: 'text', 'class': 'input', maxLength: 120, autocomplete: 'off', value: camera ? camera.location : '' });
    var enabled = check('Camera enabled', camera ? camera.enabled : true);
    var ocr = check('Read number plates', camera ? camera.ocr_enabled : true);
    var boxes = check('Show detection boxes', camera ? camera.show_overlays : true);
    var interval = el('input', { type: 'number', 'class': 'input', min: 50, max: 60000, step: 50,
      value: camera ? camera.inference_interval_ms : 250 });
    var fps = el('input', { type: 'number', 'class': 'input', min: 1, max: 60, step: 1, value: camera ? camera.fps_limit : 15 });

    var zone = { type: camera && camera.zone ? camera.zone.type : '',
      points: camera && camera.zone ? camera.zone.points.map(function (point) { return point.slice(); }) : [] };
    var zoneType = el('select', { 'class': 'input' },
      el('option', { value: '', text: 'None' }),
      el('option', { value: 'line', text: 'Crossing line (2 points)' }),
      el('option', { value: 'polygon', text: 'Zone (3 or more corners)' }));
    zoneType.value = zone.type;
    var direction = el('select', { 'class': 'input' }, directions.map(function (value) {
      return el('option', { value: value, text: DIRECTION_LABEL[value] || value });
    }));
    direction.value = camera && camera.zone ? camera.zone.direction || 'any' : 'any';
    var points = el('input', { type: 'text', 'class': 'input', autocomplete: 'off', placeholder: '0.100,0.600; 0.900,0.600',
      value: formatPoints(zone.points) });
    points.spellcheck = false;
    var hint = el('p', { 'class': 'muted' });
    var picker = zonePicker(camera, zone, function () { points.value = formatPoints(zone.points); });
    var formError = el('p', { 'class': 'field-error', hidden: true, attrs: { role: 'alert' } });

    function syncZone() {
      zone.type = zoneType.value;
      direction.disabled = zone.type !== 'line';
      points.disabled = !zone.type;
      picker.node.hidden = !zone.type;
      hint.textContent = zoneHint(role.value, zone.type);
      if (zone.type === 'line' && zone.points.length > 2) {
        zone.points = zone.points.slice(0, 2);
        points.value = formatPoints(zone.points);
      }
      picker.draw();
    }
    zoneType.addEventListener('change', syncZone);
    role.addEventListener('change', syncZone);
    points.addEventListener('input', function () {
      var parsed = parsePoints(points.value);
      if (parsed) { zone.points = parsed; picker.draw(); }
    });

    function showErrors(problems, message) {
      Object.keys(fields).forEach(function (key) {
        var problem = problems[key];
        fields[key].error.textContent = problem || '';
        fields[key].error.hidden = !problem;
        if (problem) { fields[key].control.setAttribute('aria-invalid', 'true'); }
        else { fields[key].control.removeAttribute('aria-invalid'); }
      });
      var other = Object.keys(problems).filter(function (key) { return !fields[key]; })
        .map(function (key) { return problems[key]; });
      var text = [message].concat(other).filter(Boolean).join(' ');
      formError.textContent = text;
      formError.hidden = !text;
      var first = Object.keys(fields).filter(function (key) { return problems[key]; })[0];
      if (first) { fields[first].control.focus(); }
    }

    function save() {
      var problems = {};
      var body = {
        name: name.value.trim(), source: source.value.trim(), location: location.value.trim(), role: role.value,
        enabled: enabled.input.checked, ocr_enabled: ocr.input.checked, show_overlays: boxes.input.checked,
        inference_interval_ms: interval.value === '' ? null : Number(interval.value),
        fps_limit: fps.value === '' ? null : Number(fps.value),
        zone: null
      };
      if (!body.name) { problems.name = 'Give the camera a name.'; }
      if (!body.source && !camera) { problems.source = 'Enter a webcam number, a stream address or a video file path.'; }
      if (!(body.inference_interval_ms >= 50 && body.inference_interval_ms <= 60000)) {
        problems.inference_interval_ms = 'Enter a whole number from 50 to 60000.';
      }
      if (!(body.fps_limit >= 1 && body.fps_limit <= 60)) { problems.fps_limit = 'Enter a whole number from 1 to 60.'; }
      if (zone.type) {
        var parsed = parsePoints(points.value);
        if (!parsed) { problems.zone = 'Write each point as x,y with values from 0 to 1, separated by semicolons.'; }
        else if (zone.type === 'line' && parsed.length !== 2) { problems.zone = 'A crossing line needs exactly 2 points.'; }
        else if (zone.type === 'polygon' && parsed.length < 3) { problems.zone = 'A zone needs at least 3 corners.'; }
        else { body.zone = { type: zone.type, points: parsed, direction: zone.type === 'line' ? direction.value : 'any' }; }
      }
      if (password.value) { body.password = password.value; }
      if (clearPassword && clearPassword.input.checked && !password.value) { body.clear_password = true; }
      if (Object.keys(problems).length) { showErrors(problems, ''); return; }

      showErrors({}, '');
      S.dialog.busy(true);
      var request = camera
        ? S.api('/api/cameras/' + encodeURIComponent(camera.camera_id), { method: 'PUT', body: body })
        : S.api('/api/cameras', { method: 'POST', body: body });
      request.then(function (result) {
        password.value = '';
        S.dialog.close();
        S.toast(camera ? 'Changes to \u201c' + result.camera.name + '\u201d saved.' : 'Camera \u201c' + result.camera.name + '\u201d added.', 'success');
        loadAdmin();
      }).catch(function (error) {
        S.dialog.busy(false);
        showErrors(error.fields || {}, error.code === 'validation' ? '' : error.message);
      });
    }

    var body = el('div', { 'class': 'form' },
      el('div', { 'class': 'form-grid' },
        field('name', 'Name', name),
        field('role', 'Role', role),
        field('source', 'Source', source,
          'A webcam number, a stream address (rtsp, rtsps, rtmp, http or https) or a video file on the monitoring computer.', true),
        field('password', 'Stream password', password,
          'Kept in the system keychain of the monitoring computer. It is never shown again or stored in this browser.'),
        field('location', 'Location', location, 'Optional, e.g. \u201cNorth gate\u201d.')),
      clearPassword ? clearPassword.node : null,
      el('fieldset', {}, el('legend', { text: 'Processing' }),
        el('div', { 'class': 'toolbar' }, enabled.node, ocr.node, boxes.node),
        el('div', { 'class': 'form-grid' },
          field('inference_interval_ms', 'Time between AI passes (ms)', interval),
          field('fps_limit', 'Frame-rate limit (fps)', fps))),
      el('fieldset', {}, el('legend', { text: 'Entry and exit detection' }),
        el('div', { 'class': 'form-grid' },
          field('zone_type', 'Line or zone', zoneType),
          field('direction', 'Direction that counts', direction),
          field('zone', 'Points', points, 'x,y pairs as fractions of the picture (0 to 1), separated by semicolons.', true)),
        hint, picker.node),
      camera ? el('p', { 'class': 'muted', text: 'Camera ID: ' + camera.camera_id }) : null,
      formError);

    syncZone();
    S.dialog.open({
      title: camera ? 'Edit camera' : 'Add camera',
      wide: true,
      body: body,
      actions: [{ label: 'Cancel', run: S.dialog.close },
        { label: camera ? 'Save changes' : 'Add camera', kind: 'primary', submit: true, run: save }]
    });
    name.focus();
  }

  function setEnabled(camera, toggle) {
    toggle.disabled = true;
    S.api('/api/cameras/' + encodeURIComponent(camera.camera_id), { method: 'PUT', body: { enabled: toggle.checked } })
      .then(function () {
        S.toast('\u201c' + camera.name + '\u201d ' + (toggle.checked ? 'enabled.' : 'disabled.'), 'success');
        loadAdmin();
      }).catch(function (error) {
        toggle.checked = !toggle.checked;          // the change was not saved: show the real state again
        toggle.disabled = false;
        S.toast('Could not change \u201c' + camera.name + '\u201d: ' + error.message, 'alert');
      });
  }

  function removeCamera(camera) {
    S.dialog.confirm({
      title: 'Remove camera',
      message: 'Remove \u201c' + camera.name + '\u201d? Its settings and saved password are deleted. ' +
        'Vehicle history already recorded by this camera is kept.',
      confirmLabel: 'Remove camera', danger: true
    }).then(function (confirmed) {
      if (!confirmed) { return; }
      S.api('/api/cameras/' + encodeURIComponent(camera.camera_id), { method: 'DELETE' }).then(function () {
        S.toast('\u201c' + camera.name + '\u201d removed.', 'success');
        loadAdmin();
      }).catch(function (error) {
        S.toast('Could not remove \u201c' + camera.name + '\u201d: ' + error.message, 'alert');
        loadAdmin();
      });
    });
  }

  function adminBlocked(kind, title, detail, action) {
    admin.signature = '';
    S.$('cameraAdd').disabled = true;
    S.$('cameraTable').hidden = true;
    S.state(S.$('cameraTableState'));
    S.state(S.$('cameraAdminNotice'), kind, title, detail, action);
  }

  function renderAdmin(body) {
    admin.data = body;
    if (!body.available) {
      adminBlocked('empty', 'Camera management is not available here', body.reason);
      return;
    }
    S.$('cameraAdd').disabled = false;
    var notice = S.$('cameraAdminNotice');
    if (body.engine_running) { S.state(notice); }
    else {
      S.state(notice, 'empty', null, 'The Sentrix desktop app is not running its camera feeds on this computer. ' +
        'Cameras can still be set up here; they connect when the desktop app starts.');
      notice.classList.add('state-inline');
    }

    var signature = JSON.stringify(body.cameras.map(function (camera) {
      return [camera.camera_id, camera.name, camera.role, camera.source, camera.location, camera.enabled, camera.zone,
        camera.has_password, camera.status.state, camera.status.message];
    }));
    if (signature === admin.signature) { return; }       // nothing visible changed: keep focus where it is
    admin.signature = signature;

    var table = S.$('cameraTable');
    var rows = S.clear(table.tBodies[0]);
    table.hidden = !body.cameras.length;
    if (!body.cameras.length) {
      S.state(S.$('cameraTableState'), 'empty', 'No cameras yet',
        'Add a webcam, an IP camera stream or a video file. Cameras added here also appear in the desktop app.',
        { label: 'Add camera', run: function () { openCameraDialog(null); } });
      return;
    }
    S.state(S.$('cameraTableState'));
    body.cameras.forEach(function (camera) {
      var toggle = el('input', { type: 'checkbox', checked: camera.enabled, attrs: { 'aria-label': 'Enable ' + camera.name } });
      toggle.addEventListener('change', function () { setEnabled(camera, toggle); });
      var zone = zoneSummary(camera.zone);
      var message = camera.status.state === 'unknown' ? '' : camera.status.message;
      rows.appendChild(el('tr', {},
        el('td', { 'class': 'cell-text' }, el('strong', { text: camera.name }), zone ? el('span', { 'class': 'sub', text: zone }) : null),
        el('td', { text: camera.role_label }),
        el('td', { 'class': 'cell-text' }, camera.source_kind === 'webcam' ? 'Webcam ' + camera.source : camera.source,
          camera.has_password ? el('span', { 'class': 'sub', text: 'Password saved' }) : null),
        el('td', { 'class': 'cell-text', text: camera.location || '\u2014' }),
        el('td', {}, statusBadge(camera.status), message ? el('span', { 'class': 'sub', text: message }) : null),
        el('td', {}, el('label', { 'class': 'check' }, toggle)),
        el('td', { 'class': 'actions' },
          el('button', { type: 'button', 'class': 'icon-btn', title: 'Edit', attrs: { 'aria-label': 'Edit ' + camera.name },
            on: { click: function () { openCameraDialog(camera); } } }, S.icon('edit')),
          el('button', { type: 'button', 'class': 'icon-btn', title: 'Remove', attrs: { 'aria-label': 'Remove ' + camera.name },
            on: { click: function () { removeCamera(camera); } } }, S.icon('trash')))));
    });
  }

  function loadAdmin() {
    if (!admin.active) { return; }
    if (denied()) {
      adminBlocked('error', 'Camera management is not available on this device', DENIED_TEXT);
      return;
    }
    var id = ++admin.requestId;
    S.api('/api/cameras').then(function (body) {
      if (id !== admin.requestId || !admin.active) { return; }
      admin.loaded = true;
      renderAdmin(body);
    }).catch(function (error) {
      if (id !== admin.requestId || !admin.active || error.name === 'AbortError') { return; }
      if (error.code === 'local_only') {
        adminBlocked('error', 'Camera management is not available on this device', error.message);
      } else if (!admin.loaded && error.code !== 'auth_required') {
        adminBlocked();
        S.showError(S.$('cameraAdminNotice'), error, loadAdmin);
      }
    });
  }

  /** The camera table on the "Cameras & System" page (the page itself lives in app.js). */
  S.cameraAdmin = {
    show: function (fresh) {
      if (!admin.bound) {
        admin.bound = true;
        S.$('cameraAdd').addEventListener('click', function () { openCameraDialog(null); });
      }
      if (fresh) {
        admin.active = true;
        admin.loaded = false;
        admin.signature = '';
        S.$('cameraTable').hidden = true;
        S.state(S.$('cameraAdminNotice'));
        S.loading(S.$('cameraTableState'), 'Loading cameras\u2026');
        S.poll.every(5000, function () { if (!S.$('dialog').open) { loadAdmin(); } });
      }
      loadAdmin();
    },
    hide: function () {
      admin.active = false;
      admin.requestId++;
    }
  };
})();
