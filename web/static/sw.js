/**
 * Sentrix service worker.
 *
 * - Static files are cached under a name that contains the asset version. When any
 *   file changes the server sends a new version, this script changes, the browser
 *   installs it and the old cache is dropped - so stale CSS or JS cannot linger.
 * - Live data (/api/...) is never cached. When the server cannot be reached the
 *   app is told so and shows an offline state instead of old figures.
 * - Page loads go to the network first and fall back to the cached shell offline.
 *
 * The two placeholders below are filled in by the server (see serve_sw in web/app.py).
 */

const VERSION = '__ASSET_VERSION__';
const CACHE = 'sentrix-static-' + VERSION;
const PRECACHE = __PRECACHE_URLS__;
const LEGACY_CACHE = 'sentrix-pwa-v1';          // cache of the previous, cache-first worker

self.addEventListener('install', (event) => {
  event.waitUntil((async () => {
    const cache = await caches.open(CACHE);
    await Promise.all(PRECACHE.map(async (url) => {
      try {
        const response = await fetch(new Request(url, { cache: 'reload' }));
        if (response.ok) { await cache.put(url, response); }
      } catch (err) { /* offline during install: the file is fetched on first use */ }
    }));
    // Replacing the previous cache-first worker: take over at once, otherwise it would
    // keep serving its old copy of the app. Normal updates wait until the page agrees.
    if (await caches.has(LEGACY_CACHE)) { await self.skipWaiting(); }
  })());
});

self.addEventListener('message', (event) => {
  if (event.data && event.data.type === 'SKIP_WAITING') { self.skipWaiting(); }
});

self.addEventListener('activate', (event) => {
  event.waitUntil((async () => {
    const names = await caches.keys();
    const hadLegacy = names.includes(LEGACY_CACHE);
    await Promise.all(names.filter((name) => name !== CACHE).map((name) => caches.delete(name)));
    await self.clients.claim();
    if (hadLegacy) {
      const windows = await self.clients.matchAll({ type: 'window' });
      windows.forEach((client) => { client.navigate(client.url).catch(() => {}); });
    }
  })());
});

function offlineResponse() {
  return new Response(
    JSON.stringify({ status: 'error', code: 'offline', message: 'You are offline or the server cannot be reached.' }),
    { status: 503, headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' } });
}

self.addEventListener('fetch', (event) => {
  const request = event.request;
  if (request.method !== 'GET') { return; }
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) { return; }

  if (url.pathname.startsWith('/api/')) {
    event.respondWith(fetch(request).catch(() => offlineResponse()));
    return;
  }

  if (request.mode === 'navigate') {
    event.respondWith((async () => {
      try {
        const response = await fetch(request);
        if (response.ok) {
          const cache = await caches.open(CACHE);
          cache.put('/', response.clone());
        }
        return response;
      } catch (err) {
        const cached = await caches.match('/', { cacheName: CACHE });
        return cached || new Response('Sentrix is offline.', { status: 503, headers: { 'Content-Type': 'text/plain' } });
      }
    })());
    return;
  }

  if (url.pathname.startsWith('/static/') || url.pathname === '/manifest.json') {
    event.respondWith((async () => {
      const cache = await caches.open(CACHE);
      const cached = await cache.match(request);
      if (cached) { return cached; }
      const response = await fetch(request);
      if (response.ok) { cache.put(request, response.clone()); }
      return response;
    })());
  }
});
