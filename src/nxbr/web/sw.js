/* NxBr PWA shell cache. Financial API responses are never cached. */
const CACHE_NAME = "nxbr-offline-v20-pix-withdraw-fix";
const APP_SHELL = ["/","/carteira","/static/landing.css","/static/handshake-monochrome.svg","/static/styles.css?v=20261216-pix-withdraw-fix-v15","/static/manifest.json","/static/icon.svg","/static/ed25519.js","/static/qr.js","/static/crypto-bridge.js","/static/wallet-store.js","/static/nfc-bridge.js","/static/app.js?v=20261216-pix-withdraw-fix-v15"];
self.addEventListener("install", event => event.waitUntil(caches.open(CACHE_NAME).then(cache => cache.addAll(APP_SHELL)).then(() => self.skipWaiting())));
self.addEventListener("activate", event => event.waitUntil(caches.keys().then(keys => Promise.all(keys.filter(key => key.startsWith("nxbr-offline-") && key !== CACHE_NAME).map(key => caches.delete(key)))).then(() => self.clients.claim())));
self.addEventListener("fetch", event => {
  const url = new URL(event.request.url);
  if (url.origin !== self.location.origin || url.pathname.startsWith("/api/") || event.request.method !== "GET") return;
  if (event.request.mode === "navigate") {
    event.respondWith(fetch(event.request).then(response => {
      if (response.ok) caches.open(CACHE_NAME).then(cache => cache.put(event.request, response.clone()));
      return response;
    }).catch(async () => (await caches.match(event.request)) || Response.error()));
    return;
  }
  event.respondWith(caches.match(event.request).then(cached => cached || fetch(event.request).then(response => {
    if (response.ok && response.type === "basic") caches.open(CACHE_NAME).then(cache => cache.put(event.request, response.clone()));
    return response;
  })));
});
