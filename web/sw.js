// Service worker Expenses: застосунок відкривається без мережі.
//  - сторінка й іконки: спершу мережа, без неї — збережена копія;
//  - GET-запити до API: спершу мережа, без неї — останні збережені дані
//    (з позначкою X-From-Cache). Кеш даних очищається при виході з акаунта.
const SHELL = "exp-shell-v7", DATA = "exp-api";
const BASE = new URL(self.registration.scope).pathname;
const FILES = ["", "index.html", "manifest.json", "icon.svg", "icon-192.png", "icon-512.png", "icon-maskable-512.png",
               "apple-touch-icon.png", "favicon-32.png"].map(f => BASE + f);

self.addEventListener("install", e => {
  e.waitUntil(caches.open(SHELL).then(c => c.addAll(FILES)).then(() => self.skipWaiting()));
});
self.addEventListener("activate", e => {
  e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => k.startsWith("exp-shell") && k !== SHELL).map(k => caches.delete(k))))
    .then(() => self.clients.claim()));
});

self.addEventListener("fetch", e => {
  const req = e.request, url = new URL(req.url);
  if (req.method !== "GET") return;
  if (req.mode === "navigate" && /admin/.test(url.pathname)) return;   // адмін-панель не кешуємо
  if (req.mode === "navigate") {           // будь-яка сторінка застосунку, зокрема /u/<логін>
    e.respondWith(fetch(req).then(r => { caches.open(SHELL).then(c => c.put(BASE, r.clone())); return r; })
      .catch(() => caches.match(BASE)));
    return;
  }
  if (url.origin === location.origin) {
    e.respondWith(fetch(req).catch(() => caches.match(req)));
    return;
  }
  if (url.hostname.startsWith("api.") && url.pathname.startsWith("/v1/") && !url.pathname.endsWith(".csv")) {
    e.respondWith(fetch(req).then(r => {
      if (r.ok) { const copy = r.clone(); caches.open(DATA).then(c => c.put(req.url, copy)); }
      return r;
    }).catch(async () => {
      const hit = await (await caches.open(DATA)).match(req.url);
      if (!hit) throw new Error("offline");
      const h = new Headers(hit.headers); h.set("X-From-Cache", "1");
      return new Response(await hit.blob(), { status: 200, headers: h });
    }));
  }
});
