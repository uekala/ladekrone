// Service Worker der Web-App: App-Dateien offline, Preisdaten frisch mit Rückfall auf den Cache.
const VERSION = "__VERSION__";
const SHELL = `ladekrone-app-${VERSION}`;
const DATA = "ladekrone-data";
const MAX_DATA_ENTRIES = 120;
const DATA_TIMEOUT_MS = 6000;
const PAGE_TIMEOUT_MS = 4000;
// Kam gerade keine Antwort, warten die nächsten Abrufe kürzer: Seite, Grunddaten und Kacheln
// folgen aufeinander, sonst addierten sich die Wartezeiten.
const SHORT_TIMEOUT_MS = 1000;
const SLOW_MS = 20000;
const GIVE_UP_MS = 20000; // hängende Abrufe abbrechen, sie blockieren sonst neue
// Stil und Skripte tragen die Version in der Adresse. So kann nie eine neue Datei
// auf eine alte aus dem Cache treffen, etwa ein neues app.js auf ein altes pricing.js.
const SHELL_FILES = [
  "./",
  `app.css?v=${VERSION}`,
  `app.js?v=${VERSION}`,
  `pricing.js?v=${VERSION}`,
  `i18n.js?v=${VERSION}`,
  `route.js?v=${VERSION}`,
  "manifest.webmanifest",
  "datenschutz.html",
  "privacy.html",
  "icons/icon-192.png",
  "icons/icon-512.png",
  "../assets/icon.svg",
  "../assets/fonts/atkinson-400.woff2",
  "../assets/fonts/atkinson-700.woff2",
  "../assets/fonts/bricolage.woff2",
];

self.addEventListener("install", (event) => {
  // cache: "reload" umgeht den HTTP-Cache, damit wirklich die Dateien dieser Version im Cache landen.
  const files = SHELL_FILES.map((url) => new Request(url, { cache: "reload" }));
  event.waitUntil(caches.open(SHELL).then((cache) => cache.addAll(files)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) => Promise.all(keys.filter((k) => k.startsWith("ladekrone-app-") && k !== SHELL).map((k) => caches.delete(k))))
      .then(() => self.clients.claim()),
  );
});

async function trim(cache) {
  const keys = await cache.keys();
  for (const key of keys.slice(0, Math.max(0, keys.length - MAX_DATA_ENTRIES))) await cache.delete(key);
}

async function fromCache(request) {
  const cached = await caches.match(request);
  if (!cached) return null;
  const headers = new Headers(cached.headers);
  headers.set("x-ladekrone-cache", "1");
  return new Response(await cached.blob(), { status: cached.status, statusText: cached.statusText, headers });
}

let slowUntil = 0;

/** Antwort aus dem Netz oder null, wenn sie nicht rechtzeitig kommt. */
async function inTime(network, ms) {
  let timer;
  const limit = Date.now() < slowUntil ? SHORT_TIMEOUT_MS : ms;
  const late = new Promise((resolve) => {
    timer = setTimeout(resolve, limit, null);
  });
  try {
    const response = await Promise.race([network, late]);
    slowUntil = response ? 0 : Date.now() + SLOW_MS;
    return response;
  } finally {
    clearTimeout(timer);
  }
}

function fetchLimited(request) {
  const abort = new AbortController();
  const timer = setTimeout(() => abort.abort(), GIVE_UP_MS);
  return fetch(request, { signal: abort.signal }).finally(() => clearTimeout(timer));
}

async function remember(request, response) {
  try {
    const cache = await caches.open(DATA);
    await cache.delete(request);
    await cache.put(request, response);
    await trim(cache);
  } catch {
    /* Speicher voll oder gesperrt: dann eben ohne Offline-Kopie */
  }
}

// Preisdaten: immer zuerst das Netz, damit niemand alte Preise sieht. Antwortet es nicht
// rechtzeitig (Funkloch, Tiefgarage) oder mit einem Serverfehler, hilft der Zwischenspeicher.
async function networkFirst(event) {
  const { request } = event;
  const network = fetchLimited(request).then((response) => {
    if (response.ok) event.waitUntil(remember(request, response.clone()));
    return response;
  });
  event.waitUntil(network.catch(() => {})); // auch eine späte Antwort noch merken
  try {
    const response = await inTime(network, DATA_TIMEOUT_MS);
    if (response && response.status < 500 && response.status !== 429) return response;
  } catch {
    /* kein Netz */
  }
  return (await fromCache(request)) || network;
}

// Seitenaufruf: aktuelle Seite aus dem Netz, bei schlechter Verbindung die gespeicherte.
async function page(request) {
  const network = fetchLimited(request);
  network.catch(() => {});
  try {
    const response = await inTime(network, PAGE_TIMEOUT_MS);
    if (response) return response;
  } catch {
    /* kein Netz */
  }
  const cache = await caches.open(SHELL);
  const saved = (await cache.match(request, { ignoreSearch: true })) || (await cache.match("./"));
  return saved || network.catch(() => Response.error());
}

// App-Dateien: genau diese Adresse aus dem Cache, sonst aus dem Netz. Eine Datei mit
// anderer Version (?v=…) gilt nur als Notbehelf, wenn das Netz fehlt.
async function cacheFirst(request) {
  const cache = await caches.open(SHELL);
  const cached = await cache.match(request);
  if (cached) return cached;
  try {
    const response = await fetch(request);
    if (response.ok) cache.put(request, response.clone());
    return response;
  } catch {
    return (await cache.match(request, { ignoreSearch: true })) || Response.error();
  }
}

self.addEventListener("fetch", (event) => {
  const { request } = event;
  if (request.method !== "GET") return;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;
  if (url.pathname.includes("/v1/")) {
    event.respondWith(networkFirst(event));
  } else if (request.mode === "navigate") {
    event.respondWith(page(request));
  } else {
    event.respondWith(cacheFirst(request));
  }
});
