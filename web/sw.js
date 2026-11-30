self.addEventListener("install", event => {
  event.waitUntil(self.skipWaiting());
});

self.addEventListener("activate", event => {
  event.waitUntil((async () => {
    const prefix = "autoclip-shell:" + new URL(self.registration.scope).pathname + ":";
    const names = await caches.keys();
    await Promise.all(names.filter(name => name.startsWith(prefix))
      .map(name => caches.delete(name)));
    await self.registration.unregister();
  })());
});
