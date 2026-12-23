// Keeps the app shell available offline. The outlook itself is always fetched fresh.
importScripts("care-core.js");
const CACHE = "stormwatch-v17";
const PREFS = "stormwatch-prefs";          // the page stores the chosen language and the family code here
const SHELL = ["./", "index.html", "config.js", "care-core.js", "care.js", "manifest.webmanifest",
  "vendor/leaflet/leaflet.js", "vendor/leaflet/leaflet.css", "icons/icon-192.png"];

self.addEventListener("install", e => {
  e.waitUntil(caches.open(CACHE).then(c => c.addAll(SHELL)).then(() => self.skipWaiting()));
});
self.addEventListener("activate", e => {
  e.waitUntil(caches.keys().then(keys => Promise.all(keys.filter(k => k !== CACHE && k !== PREFS).map(k => caches.delete(k))))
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
// Alerts carry English and Spanish; show the language chosen in the app, else the phone's.
async function language() {
  try {
    const r = await (await caches.open(PREFS)).match("lang");
    if (r) return await r.text();
  } catch {}
  return (self.navigator.language || "").toLowerCase().startsWith("es") ? "es" : "en";
}
// Pet care reminders arrive encrypted; the family code on this phone opens them. Without it, show the plain fallback.
async function showCare(msg, lang, es) {
  let text = { title: es ? msg.title_es : msg.title, body: es ? msg.body_es : msg.body };
  try {
    const code = await (await (await caches.open(PREFS)).match("family")).text();
    text = (await CareCore.open(code, msg.care))[lang === "es" ? "es" : "en"];
  } catch {}
  return self.registration.showNotification(text.title, { body: text.body, icon: "icons/icon-192.png",
    badge: "icons/icon-192.png", tag: "care-" + msg.ref });
}
// Every storm alert gets its own tag, so each one stays on the phone instead of replacing the last.
// If anything here fails, still show the alert: iPhone drops alerts (and later the whole sign-up) otherwise,
// and the push also carries a plain copy the phone shows by itself as a last resort.
self.addEventListener("push", e => {
  let msg = { title: "Stormwatch", body: "Storm outlook changed. Tap to open." };
  try { msg = { ...msg, ...e.data.json() }; } catch {}
  const plain = () => self.registration.showNotification(msg.title, {
    body: msg.body, icon: "icons/icon-192.png", tag: "storm-" + Date.now() });
  e.waitUntil(language().then(async lang => {
    const es = lang === "es" && msg.title_es;
    if (msg.care) return showCare(msg, lang, es);
    return self.registration.showNotification(es ? msg.title_es : msg.title, {
      body: es ? msg.body_es : msg.body, icon: "icons/icon-192.png", badge: "icons/icon-192.png",
      tag: "storm-" + Date.now(),
    });
  }).catch(plain));
});
self.addEventListener("notificationclick", e => {
  e.notification.close();
  const tab = (e.notification.tag || "").startsWith("care-") ? "care" : "storm";
  e.waitUntil(clients.matchAll({ type: "window", includeUncontrolled: true }).then(list =>
    list.length ? (list[0].postMessage({ tab }), list[0].focus()) : clients.openWindow(tab === "care" ? "./#care" : "./")));
});
