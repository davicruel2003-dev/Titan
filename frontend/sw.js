const VERSION = new URL(self.location.href).searchParams.get("v") || "dev";
const CACHE = "titan-shell-" + VERSION;
const SHELL = ["/", "/static/app.css", "/static/app.js", "/static/lightweight-charts.js", "/manifest.webmanifest", "/static/icon.svg"];

function freshPath(pathname) {
  return pathname === "/" || pathname === "/sw.js" || pathname === "/manifest.webmanifest" || pathname === "/static/app.js" || pathname === "/static/app.css" || pathname === "/static/lightweight-charts.js";
}

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE).then((cache) => cache.addAll(SHELL).catch(() => undefined)).then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) => Promise.all(keys.filter((key) => key !== CACHE).map((key) => caches.delete(key)))).then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);
  if (url.origin !== self.location.origin) return;
  if (url.pathname.startsWith("/api/") || url.pathname === "/ws") return;
  if (!freshPath(url.pathname) && url.pathname !== "/static/icon.svg") return;
  event.respondWith(
    fetch(event.request).then((response) => {
      if (response && response.ok) {
        const copy = response.clone();
        caches.open(CACHE).then((cache) => cache.put(event.request, copy).catch(() => undefined));
      }
      return response;
    }).catch(() => caches.match(event.request).then((hit) => hit || caches.match(event.request, { ignoreSearch: true })))
  );
});
