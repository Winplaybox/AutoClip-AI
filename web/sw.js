const VERSION = "dev";
const scope = new URL(self.registration.scope);
const prefix = "autoclip-shell:" + scope.pathname + ":";
const cacheName = prefix + VERSION;
const index = new URL("index.html", scope).href;
const versioned = name => VERSION === "dev" ? name : name + "?v=" + VERSION;
const assets = new Set([
  index,
  ...["styles.css", "config.js", "app.js", "pwa.js"].map(versioned),
  "theme.js", "manifest.webmanifest", "assets/favicon.svg",
  "assets/icon-192.png", "assets/icon-512.png", "assets/icon-maskable-512.png",
].map(path => new URL(path, scope).href));

self.addEventListener("install", event => {
  event.waitUntil((async () => {
    const cache = await caches.open(cacheName);
    await cache.addAll([...assets].map(url => new Request(url, { cache: "reload", redirect: "error" })));
    await self.skipWaiting();
  })());
});

self.addEventListener("activate", event => {
  event.waitUntil((async () => {
    const names = await caches.keys();
    await Promise.all(names.filter(name => name.startsWith(prefix) && name !== cacheName)
      .map(name => caches.delete(name)));
    await self.clients.claim();
  })());
});

self.addEventListener("fetch", event => {
  const { request } = event;
  if (request.method !== "GET") return;
  const url = new URL(request.url);
  const page = request.mode === "navigate" && url.origin === scope.origin &&
    (url.pathname === scope.pathname || url.pathname === scope.pathname + "index.html");
  if (!page && !assets.has(url.href)) return;
  event.respondWith((async () => {
    if (page) {
      try { return await fetch(request); } catch { /* use the offline shell */ }
    }
    const cache = await caches.open(cacheName);
    return await cache.match(page ? index : request) || fetch(request);
  })());
});
