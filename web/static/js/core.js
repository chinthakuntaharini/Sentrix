/**
 * Sentrix dashboard core: DOM helpers, formatting, preferences, API client,
 * router, polling, banners, dialogs and toasts.
 *
 * Rendering rule: data from the server is only ever put into the page as text
 * (textContent / attributes), never as HTML, so a plate, reason or camera name
 * can never inject markup.
 */
(function () {
  'use strict';

  var S = window.Sentrix = { views: {}, access: null };

  // ------------------------------------------------------------------ DOM

  var SVG_NS = 'http://www.w3.org/2000/svg';
  var DIRECT = ['id', 'href', 'type', 'value', 'title', 'hidden', 'disabled', 'checked', 'placeholder',
    'src', 'alt', 'name', 'colSpan', 'scope', 'tabIndex', 'htmlFor', 'required', 'maxLength', 'selected',
    'min', 'max', 'step', 'autocomplete', 'loading', 'open'];

  function append(node, children) {
    children.forEach(function (child) {
      if (child === null || child === undefined || child === false) { return; }
      if (Array.isArray(child)) { append(node, child); return; }
      node.appendChild(child instanceof Node ? child : document.createTextNode(String(child)));
    });
  }

  /** Create an element. props: class, text, attrs{}, dataset{}, on{}, plus common DOM properties. */
  S.el = function (tag, props) {
    var node = document.createElement(tag);
    props = props || {};
    Object.keys(props).forEach(function (key) {
      var value = props[key];
      if (value === null || value === undefined) { return; }
      if (key === 'class') { node.className = value; }
      else if (key === 'text') { node.textContent = String(value); }
      else if (key === 'attrs') {
        Object.keys(value).forEach(function (name) {
          if (value[name] !== null && value[name] !== undefined && value[name] !== false) {
            node.setAttribute(name, value[name] === true ? '' : String(value[name]));
          }
        });
      }
      else if (key === 'dataset') { Object.keys(value).forEach(function (name) { node.dataset[name] = value[name]; }); }
      else if (key === 'on') { Object.keys(value).forEach(function (name) { node.addEventListener(name, value[name]); }); }
      else if (DIRECT.indexOf(key) !== -1) { node[key] = value; }
    });
    append(node, Array.prototype.slice.call(arguments, 2));
    return node;
  };

  S.svg = function (tag, attrs) {
    var node = document.createElementNS(SVG_NS, tag);
    Object.keys(attrs || {}).forEach(function (name) { node.setAttribute(name, String(attrs[name])); });
    append(node, Array.prototype.slice.call(arguments, 2));
    return node;
  };

  S.icon = function (name) {
    return S.svg('svg', { 'class': 'icon', 'aria-hidden': 'true' }, S.svg('use', { href: '#i-' + name }));
  };

  S.clear = function (node) { node.replaceChildren(); return node; };
  S.$ = function (id) { return document.getElementById(id); };

  /** Fill a `.state` box (loading / empty / error). Call with only the node to clear it. */
  S.state = function (node, kind, title, detail, action) {
    S.clear(node);
    node.classList.toggle('state-error', kind === 'error');
    node.hidden = !kind;
    if (kind) { node.dataset.kind = kind; } else { delete node.dataset.kind; }
    if (!kind) { return; }
    if (title) { node.appendChild(S.el('strong', { text: title })); }
    if (detail) { node.appendChild(S.el('span', { text: detail })); }
    if (action) {
      node.appendChild(S.el('div', {}, S.el('button', {
        type: 'button', 'class': 'btn btn-secondary btn-sm', text: action.label, on: { click: action.run }
      })));
    }
  };
  S.loading = function (node, text) { S.state(node, 'loading', null, text || 'Loading…'); };

  // ------------------------------------------------------------------ formatting

  var dateTimeFormat = new Intl.DateTimeFormat(undefined, {
    day: '2-digit', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false });
  var dateFormat = new Intl.DateTimeFormat(undefined, { day: '2-digit', month: 'short', year: 'numeric' });
  var timeFormat = new Intl.DateTimeFormat(undefined, { hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false });
  var shortDayFormat = new Intl.DateTimeFormat(undefined, { day: '2-digit', month: 'short' });

  function toDate(value) {
    if (value === null || value === undefined || value === '') { return null; }
    var date = typeof value === 'number' ? new Date(value * 1000) : new Date(value);
    return isNaN(date.getTime()) ? null : date;
  }

  S.fmt = {
    dateTime: function (value) { var d = toDate(value); return d ? dateTimeFormat.format(d) : '—'; },
    date: function (value) { var d = toDate(value); return d ? dateFormat.format(d) : '—'; },
    time: function (value) { var d = toDate(value); return d ? timeFormat.format(d) : '—'; },
    shortDay: function (value) { var d = toDate(value); return d ? shortDayFormat.format(d) : ''; },
    relative: function (value) {
      var d = toDate(value);
      if (!d) { return '—'; }
      var seconds = Math.round((Date.now() - d.getTime()) / 1000);
      if (seconds < 0) { return dateTimeFormat.format(d); }
      if (seconds < 60) { return 'Just now'; }
      if (seconds < 3600) { return Math.floor(seconds / 60) + ' min ago'; }
      if (seconds < 86400) { return Math.floor(seconds / 3600) + ' h ago'; }
      return dateFormat.format(d);
    },
    percent: function (value) {
      var n = Number(value);
      return value === null || value === undefined || isNaN(n) || n <= 0 ? '—' : Math.round(n * 100) + '%';
    },
    number: function (value) {
      var n = Number(value);
      return value === null || value === undefined || isNaN(n) ? '—' : n.toLocaleString();
    },
    title: function (value) {
      var text = String(value || '');
      return text ? text.charAt(0).toUpperCase() + text.slice(1) : '';
    },
    /** Value for a datetime-local input (local time) from an ISO string, and back. */
    toLocalInput: function (value) {
      var d = toDate(value);
      if (!d) { return ''; }
      var local = new Date(d.getTime() - d.getTimezoneOffset() * 60000);
      return local.toISOString().slice(0, 16);
    },
    fromLocalInput: function (value) {
      var d = value ? new Date(value) : null;
      return d && !isNaN(d.getTime()) ? d.toISOString() : '';
    }
  };

  S.normalisePlate = function (text) { return String(text || '').toUpperCase().replace(/[^A-Z0-9]/g, ''); };

  // ------------------------------------------------------------------ shared pieces

  S.badge = function (text, kind) {
    return S.el('span', { 'class': 'badge' + (kind ? ' badge-' + kind : ''), text: text });
  };

  var STATE_CODES = ('AN AP AR AS BR CG CH DD DL DN GA GJ HP HR JH JK KA KL LA LD MH ML MN MP MZ NL OD OR PB ' +
    'PY RJ SK TG TN TR TS UA UK UP WB').split(' ');

  /** Registration spacing: 'ts09ab1234' -> 'TS 09 AB 1234', '22BH1234AA' -> '22 BH 1234 AA'.
   *  Anything that is no Indian registration is shown as read (upper case); a trailing '?'
   *  (read, but not confirmed) is kept. */
  S.formatPlate = function (text) {
    var raw = String(text || '').trim();
    var unsure = /\?\s*$/.test(raw);
    var norm = S.normalisePlate(raw);
    var m = /^([A-Z]{2})(\d{1,2})([A-Z]{0,3})(\d{4})$/.exec(norm);
    var out;
    if (m && STATE_CODES.indexOf(m[1]) >= 0) {
      out = [m[1], m[2], m[3], m[4]].filter(Boolean).join(' ');
    } else if ((m = /^(\d{2})(BH)(\d{4})([A-Z]{1,2})$/.exec(norm))) {
      out = m.slice(1).join(' ');
    } else {
      out = raw.replace(/\?\s*$/, '').trim().toUpperCase();
    }
    return unsure ? out + ' ?' : out;
  };

  S.plate = function (text, large) {
    var value = String(text || '').trim();
    var norm = S.normalisePlate(value);
    if (!norm || norm === 'NOPLATE') { return S.el('span', { 'class': 'plate plate-none', text: 'No plate' }); }
    return S.el('span', { 'class': 'plate' + (large ? ' plate-lg' : ''), text: S.formatPlate(value) });
  };

  /** "Car · Honda City · white" from whichever of the attributes are really known. */
  S.vehicleText = function (row) {
    var parts = [];
    if (row.vehicle_type && row.has_vehicle_type !== false) { parts.push(S.fmt.title(row.vehicle_type)); }
    var known = row.has_make_model === undefined ? true : row.has_make_model;
    var makeModel = [row.make, row.model].filter(function (v) { return v && String(v).toLowerCase() !== 'unknown'; }).join(' ');
    if (known && makeModel) { parts.push(makeModel); }
    var colourKnown = row.has_color === undefined ? true : row.has_color;
    if (colourKnown && row.color && String(row.color).toLowerCase() !== 'unknown') { parts.push(String(row.color).toLowerCase()); }
    return parts.join(' · ') || '—';
  };

  S.statusBadges = function (row) {
    var box = S.el('span', { 'class': 'badges' });
    if (row.watchlist_hit || row.on_watchlist) { box.appendChild(S.badge('Watchlist', 'danger')); }
    if (row.is_known) { box.appendChild(S.badge('Known', 'success')); }
    else if (row.plate_norm !== '' && row.plate_number !== 'NO PLATE') { box.appendChild(S.badge('Visitor', 'neutral')); }
    if (row.is_demo) { box.appendChild(S.badge('Demo', 'warning')); }
    return box;
  };

  /** Make a table row act like a link (click, Enter, Space). */
  S.rowLink = function (row, go) {
    row.tabIndex = 0;
    row.addEventListener('click', function (event) {
      if (event.target.closest('button, a, input, select')) { return; }
      go();
    });
    row.addEventListener('keydown', function (event) {
      if ((event.key === 'Enter' || event.key === ' ') && event.target === row) { event.preventDefault(); go(); }
    });
    return row;
  };

  // ------------------------------------------------------------------ preferences

  var PREF_KEY = 'sentrix.prefs';
  var prefCache = null;
  // Display preferences only. Nothing sensitive (tokens, camera credentials) is ever stored here.
  S.prefs = {
    all: function () {
      if (prefCache) { return prefCache; }
      try { prefCache = JSON.parse(window.localStorage.getItem(PREF_KEY) || '{}') || {}; }
      catch (e) { prefCache = {}; }
      return prefCache;
    },
    get: function (key, fallback) {
      var value = this.all()[key];
      return value === undefined ? fallback : value;
    },
    set: function (key, value) {
      this.all()[key] = value;
      try { window.localStorage.setItem(PREF_KEY, JSON.stringify(prefCache)); } catch (e) { /* private mode */ }
    }
  };

  // ------------------------------------------------------------------ banners and data status

  var banners = {};
  S.banner = {
    set: function (id, kind, text, action) {
      var host = S.$('banners');
      var node = banners[id];
      var signature = kind + '|' + text + '|' + (action ? action.label : '');
      if (node && node.dataset.signature === signature) { return; }
      if (node) { node.remove(); }
      node = S.el('div', { 'class': 'banner banner-' + kind, dataset: { signature: signature } },
        S.icon(kind === 'info' ? 'info' : 'alert'),
        S.el('div', { 'class': 'banner-text', text: text }));
      if (action) {
        node.appendChild(S.el('button', { type: 'button', 'class': 'btn btn-secondary btn-sm', text: action.label,
          on: { click: action.run } }));
      }
      banners[id] = node;
      host.appendChild(node);
    },
    clear: function (id) {
      if (banners[id]) { banners[id].remove(); delete banners[id]; }
    }
  };

  var STATUS_TEXT = {
    connected: 'Live data', local: 'Local history', demo: 'Demonstration data',
    unavailable: 'Database unavailable', offline: 'Offline', loading: 'Checking data source'
  };
  var offline = false;

  function renderStatus() {
    var state = offline ? 'offline' : S.data.state;
    var pill = S.$('dataStatus');
    pill.dataset.state = state;
    pill.title = offline ? '' : (S.data.message || '');
    S.$('dataStatusText').textContent = STATUS_TEXT[state] || state;
  }

  S.data = {
    state: 'loading',
    message: '',
    recordLimit: null,
    limitReached: false,
    /** Reflect where the records in a response came from (every data response carries this). */
    update: function (body) {
      var db = body.database || {};
      var state = body.demo ? 'demo' : (db.state || 'connected');
      this.state = state;
      this.message = db.message || '';
      this.recordLimit = db.record_limit || null;
      // True when as many records were loaded as the server asks the database for:
      // more may be stored than are shown.
      this.limitReached = !!(db.record_limit && db.records_loaded >= db.record_limit && !body.demo);
      renderStatus();

      if (state === 'demo') {
        S.banner.set('data', 'warning',
          'Demonstration data is shown. These vehicles and alerts are samples, not real observations.',
          { label: 'Show real data', run: function () { S.setDemo(false); } });
      } else if (state === 'unavailable') {
        S.banner.set('data', 'danger',
          'The database cannot be reached, so no records are shown. ' + (db.message || ''));
      } else if (state === 'local') {
        S.banner.set('data', 'info', db.message || 'Showing the local history of this computer.');
      } else {
        S.banner.clear('data');
      }
    }
  };

  S.setDemo = function (on) {
    S.prefs.set('demo', !!on);
    var toggle = S.$('demoToggle');
    if (toggle) { toggle.checked = !!on; }
    S.router.refresh();
  };

  // ------------------------------------------------------------------ API client

  S.ApiError = function (status, code, message, fields) {
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
    this.message = message;
    this.fields = fields || {};
  };
  S.ApiError.prototype = Object.create(Error.prototype);

  var DEMO_PATHS = ['/api/overview', '/api/records', '/api/history', '/api/live-feed', '/api/analytics',
    '/api/known-vehicles', '/api/watchlist', '/api/vehicle/', '/api/map/'];
  var TZ_PATHS = ['/api/overview', '/api/analytics'];

  function startsWithAny(path, list) {
    return list.some(function (prefix) { return path.indexOf(prefix) === 0; });
  }

  function setOffline(value) {
    if (value === offline) { return; }
    offline = value;
    S.$('offlineBadge').hidden = !offline;
    if (offline) {
      S.banner.set('offline', 'danger', 'The server cannot be reached. Figures on screen may be out of date; ' +
        'they refresh automatically when the connection returns.');
    } else {
      S.banner.clear('offline');
    }
    renderStatus();
  }
  S.isOffline = function () { return offline; };

  /**
   * Call the backend. options: method, params{}, body (sent as JSON), signal.
   * Rejects with ApiError (status 0 / code 'offline' when the server cannot be reached).
   */
  S.api = function (path, options) {
    options = options || {};
    var url = new URL(path, window.location.origin);
    if (startsWithAny(url.pathname, DEMO_PATHS)) {
      url.searchParams.set('demo', S.prefs.get('demo', false) ? '1' : '0');
    }
    if (startsWithAny(url.pathname, TZ_PATHS)) {
      url.searchParams.set('tz', String(-new Date().getTimezoneOffset()));
    }
    Object.keys(options.params || {}).forEach(function (key) {
      var value = options.params[key];
      if (value !== undefined && value !== null && value !== '') { url.searchParams.set(key, value); }
    });
    var init = { method: options.method || 'GET', headers: { Accept: 'application/json' },
      credentials: 'same-origin', signal: options.signal };
    var payload = options.body !== undefined ? options.body : options.json;
    if (payload !== undefined) {
      init.headers['Content-Type'] = 'application/json';
      init.body = JSON.stringify(payload);
    }
    return window.fetch(url, init).then(function (response) {
      return response.json().catch(function () { return null; }).then(function (body) {
        if (response.status === 503 && body && body.code === 'offline') {
          setOffline(true);
          throw new S.ApiError(0, 'offline', body.message);
        }
        setOffline(false);
        if (!response.ok || (body && body.status === 'error')) {
          var error = new S.ApiError(response.status, (body && body.code) || 'error',
            (body && body.message) || 'The request failed (' + response.status + ').', body && body.fields);
          if (response.status === 401 && error.code === 'auth_required') { S.auth.required(); }
          throw error;
        }
        // Only responses built from the detection records describe the data source
        // (the watchlist reports its own database state, shown on its own page).
        if (body && body.database && body.database.source !== undefined) { S.data.update(body); }
        return body;
      });
    }, function (error) {
      if (error && error.name === 'AbortError') { throw error; }
      setOffline(true);
      throw new S.ApiError(0, 'offline', 'The server cannot be reached. Check the connection.');
    });
  };

  /** Describe an error for a `.state` box, with a retry button. */
  S.showError = function (node, error, retry) {
    if (error && error.name === 'AbortError') { return; }
    var offline = error && error.code === 'offline';
    S.state(node, 'error', offline ? 'No connection' : 'Something went wrong',
      (error && error.message) || 'Please try again.', retry ? { label: 'Try again', run: retry } : null);
  };

  // ------------------------------------------------------------------ access

  S.auth = {
    load: function () {
      return S.api('/api/session').then(function (body) {
        S.access = body.access;
        return body.access;
      });
    },
    blocked: function () { return !!(S.access && S.access.auth_required && !S.access.authenticated); },
    required: function () {
      if (S.access) { S.access.authenticated = false; S.access.auth_required = true; }
      if (S.router.current !== 'signin') { S.router.apply(); }
    }
  };

  // ------------------------------------------------------------------ polling

  var timers = [];
  S.poll = {
    /** Run fn every `ms` while this view is shown and the tab is visible. */
    every: function (ms, fn) {
      var timer = { ms: ms, fn: fn, id: window.setInterval(function () { if (!document.hidden) { fn(); } }, ms) };
      timers.push(timer);
      return timer;
    },
    stopAll: function () {
      timers.forEach(function (timer) { window.clearInterval(timer.id); });
      timers = [];
    },
    resume: function () { timers.forEach(function (timer) { timer.fn(); }); }
  };
  document.addEventListener('visibilitychange', function () { if (!document.hidden) { S.poll.resume(); } });
  window.addEventListener('online', function () {
    // One cheap request confirms the server is reachable again (clears the offline notice)
    S.api('/api/session').then(function () { S.poll.resume(); }, function () {});
  });

  // ------------------------------------------------------------------ router

  var TITLES = {};
  S.router = {
    current: null,
    params: {},
    parse: function () {
      var hash = window.location.hash.replace(/^#\/?/, '');
      var index = hash.indexOf('?');
      var name = index === -1 ? hash : hash.slice(0, index);
      var params = {};
      new URLSearchParams(index === -1 ? '' : hash.slice(index + 1)).forEach(function (value, key) { params[key] = value; });
      return { name: name || 'overview', params: params };
    },
    href: function (name, params) {
      var query = new URLSearchParams();
      Object.keys(params || {}).forEach(function (key) {
        var value = params[key];
        if (value !== undefined && value !== null && value !== '') { query.set(key, value); }
      });
      var text = query.toString();
      return '#/' + name + (text ? '?' + text : '');
    },
    go: function (name, params) { window.location.hash = this.href(name, params); },
    /** Change the address without adding a history entry, then re-render (used by filters). */
    replace: function (name, params) {
      window.history.replaceState(null, '', this.href(name, params));
      this.apply();
    },
    refresh: function () { this.apply(true); },
    apply: function (force) {
      var route = this.parse();
      var name = route.name;
      if (S.auth.blocked()) { name = 'signin'; }
      else if (!S.views[name] || name === 'signin') { name = 'overview'; }

      var changed = name !== this.current;
      if (changed || force) {
        var previous = S.views[this.current];
        S.poll.stopAll();
        if (previous && previous.hide) { previous.hide(); }
      }
      if (changed) {
        document.querySelectorAll('.view').forEach(function (section) { section.hidden = section.id !== 'view-' + name; });
        document.querySelectorAll('.nav a').forEach(function (link) {
          if (link.dataset.route === name) { link.setAttribute('aria-current', 'page'); }
          else { link.removeAttribute('aria-current'); }
        });
        var section = S.$('view-' + name);
        TITLES[name] = TITLES[name] || section.dataset.title;
        S.$('pageTitle').textContent = TITLES[name];
        S.$('pageGroup').textContent = section.dataset.group || '';     // which part of the app this is
        document.body.dataset.route = name;
        document.title = TITLES[name] + ' · Sentrix';
        S.nav.close();
        if (this.current) { window.scrollTo(0, 0); S.$('main').focus({ preventScroll: true }); }
        this.current = name;
      }
      this.params = route.params;
      if (S.views[name] && S.views[name].show) { S.views[name].show(route.params, changed || !!force); }
    }
  };

  // ------------------------------------------------------------------ navigation drawer (small screens)

  S.nav = {
    open: function () {
      S.$('sidebar').classList.add('is-open');
      S.$('scrim').hidden = false;
      S.$('menuButton').setAttribute('aria-expanded', 'true');
    },
    close: function () {
      S.$('sidebar').classList.remove('is-open');
      S.$('scrim').hidden = true;
      S.$('menuButton').setAttribute('aria-expanded', 'false');
    }
  };

  // ------------------------------------------------------------------ dialog

  var dialogSubmit = null;
  var dialogClosed = null;
  S.dialog = {
    /**
     * options: title, body (node), wide, actions [{label, kind, run, submit}], onClose.
     * An action with submit:true is also triggered by pressing Enter in the form.
     */
    open: function (options) {
      var dialog = S.$('dialog');
      S.$('dialogTitle').textContent = options.title;
      S.clear(S.$('dialogBody')).appendChild(options.body);
      var foot = S.clear(S.$('dialogFoot'));
      dialogSubmit = null;
      dialogClosed = options.onClose || null;
      (options.actions || []).forEach(function (action) {
        var button = S.el('button', {
          type: action.submit ? 'submit' : 'button',
          'class': 'btn btn-' + (action.kind || 'secondary'),
          text: action.label
        });
        if (action.submit) { dialogSubmit = action.run; }
        else { button.addEventListener('click', action.run); }
        foot.appendChild(button);
      });
      dialog.classList.toggle('dialog-wide', !!options.wide);
      if (!dialog.open) { dialog.showModal(); }
    },
    close: function () {
      var dialog = S.$('dialog');
      if (!dialog.open) { return; }
      var callback = dialogClosed;
      dialogClosed = null;
      dialogSubmit = null;
      dialog.close();
      if (callback) { callback(); }
    },
    /** Disable the dialog's buttons while a request is running. */
    busy: function (busy) {
      S.$('dialogFoot').querySelectorAll('button').forEach(function (button) { button.disabled = !!busy; });
    },
    confirm: function (options) {
      return new Promise(function (resolve) {
        var settled = false;
        function finish(value) {
          if (!settled) { settled = true; resolve(value); }
          S.dialog.close();
        }
        S.dialog.open({
          title: options.title,
          body: S.el('p', { text: options.message }),
          onClose: function () { finish(false); },
          actions: [
            { label: 'Cancel', run: function () { finish(false); } },
            { label: options.confirmLabel || 'Confirm', kind: options.danger ? 'danger' : 'primary', submit: true,
              run: function () { finish(true); } }
          ]
        });
      });
    }
  };

  // ------------------------------------------------------------------ toasts

  S.toast = function (message, kind) {
    var host = S.$('toasts');
    var toast = S.el('div', { 'class': 'toast' + (kind ? ' toast-' + kind : '') },
      S.icon(kind === 'alert' ? 'alert' : (kind === 'success' ? 'check' : 'info')),
      S.el('span', { text: message }));
    var close = S.el('button', { type: 'button', 'class': 'icon-btn', attrs: { 'aria-label': 'Dismiss' } }, S.icon('close'));
    close.addEventListener('click', function () { toast.remove(); });
    toast.appendChild(close);
    host.appendChild(toast);
    while (host.children.length > 4) { host.firstElementChild.remove(); }
    window.setTimeout(function () { toast.remove(); }, kind === 'alert' ? 9000 : 5000);
  };

  // ------------------------------------------------------------------ wiring that every page needs

  S.initShell = function () {
    S.$('menuButton').addEventListener('click', function () {
      if (S.$('sidebar').classList.contains('is-open')) { S.nav.close(); } else { S.nav.open(); }
    });
    S.$('scrim').addEventListener('click', S.nav.close);
    document.addEventListener('keydown', function (event) {
      if (event.key === 'Escape' && S.$('sidebar').classList.contains('is-open')) { S.nav.close(); }
    });

    var dialog = S.$('dialog');
    S.$('dialogClose').addEventListener('click', S.dialog.close);
    S.$('dialogForm').addEventListener('submit', function (event) {
      event.preventDefault();
      if (dialogSubmit) { dialogSubmit(); }
    });
    dialog.addEventListener('close', function () {
      if (dialog.open) { return; }                 // already showing the next dialog
      var callback = dialogClosed;                 // still set when it was closed with the Escape key
      dialogClosed = null;
      dialogSubmit = null;
      S.clear(S.$('dialogBody'));                  // nothing typed into a dialog (e.g. a password) is kept
      S.clear(S.$('dialogFoot'));
      if (callback) { callback(); }
    });
    // A click on the backdrop closes the dialog - but not a drag that merely ends there
    // (selecting text in a field and letting go outside must not discard a form).
    var pressedOnBackdrop = false;
    dialog.addEventListener('mousedown', function (event) { pressedOnBackdrop = event.target === dialog; });
    dialog.addEventListener('click', function (event) {
      if (event.target === dialog && pressedOnBackdrop) { S.dialog.close(); }
    });

    S.$('quickSearch').addEventListener('submit', function (event) {
      event.preventDefault();
      var input = S.$('quickSearchInput');
      var plate = S.normalisePlate(input.value);
      if (plate.length >= 2) {
        input.value = '';
        input.blur();
        S.router.go('history', { plate: plate });
      }
    });

    window.addEventListener('hashchange', function () { S.router.apply(); });
    window.addEventListener('offline', function () { setOffline(true); });
  };
})();
