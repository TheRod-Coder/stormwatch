// Keeps the app shell available offline. The outlook itself is always fetched fresh.
const CACHE = "stormwatch-v7";
const SHELL = ["./", "index.html", "config.js", "manifest.webmanifest",
  "vendor/leaflet/leaflet.js", "vendor/leaflet/leaflet.css", "icons/icon-192.png"];

self.addEventListener("install", e => {
  e.waitUntil(caches.open(CACHE).then(c => c.addAll(SHELL)).then(() => self.skipWaiting()));
});
self.addEventListener("activate", e => {
  e.waitUntil(caches.keys().then(keys => Promise.all(keys.filter(k => k !== CACHE).map(k => caches.delete(k))))
    .then(() => self.clients.claim()));
});
self.addEventListener("fetch", e => {
  const url = new URL(e.request.url);
  if (url.origin !== location.origin) return;           // outlook and map tiles: straight to the network
  // Network first, and past the browser's own cache (GitHub Pages lets it keep files for 10 minutes),
  // so a new version of the page shows up on the next open.
  e.respondWith(fetch(e.request, { cache: "no-cache" }).then(r => {
    const copy = r.clone();
    caches.open(CACHE).then(c => c.put(e.request, copy));
    return r;
  }).catch(() => caches.match(e.request)));
});

// Storm alerts. iPhone stops delivering if a push arrives without a notification, so always show one.
self.addEventListener("push", e => {
  let msg = { title: "Stormwatch", body: "Storm outlook changed. Tap to open." };
  try { msg = { ...msg, ...e.data.json() }; } catch {}
  e.waitUntil(self.registration.showNotification(msg.title, {
    body: msg.body, icon: "icons/icon-192.png", badge: "icons/icon-192.png", tag: "stormwatch", renotify: true,
  }));
});
self.addEventListener("notificationclick", e => {
  e.notification.close();
  e.waitUntil(clients.matchAll({ type: "window", includeUncontrolled: true }).then(list =>
    list.length ? list[0].focus() : clients.openWindow("./")));
});
