/**
 * Field PWA service worker (offline slice, TOP-30 #14).
 *
 * This is a small, dependency-free service worker dedicated to the field shell.
 * It is registered with `scope: '/field'` by `registerFieldServiceWorker()` so
 * it does NOT collide with:
 *   - the workbox SW that `vite-plugin-pwa` emits at `/sw.js` (app-wide), and
 *   - the deliberate self-destruct stub checked in at `public/sw.js`
 *     (which clears caches + unregisters the old root SW; see its header).
 *
 * Correctness of field data never depends on this worker: the IndexedDB
 * mutation queue (`shared/lib/offline/mutationQueue.ts`) is the source of truth
 * for unsynced writes. This worker is purely an accelerator so the field shell
 * and the last-viewed read data paint instantly and load when fully offline.
 *
 * Two cache lanes:
 *   - oe-field-shell    precache of the app shell entry, served as the offline
 *                       navigation fallback so a cold `/field` open works.
 *   - oe-field-data     runtime NetworkFirst for field-diary, punch list,
 *                       inspections and NCR GETs (e.g. the Today screen and the
 *                       offline pack) so the last-viewed lists are available
 *                       offline. Mutations bypass the SW entirely.
 */

/* eslint-disable no-restricted-globals */

const SHELL_CACHE = 'oe-field-shell-v1';
const DATA_CACHE = 'oe-field-data-v1';
// How long a field list waits for the network before the cached copy is shown.
const NETWORK_TIMEOUT_MS = 4000;

// The SPA entry. Caching index.html lets a cold offline open of /field paint
// the shell, which then mounts the field routes from the bundled JS (already
// served via the browser HTTP cache / workbox precache when present).
const SHELL_URLS = ['/', '/index.html'];

self.addEventListener('install', (event) => {
  event.waitUntil(
    (async () => {
      const cache = await caches.open(SHELL_CACHE);
      // addAll is all-or-nothing; tolerate a missing entry so install never
      // wedges on a dev server that does not serve one of the URLs.
      await Promise.all(
        SHELL_URLS.map((url) =>
          cache.add(url).catch(() => {
            /* tolerate */
          }),
        ),
      );
      await self.skipWaiting();
    })(),
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    (async () => {
      const keys = await caches.keys();
      await Promise.all(
        keys
          .filter((k) => k.startsWith('oe-field-') && k !== SHELL_CACHE && k !== DATA_CACHE)
          .map((k) => caches.delete(k)),
      );
      await self.clients.claim();
    })(),
  );
});

// The app asks for the data lane to be emptied on sign-out or user switch: the
// cache is keyed by URL only, so the next person on a shared phone would
// otherwise read the previous user's lists offline.
self.addEventListener('message', (event) => {
  if (!event.data || event.data.type !== 'oe-field-clear') return;
  event.waitUntil(caches.delete(DATA_CACHE));
});

// Lists a site manager opens first. Reads only; the SW never sees a mutation.
const FIELD_LIST_PREFIXES = [
  '/api/v1/field-diary/',
  '/api/v1/field/',
  '/api/v1/punchlist/',
  '/api/v1/inspections/',
  '/api/v1/ncr/',
];

function isFieldDataRequest(url) {
  return FIELD_LIST_PREFIXES.some((prefix) => url.pathname.startsWith(prefix));
}

self.addEventListener('fetch', (event) => {
  const req = event.request;
  if (req.method !== 'GET') {
    // Never intercept writes: the mutation queue owns those.
    return;
  }
  const url = new URL(req.url);

  // Field read data: NetworkFirst with a cache fallback so the last-viewed
  // Today screen survives going offline.
  if (isFieldDataRequest(url)) {
    event.respondWith(
      (async () => {
        const cache = await caches.open(DATA_CACHE);
        const network = fetch(req).then((fresh) => {
          if (fresh && fresh.status === 200) {
            event.waitUntil(cache.put(req, fresh.clone()));
          }
          return fresh;
        });
        // One bar of signal can hold a request for a minute: past the timeout the
        // last-viewed copy is served, and the network answer still refreshes the cache.
        network.catch(() => undefined);
        let timer;
        const slow = new Promise((resolve) => {
          timer = setTimeout(() => resolve(null), NETWORK_TIMEOUT_MS);
        });
        try {
          const first = await Promise.race([network, slow]);
          if (first) return first;
          const cached = await cache.match(req);
          if (cached) return cached;
          return await network;
        } catch {
          const cached = await cache.match(req);
          if (cached) return cached;
          throw new Error('offline and no cached field data');
        } finally {
          clearTimeout(timer);
        }
      })(),
    );
    return;
  }

  // SPA navigation requests: serve the cached shell when offline so a refresh
  // on /field deep-links does not break.
  if (req.mode === 'navigate') {
    event.respondWith(
      (async () => {
        try {
          const fresh = await fetch(req);
          // Keep the offline shell on the current build: the copy taken at install
          // names hashed bundles a later deploy removed, so an offline open would be blank.
          if (fresh && fresh.status === 200 && (fresh.headers.get('content-type') || '').includes('text/html')) {
            const copy = fresh.clone();
            event.waitUntil(caches.open(SHELL_CACHE).then((cache) => cache.put('/index.html', copy)));
          }
          return fresh;
        } catch {
          const cache = await caches.open(SHELL_CACHE);
          const cached = (await cache.match('/index.html')) || (await cache.match('/'));
          if (cached) return cached;
          throw new Error('offline and no cached shell');
        }
      })(),
    );
  }
});
