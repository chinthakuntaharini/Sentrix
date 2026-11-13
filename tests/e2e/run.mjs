#!/usr/bin/env node
/**
 * Browser tests for the Sentrix dashboard.
 *
 *   node tests/e2e/run.mjs --browser <chrome or edge> --python <python> [--shots <folder>] [--only <text>]
 *
 * No packages are needed: Chrome/Edge is driven through its DevTools protocol with
 * the WebSocket and fetch that are built into Node 22+. The site under test is
 * tests/web_e2e_server.py (fixtures only; see that file), which this script starts,
 * stops and restarts itself - stopping it is how "the server is unreachable" is tested.
 *
 * Prints one JSON line with the results as its last line of output.
 */
import { spawn } from 'node:child_process';
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { createServer } from 'node:net';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const ARGS = {};
process.argv.slice(2).forEach((arg, index, all) => { if (arg.startsWith('--')) { ARGS[arg.slice(2)] = all[index + 1]; } });
const REPO = resolve(dirname(fileURLToPath(import.meta.url)), '..', '..');
const SHOTS = ARGS.shots ? resolve(ARGS.shots) : null;
if (SHOTS) { mkdirSync(SHOTS, { recursive: true }); }
const sleep = (ms) => new Promise((done) => setTimeout(done, ms));
const js = (value) => JSON.stringify(value);

function assert(condition, message) { if (!condition) { throw new Error(message); } }

function equal(actual, expected, message) {
  assert(js(actual) === js(expected), `${message}: expected ${js(expected)}, got ${js(actual)}`);
}

// ------------------------------------------------------------------ site under test
let PORT = 0;
let BASE = '';
let server = null;

function freePort() {
  return new Promise((done, fail) => {
    const probe = createServer();
    probe.on('error', fail);
    probe.listen(0, '127.0.0.1', () => { const { port } = probe.address(); probe.close(() => done(port)); });
  });
}

async function startServer() {
  let output = '';
  server = spawn(ARGS.python || 'python', ['-m', 'tests.web_e2e_server', String(PORT)],
    { cwd: REPO, stdio: ['ignore', 'pipe', 'pipe'], env: { ...process.env, PYTHONUNBUFFERED: '1' } });
  server.stdout.on('data', (chunk) => { output += chunk; });
  server.stderr.on('data', (chunk) => { output += chunk; });
  const child = server;
  child.exited = new Promise((done) => child.on('exit', done));
  for (let i = 0; i < 240; i++) {
    if (child.exitCode !== null) { throw new Error('The test site stopped while starting:\n' + output.slice(-3000)); }
    try { if ((await fetch(BASE + '/api/health')).ok) { return; } } catch { /* not listening yet */ }
    await sleep(250);
  }
  throw new Error('The test site did not start:\n' + output.slice(-3000));
}

async function stopServer() {
  if (!server) { return; }
  const child = server;
  server = null;
  try { await fetch(BASE + '/__test__/shutdown', { method: 'POST' }); } catch { /* already gone */ }
  await Promise.race([child.exited, sleep(8000)]);
  if (child.exitCode === null) { child.kill(); }
}

async function control(name, body = {}) {
  const response = await fetch(`${BASE}/__test__/${name}`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: js(body) });
  assert(response.ok, `test switch ${name} failed (${response.status})`);
  return response.json();
}
const siteState = async () => (await fetch(BASE + '/__test__/state')).json();
const apiGet = async (path, init) => {             // the body is always read, so no connection is left half-open
  const response = await fetch(BASE + path, init);
  const body = await response.text();
  return { status: response.status, headers: response.headers, text: async () => body };
};

// ------------------------------------------------------------------ browser (DevTools protocol)
class Browser {
  static async launch(executable) {
    const profile = mkdtempSync(join(tmpdir(), 'sentrix-e2e-'));
    const child = spawn(executable, ['--headless=new', '--remote-debugging-port=0', `--user-data-dir=${profile}`,
      '--no-first-run', '--no-default-browser-check', '--disable-extensions', '--mute-audio', '--hide-scrollbars',
      '--disable-background-timer-throttling', '--disable-renderer-backgrounding', '--disable-backgrounding-occluded-windows',
      '--window-size=1440,900', 'about:blank'], { stdio: ['ignore', 'ignore', 'pipe'] });
    const address = await new Promise((done, fail) => {
      let text = '';
      const timer = setTimeout(() => fail(new Error('The browser did not start: ' + text.slice(0, 400))), 30000);
      child.stderr.on('data', (chunk) => {
        text += chunk;
        const found = /DevTools listening on (ws:\/\/\S+)/.exec(text);
        if (found) { clearTimeout(timer); done(found[1]); }
      });
      child.on('exit', (code) => { clearTimeout(timer); fail(new Error('The browser exited at once (code ' + code + ')')); });
    });
    const socket = new WebSocket(address);
    await new Promise((done, fail) => { socket.addEventListener('open', done); socket.addEventListener('error', fail); });
    return new Browser(child, socket, profile);
  }
  constructor(child, socket, profile) {
    this.child = child; this.socket = socket; this.profile = profile;
    this.nextId = 0; this.pending = new Map(); this.listeners = [];
    socket.addEventListener('message', (event) => {
      const message = JSON.parse(event.data);
      if (message.id) {
        const waiting = this.pending.get(message.id);
        this.pending.delete(message.id);
        if (!waiting) { return; }
        if (message.error) { waiting.fail(new Error(`${waiting.method}: ${message.error.message}`)); } else { waiting.done(message.result); }
      } else {
        this.listeners.forEach((listener) => listener(message));
      }
    });
  }
  send(method, params = {}, sessionId) {
    const id = ++this.nextId;
    return new Promise((done, fail) => {
      this.pending.set(id, { done, fail, method });
      this.socket.send(js({ id, method, params, sessionId }));
    });
  }
  async close() {
    try { await this.send('Browser.close'); } catch { /* ignore */ }
    await sleep(500);
    try { this.child.kill(); } catch { /* ignore */ }
    for (let i = 0; i < 10; i++) {
      try { rmSync(this.profile, { recursive: true, force: true }); break; } catch { await sleep(300); }
    }
  }
}

class Page {
  static async open(browser) {
    const { targetId } = await browser.send('Target.createTarget', { url: 'about:blank' });
    const { sessionId } = await browser.send('Target.attachToTarget', { targetId, flatten: true });
    const page = new Page(browser, sessionId);
    for (const domain of ['Page', 'Runtime', 'Network', 'Log']) { await page.send(domain + '.enable'); }
    await page.send('Emulation.setFocusEmulationEnabled', { enabled: true });
    await page.viewport(1440, 900);
    return page;
  }
  constructor(browser, sessionId) {
    this.browser = browser; this.sessionId = sessionId;
    this.problems = [];                    // script errors and security-policy violations
    this.requests = new Map();             // requests in flight
    this.urls = [];                        // every request made (cleared by tests that count)
    this.snapshotPeak = 0;
    this.loads = 0;
    browser.listeners.push((message) => { if (message.sessionId === sessionId) { this.onEvent(message.method, message.params); } });
  }
  onEvent(method, params) {
    if (method === 'Runtime.exceptionThrown') {
      const detail = params.exceptionDetails;
      this.problems.push('exception: ' + ((detail.exception && detail.exception.description) || detail.text));
    } else if (method === 'Runtime.consoleAPICalled' && params.type === 'error') {
      this.problems.push('console.error: ' + params.args.map((a) => a.value || a.description || '').join(' '));
    } else if (method === 'Log.entryAdded') {
      const entry = params.entry;
      // Failed requests are expected in the negative tests; policy violations never are
      if (entry.source === 'security' || /Content Security Policy|Refused to/i.test(entry.text)) {
        this.problems.push('browser: ' + entry.text);
      }
    } else if (method === 'Network.requestWillBeSent') {
      this.requests.set(params.requestId, params.request.url);
      this.urls.push(params.request.url);
      const snapshots = [...this.requests.values()].filter((url) => url.includes('/snapshot')).length;
      this.snapshotPeak = Math.max(this.snapshotPeak, snapshots);
    } else if (method === 'Network.loadingFinished' || method === 'Network.loadingFailed') {
      this.requests.delete(params.requestId);
    } else if (method === 'Page.loadEventFired') {
      this.loads++;
    }
  }
  send(method, params = {}) { return this.browser.send(method, params, this.sessionId); }
  async eval(expression) {
    const result = await this.send('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true, userGesture: true });
    if (result.exceptionDetails) {
      const detail = result.exceptionDetails;
      throw new Error('In page: ' + ((detail.exception && detail.exception.description) || detail.text) + '\n  ' + expression.slice(0, 200));
    }
    return result.result.value;
  }
  async waitFor(expression, what, timeout = 10000) {
    const end = Date.now() + timeout;
    let last;
    while (Date.now() < end) {
      try { last = await this.eval(expression); if (last) { return last; } } catch (error) { last = error.message; }
      await sleep(100);
    }
    throw new Error(`Timed out waiting for ${what || expression}` + (typeof last === 'string' ? ` (${last.slice(0, 160)})` : ''));
  }
  async goto(url) {
    const before = this.loads;
    await this.send('Page.navigate', { url });
    const end = Date.now() + 20000;
    while (this.loads === before && Date.now() < end) { await sleep(50); }
  }
  async reload() {
    const before = this.loads;
    await this.send('Page.reload');
    const end = Date.now() + 20000;
    while (this.loads === before && Date.now() < end) { await sleep(50); }
  }
  viewport(width, height, mobile = false) {
    this.size = { width, height };
    return this.send('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: 1, mobile });
  }
  async point(selector, fx = 0.5, fy = 0.5) {
    const box = await this.eval(`(() => {
      const el = document.querySelector(${js(selector)});
      if (!el) { return null; }
      el.scrollIntoView({ block: 'center', inline: 'center' });
      const r = el.getBoundingClientRect();
      return { x: r.left + r.width * ${fx}, y: r.top + r.height * ${fy}, w: r.width, h: r.height };
    })()`);
    assert(box, 'No such element: ' + selector);
    assert(box.w > 0 && box.h > 0, 'Element is not visible: ' + selector);
    return box;
  }
  /** A real mouse click, so an element hidden behind something else is not "clicked". */
  async click(selector, fx = 0.5, fy = 0.5) {
    const { x, y } = await this.point(selector, fx, fy);
    const hit = await this.eval(`(() => {
      const target = document.querySelector(${js(selector)});
      const top = document.elementFromPoint(${x}, ${y});
      return !!top && (target === top || target.contains(top) || top.contains(target));
    })()`);
    assert(hit, 'Something covers the element: ' + selector);
    for (const type of ['mousePressed', 'mouseReleased']) {
      await this.send('Input.dispatchMouseEvent', { type, x, y, button: 'left', clickCount: 1 });
    }
  }
  async type(selector, text) {
    await this.eval(`(() => { const el = document.querySelector(${js(selector)}); el.focus(); el.value = '';
      el.dispatchEvent(new Event('input', { bubbles: true })); })()`);
    if (text) { await this.send('Input.insertText', { text }); }
  }
  select(selector, value) {
    return this.eval(`(() => { const el = document.querySelector(${js(selector)}); el.value = ${js(value)};
      el.dispatchEvent(new Event('change', { bubbles: true })); return el.value; })()`);
  }
  async press(key) {
    const codes = { Enter: 13, Escape: 27, Tab: 9, ' ': 32 };
    const base = { key, code: key === ' ' ? 'Space' : key, windowsVirtualKeyCode: codes[key], nativeVirtualKeyCode: codes[key] };
    await this.send('Input.dispatchKeyEvent', { type: 'keyDown', ...base, text: key === 'Enter' ? '\r' : (key === ' ' ? ' ' : undefined) });
    await this.send('Input.dispatchKeyEvent', { type: 'keyUp', ...base });
  }
  async shot(name, full = true) {
    if (!SHOTS) { return; }
    let params = { format: 'png' };
    if (full) {
      const height = await this.eval('Math.max(document.documentElement.scrollHeight, window.innerHeight)');
      params = { format: 'png', captureBeyondViewport: true, clip: { x: 0, y: 0, width: this.size.width, height: Math.min(height, 6000), scale: 1 } };
    }
    await this.eval('window.scrollTo(0, 0)');
    const { data } = await this.send('Page.captureScreenshot', params);
    writeFileSync(join(SHOTS, name + '.png'), Buffer.from(data, 'base64'));
  }
  // -- small readers ---------------------------------------------------
  text(selector) { return this.eval(`((document.querySelector(${js(selector)}) || {}).textContent || '').replace(/\\s+/g, ' ').trim()`); }
  texts(selector) { return this.eval(`[...document.querySelectorAll(${js(selector)})].map((el) => el.textContent.replace(/\\s+/g, ' ').trim())`); }
  count(selector) { return this.eval(`document.querySelectorAll(${js(selector)}).length`); }
  shown(selector) { return this.eval(`(() => { const el = document.querySelector(${js(selector)}); return !!el && el.getClientRects().length > 0; })()`); }
  hash() { return this.eval('location.hash'); }
}

// ------------------------------------------------------------------ helpers shared by the scenarios
let page;
const VIEW = (name) => `!document.querySelector('#view-${name}').hidden`;
const loadedImages = (scope) => `[...document.querySelectorAll(${js(scope + ' img')})].filter((img) => !img.hidden && img.naturalWidth > 0).length`;

async function open(route) {
  await page.goto(BASE + '/' + (route || ''));
  await page.waitFor(`window.Sentrix && window.Sentrix.router.current`, 'the app to start');
}

async function go(route, ready, what) {
  await page.eval(`location.hash = ${js(route)}`);
  await page.waitFor(ready, what || route);
}
const toastText = () => page.texts('#toasts .toast');
const waitToast = (part, timeout) => page.waitFor(
  `[...document.querySelectorAll('#toasts .toast')].some((t) => t.textContent.includes(${js(part)}))`, `a notice containing "${part}"`, timeout);
const clearToasts = () => page.eval(`document.querySelectorAll('#toasts .toast').forEach((t) => t.remove())`);
const bannerText = () => page.text('#banners');
const noOverflow = async (label) => {
  const sizes = await page.eval('[document.documentElement.scrollWidth, document.documentElement.clientWidth]');
  if (sizes[0] <= sizes[1] + 1) { return; }
  const culprits = await page.eval(`[...document.querySelectorAll("body *")].filter((el) => !el.closest(".table-wrap") && el.getBoundingClientRect().right > document.documentElement.clientWidth + 1)
    .slice(0, 4).map((el) => el.tagName.toLowerCase() + (el.id ? '#' + el.id : '') + (el.className && el.className.baseVal === undefined ? '.' + el.className : ''))`);
  assert(false, `${label}: the page scrolls sideways (${sizes[0]} > ${sizes[1]}; ${culprits.join(', ')})`);
};
const noScriptInjection = async (label) => {
  equal(await page.eval('typeof window.__xss'), 'undefined', `${label}: markup from the data was executed`);
};
/** Problems a screen-reader or keyboard user would hit on the page as it is now. */

const A11Y = `(() => {
  const visible = (el) => el.getClientRects().length > 0;
  const named = (el) => (el.getAttribute('aria-label') || el.textContent || el.title || '').trim().length > 0;
  const problems = [];
  document.querySelectorAll('img').forEach((img) => { if (!img.hasAttribute('alt')) { problems.push('img without alt'); } });
  document.querySelectorAll('button, a[href]').forEach((el) => { if (visible(el) && !named(el)) { problems.push('unnamed ' + el.tagName + ' ' + el.className); } });
  document.querySelectorAll('input, select, textarea').forEach((el) => {
    if (!visible(el)) { return; }
    const labelled = el.closest('label') || el.getAttribute('aria-label') || (el.id && document.querySelector('label[for="' + el.id + '"]'));
    if (!labelled) { problems.push('unlabelled ' + el.tagName + '#' + el.id); }
  });
  const ids = {};
  document.querySelectorAll('[id]').forEach((el) => { ids[el.id] = (ids[el.id] || 0) + 1; });
  Object.keys(ids).forEach((id) => { if (ids[id] > 1) { problems.push('duplicate id ' + id); } });
  if ([...document.querySelectorAll('h1')].filter(visible).length !== 1) { problems.push('not exactly one h1'); }
  if (!document.documentElement.lang) { problems.push('no page language'); }
  if (!document.querySelector('main')) { problems.push('no main landmark'); }
  return problems;
})()`;
const accessible = async (label) => equal(await page.eval(A11Y), [], `${label}: accessibility`);

// ------------------------------------------------------------------ scenarios
const scenarios = [];
const scenario = (name, run) => scenarios.push({ name, run });

scenario('navigation: eight sections, no page reloads, back button', async () => {
  await open();
  await page.waitFor(`${VIEW('overview')} && document.querySelector('#kpiTotal').textContent.trim() === '43'`, 'the overview figures');
  equal(await page.count('.nav a'), 8, 'navigation entries');
  await page.eval('window.__marker = 42');
  const sections = [['cameras', 'Live Cameras'], ['map', 'Site Map'], ['records', 'Vehicle Records'], ['history', 'Vehicle History'],
    ['analytics', 'Analytics'], ['watchlist', 'Watchlist & Alerts'], ['settings', 'Cameras & System'], ['overview', 'Overview']];
  for (const [route, title] of sections) {
    await page.click(`.nav a[data-route="${route}"]`);
    await page.waitFor(VIEW(route), `the ${route} section`);
    equal(await page.eval(`[...document.querySelectorAll('.view')].filter((v) => !v.hidden).map((v) => v.id)`), ['view-' + route], 'visible sections');
    equal(await page.text('#pageTitle'), title, 'page title');
    equal(await page.eval(`document.querySelector('.nav a[aria-current="page"]').dataset.route`), route, 'current navigation entry');
    assert((await page.eval('document.title')).startsWith(title), 'document title follows the section');
    await accessible(route);
  }
  equal(await page.eval('window.__marker'), 42, 'the page was reloaded while navigating');
  await page.eval('history.back()');
  await page.waitFor(VIEW('settings'), 'the back button');
  await go('#/does-not-exist', VIEW('overview'), 'an unknown address falling back to the overview');
  await page.type('#quickSearchInput', 'ka 02 mn 1826');
  await page.press('Enter');
  await page.waitFor(`${VIEW('history')} && document.querySelector('#historyTimeline').children.length === 2`, 'the quick search opening a history');
});

scenario('overview: figures and recent activity come from the backend', async () => {
  await open('#/overview');
  await page.waitFor(`document.querySelector('#recentTable tbody').children.length === 12`, 'recent activity');
  const api = await page.eval(`fetch('/api/overview?demo=0&tz=' + (-new Date().getTimezoneOffset())).then((r) => r.json())`);
  equal(await page.text('#kpiTotal'), String(api.summary.total_detections), 'total detections');
  equal(await page.text('#kpiPlates'), String(api.summary.unique_plates), 'unique plates');
  equal(await page.text('#kpiKnown'), String(api.summary.known_residents), 'known vehicles');
  equal(await page.text('#kpiVisitors'), String(api.summary.visitors), 'visitors');
  equal(await page.text('#kpiAlerts'), String(api.summary.watchlist_alerts), 'watchlist alerts');
  equal(await page.text('#kpiCameras'), '18 / 19', 'cameras online');
  equal(await page.text('#kpiCamerasNote'), '1 disconnected', 'disconnected cameras');
  const first = await page.text('#recentTable tbody tr');
  const newest = api.recent[0];
  // Plates are shown in registration spacing (RJ 14 CA 7744): compare without spaces.
  assert(first.replace(/\s/g, '').includes(newest.plate_number.replace(/\s/g, '')) && first.includes(newest.camera_source),
    'newest detection is listed first: ' + first);
  assert(first.includes(Math.round(newest.plate_confidence * 100) + '%'), 'OCR confidence is shown: ' + first);
  equal(await page.count('#overviewAlerts li'), api.recent_alerts.length, 'recent watchlist alerts');
  assert((await page.text('#overviewPeak')).includes(api.summary.peak_hour), 'peak hour');
  equal(await page.count('#overviewHourly rect.bar'), api.hourly_density.counts.filter((c) => c > 0).length, 'hourly bars');
  equal(await page.count('#overviewStates button.bar-row'), api.state_distribution.length, 'state rows');
  equal(await page.count('#overviewTypes .bar-row'), api.vehicle_types.length, 'vehicle type rows');
  // Hostile text in a record is shown as text
  const hostile = await page.eval(`[...document.querySelectorAll('#recentTable tbody tr')].find((r) => r.textContent.includes('XS55XS5555')).textContent`);
  assert(hostile.includes('<img src=x') && hostile.includes('<svg onload'), 'the hostile make and camera name are shown literally');
  await noScriptInjection('overview');
  // A record without make/model shows no invented ones
  const truck = await page.eval(`[...document.querySelectorAll('#recentTable tbody tr')].find((r) => r.textContent.includes('TS 09 FA 4040')).children[2].textContent`);
  equal(truck, 'Truck · red', 'no placeholder make or model');
  await page.shot('desktop-overview');
  await page.click('#overviewStates button.bar-row');
  await page.waitFor(`${VIEW('records')} && location.hash.includes('state=')`, 'a state row opening its vehicles');
});

scenario('records: search, filters, sorting, paging, deep links, row opens history', async () => {
  await open('#/records');
  const rows = `document.querySelector('#recordsTable tbody').children.length`;
  await page.waitFor(`${rows} === 25`, 'the first page of vehicles');
  equal(await page.text('#recordsCount'), '1–25 of 37 vehicles', 'count');
  equal(await page.text('#recordsPager span'), 'Page 1 of 2', 'pager');
  await page.shot('desktop-records');
  await page.click('#recordsPager button[aria-label="Next page"]');
  await page.waitFor(`${rows} === 12`, 'the second page');
  assert((await page.hash()).includes('page=2'), 'the page number is in the address');
  await page.click('#recordsPager button[aria-label="Previous page"]');
  await page.waitFor(`${rows} === 25`, 'the first page again');
  await page.type('#recordSearch', 'ka 02');
  await page.waitFor(`${rows} === 1`, 'a partial plate search');
  assert((await page.text('#recordsTable tbody tr')).includes('KA 02 MN 1826'), 'the plate found by a partial search');
  await page.type('#recordSearch', 'creta');
  await page.waitFor(`${rows} === 15`, 'a model search');
  await page.type('#recordSearch', 'no such vehicle');
  await page.waitFor(`document.querySelector('#recordsState').textContent.includes('No matching vehicles')`, 'the empty state');
  await page.click('#recordsState button');
  await page.waitFor(`${rows} === 25`, 'the filters being cleared');
  equal(await page.eval(`[...document.querySelector('#recordType').options].map((o) => o.value)`), ['', 'car', 'motorcycle', 'suv', 'truck'], 'type filter options');
  await page.select('#recordType', 'truck');
  await page.waitFor(`${rows} === 1 && location.hash.includes('type=truck')`, 'the type filter');
  await page.select('#recordType', '');
  await page.select('#recordStatus', 'watchlist');
  await page.waitFor(`${rows} === 1 && document.querySelector('#recordsTable tbody tr').textContent.includes('HR 26 DQ 5511')`, 'the watchlist filter');
  assert((await page.text('#recordsTable tbody tr')).includes('Watchlist'), 'watchlist status badge');
  await page.select('#recordStatus', 'known');
  await page.waitFor(`${rows} === 1 && document.querySelector('#recordsTable tbody tr').textContent.includes('MH 12 DE 1433')`, 'the known-vehicle filter');
  await page.click('#recordReset');
  await page.waitFor(`${rows} === 25 && location.hash === '#/records'`, 'reset');
  await page.select('#recordCamera', 'Parking Area');
  await page.waitFor(`${rows} > 0 && ${rows} < 25`, 'the camera filter');
  await page.select('#recordState', 'MH');
  await page.waitFor(`${rows} === 0 || document.querySelector('#recordsState').textContent.length > 0`, 'combined filters');
  await page.click('#recordReset');
  await page.waitFor(`${rows} === 25`, 'reset');
  await page.eval(`[...document.querySelectorAll('#recordsTable thead .th-sort')].find((b) => b.textContent === 'Plate').click()`);
  await page.waitFor(`location.hash.includes('sort=plate_number')`, 'sorting by plate');
  await page.waitFor(`document.querySelector('#recordsTable thead th[aria-sort="ascending"]')`, 'the sort indicator');
  const plates = await page.texts('#recordsTable tbody tr td:first-child .plate');
  equal(plates, [...plates].sort((a, b) => a.toLowerCase() < b.toLowerCase() ? -1 : 1), 'plates in ascending order');
  await page.eval(`[...document.querySelectorAll('#recordsTable thead .th-sort')].find((b) => b.textContent === 'Plate').click()`);
  await page.waitFor(`document.querySelector('#recordsTable thead th[aria-sort="descending"]')`, 'reversing the order');
  await page.click('#recordView button[data-view="detections"]');
  await page.waitFor(`document.querySelector('#recordsCount').textContent === '1–25 of 43 detections'`, 'the detections view');
  equal((await page.texts('#recordsTable thead th')).filter((t) => t !== 'Actions' && t !== ''), ['Time', 'Plate', 'Vehicle', 'State', 'Camera', 'OCR confidence', 'Status'], 'detection columns');
  await noScriptInjection('records');
  await accessible('records');
  await open('#/records?status=watchlist&view=detections');
  await page.waitFor(`${rows} === 2`, 'filters restored from the address');
  equal(await page.eval(`document.querySelector('#recordStatus').value`), 'watchlist', 'status filter restored');
  await page.eval(`document.querySelector('#recordsTable tbody tr').focus()`);
  await page.press('Enter');
  await page.waitFor(`${VIEW('history')} && document.querySelector('#historyPlate').value === 'HR26DQ5511'`, 'a row opening the vehicle history');
});

scenario('records: snapshot preview with vehicle details, select several and delete them', async () => {
  await open('#/records?view=detections');
  const rows = `document.querySelector('#recordsTable tbody').children.length`;
  await page.waitFor(`${rows} === 25`, 'the detections');
  await page.eval(`document.querySelector('#recordsTable tbody tr .thumb-snapshot-btn').click()`);
  await page.waitFor(`document.querySelector('#dialog').open && !!document.querySelector('#dialog .snapshot-preview .facts')`, 'the snapshot preview');
  const facts = await page.text('#dialog .snapshot-preview .facts');
  for (const part of ['Number plate', 'Entered', 'Camera', 'State']) {
    assert(facts.includes(part), `the preview shows "${part}": ` + facts);
  }
  await page.shot('desktop-snapshot-preview', false);
  await page.click('#dialogFoot button:not([type="submit"]):last-child');
  await page.waitFor(`!document.querySelector('#dialog').open`, 'the preview closing');

  const total = Number((await page.text('#recordsCount')).match(/of (\d+)/)[1]);
  assert(await page.eval(`document.querySelector('#recordDeleteSelected').hidden`), 'nothing selected yet');
  await page.eval(`[...document.querySelectorAll('#recordsTable tbody .row-select')].slice(0, 3).forEach((b) => b.click())`);
  await page.waitFor(`!document.querySelector('#recordDeleteSelected').hidden && document.querySelector('#recordSelectedCount').textContent === '3'`, 'three rows selected');
  await page.shot('desktop-records-selected');
  await page.click('#recordDeleteSelected');
  await page.waitFor(`document.querySelector('#dialog').open`, 'the delete confirmation');
  await page.type('#dialogBody input[type="password"]', '9933');
  await page.click('#dialogFoot button[type="submit"]');
  await page.waitFor(`!document.querySelector('#dialog').open && document.querySelector('#recordDeleteSelected').hidden`, 'the deletion');
  await page.waitFor(`document.querySelector('#recordsCount').textContent.includes('of ${total - 3} ')`, 'three fewer detections');
});

scenario('history: timeline, filters, suggestions, events, evidence, watchlist button', async () => {
  await open('#/history');
  await page.waitFor(`document.querySelector('#historyState').textContent.includes('Look up a vehicle')`, 'the empty history page');
  await page.type('#historyPlate', 'mh 12 de 1433');
  equal(await page.text('#historyPlateHint'), 'Registration: Maharashtra', 'state hint while typing');
  await page.press('Enter');
  const items = `document.querySelector('#historyTimeline').children.length`;
  await page.waitFor(`!document.querySelector('#historyResult').hidden && ${items} === 4`, 'the timeline');
  assert((await page.hash()).includes('plate=MH12DE1433'), 'the plate is in the address');
  const summary = await page.text('#historySummary');
  for (const part of ['MH 12 DE 1433', 'MH · Maharashtra', 'Known vehicle', 'First seen', 'Longest run of days', 'not the route']) {
    assert(summary.includes(part), `summary mentions "${part}"`);
  }
  equal(await page.texts('#historySummary .sequence strong'), ['Gate 1', 'Exit Gate'], 'order of cameras');
  equal(await page.texts('#historyTimeline .tl-title .camera'), ['Gate 1', 'Gate 1', 'Gate 1', 'Exit Gate'], 'chronological order');
  equal(await page.texts('#historyTimeline .tl-title .badge'), Array(4).fill('Plate text match'), 'old records are not called confirmed');
  await page.shot('desktop-history');
  await page.select('#historyCamera', 'Exit Gate');
  await page.waitFor(`${items} === 1`, 'the camera filter');
  assert((await page.text('#historySummary')).includes('1 of 4 entries are shown'), 'the filter is announced');
  assert((await page.text('#historySummary')).includes('Known vehicle'), 'a filter does not change what is known about the vehicle');
  await page.select('#historyCamera', '');
  await page.waitFor(`${items} === 4`, 'the filter being cleared');
  await page.eval(`(() => { const el = document.querySelector('#historyFrom'); el.value = '2026-10-11T00:00'; el.dispatchEvent(new Event('change', { bubbles: true })); })()`);
  const expected = await page.eval(`fetch('/api/history?demo=0&plate=MH12DE1433&from=' + encodeURIComponent(new Date('2026-10-11T00:00').toISOString())).then((r) => r.json()).then((b) => b.timeline.length)`);
  assert(expected > 0 && expected < 4, 'the date filter fixture selects part of the history');
  await page.waitFor(`${items} === ${expected}`, 'the date filter');
  // A vehicle from the monitoring computer's own history: events, OCR readings, snapshots
  await go('#/history?plate=TS09AB1234', `${items} === 3`, 'the local history timeline');
  equal(await page.texts('#historyTimeline .tl-title .badge'), ['Confirmed plate', 'Recorded event', 'Confirmed plate'], 'confirmed sightings and a recorded event');
  const event = await page.text('#historyTimeline .tl-event');
  assert(event.includes('Entry') && event.includes('crossed the line'), 'the entry event says what it is based on: ' + event);
  assert(await page.count('#historyTimeline details.readings') >= 1, 'original OCR readings are available');
  await page.waitFor(`${loadedImages('#historyTimeline')} >= 2`, 'evidence thumbnails');
  await page.click('#historyTimeline .tl-evidence');
  await page.waitFor(`document.querySelector('#dialog').open && ${loadedImages('#dialog')} === 1`, 'the enlarged snapshot');
  await page.shot('desktop-history-snapshot', false);
  await page.press('Escape');
  await page.waitFor(`!document.querySelector('#dialog').open`, 'the dialog closing');
  await page.shot('desktop-history-local');
  // Unknown and invalid plates
  await page.type('#historyPlate', 'ts09');
  await page.press('Enter');
  await page.waitFor(`document.querySelector('#historyState').textContent.includes('No records for TS09')`, 'the not-found state');
  const suggestions = await page.texts('#historyState .suggestions button');
  assert(suggestions.includes('TS09FA4040'), 'similar plates are suggested: ' + suggestions);
  await page.eval(`[...document.querySelectorAll('#historyState .suggestions button')].find((b) => b.textContent === 'TS09FA4040').click()`);
  await page.waitFor(`${items} === 2 && document.querySelector('#historyPlate').value === 'TS09FA4040'`, 'a suggestion opening its history');
  await page.type('#historyPlate', '!');
  await page.press('Enter');
  await page.waitFor(`document.querySelector('#historyState').textContent.includes('Check the number plate')`, 'validation of the plate');
  // Watchlist from the history page
  await go('#/history?plate=MH12DE1433', `${items} === 4`, 'the history again');
  await page.click('#historySummary .summary-head button');
  await page.waitFor(`document.querySelector('#dialog').open`, 'the reason dialog');
  await page.send('Input.insertText', { text: 'Seen near the depot' });
  await page.press('Enter');
  await waitToast('MH12DE1433 was added to the watchlist');
  await page.waitFor(`document.querySelector('#historySummary').textContent.includes('On the watchlist')`, 'the watchlist badge');
  assert((await page.text('#historySummary')).includes('Watchlist reason: Seen near the depot'), 'the reason is shown');
  assert((await siteState()).watchlist.some((w) => w.plate_number === 'MH12DE1433' && w.reason === 'Seen near the depot'), 'the entry was saved by the backend');
  await clearToasts();
  await page.click('#historySummary .summary-head button');
  await page.waitFor(`document.querySelector('#dialog').open`, 'the confirmation');
  await page.click('#dialogFoot button[type="submit"]');
  await page.waitFor(`!document.querySelector('#historySummary').textContent.includes('On the watchlist')`, 'the badge going away');
  assert(!(await siteState()).watchlist.some((w) => w.plate_number === 'MH12DE1433'), 'the entry was removed by the backend');
  await accessible('history');
});

scenario('analytics: charts drawn from the backend figures', async () => {
  await open('#/analytics');
  await page.waitFor(`!document.querySelector('#analyticsGrid').hidden && document.querySelector('#chartDaily svg')`, 'the charts');
  const api = await page.eval(`fetch('/api/analytics?demo=0&tz=' + (-new Date().getTimezoneOffset())).then((r) => r.json())`);
  equal(await page.count('#chartDaily rect.bar'), api.daily_volume.length, 'one bar per day');
  equal(await page.count('#chartHourly rect.bar'), api.hourly_density.counts.filter((c) => c > 0).length, 'hourly bars');
  assert((await page.text('#hourlyNote')).includes(api.summary.peak_hour), 'peak hour');
  equal(await page.count('#chartTypes .bar-row'), api.vehicle_types.length, 'vehicle types');
  equal(await page.count('#chartStates button.bar-row'), api.state_distribution.length, 'states');
  equal(await page.count('#chartCameras button.bar-row'), api.camera_activity.length, 'camera activity');
  const legend = await page.text('#chartKnown .legend');
  assert(legend.includes('Known vehicles: ' + api.summary.known_residents) && legend.includes('Visitors: ' + api.summary.visitors), 'known and visitors: ' + legend);
  const known = await page.eval(`fetch('/api/known-vehicles?demo=0').then((r) => r.json())`);
  equal(await page.count('#knownTable tbody tr'), known.count, 'known vehicles table');
  await noScriptInjection('analytics');
  await accessible('analytics');
  await page.shot('desktop-analytics');
  await page.eval(`[...document.querySelectorAll('#chartCameras button.bar-row')].find((b) => b.textContent.includes('Exit Gate')).click()`);
  await page.waitFor(`${VIEW('records')} && location.hash.includes('camera=Exit')`, 'a camera row opening its detections');
  await page.waitFor(`document.querySelector('#recordsTable tbody').children.length > 0`, 'the detections of that camera');
  assert((await page.texts('#recordsTable tbody tr td:nth-child(6)')).every((name) => name === 'Exit Gate'), 'only that camera is listed');   // after the select box
});

scenario('watchlist: add, validation, duplicates, remove, failures are reported', async () => {
  await open('#/watchlist');
  const rows = `document.querySelector('#watchTable tbody').children.length`;
  await page.waitFor(`${rows} === 1`, 'the watchlist');
  const entry = await page.text('#watchTable tbody tr');
  assert(entry.includes('HR 26 DQ 5511') && entry.includes('Parking restriction') && entry.includes('North Road'), 'entry with reason and last camera: ' + entry);
  equal(await page.texts('#alertList .badge'), ['Alert raised', 'Alert raised'], 'recent alerts');
  await page.type('#watchPlate', '!');
  await page.click('#watchAdd');
  await page.waitFor(`!document.querySelector('#watchError').hidden`, 'validation in the browser');
  assert((await page.text('#watchError')).includes('2 to 12 letters'), 'validation message');
  equal((await siteState()).watchlist.length, 1, 'nothing was saved');
  await page.type('#watchPlate', 'ts 09 fa 4040');
  await page.type('#watchReason', 'Unpaid <b>dues</b>');
  await page.press('Enter');
  await waitToast('TS09FA4040 was added to the watchlist');
  await page.waitFor(`${rows} === 2`, 'the new entry');
  const added = await page.eval(`[...document.querySelectorAll('#watchTable tbody tr')].find((r) => r.textContent.includes('TS 09 FA 4040')).textContent`);
  assert(added.includes('Unpaid <b>dues</b>'), 'the reason is shown as typed: ' + added);
  equal(await page.count('#watchTable b'), 0, 'markup in a reason is not interpreted');
  equal(await page.eval(`document.querySelector('#watchPlate').value + document.querySelector('#watchReason').value`), '', 'the form is cleared');
  assert((await siteState()).watchlist.some((w) => w.plate_number === 'TS09FA4040'), 'saved by the backend');
  await page.waitFor(`document.querySelector('#alertList').textContent.includes('No alert recorded')`, 'earlier sightings of the new entry');
  await page.shot('desktop-watchlist');
  await page.type('#watchPlate', 'TS09FA4040');
  await page.click('#watchAdd');
  await page.waitFor(`document.querySelector('#watchError').textContent.includes('already on the watchlist')`, 'the duplicate being refused');
  equal((await siteState()).watchlist.length, 2, 'no duplicate was saved');
  await clearToasts();
  await page.eval(`[...document.querySelectorAll('#watchTable tbody tr')].find((r) => r.textContent.includes('TS 09 FA 4040')).querySelector('button').click()`);
  await page.waitFor(`document.querySelector('#dialog').open`, 'the confirmation');
  await page.click('#dialogFoot button:not([type="submit"])');
  await sleep(300);
  equal((await siteState()).watchlist.length, 2, 'cancelling keeps the entry');
  await page.eval(`[...document.querySelectorAll('#watchTable tbody tr')].find((r) => r.textContent.includes('TS 09 FA 4040')).querySelector('button').click()`);
  await page.waitFor(`document.querySelector('#dialog').open`, 'the confirmation');
  await page.click('#dialogFoot button[type="submit"]');
  await waitToast('TS09FA4040 was removed');
  await page.waitFor(`${rows} === 1`, 'the entry disappearing');
  equal((await siteState()).watchlist.map((w) => w.plate_number), ['HR26DQ5511'], 'removed by the backend');
  // The database goes away: nothing is pretended
  await control('local-history', { enabled: false });
  await control('db', { fail: true });
  await clearToasts();
  await page.type('#watchPlate', 'KA01AB1234');
  await page.click('#watchAdd');
  await page.waitFor(`document.querySelector('#watchError').textContent.includes('could not be saved')`, 'the failed save being reported');
  equal((await toastText()).filter((t) => t.includes('was added')).length, 0, 'no success notice for a failed save');
  await page.click('.nav a[data-route="overview"]');
  await page.click('.nav a[data-route="watchlist"]');
  await page.waitFor(`document.querySelector('#watchState').textContent.includes('cannot be read')`, 'the unreadable watchlist being reported');
  await accessible('watchlist');
});

scenario('data source problems: local fallback, outage, recovery', async () => {
  await open('#/overview');
  await page.waitFor(`document.querySelector('#dataStatusText').textContent === 'Live data'`, 'the normal state');
  await control('db', { fail: true });
  await page.waitFor(`document.querySelector('#dataStatusText').textContent === 'Local history'`, 'the local history taking over', 15000);
  assert((await bannerText()).includes('local history'), 'the fallback is announced');
  await page.waitFor(`document.querySelector('#kpiTotal').textContent.trim() === '2'`, 'figures from the local history');
  await control('local-history', { enabled: false });
  await page.waitFor(`document.querySelector('#dataStatusText').textContent === 'Database unavailable'`, 'the outage being shown', 15000);
  assert((await bannerText()).includes('cannot be reached'), 'the outage banner');
  await page.waitFor(`document.querySelector('#kpiTotal').textContent.trim() === 'Unavailable'`, 'figures marked unavailable');
  equal(await page.text('#kpiKnown'), 'Unavailable', 'no invented figures');
  assert((await page.text('#recentState')).includes('No records to show'), 'recent activity explains itself');
  await page.shot('desktop-overview-outage');
  await go('#/records', `document.querySelector('#recordsState').textContent.includes('cannot be reached')`, 'records during the outage');
  await go('#/analytics', `document.querySelector('#analyticsState').textContent.includes('unavailable')`, 'analytics during the outage');
  await go('#/history?plate=MH12DE1433', `document.querySelector('#historyState').textContent.includes('cannot be reached')`, 'history during the outage');
  await control('db', { fail: false });
  await page.waitFor(`document.querySelector('#dataStatusText').textContent === 'Live data'`, 'recovery without a reload', 15000);
  await page.waitFor(`document.querySelector('#banners').textContent.trim() === ''`, 'the banner going away');
});

scenario('server unreachable: offline state, cached app shell, recovery', async () => {
  await open('#/overview');
  await page.waitFor(`document.querySelector('#recentTable tbody').children.length === 12`, 'the overview');
  await page.waitFor(`navigator.serviceWorker.controller !== null`, 'the service worker taking control', 20000);
  await stopServer();
  await page.waitFor(`!document.querySelector('#offlineBadge').hidden`, 'the offline badge', 20000);
  equal(await page.text('#dataStatusText'), 'Offline', 'status');
  assert((await bannerText()).includes('cannot be reached'), 'the offline banner');
  equal(await page.count('#recentTable tbody tr'), 12, 'figures already on screen stay (marked as possibly out of date)');
  await page.reload();
  await page.waitFor(`window.Sentrix && window.Sentrix.router.current === 'overview'`, 'the app shell loading from the cache', 20000);
  equal(await page.count('.nav a'), 8, 'navigation is available offline');
  await page.waitFor(`document.querySelector('#recentState').textContent.includes('No connection')`, 'the page saying it has no connection', 20000);
  equal(await page.count('#recentTable tbody tr'), 0, 'no stale records are shown after a reload');
  await page.shot('desktop-offline');
  await go('#/cameras', `document.querySelector('#cameraNotice').textContent.includes('No connection')`, 'cameras offline');
  equal(await page.count('#cameraGrid img'), 0, 'no camera picture offline');
  await go('#/records', `document.querySelector('#recordsState').textContent.includes('No connection')`, 'records offline');
  await startServer();
  await page.click('#recordsState button');
  await page.waitFor(`document.querySelector('#recordsTable tbody').children.length === 25`, 'the retry button', 20000);
  await page.waitFor(`document.querySelector('#offlineBadge').hidden && !document.querySelector('#banners').textContent.includes('cannot be reached')`, 'the offline notice going away');
});

scenario('live cameras: 2x2, 4x4, 6x6, paging, enlarged view, engine stop, tile assignment', async () => {
  await open('#/cameras');
  const tiles = `document.querySelectorAll('#cameraGrid .tile').length`;
  const pictures = `document.querySelectorAll('#cameraGrid .tile[data-picture="1"]').length`;
  await page.waitFor(`${tiles} === 4 && ${pictures} === 4`, 'four live tiles');
  equal(await page.texts('#cameraGrid .tile-name'), ['Gate 1', 'Exit Gate', 'North Road', 'Parking Area'], 'cameras in configured order');
  equal(await page.text('#cameraSummary'), '20 cameras · 18 online · 1 not connected · 1 disabled', 'summary');
  assert((await page.text('#cameraGrid .tile .tile-foot')).includes('TS 09 AB 1234'), 'time of the latest frame and the last plate are shown');
  const firstSource = await page.eval(`document.querySelector('#cameraGrid img').src`);
  assert(firstSource.includes('overlay=1'), 'boxes drawn by the backend are requested');
  await page.waitFor(`document.querySelector('#cameraGrid img').src !== ${js(firstSource)}`, 'the picture being refreshed');
  await page.shot('desktop-cameras-2x2');
  equal(await page.text('#cameraPageLabel'), 'Page 1 of 5', 'paging for 20 cameras on 4 tiles');
  await page.click('#cameraNext');
  await page.waitFor(`document.querySelector('#cameraGrid .tile-name').textContent === 'Dead'`, 'the second page');
  const dead = await page.text('#cameraGrid .tile');
  assert(dead.includes('Offline') && dead.includes('Cannot reach 10.0.0.9:554'), 'the unreachable camera says why: ' + dead);
  assert(!(await page.eval('document.body.innerHTML')).includes('hunter2'), 'the stream password is nowhere in the page');
  equal(await page.eval(`document.querySelector('#cameraGrid .tile').dataset.state`), 'offline', 'offline state');
  equal(await page.eval(`!!document.querySelector('#cameraGrid .tile img').hidden`), true, 'no picture for an offline camera');
  assert((await page.eval(`document.querySelectorAll('#cameraGrid .tile')[1].textContent`)).includes('Disabled'), 'the disabled camera says so');
  await page.waitFor(`${pictures} === 2`, 'the two working cameras of this page');
  await page.click('#cameraPrev');
  await page.waitFor(`document.querySelector('#cameraGrid .tile-name').textContent === 'Gate 1'`, 'the first page again');
  await page.click('#gridLayout button[data-grid="4"]');
  await page.waitFor(`${tiles} === 16 && ${pictures} >= 14`, 'sixteen tiles');
  equal(await page.text('#cameraPageLabel'), 'Page 1 of 2', 'paging for 4x4');
  await page.shot('desktop-cameras-4x4');
  await page.click('#gridLayout button[data-grid="6"]');
  await page.waitFor(`${tiles} === 36`, 'thirty-six tiles');
  equal(await page.count('#cameraGrid .tile-empty'), 16, 'free tiles are shown as empty');
  await page.waitFor(`${pictures} === 18`, 'every working camera showing a picture', 20000);
  equal(await page.shown('#cameraPager'), false, 'everything fits on one page');
  await sleep(1500);
  page.snapshotPeak = 0;
  const lag = await page.eval(`new Promise((done) => { let worst = 0, n = 0, last = performance.now();
    const tick = () => { const now = performance.now(); worst = Math.max(worst, now - last - 50); last = now; if (++n < 40) { setTimeout(tick, 50); } else { done(worst); } };
    setTimeout(tick, 50); })`);
  assert(lag < 250, `the page stays responsive with 36 tiles (worst delay ${Math.round(lag)} ms)`);
  assert(page.snapshotPeak <= 4, `previews are requested a few at a time (peak ${page.snapshotPeak})`);
  await noOverflow('6x6 grid');
  await page.shot('desktop-cameras-6x6');
  await page.reload();
  await page.waitFor(`${tiles} === 36`, 'the chosen layout being remembered');
  await page.click('#overlayToggle');
  await page.waitFor(`[...document.querySelectorAll('#cameraGrid img')].some((img) => img.src.includes('overlay=0'))`, 'previews without boxes');
  await page.click('#overlayToggle');
  await page.click('#gridLayout button[data-grid="2"]');
  await page.waitFor(`${tiles} === 4 && ${pictures} === 4`, 'the 2x2 grid');
  await page.click('#cameraGrid .tile .tile-open');
  await page.waitFor(`!document.querySelector('#cameraSingle').hidden && document.querySelector('#cameraStage').dataset.picture === '1'`, 'the enlarged view');
  assert((await page.hash()).includes('camera='), 'the enlarged camera is in the address');
  equal(await page.text('#cameraSingleName'), 'Gate 1', 'camera name');
  equal(await page.text('#cameraSingleStatus'), 'Online', 'connection status');
  assert((await page.text('#cameraSingleMeta')).includes('fps'), 'frame rate');
  await page.waitFor(`document.querySelector('#cameraStage img').naturalWidth >= 640`, 'a larger picture for the enlarged view');
  await page.shot('desktop-camera-enlarged', false);
  await page.press('Escape');
  await page.waitFor(`document.querySelector('#cameraSingle').hidden && ${tiles} === 4`, 'Escape returning to the grid');
  // The desktop engine stops: no picture may stay on screen as if it were live
  await control('engine', { running: false });
  await page.waitFor(`${pictures} === 0 && document.querySelector('#cameraGrid .tile').textContent.includes('No live status')`, 'pictures disappearing', 15000);
  assert((await bannerText()).includes('not running'), 'the reason is given');
  assert((await page.text('#cameraSummary')).includes('status unknown'), 'status is reported as unknown, not as offline');
  await page.shot('desktop-cameras-engine-stopped');
  await control('engine', { running: true });
  await page.waitFor(`${pictures} === 4`, 'pictures returning when the engine is back', 20000);
  // Put another camera on the first tile (shared with the desktop grid)
  await page.click('#cameraGrid .tile .tile-menu');
  await page.waitFor(`document.querySelector('#dialog').open`, 'the tile dialog');
  const wanted = await page.eval(`[...document.querySelectorAll('#dialogBody option')].find((o) => o.textContent === 'Camera 20').value`);
  await page.select('#dialogBody select', wanted);
  await page.click('#dialogFoot button[type="submit"]');
  await page.waitFor(`document.querySelector('#cameraGrid .tile-name').textContent === 'Camera 20'`, 'the chosen camera on the first tile');
  equal((await siteState()).cameras.find((c) => c.name === 'Camera 20').tile_index, 0, 'saved in the shared camera registry');
  await clearToasts();
  await page.click('#cameraGrid .tile .tile-menu');
  await page.waitFor(`document.querySelector('#dialog').open`, 'the tile dialog');
  await page.select('#dialogBody select', '');
  await page.click('#dialogFoot button[type="submit"]');
  await page.waitFor(`document.querySelector('#cameraGrid .tile-name').textContent === 'Gate 1'`, 'the automatic order returning');
  await accessible('cameras');
});

scenario('camera management: add, validate, credentials stay private, zone, disable, remove', async () => {
  await open('#/settings');
  const rows = `document.querySelector('#cameraTable tbody').children.length`;
  await page.waitFor(`${rows} === 20`, 'the camera table');
  const deadRow = await page.eval(`[...document.querySelectorAll('#cameraTable tbody tr')].find((r) => r.textContent.includes('Dead')).textContent`);
  assert(deadRow.includes('rtsp://viewer@10.0.0.9:554/ch1') && deadRow.includes('Password saved') && deadRow.includes('Offline'), 'masked source and status: ' + deadRow);
  const reloadsBefore = (await siteState()).reloads;
  await page.shot('desktop-settings');
  await page.click('#cameraAdd');
  await page.waitFor(`document.querySelector('#dialog').open`, 'the camera dialog');
  assert(await page.eval(`document.querySelector('#dialog').contains(document.activeElement)`), 'focus moves into the dialog');
  await page.click('#dialogFoot button[type="submit"]');
  await page.waitFor(`[...document.querySelectorAll('#dialogBody .field-error')].some((e) => !e.hidden && e.textContent.includes('Give the camera a name'))`, 'validation in the browser');
  equal(await page.eval(rows), 20, 'nothing was added');
  const input = (label) => `[...document.querySelectorAll('#dialogBody label.field')].find((l) => l.querySelector('.field-label').textContent === ${js(label)}).querySelector('input, select')`;
  const fill = async (label, value) => { await page.eval(`${input(label)}.focus(); ${input(label)}.value = ''`); await page.send('Input.insertText', { text: value }); };
  await fill('Name', 'Lobby <i>cam</i>');
  await fill('Source', 'ftp://10.1.2.3/video');
  await page.click('#dialogFoot button[type="submit"]');
  await page.waitFor(`[...document.querySelectorAll('#dialogBody .field-error')].some((e) => !e.hidden && e.textContent.includes('Unsupported stream type'))`, 'validation by the backend');
  await fill('Source', 'rtsp://admin:s3cretPW@10.1.2.3:554/stream?token=tok123');
  await fill('Location', 'Reception');
  await page.eval(`${input('Role')}.value = 'gate'; ${input('Role')}.dispatchEvent(new Event('change', { bubbles: true }))`);
  await page.shot('desktop-camera-dialog', false);
  await page.click('#dialogFoot button[type="submit"]');
  await page.waitFor(`!document.querySelector('#dialog').open && ${rows} === 21`, 'the new camera in the table');
  const added = await page.eval(`[...document.querySelectorAll('#cameraTable tbody tr')].find((r) => r.textContent.includes('Lobby')).textContent`);
  assert(added.includes('Lobby <i>cam</i>') && added.includes('rtsp://admin@10.1.2.3:554/stream?token=***') && added.includes('Password saved'), 'name as typed, masked source: ' + added);
  equal(await page.count('#cameraTable i'), 0, 'markup in a camera name is not interpreted');
  // The credentials are stored by the backend and nowhere else
  const saved = (await siteState()).cameras.find((c) => c.name === 'Lobby <i>cam</i>');
  assert(saved && saved.has_password && !saved.source.includes('s3cretPW'), 'the password went to the secret store, not into the configuration');
  for (const [where, text] of [['the page', await page.eval('document.documentElement.outerHTML')],
    ['browser storage', await page.eval('JSON.stringify(localStorage) + JSON.stringify(sessionStorage) + document.cookie')],
    ['the camera API', await (await apiGet('/api/cameras')).text()]]) {
    assert(!text.includes('s3cretPW') && !text.includes('tok123'), 'credentials leaked into ' + where);
  }
  assert((await siteState()).reloads > reloadsBefore, 'the running engine was told about the new camera');
  // Edit: rename, set a password, draw a crossing line on the picture
  await clearToasts();
  await page.eval(`[...document.querySelectorAll('#cameraTable tbody tr')].find((r) => r.textContent.includes('Gate 1')).querySelector('button[aria-label^="Edit"]').click()`);
  await page.waitFor(`document.querySelector('#dialog').open && ${loadedImages('#dialogBody .zone-picker')} === 1`, 'the edit dialog with a camera picture');
  equal(await page.eval(`${input('Stream password')}.value`), '', 'a password is never put back into the form');
  await fill('Name', 'Main Gate');
  await page.eval(`${input('Line or zone')}.value = 'line'; ${input('Line or zone')}.dispatchEvent(new Event('change', { bubbles: true }))`);
  await page.click('#dialogBody .zone-picker', 0.2, 0.7);
  await page.click('#dialogBody .zone-picker', 0.8, 0.5);
  await page.click('#dialogBody .zone-picker', 0.25, 0.75);        // a third click starts a new line
  await page.click('#dialogBody .zone-picker', 0.75, 0.55);
  const typed = await page.eval(`${input('Points')}.value`);
  const clicked = typed.split(';').map((pair) => pair.split(',').map(Number));
  assert(clicked.length === 2 && [0.25, 0.75, 0.75, 0.55].every((want, i) => Math.abs(clicked.flat()[i] - want) < 0.02),
    'the clicked points are written out: ' + typed);
  equal(await page.count('#dialogBody .zone-dot'), 2, 'two markers on the picture');
  await page.eval(`${input('Direction that counts')}.value = 'forward'`);
  await page.shot('desktop-camera-zone', false);
  await page.click('#dialogFoot button[type="submit"]');
  await page.waitFor(`!document.querySelector('#dialog').open && document.querySelector('#cameraTable').textContent.includes('Main Gate')`, 'the edited camera');
  const edited = (await siteState()).cameras.find((c) => c.name === 'Main Gate');
  equal([edited.zone.type, edited.zone.direction, edited.zone.points.length, edited.source], ['line', 'forward', 2, '0'], 'zone saved, source untouched');
  assert(Math.abs(edited.zone.points[0][0] - 0.25) < 0.02 && Math.abs(edited.zone.points[1][1] - 0.55) < 0.02, 'points are where they were clicked');
  assert((await page.eval(`[...document.querySelectorAll('#cameraTable tbody tr')].find((r) => r.textContent.includes('Main Gate')).textContent`)).includes('Crossing line (forward)'), 'the zone is summarised in the table');
  // Disable and enable
  await clearToasts();
  const toggle = `[...document.querySelectorAll('#cameraTable tbody tr')].find((r) => r.textContent.includes('Main Gate')).querySelector('input[type="checkbox"]')`;
  await page.eval(`${toggle}.click()`);
  await page.waitFor(`[...document.querySelectorAll('#cameraTable tbody tr')].find((r) => r.textContent.includes('Main Gate')).textContent.includes('Disabled')`, 'the camera being disabled');
  equal((await siteState()).cameras.find((c) => c.name === 'Main Gate').enabled, false, 'saved by the backend');
  await page.eval(`${toggle}.click()`);
  await page.waitFor(`[...document.querySelectorAll('#cameraTable tbody tr')].find((r) => r.textContent.includes('Main Gate')).textContent.includes('Online')`, 'the camera being enabled again');
  // Remove
  await clearToasts();
  await page.eval(`[...document.querySelectorAll('#cameraTable tbody tr')].find((r) => r.textContent.includes('Lobby')).querySelector('button[aria-label^="Remove"]').click()`);
  await page.waitFor(`document.querySelector('#dialog').open`, 'the confirmation');
  await page.click('#dialogFoot button[type="submit"]');
  await page.waitFor(`${rows} === 20`, 'the camera disappearing');
  assert(!(await siteState()).cameras.some((c) => c.name.startsWith('Lobby')), 'removed from the shared registry');
  await noScriptInjection('camera management');
  await accessible('settings');
  // No desktop engine: the table says so instead of showing a status
  await control('engine', { running: false });
  await page.waitFor(`document.querySelector('#cameraAdminNotice').textContent.includes('not running')`, 'the notice about the missing engine', 15000);
  await page.waitFor(`[...document.querySelectorAll('#cameraTable tbody tr')].every((r) => r.textContent.includes('Status unknown') || r.textContent.includes('Disabled'))`, 'statuses reported as unknown');
});

scenario('demonstration data: explicit, labelled, read-only', async () => {
  await open('#/settings');
  await page.waitFor(`document.querySelector('#systemData').children.length > 0`, 'the system panel');
  equal(await page.eval(`document.querySelector('#demoToggle').checked`), false, 'demonstration data is off by default');
  await page.click('#demoToggle');
  await page.waitFor(`document.querySelector('#banners').textContent.includes('Demonstration data is shown')`, 'the demonstration banner');
  equal(await page.text('#dataStatusText'), 'Demonstration data', 'status');
  await go('#/overview', `document.querySelector('#recentTable tbody').children.length === 12`, 'demonstration records');
  equal(await page.count('#recentTable tbody .badge-warning'), 12, 'every demonstration record is labelled');
  equal(await page.text('#kpiTotalNote'), 'Sample records', 'the total is labelled');
  await page.shot('desktop-overview-demo');
  await go('#/watchlist', `document.querySelector('#watchTable tbody').children.length === 2`, 'the demonstration watchlist');
  equal(await page.eval(`document.querySelector('#watchAdd').disabled`), true, 'demonstration data cannot be changed');
  equal(await page.eval(`[...document.querySelectorAll('#watchTable tbody button')].every((b) => b.disabled)`), true, 'nor removed');
  await page.eval(`[...document.querySelectorAll('#banners button')].find((b) => b.textContent === 'Show real data').click()`);
  await page.waitFor(`document.querySelector('#dataStatusText').textContent === 'Live data' && document.querySelector('#watchTable tbody').children.length === 1`, 'real data returning');
  equal(await page.eval(`document.querySelector('#watchAdd').disabled`), false, 'the real watchlist can be edited again');
  equal(await page.count('#watchTable tbody .badge-warning'), 0, 'no demonstration entries in the real watchlist');
});

scenario('access token: sign in, wrong token, protected API, sign out', async () => {
  await control('token', { value: 'open-sesame' });
  equal((await apiGet('/api/overview')).status, 401, 'the API refuses unsigned requests');
  await open();
  await page.waitFor(VIEW('signin'), 'the sign-in page');
  equal(await page.eval(`[...document.querySelectorAll('.view')].filter((v) => !v.hidden).length`), 1, 'nothing else is shown');
  await page.type('#signinToken', 'wrong');
  await page.press('Enter');
  await page.waitFor(`document.querySelector('#signinError').textContent.includes('not correct')`, 'a wrong token being refused');
  await page.type('#signinToken', 'open-sesame');
  await page.press('Enter');
  await page.waitFor(`${VIEW('overview')} && document.querySelector('#kpiTotal').textContent.trim() === '43'`, 'the dashboard after signing in');
  const stored = await page.eval('JSON.stringify(localStorage) + JSON.stringify(sessionStorage) + document.cookie');
  assert(!stored.includes('open-sesame') && !stored.includes('sentrix_session'), 'the token is not kept where scripts can read it');
  await go('#/cameras', `${`document.querySelectorAll('#cameraGrid .tile[data-picture="1"]').length`} >= 1`, 'cameras after signing in');
  await go('#/settings', `!document.querySelector('#signOut').hidden`, 'the sign-out button');
  await page.click('#signOut');
  await page.waitFor(VIEW('signin'), 'the sign-in page after signing out');
  equal((await page.eval(`fetch('/api/overview').then((r) => r.status)`)), 401, 'the session is over');
});

scenario('another device without a token: no cameras, no snapshots', async () => {
  await control('local', { value: false });
  page.urls.length = 0;
  await open('#/cameras');
  await page.waitFor(`document.querySelector('#cameraNotice').textContent.includes('not available on this device')`, 'the explanation');
  equal(await page.shown('#cameraGrid'), false, 'no grid');
  await go('#/settings', `document.querySelector('#cameraAdminNotice').textContent.includes('not available on this device')`, 'camera management refused');
  equal(await page.eval(`document.querySelector('#cameraAdd').disabled`), true, 'no cameras can be added');
  await go('#/history?plate=TS09AB1234', `document.querySelector('#historyTimeline').children.length === 3`, 'vehicle history is still available');
  assert((await page.text('#historyTimeline')).includes('snapshot is kept on the monitoring computer'), 'snapshots are mentioned, not shown');
  equal(await page.count('#historyTimeline img'), 0, 'no snapshot is requested');
  await go('#/overview', `document.querySelector('#kpiTotal').textContent.trim() === '43'`, 'vehicle data is still available');
  await sleep(1500);
  equal(page.urls.filter((url) => /\/api\/(cameras|evidence)/.test(url)).length, 0, 'no camera or snapshot request was even attempted');
  equal((await page.eval(`fetch('/api/cameras').then((r) => r.status)`)), 403, 'and the backend would refuse it');
});

scenario('notices for new detections', async () => {
  await open('#/overview');
  await page.waitFor(`document.querySelector('#recentTable tbody').children.length === 12`, 'the overview');
  await sleep(600);
  equal((await toastText()).length, 0, 'records that were already there are not announced');
  await control('detection', { plate: 'TS09ZZ9999', camera: 'Gate 1', watchlist_hit: true });
  await waitToast('Watchlist alert: TS09ZZ9999 at Gate 1', 15000);
  await page.waitFor(`document.querySelector('#recentTable tbody tr').textContent.includes('TS 09 ZZ 9999')`, 'the overview updating by itself');
  equal(await page.text('#kpiAlerts'), '3', 'the alert count updating');
  await page.shot('desktop-overview-alert', false);
  await clearToasts();
  await control('detection', { plate: 'KA51MM0001', camera: 'North Road' });
  await waitToast('New vehicle: KA51MM0001 at North Road', 15000);
  await go('#/settings', `document.querySelector('#prefAll').checked === true`, 'the alert settings');
  await page.click('#prefAll');
  await page.click('#soundButton');
  equal(await page.eval(`document.querySelector('#soundButton').getAttribute('aria-pressed')`), 'false', 'the sound switch');
  equal(await page.eval(`document.querySelector('#prefSound').checked`), false, 'both sound switches agree');
  await clearToasts();
  await control('detection', { plate: 'KA51MM0002', camera: 'North Road' });
  await sleep(7000);
  equal((await toastText()).filter((t) => t.includes('KA51MM0002')).length, 0, 'ordinary vehicles are not announced once that is switched off');
  await control('detection', { plate: 'TS09ZZ9998', camera: 'Exit Gate', watchlist_hit: true });
  await waitToast('Watchlist alert: TS09ZZ9998', 15000);
  await page.eval(`localStorage.clear()`);
});

scenario('responsive layouts: desktop, tablet, phone', async () => {
  const routes = [['overview', `document.querySelector('#recentTable tbody').children.length === 12`],
    ['cameras', `${`document.querySelectorAll('#cameraGrid .tile[data-picture="1"]').length`} >= 3`],
    ['records', `document.querySelector('#recordsTable tbody').children.length === 25`],
    ['history?plate=MH12DE1433', `document.querySelector('#historyTimeline').children.length === 4`],
    ['analytics', `document.querySelector('#chartDaily svg')`],
    ['watchlist', `document.querySelector('#watchTable tbody').children.length === 1`],
    ['settings', `document.querySelector('#cameraTable tbody').children.length === 20 && document.querySelector('#systemData').children.length > 0`]];
  for (const [device, width, height, mobile] of [['desktop', 1440, 900, false], ['tablet', 820, 1180, true], ['phone', 390, 844, true]]) {
    await page.viewport(width, height, mobile);
    await open('#/overview');
    for (const [route, ready] of routes) {
      await go('#/' + route, ready, `${route} on a ${device}`);
      await noOverflow(`${route} on a ${device}`);
      await clearToasts();
      await page.shot(`${device}-${route.split('?')[0]}`);
    }
    if (device !== 'desktop') {
      equal(await page.eval(`document.querySelector('#sidebar').getBoundingClientRect().right <= 0`), true, `${device}: the navigation is tucked away`);
      await page.click('#menuButton');
      await page.waitFor(`document.querySelector('#sidebar').classList.contains('is-open') && document.querySelector('#sidebar').getBoundingClientRect().left === 0`, 'the navigation drawer');
      equal(await page.eval(`document.querySelector('#menuButton').getAttribute('aria-expanded')`), 'true', 'drawer state for assistive technology');
      await page.shot(`${device}-navigation`, false);
      await page.click('.nav a[data-route="records"]');
      await page.waitFor(`${VIEW('records')} && document.querySelector('#sidebar').getBoundingClientRect().right <= 0`, 'the drawer closing after a choice');
      await page.click('#menuButton');
      await page.waitFor(`document.querySelector('#sidebar').classList.contains('is-open')`, 'the drawer');
      await page.press('Escape');
      await page.waitFor(`!document.querySelector('#sidebar').classList.contains('is-open')`, 'Escape closing the drawer');
      await go('#/cameras', `${`document.querySelectorAll('#cameraGrid .tile[data-picture="1"]').length`} >= 3`, 'cameras');
      await page.click('#gridLayout button[data-grid="6"]');
      await page.waitFor(`document.querySelectorAll('#cameraGrid .tile').length === 36`, '36 tiles');
      await noOverflow(`6x6 grid on a ${device}`);
      await page.shot(`${device}-cameras-6x6`);
      await page.eval('localStorage.clear()');
    } else {
      equal(await page.shown('#menuButton'), false, 'desktop: the sidebar is always there');
      equal(await page.eval(`document.querySelector('#sidebar').getBoundingClientRect().left`), 0, 'desktop: persistent sidebar');
    }
  }
  await page.viewport(1440, 900);
});

scenario('PWA: manifest, service worker cache, API never cached, update, old cache replaced', async () => {
  await open('#/overview');
  const manifest = await page.eval(`fetch(document.querySelector('link[rel="manifest"]').href).then((r) => r.json())`);
  equal([manifest.display, manifest.start_url, manifest.scope], ['standalone', '/', '/'], 'installable manifest');
  for (const icon of manifest.icons) { equal((await apiGet(icon.src)).status, 200, 'icon ' + icon.src); }
  const headers = (await apiGet('/')).headers;
  assert(/script-src 'self'/.test(headers.get('content-security-policy')), 'a content security policy is sent');
  await page.waitFor(`navigator.serviceWorker.controller !== null`, 'the service worker', 20000);
  const version = await page.eval('document.body.dataset.version');
  const cached = () => page.eval(`caches.keys().then(async (names) => { const out = {};
    for (const name of names) { out[name] = (await (await caches.open(name)).keys()).map((r) => new URL(r.url).pathname + new URL(r.url).search); } return out; })`);
  await page.waitFor(`caches.keys().then((names) => names.length === 1 && names[0] === 'sentrix-static-${version}')`, 'the versioned cache');
  let store = await cached();
  const files = store['sentrix-static-' + version];
  for (const name of ['css/style.css', 'js/core.js', 'js/app.js', 'js/cameras.js', 'js/analytics.js', 'js/pwa.js']) {
    assert(files.includes(`/static/${name}?v=${version}`), name + ' is cached for offline use');
  }
  await go('#/records', `document.querySelector('#recordsTable tbody').children.length === 25`, 'some API traffic');
  store = await cached();
  equal(Object.values(store).flat().filter((path) => path.startsWith('/api/')), [], 'API responses are never cached');
  // A new version of the files appears: the app notices, offers it, and switches cleanly
  await control('version', { value: 'e2eversion02' });
  equal(await page.eval('window.SentrixPWA.checkForUpdate()'), true, 'the update is found');
  await page.waitFor(`document.querySelector('#banners').textContent.includes('new version of Sentrix is ready')`, 'the update notice');
  equal(await page.eval('document.body.dataset.version'), version, 'the running page keeps its files until the user agrees');
  const loads = page.loads;
  await page.eval(`[...document.querySelectorAll('#banners button')].find((b) => b.textContent === 'Update now').click()`);
  await page.waitFor(`document.body.dataset.version === 'e2eversion02' && window.Sentrix && window.Sentrix.router.current`, 'the page reloading into the new version', 20000);
  assert(page.loads > loads, 'the page was reloaded');
  await page.waitFor(`caches.keys().then((names) => names.length === 1 && names[0] === 'sentrix-static-e2eversion02')`, 'the old cache being dropped');
  // An installation that still has the previous, cache-first worker's cache is taken over at once
  await page.eval(`caches.open('sentrix-pwa-v1').then((cache) => cache.put('/', new Response('stale page from the old worker')))`);
  await control('version', { value: 'e2eversion03' });
  const before = page.loads;
  await page.eval('navigator.serviceWorker.getRegistration().then((r) => r.update())');
  await page.waitFor(`document.body.dataset.version === 'e2eversion03' && window.Sentrix && window.Sentrix.router.current`, 'the old worker being replaced without asking', 20000);
  assert(page.loads > before, 'open pages are reloaded onto the new files');
  equal(await page.eval(`caches.has('sentrix-pwa-v1')`), false, 'the stale cache is gone');
});

// ------------------------------------------------------------------ run
async function main() {
  assert(ARGS.browser, 'Pass --browser <path to chrome or msedge>');
  PORT = await freePort();
  BASE = `http://127.0.0.1:${PORT}`;
  const results = [];
  let browser = null;
  try {
    await startServer();
    browser = await Browser.launch(ARGS.browser);
    for (const item of scenarios) {
      if (ARGS.only && !item.name.includes(ARGS.only)) { continue; }
      const started = Date.now();
      page = await Page.open(browser);                 // a clean tab; storage and service worker are cleared below
      const result = { name: item.name, ok: true };
      try {
        if (!server) { await startServer(); }
        await control('reset');
        await page.send('Network.clearBrowserCookies');
        await page.send('Storage.clearDataForOrigin', { origin: BASE, storageTypes: 'all' });
        await item.run();
        if (page.problems.length) { throw new Error('Errors in the page: ' + [...new Set(page.problems)].join(' | ')); }
      } catch (error) {
        result.ok = false;
        result.error = String((error && error.message) || error);
        try { await page.shot('FAILED-' + item.name.replace(/[^a-z0-9]+/gi, '-').slice(0, 50), false); } catch { /* ignore */ }
      }
      result.seconds = Math.round((Date.now() - started) / 100) / 10;
      results.push(result);
      console.error(`${result.ok ? 'ok  ' : 'FAIL'} ${result.name} (${result.seconds}s)${result.ok ? '' : '\n     ' + result.error}`);
      try { await browser.send('Target.closeTarget', { targetId: (await browser.send('Target.getTargets')).targetInfos.find((t) => t.attached && t.type === 'page' && t.url.startsWith(BASE))?.targetId }); } catch { /* ignore */ }
    }
  } finally {
    if (browser) { await browser.close(); }
    await stopServer();
  }
  const failed = results.filter((r) => !r.ok);
  console.log(js({ passed: results.length - failed.length, failed: failed.length, results }));
  process.exit(failed.length || !results.length ? 1 : 0);
}

main().catch((error) => {
  console.error(error);
  console.log(js({ passed: 0, failed: 1, results: [{ name: 'start', ok: false, error: String(error.message || error) }] }));
  stopServer().finally(() => process.exit(1));
});
