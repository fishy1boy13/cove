/* Service worker: precache the app shell, cache-first for the shell, network-first for
   list/recipe/product GETs, and the cached "/" when a navigation is offline. */
const VERSION = 'cove-v7';
const SHELL = [
  '/', '/style.css', '/core.js', '/install.js', '/lists.js', '/planner.js', '/recipes.js', '/stock.js',
  '/chores.js', '/money.js', '/userfields.js', '/home.js', '/accounts.js', '/settings.js',
  '/manifest.webmanifest', '/icon.svg', '/icon-192.png', '/icon-512.png', '/icon-maskable-512.png', '/apple-touch-icon.png'
];
const API_PREFIXES = ['/api/lists/', '/api/recipes', '/api/products'];

self.addEventListener('install', e => {
  e.waitUntil((async () => {
    const c = await caches.open(VERSION);
    // One missing file must not break the install while other tabs are still being written.
    await Promise.all(SHELL.map(u => c.add(u).catch(() => {})));
    await self.skipWaiting();
  })());
});

self.addEventListener('activate', e => {
  e.waitUntil((async () => {
    const old = (await caches.keys()).filter(k => k !== VERSION);
    await Promise.all(old.map(k => caches.delete(k)));
    await self.clients.claim();
    if (old.length) for (const client of await self.clients.matchAll({type:'window'})) client.postMessage({type:'updated'});
  })());
});

async function networkFirst(req){
  const cache = await caches.open(VERSION);
  try {
    const res = await fetch(req);
    if (res.ok) cache.put(req, res.clone());
    return res;
  } catch(e){
    return (await cache.match(req)) || (await cache.match(req, {ignoreSearch:true})) ||
      new Response(JSON.stringify({error: 'offline'}), {status: 503, headers: {'Content-Type': 'application/json'}});
  }
}

async function cacheFirst(req){
  const cache = await caches.open(VERSION);
  const hit = await cache.match(req);
  if (hit) return hit;
  const res = await fetch(req);
  if (res.ok) cache.put(req, res.clone());
  return res;
}

self.addEventListener('fetch', e => {
  const req = e.request;
  if (req.method !== 'GET') return;  // writes go to the network (or the app's own offline queue)
  const url = new URL(req.url);
  if (url.origin !== location.origin) return;
  if (req.mode === 'navigate'){
    e.respondWith(fetch(req).catch(async () => (await caches.match('/')) || Response.error()));
    return;
  }
  if (url.pathname.startsWith('/api/')){
    if (API_PREFIXES.some(p => url.pathname.startsWith(p))) e.respondWith(networkFirst(req));
    return;
  }
  e.respondWith(cacheFirst(req));
});
