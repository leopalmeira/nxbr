/* NXBR PWA shell cache. APK downloads and financial API responses are never cached. */
const CACHE_NAME = "nxbr-app-shell-v22-visual-history-redemption";
const APP_SHELL = [
  "/",
  "/carteira",
  "/static/landing.css",
  "/static/handshake-monochrome.svg",
  "/static/styles.css?v=20261229-visual-history-redemption-receipts-v43",
  "/static/manifest.json",
  "/static/icon.svg",
  "/static/ed25519.js",
  "/static/qr.js",
  "/static/crypto-bridge.js",
  "/static/wallet-store.js",
  "/static/nfc-bridge.js",
  "/static/jsQR.js",
  "/static/app.js?v=20261229-visual-history-redemption-receipts-v43"
];

self.addEventListener("install", event => {
  event.waitUntil(
    caches.open(CACHE_NAME)
      .then(cache => cache.addAll(APP_SHELL))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", event => {
  event.waitUntil(
    caches.keys()
      .then(keys => Promise.all(keys
        // Remove only obsolete application-shell caches. Never touch wallet backup caches.
        .filter(key =>
          (key.startsWith("nxbr-offline-camera-") || key.startsWith("nxbr-app-shell-")) &&
          key !== CACHE_NAME
        )
        .map(key => caches.delete(key))
      ))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", event => {
  const request = event.request;
  const url = new URL(request.url);

  if (url.origin !== self.location.origin || request.method !== "GET") return;
  if (url.pathname.startsWith("/api/")) return;

  // Download endpoints must always reach the server/browser. Never serve or store APKs
  // from a stale PWA cache, which can cause repeated or incorrect download behaviour.
  if (url.pathname === "/download" ||
      url.pathname === "/download/" ||
      url.pathname.startsWith("/download/apk/") ||
      url.pathname.toLowerCase().endsWith(".apk")) {
    return;
  }

  if (request.mode === "navigate") {
    event.respondWith(
      fetch(request, { cache: "no-store" }).then(response => {
        if (response.ok && (url.pathname === "/" || url.pathname === "/carteira" || url.pathname === "/carteira/")) {
          const copy = response.clone();
          caches.open(CACHE_NAME).then(cache => cache.put(request, copy));
        }
        return response;
      }).catch(async () => {
        const cache = await caches.open(CACHE_NAME);
        return (await cache.match(request)) ||
          (url.pathname.startsWith("/carteira") ? await cache.match("/carteira") : await cache.match("/")) ||
          Response.error();
      })
    );
    return;
  }

  event.respondWith(
    caches.open(CACHE_NAME).then(async cache => {
      const cached = await cache.match(request);
      if (cached) return cached;
      const response = await fetch(request);
      if (response.ok && response.type === "basic") {
        cache.put(request, response.clone());
      }
      return response;
    })
  );
});
