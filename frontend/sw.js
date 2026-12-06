// Caches the app shell so it opens instantly. API calls and clips always go to the network.
const CACHE = "zofax-v11";
const SHELL = ["/", "/index.html", "/styles.css", "/js/app.js", "/js/ui.js", "/js/api.js", "/js/chart.js", "/manifest.webmanifest", "/icons/logo.png", "/icons/favicon-64.png", "/icons/icon-192.png", "/fonts/Orbitron.woff2", "/fonts/Rajdhani-500.woff2", "/fonts/Rajdhani-600.woff2", "/fonts/Rajdhani-700.woff2", "/fonts/JetBrainsMono.woff2"];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});
self.addEventListener("activate", (e) => {
  e.waitUntil(
    caches.keys().then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});
// Push notifications (iPhone home-screen app, Android, desktop browsers).
self.addEventListener("push", (e) => {
  let d = {};
  try { d = e.data ? e.data.json() : {}; } catch { d = { body: e.data && e.data.text() }; }
  e.waitUntil(self.registration.showNotification(d.title || "ZofaxClipping", {
    body: d.body || "", tag: d.tag, data: { url: d.url || "/" }, icon: "/icons/icon-192.png", badge: "/icons/favicon-64.png",
  }));
});
self.addEventListener("notificationclick", (e) => {
  e.notification.close();
  const url = (e.notification.data && e.notification.data.url) || "/";
  e.waitUntil(self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((wins) => {
    for (const w of wins) { if ("focus" in w) { w.postMessage({ url }); return w.focus(); } }
    return self.clients.openWindow(url);
  }));
});

self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET" || url.origin !== location.origin) return;
  if (url.pathname.startsWith("/api/") || url.pathname.startsWith("/files/")) return;
  // Network first, fall back to cache when offline.
  e.respondWith(
    fetch(e.request).then((res) => {
      const copy = res.clone();
      if (res.ok) caches.open(CACHE).then((c) => c.put(url.pathname === "/" ? "/" : e.request, copy));
      return res;
    }).catch(() => caches.match(url.pathname === "/" ? "/" : e.request))
  );
});
