import { evaluate, localTime, tilesForRadius, distanceKm, offerRank, PRICE_STALE_MS } from "./pricing.js";
import { TEXT, pickLang } from "./i18n.js";
import { parseRoute, routeRequest, stationsAlong, tilesAlong } from "./route.js";

const DATA = "../v1/";
const SHOWN = 30; // so viele Stationen höchstens in der Liste
const $ = (id) => document.getElementById(id);

const store = {
  get(key, fallback) {
    try {
      const raw = localStorage.getItem(`ladekrone.${key}`);
      return raw === null ? fallback : JSON.parse(raw);
    } catch {
      return fallback;
    }
  },
  set(key, value) {
    try {
      localStorage.setItem(`ladekrone.${key}`, JSON.stringify(value));
    } catch {
      /* privater Modus: dann eben ohne Merken */
    }
  },
};

// Sprache: gespeicherte Wahl, sonst die des Browsers
// (ohne Seite, etwa in Tests, immer Deutsch)
const lang = pickLang(store.get("lang", null), typeof document === "undefined" ? [] : navigator.languages);
const T = TEXT[lang];

const euro = new Intl.NumberFormat(T.locale, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const one = new Intl.NumberFormat(T.locale, { minimumFractionDigits: 1, maximumFractionDigits: 1 });
const whole = new Intl.NumberFormat(T.locale);
const clock = new Intl.DateTimeFormat(T.locale, { timeZone: "Europe/Berlin", hour: "2-digit", minute: "2-digit" });
const dateLong = new Intl.DateTimeFormat(T.locale, {
  timeZone: "Europe/Berlin", day: "numeric", month: "long", hour: "2-digit", minute: "2-digit",
});
const dateShort = new Intl.DateTimeFormat(T.locale, {
  timeZone: "Europe/Berlin", day: "2-digit", month: "2-digit", year: "numeric",
});
// Bleibt die App lange offen (installiert im Hintergrund), soll ein neuer Datenstand
// des Sammlers trotzdem ankommen: meta.json höchstens so lange wiederverwenden.
const META_MAX_AGE_MS = 15 * 60 * 1000;
// Kam statt frischer Daten nur der Zwischenspeicher: nach dieser Zeit neu versuchen.
const RETRY_MS = 60 * 1000;
// Danach gilt ein Abruf als gescheitert, statt ewig „wird geladen“ zu zeigen.
const LOAD_TIMEOUT_MS = 25 * 1000;
// Eigener Standort: beim Zurückkehren neu bestimmen, wenn er älter ist als das …
const GPS_MAX_AGE_MS = 2 * 60 * 1000;
// … und die Anzeige nur bei einer nennenswerten Bewegung neu aufbauen.
const GPS_MOVED_KM = 0.3;
const CONNECTORS = { ccs: "CCS", type2: T.type2, chademo: "CHAdeMO" };

// ---------------------------------------------------------------------------
// Zustand und Einstellungen (nur auf diesem Gerät)
// ---------------------------------------------------------------------------


const state = {
  meta: null,
  metaFetched: 0,
  tiles: new Map(), // Kachel → {stations, retryAt}
  place: null, // {lat, lon, label, gps}
  shown: null, // Ort oder Strecke, zu der die Ergebnisse auf der Seite gehören
  located: 0, // wann der eigene Standort zuletzt bestimmt wurde
  filters: { power: 0, radius: 10, operator: "", connector: "any", tariff: "adhoc", charge: 0, detour: 0, corridor: 5, ...store.get("filters", {}) },
  route: null, // Strecke ab state.place: {to, line, at, km, minutes}
  section: 0, // Abschnitt der Strecke, 0 = ganze Strecke, sonst je 100 km
  quarter: null,
  offline: false,
  check: null, // Preise für den Tarif-Vergleich des Gewinners
};

// ---------------------------------------------------------------------------
// Hilfen
// ---------------------------------------------------------------------------

const esc = (value) =>
  String(value ?? "").replace(/[&<>"']/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[ch]);

function splitAddress(address) {
  if (!address) return { street: "", city: "" };
  const parts = address.split(", ");
  const last = parts.length > 1 ? parts.pop() : "";
  return { street: parts.join(", "), city: last.replace(/^\d{5}\s+/, "") };
}

function when(ms) {
  const now = localTime(Date.now());
  const then = localTime(ms);
  const sameDay = now.year === then.year && now.month === then.month && now.day === then.day;
  const tomorrow = localTime(ms - 86400000);
  const isTomorrow = tomorrow.year === now.year && tomorrow.month === now.month && tomorrow.day === now.day;
  const prefix = sameDay ? "" : isTomorrow ? T.tomorrow : T.dayAfter;
  return `${prefix}${T.clock(clock.format(ms))}`;
}

function routeUrl(lat, lon) {
  const apple = /iPad|iPhone|iPod/.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
  return apple
    ? `https://maps.apple.com/?daddr=${lat},${lon}`
    : `https://www.google.com/maps/dir/?api=1&destination=${lat},${lon}`;
}

/** Lage einer Station: Entfernung oder, mit Strecke, Kilometer ab Start und Abstand. */
const whereText = (offer) =>
  offer.atKm === null
    ? T.away(one.format(offer.distanceKm))
    : T.onRoute(whole.format(Math.round(offer.atKm)), one.format(offer.distanceKm));

function facts(offer) {
  const items = [whereText(offer)];
  if (offer.powerKw) items.push(`${whole.format(Math.round(offer.powerKw))} kW`);
  const plugs = offer.connectors.map((k) => CONNECTORS[k] || k).join(", ");
  const kind = [offer.current ? offer.current.toUpperCase() : "", plugs].filter(Boolean).join(" ");
  if (kind) items.push(kind);
  if (offer.points > 1) items.push(T.points(offer.points));
  return items;
}

function feeText(price) {
  const parts = [];
  if (price.sessionFee) parts.push(T.sessionFee(euro.format(price.sessionFee)));
  if (price.minuteFee) {
    parts.push(
      price.minuteFeeFrom
        ? T.blockFee(euro.format(price.minuteFee), price.minuteFeeFrom)
        : T.timeFee(euro.format(price.minuteFee)),
    );
  }
  return parts.join(". ");
}

function untilText(offer) {
  if (!offer.until) return "";
  if (offer.nextPrice === null && offer.limitedHours) return T.openUntil(when(offer.until));
  if (offer.nextPrice === null) return T.untilNone(when(offer.until));
  return T.untilNext(when(offer.until), euro.format(offer.nextPrice));
}

// Zuletzt gesetzter Inhalt je Element. Unveränderte Bereiche bleiben unangetastet: Sonst
// klappten bei jeder Aktualisierung offene Stationen zu und Eingabefelder verlören den Fokus.
const lastHtml = new WeakMap();
function setHtml(el, html) {
  if (lastHtml.get(el) === html) return;
  const open = new Set([...el.querySelectorAll("details[open]")].map((d) => d.dataset.id));
  el.innerHTML = html;
  lastHtml.set(el, html);
  if (open.size) for (const d of el.querySelectorAll("details")) d.open = open.has(d.dataset.id);
}

function note(text, kind = "", retry = null) {
  const el = $("note");
  el.textContent = text;
  el.className = `note ${kind}`;
  el.hidden = !text;
  // Bei einem Ladefehler gleich hier neu versuchen, statt die Seite neu laden zu müssen.
  if (retry) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "note-retry";
    button.textContent = T.retry;
    button.addEventListener("click", () => { note(""); retry(); });
    el.append(" ", button);
  }
}

// ---------------------------------------------------------------------------
// Daten laden
// ---------------------------------------------------------------------------

async function getJson(path) {
  const abort = new AbortController();
  const timer = setTimeout(() => abort.abort(), LOAD_TIMEOUT_MS);
  try {
    // no-cache: beim Server nachfragen, statt bis zu 10 Minuten alte Dateien aus dem
    // HTTP-Cache zu nehmen. Sonst träfe eine neue meta.json auf alte Kacheln.
    const response = await fetch(DATA + path, { cache: "no-cache", signal: abort.signal });
    if (!response.ok) throw new Error(`${path}: ${response.status}`);
    const cached = response.headers.get("x-ladekrone-cache") === "1";
    if (cached) state.offline = true;
    return { data: await response.json(), cached };
  } finally {
    clearTimeout(timer);
  }
}

let metaPromise = null;
function loadMeta() {
  if (state.meta && Date.now() - state.metaFetched < META_MAX_AGE_MS) return Promise.resolve(state.meta);
  // Start und erste Suche fragen gleichzeitig: ein gemeinsamer Abruf genügt.
  metaPromise ??= fetchMeta().finally(() => {
    metaPromise = null;
  });
  return metaPromise;
}

async function fetchMeta() {
  const retrySoon = () => Date.now() - META_MAX_AGE_MS + RETRY_MS;
  let result;
  try {
    result = await getJson("meta.json");
  } catch (error) {
    if (!state.meta) throw error;
    state.metaFetched = retrySoon();
    return state.meta; // ohne Netz mit dem bisherigen Stand weiter
  }
  const meta = result.data;
  // Neuer Datenstand: geladene Kacheln verwerfen, sonst blieben alte Preise stehen. Eine neue
  // Map statt clear(), damit ein noch laufender Abruf nichts Altes hineinschreibt.
  if (state.meta && state.meta.generated !== meta.generated) state.tiles = new Map();
  meta.tileSet = new Set(meta.tiles);
  state.meta = meta;
  state.metaFetched = result.cached ? retrySoon() : Date.now();
  $("stand").textContent = T.stand(dateLong.format(new Date(meta.generated)));
  return meta;
}

export async function loadTiles(lat, lon, radius) {
  return loadKeys((tileDeg) => tilesForRadius(lat, lon, radius, tileDeg));
}

async function loadKeys(select) {
  const meta = await loadMeta();
  const keys = select(meta.tile_deg).filter((k) => meta.tileSet.has(k));
  const tiles = state.tiles;
  const now = Date.now();
  const missing = keys.filter((k) => !tiles.has(k) || tiles.get(k).retryAt <= now);
  const results = await Promise.allSettled(missing.map((k) => getJson(`tiles/${k}.json`)));
  let failed = 0;
  results.forEach((result, i) => {
    if (result.status === "fulfilled") {
      const { data, cached } = result.value;
      tiles.set(missing[i], { stations: data.stations || [], retryAt: cached ? Date.now() + RETRY_MS : Infinity });
    } else if (!tiles.has(missing[i])) failed += 1;
  });
  return { stations: keys.flatMap((k) => tiles.get(k)?.stations || []), failed };
}

// Ortsverzeichnis für Suche und "In der Nähe von …"
let placesPromise = null;
function loadPlaces() {
  placesPromise ??= getJson("places.json").then(({ data }) => buildPlaceIndex(data.places)).catch(() => {
    placesPromise = null;
    return null;
  });
  return placesPromise;
}

const fold = (s) => s.toLowerCase().normalize("NFD").replace(/[̀-ͯ]/g, "").replace(/ß/g, "ss");
const foldUmlaut = (s) =>
  s.toLowerCase().replace(/ä/g, "ae").replace(/ö/g, "oe").replace(/ü/g, "ue").replace(/ß/g, "ss")
    .normalize("NFD").replace(/[̀-ͯ]/g, "");

export function buildPlaceIndex(rows) {
  const postcodes = rows.map(([plz, city, lat, lon, n]) => ({ plz, city, lat, lon, n }));
  // Gleichnamige Orte zusammenfassen, solange sie nah beieinander liegen (Berlin hat viele PLZ).
  const byName = new Map();
  for (const p of postcodes) {
    const key = fold(p.city);
    const clusters = byName.get(key) || [];
    let cluster = clusters.find((c) => distanceKm(c.lat, c.lon, p.lat, p.lon) < 25);
    if (!cluster) {
      cluster = { city: p.city, lat: 0, lon: 0, n: 0, plz: p.plz, top: 0 };
      clusters.push(cluster);
    }
    cluster.lat = (cluster.lat * cluster.n + p.lat * p.n) / (cluster.n + p.n);
    cluster.lon = (cluster.lon * cluster.n + p.lon * p.n) / (cluster.n + p.n);
    cluster.n += p.n;
    if (p.n > cluster.top) {
      cluster.top = p.n;
      cluster.plz = p.plz;
    }
    byName.set(key, clusters);
  }
  const cities = [];
  for (const clusters of byName.values()) {
    for (const c of clusters) {
      const hint = clusters.length > 1 ? T.plzHint(c.plz.slice(0, 2)) : "";
      const words = [c.city, ...c.city.split(/[\s-]+/).slice(1)];
      cities.push({ ...c, hint, keys: words.flatMap((w) => [fold(w), foldUmlaut(w)]) });
    }
  }
  cities.sort((a, b) => b.n - a.n);
  return { postcodes, cities };
}

export function searchPlaces(index, query) {
  const q = query.trim();
  if (!q) return [];
  // „47798“, aber auch „47798 Krefeld“ oder „D-47798“
  const plz = /^(?:D[\s-]*)?(\d{1,5})(?!\d)/i.exec(q)?.[1];
  if (plz) {
    return index.postcodes
      .filter((p) => p.plz.startsWith(plz))
      .slice(0, 8)
      .map((p) => ({ label: `${p.plz} ${p.city}`, hint: "", lat: p.lat, lon: p.lon }));
  }
  const a = fold(q);
  const b = foldUmlaut(q);
  return index.cities
    .filter((c) => c.keys.some((k) => k.startsWith(a) || k.startsWith(b)))
    .slice(0, 8)
    .map((c) => ({ label: c.city, hint: c.hint, lat: c.lat, lon: c.lon }));
}

function nearestCity(index, lat, lon) {
  let best = null;
  for (const p of index.postcodes) {
    const d = distanceKm(lat, lon, p.lat, p.lon);
    if (d < 15 && (!best || d < best.d)) best = { d, city: p.city };
  }
  return best?.city || null;
}

// ---------------------------------------------------------------------------
// Anzeige
// ---------------------------------------------------------------------------

function oldPriceDate(price) {
  const updated = Date.parse(price.updated ?? "");
  if (Number.isNaN(updated) || Date.now() - updated <= PRICE_STALE_MS) return "";
  return dateShort.format(updated);
}

function totalText(offer, short = false) {
  if (offer.totalCost == null || !offer.chargeKwh) return "";
  const total = (short ? T.totalShort : T.total)(whole.format(offer.chargeKwh), euro.format(offer.totalCost));
  if (offer.detourCost == null) return total;
  const cost = euro.format(offer.detourCost);
  return short ? `${total} · ${T.detourShort(cost)}` : `${total}, ${T.detour(cost, one.format(offer.detourKm))}`;
}

function trendText(offer) {
  if (offer.previousPrice == null || !offer.priceSince) return "";
  const since = Date.parse(`${offer.priceSince}T12:00:00Z`);
  const cents = Math.round((offer.price.kwh - offer.previousPrice) * 100);
  if (Number.isNaN(since) || !cents) return "";
  return T.trend(cents > 0, dateShort.format(since), whole.format(Math.abs(cents)), euro.format(offer.previousPrice));
}

/** Ab wie vielen kWh im Monat sich ein Tarif mit Grundgebühr gegenüber ad hoc lohnt. */
export function breakEvenKwh(monthlyFee, adhocKwh, tariffKwh) {
  const saving = adhocKwh - tariffKwh;
  if (!(monthlyFee > 0) || !(saving > 1e-9)) return null;
  return monthlyFee / saving;
}

function renderTariffCheck(offer, adhoc) {
  if (offer.price.tariff === "adHoc" || !adhoc) return "";
  const saving = adhoc.price.kwh - offer.price.kwh;
  if (!(saving > 1e-9)) {
    return `<aside class="check"><strong>${esc(T.noBenefit)}</strong>
      <p>${esc(T.adhocCosts(euro.format(adhoc.price.kwh)))}</p></aside>`;
  }
  const fee = Number(store.get("monthlyFee", 0)) || 0;
  const even = breakEvenKwh(fee, adhoc.price.kwh, offer.price.kwh);
  const result = even === null ? T.enterFee : T.worthFrom(whole.format(Math.ceil(even)));
  return `<aside class="check" aria-label="${esc(T.checkLabel)}">
    <strong>${esc(T.cheaperBy(whole.format(Math.round(saving * 100)), euro.format(adhoc.price.kwh)))}</strong>
    <label>${esc(T.monthlyFee)}
      <input id="monthly-fee" type="number" inputmode="decimal" min="0" max="99" step="0.01" value="${fee || ""}" placeholder="${esc(T.feePlaceholder)}"> €</label>
    <p id="check-result">${esc(result)}</p>
  </aside>`;
}

const adhocText = (offer) => (offer.adhocKwh == null ? "" : euro.format(offer.adhocKwh));

function priceNote(offer) {
  const kind = offer.price.tariff;
  if (kind === "own") {
    return `<p class="price-note"><strong>${esc(offer.price.tariffName)}</strong>${esc(T.ownNote(adhocText(offer)))}</p>`;
  }
  if (kind && kind !== "adHoc") {
    const label = offer.price.tariffName || { contract: T.contract, subscription: T.subscription }[kind] || kind;
    return `<p class="price-note"><strong>${esc(label)}</strong>${esc(T.tariffNote)}</p>`;
  }
  return `<p class="price-note"><strong>${esc(T.adhocStrong)}</strong>${esc(T.adhocNote)}</p>`;
}

function renderWinner(offer, near = false) {
  const { street, city } = splitAddress(offer.address);
  const fees = feeText(offer.price);
  return `<article class="winner" aria-labelledby="winner-price">
    <p class="label"><img src="icons/icon-192.png" alt="">${esc(near ? (state.route ? T.firstOnRoute : T.nearest) : state.route ? T.cheapestRoute : T.cheapestNow)}</p>
    <p class="price" id="winner-price"><span class="num">${euro.format(offer.price.kwh)}</span><span class="unit">€/kWh</span></p>
    ${totalText(offer) ? `<p class="total">${esc(totalText(offer))}</p>` : ""}
    ${priceNote(offer)}
    ${oldPriceDate(offer.price) ? `<p class="price-old">${esc(T.oldPrice(oldPriceDate(offer.price)))}</p>` : ""}
    ${trendText(offer) ? `<p class="trend">${esc(trendText(offer))}</p>` : ""}
    <p class="who">${esc(offer.operator || T.unknownNetwork)}</p>
    <p class="addr">${esc([street, city].filter(Boolean).join(", "))}</p>
    <ul class="facts">${facts(offer).map((f) => `<li>${esc(f)}</li>`).join("")}</ul>
    ${offer.until ? `<p class="until">${esc(untilText(offer))}</p>` : ""}
    ${fees ? `<p class="fees">${esc(fees)}</p>` : ""}
    <div class="actions"><a class="btn primary" href="${routeUrl(offer.latitude, offer.longitude)}" target="_blank" rel="noopener">${esc(T.route)}</a></div>
  </article>`;
}

const CLOCK_ICON =
  '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 2a10 10 0 1 1 0 20 10 10 0 0 1 0-20Zm0 2a8 8 0 1 0 0 16 8 8 0 0 0 0-16Zm0 2.2a1 1 0 0 1 1 1v4.4l3 1.8a1 1 0 1 1-1 1.7l-3.5-2.1a1 1 0 0 1-.5-.9V7.2a1 1 0 0 1 1-1Z"/></svg>';

function renderLater(outlook, current) {
  if (!outlook || !current || outlook.start === null || offerRank(outlook.offer) >= offerRank(current) - 1e-9) return "";
  const o = outlook.offer;
  const { city } = splitAddress(o.address);
  const old = oldPriceDate(o.price);
  const text = T.laterText(when(outlook.start), outlook.end ? when(outlook.end) : "", o.operator || T.unknown, city, one.format(o.distanceKm));
  return `<aside class="later" aria-label="${esc(T.laterLabel)}">${CLOCK_ICON}
    <strong>${esc(T.laterTitle(euro.format(o.price.kwh)))}</strong>
    <p>${esc(old ? `${text} · ${T.oldShort(old)}` : text)}</p>
  </aside>`;
}

const levelDot = (name) =>
  name ? `<span class="level ${name}" role="img" aria-label="${esc(T.levels[name])}" title="${esc(T.levels[name])}"></span>` : "";

/**
 * Ordnet Preise im Umkreis in günstig, mittel und teuer: je ein Drittel der Spanne
 * zwischen günstigstem und teuerstem Angebot. Bei weniger als 5 ct Spanne oder
 * weniger als drei Angeboten gibt es keine Einordnung.
 */
export function priceLevels(prices) {
  const known = prices.filter((p) => Number.isFinite(p));
  const low = Math.min(...known);
  const high = Math.max(...known);
  if (known.length < 3 || high - low < 0.05 - 1e-9) return () => null;
  const step = (high - low) / 3;
  return (price) => (price <= low + step + 1e-9 ? "low" : price >= high - step - 1e-9 ? "high" : "mid");
}

function renderList(offers, level = () => null) {
  if (!offers.length) return "";
  const rows = offers.map((o) => {
    const { street, city } = splitAddress(o.address);
    const fees = feeText(o.price);
    const head = [o.atKm === null ? `${one.format(o.distanceKm)} km` : whereText(o), o.powerKw ? `${whole.format(Math.round(o.powerKw))} kW` : "", o.current.toUpperCase()]
      .filter(Boolean)
      .join(" · ");
    const where = [street, city].filter(Boolean).join(", ");
    return `<li><details data-id="${esc(o.stationId)}">
      <summary>
        <span class="op">${esc(o.operator || T.unknownNetwork)}</span>
        <span class="p">${levelDot(level(o.price.kwh))}${euro.format(o.price.kwh)}<small>€/kWh</small></span>
        <span class="sub">${esc(head)}</span>
        ${where ? `<span class="sub addr">${esc(where)}</span>` : ""}
        ${o.price.tariff === "own" ? `<span class="change">${esc(T.ownShort(o.price.tariffName, adhocText(o)))}</span>` : ""}
        ${o.until ? `<span class="change">${esc(untilText(o))}</span>` : ""}
        ${oldPriceDate(o.price) ? `<span class="change old">${esc(T.oldShort(oldPriceDate(o.price)))}</span>` : ""}
        ${totalText(o, true) ? `<span class="change old">${esc(totalText(o, true))}</span>` : ""}
      </summary>
      <div class="detail">
        <p>${esc(facts(o).slice(1).join(", "))}</p>
        ${fees ? `<p>${esc(fees)}</p>` : ""}
        ${trendText(o) ? `<p>${esc(trendText(o))}</p>` : ""}
        <a class="btn" href="${routeUrl(o.latitude, o.longitude)}" target="_blank" rel="noopener">${esc(T.route)}</a>
      </div>
    </details></li>`;
  });
  return `<section class="more" aria-labelledby="more-title"><h3 id="more-title">${esc(T.more)}</h3>
    <ul class="list">${rows.join("")}</ul></section>`;
}

function renderEmpty(count) {
  const radius = state.filters.radius;
  const text = state.route
    ? count ? T.emptyRouteNoPrice(whole.format(count)) : T.emptyRoute
    : count ? T.emptyNoPrice(radius, whole.format(count)) : T.emptyNone(radius);
  const bigger = state.route ? null : [5, 10, 25, 50].find((r) => r > radius);
  const f = state.filters;
  const filtered = f.power > 0 || f.operator || f.connector !== "any";
  return `<div class="empty"><p>${esc(text)}</p><div class="actions">${
    bigger ? `<button class="btn" type="button" data-radius="${bigger}">${esc(T.bigger(bigger))}</button>` : ""
  }${filtered ? `<button class="btn ghost" type="button" data-reset>${esc(T.reset)}</button>` : ""}</div></div>`;
}

function updateOperatorOptions(stations) {
  const select = $("f-operator");
  const counts = new Map();
  for (const s of stations) {
    const name = s.o || s.b;
    if (name && (s.r || []).length) counts.set(name, (counts.get(name) || 0) + 1);
  }
  const names = [...counts.entries()].sort((a, b) => b[1] - a[1]).slice(0, 40).map(([n]) => n);
  const chosen = state.filters.operator;
  if (chosen && !names.includes(chosen)) names.unshift(chosen);
  names.sort((a, b) => a.localeCompare(b, lang));
  setHtml(
    select,
    `<option value="">${esc(T.allNetworks)}</option>` + names.map((n) => `<option value="${esc(n)}">${esc(n)}</option>`).join(""),
  );
  select.value = chosen;
}

function syncFilterControls() {
  const f = state.filters;
  $("f-power").value = String(f.power);
  $("f-radius").value = String(f.radius);
  $("f-connector").value = f.connector;
  $("f-tariff").value = f.tariff || "adhoc";
  $("f-charge").value = String(f.charge || 0);
  $("f-charge").classList.toggle("set", Boolean(f.charge));
  $("f-detour").value = String(f.detour || 0);
  $("f-detour").classList.toggle("set", f.detour > 0);
  $("f-radius").classList.toggle("set", f.radius !== 10 && !state.route);
  $("f-radius").closest("label").hidden = Boolean(state.route); // dort zählt der Abstand zur Strecke
  $("f-power").classList.toggle("set", f.power > 0);
  $("f-operator").classList.toggle("set", Boolean(f.operator));
  $("f-connector").classList.toggle("set", f.connector !== "any");
  $("f-tariff").classList.toggle("set", (f.tariff || "adhoc") !== "adhoc");
  // Der Knopf zeigt, wie viele Filter vom Standard abweichen.
  const active = document.querySelectorAll("#filters select.set").length;
  const toggle = $("filters-toggle");
  toggle.textContent = active ? T.filtersActive(active) : T.filters;
  toggle.classList.toggle("set", active > 0);
}

/** Leert die Ergebnisse; `winner` steht an ihrer Stelle, etwa der Ladehinweis. */
function clearResults(winner = "") {
  setHtml($("winner"), winner);
  setHtml($("later"), "");
  setHtml($("more"), "");
  $("summary").textContent = "";
}

let renderToken = 0;
async function render() {
  const place = state.place;
  if (!place) return;
  const token = ++renderToken;
  state.offline = !navigator.onLine;
  document.body.classList.add("has-place");
  $("results").hidden = false;
  $("place-title").textContent = titleText();
  syncFilterControls();
  renderRouteBox();
  renderPlaceTools();
  const f = state.filters;
  // Preise des vorigen Orts nie unter dem Namen des neuen stehen lassen.
  const shown = state.route || place;
  if (state.shown !== shown || !$("winner").innerHTML) {
    clearResults(`<p class="loading">${esc(T.loading)}</p>`);
    state.shown = shown;
    mapState.offers = [];
  }
  $("results").setAttribute("aria-busy", "true");
  let loaded;
  try {
    const { route } = state;
    loaded = route
      ? await loadKeys((tileDeg) => tilesAlong(route, f.corridor, tileDeg))
      : await loadTiles(place.lat, place.lon, f.radius);
  } catch {
    if (token !== renderToken) return;
    renderFailed();
    return;
  }
  if (token !== renderToken) return;
  try {
    renderResults(place, loaded);
    $("results").setAttribute("aria-busy", "false");
  } catch (error) {
    console.error(error);
    renderFailed();
  }
}

function renderFailed() {
  clearResults();
  $("results").setAttribute("aria-busy", "false");
  note(T.loadError, "error", render);
}

function renderResults(place, loaded) {
  const f = state.filters;
  const now = Date.now();
  state.quarter = Math.floor(now / 900000);
  const near = f.charge === "near";
  const filters = {
    minPowerKw: f.power,
    connector: f.connector,
    operators: f.operator ? [f.operator] : [],
    tariff: f.tariff || "adhoc",
    chargeKwh: near ? 0 : f.charge || 0,
    consumption: f.detour || 0,
    ownTariffs: ownTariffs(),
  };
  const { route, section } = state;
  const stations = route
    ? stationsAlong(loaded.stations, route, f.corridor, ...(section ? [(section - 1) * SECTION_KM, section * SECTION_KM] : []))
    : loaded.stations;
  const radius = route ? Infinity : f.radius;
  const found = evaluate(stations, place.lat, place.lon, radius, filters, now, SHOWN + 1, near);
  const { outlook, count } = found;
  // „Nach Entfernung“: dieselben Angebote, die nächste Station zuerst
  const offers = found.nearest || found.offers;
  updateOperatorOptions(stations);
  if (loaded.failed) note(T.partial, "error", render);
  else if (state.offline) note(T.offline);
  else note("");
  mapState.offers = offers;
  updateMap();
  if (!offers.length) {
    clearResults(renderEmpty(count));
    return;
  }
  let adhoc = null;
  if (offers[0].price.tariff !== "adHoc") {
    // Zum Vergleich: der Ad-hoc-Preis an derselben Station
    const same = stations.filter((s) => s.id === offers[0].stationId);
    const plain = evaluate(same, place.lat, place.lon, radius, { ...filters, tariff: "adhoc", chargeKwh: 0, ownTariffs: [] }, now, 0);
    adhoc = plain.offers.find((o) => o.stationId === offers[0].stationId) || null;
  }
  state.check = adhoc ? { adhoc: adhoc.price.kwh, tariff: offers[0].price.kwh } : null;
  setHtml($("winner"), renderWinner(offers[0], near) + renderTariffCheck(offers[0], adhoc));
  // „Später günstiger“ misst sich am günstigsten Angebot, nicht am nächsten. Unterwegs hilft
  // Warten an einer Station nicht, deshalb nicht mit Strecke.
  setHtml($("later"), route ? "" : renderLater(outlook, found.offers[0]));
  const level = priceLevels(found.offers.map((o) => o.price.kwh));
  const legend = level(found.offers[0].price.kwh)
    ? `<p class="legend">${["low", "mid", "high"].map((name) => `${levelDot(name)}${esc(T.levels[name])}`).join(" ")} ${esc(route ? T.levelsRoute : T.levelsNote)}</p>`
    : "";
  setHtml($("more"), renderList(offers.slice(1, SHOWN + 1), level).replace("</h3>", `</h3>${legend}`));
  const priced = whole.format(offers.reduce((sum, o) => sum + o.merged, 0));
  $("summary").textContent = route
    ? T.summaryRoute(priced, whole.format(count), f.corridor)
    : T.summary(priced, whole.format(count), f.radius);
}

// ---------------------------------------------------------------------------
// Merken und Teilen
// ---------------------------------------------------------------------------

// ---------------------------------------------------------------------------
// Karte (erst auf Wunsch: lädt dann die Kartenbibliothek und Kartendaten von OpenFreeMap)
// ---------------------------------------------------------------------------

const MAP_STYLE = "https://tiles.openfreemap.org/styles/liberty";
const MAP_MARKERS = 40;
const mapState = { open: false, map: null, markers: [], loading: null, ready: null, offers: [], drawn: "" };

function loadMapLibrary() {
  mapState.loading ??= new Promise((resolve, reject) => {
    const css = document.createElement("link");
    css.rel = "stylesheet";
    css.href = "vendor/maplibre-gl.css";
    document.head.append(css);
    const script = document.createElement("script");
    script.src = "vendor/maplibre-gl.js";
    script.onload = () => (window.maplibregl ? resolve(window.maplibregl) : reject(new Error("maplibre")));
    script.onerror = () => reject(new Error("maplibre"));
    document.head.append(script);
  }).catch((error) => {
    mapState.loading = null;
    throw error;
  });
  return mapState.loading;
}

function popupContent(offer) {
  const box = document.createElement("div");
  box.className = "map-popup";
  const title = document.createElement("strong");
  title.textContent = offer.operator || T.unknownNetwork;
  const price = document.createElement("p");
  price.textContent = `${euro.format(offer.price.kwh)} €/kWh · ${facts(offer).slice(1).join(", ")}`;
  const address = document.createElement("p");
  address.textContent = offer.address || "";
  const route = document.createElement("a");
  route.href = routeUrl(offer.latitude, offer.longitude);
  route.target = "_blank";
  route.rel = "noopener";
  route.textContent = T.route;
  box.append(title, price, address, route);
  return box;
}

/** Zeichnet die Strecke, sobald der Kartenstil geladen ist; ohne Strecke eine leere Linie. */
function drawRoute() {
  const { map, ready } = mapState;
  ready.then(() => {
    const coordinates = (state.route?.line || []).map(([lat, lon]) => [lon, lat]);
    const data = { type: "Feature", properties: {}, geometry: { type: "LineString", coordinates } };
    const source = map.getSource("route");
    if (source) source.setData(data);
    else if (coordinates.length) {
      map.addSource("route", { type: "geojson", data });
      map.addLayer({
        id: "route", type: "line", source: "route",
        layout: { "line-join": "round", "line-cap": "round" },
        paint: { "line-color": "#5B3FD6", "line-width": 5, "line-opacity": 0.75 },
      });
    }
  });
}

function drawMarkers(lib) {
  const { map } = mapState;
  const place = state.place;
  if (!map || !place) return;
  // Nur neu zeichnen, wenn sich Ort oder Angebote geändert haben: Sonst spränge die
  // Karte bei jeder Aktualisierung zurück, während jemand sie verschiebt.
  const { route } = state;
  const key = JSON.stringify([place.lat, place.lon, route?.to, mapState.offers.slice(0, MAP_MARKERS).map((o) => [o.stationId, o.price.kwh])]);
  if (key === mapState.drawn) return;
  mapState.drawn = key;
  mapState.markers.forEach((marker) => marker.remove());
  mapState.markers = [];
  const bounds = new lib.LngLatBounds([place.lon, place.lat], [place.lon, place.lat]);
  const here = document.createElement("div");
  here.className = "map-here";
  here.setAttribute("aria-label", place.label);
  mapState.markers.push(new lib.Marker({ element: here }).setLngLat([place.lon, place.lat]).addTo(map));
  drawRoute();
  if (route) {
    const goal = document.createElement("div");
    goal.className = "map-here goal";
    goal.setAttribute("aria-label", route.to.label);
    mapState.markers.push(new lib.Marker({ element: goal }).setLngLat([route.to.lon, route.to.lat]).addTo(map));
    route.line.forEach(([lat, lon]) => bounds.extend([lon, lat]));
  }
  // Rückwärts einsetzen, damit der günstigste Preis oben liegt.
  mapState.offers.slice(0, MAP_MARKERS).reverse().forEach((offer, index, list) => {
    const best = index === list.length - 1;
    const pin = document.createElement("button");
    pin.type = "button";
    pin.className = best ? "map-pin best" : "map-pin";
    pin.textContent = euro.format(offer.price.kwh);
    pin.setAttribute("aria-label", `${offer.operator || T.unknownNetwork}, ${euro.format(offer.price.kwh)} €/kWh`);
    const popup = new lib.Popup({ offset: 18, maxWidth: "220px" }).setDOMContent(popupContent(offer));
    const position = [offer.longitude, offer.latitude];
    mapState.markers.push(new lib.Marker({ element: pin }).setLngLat(position).setPopup(popup).addTo(map));
    bounds.extend(position);
  });
  map.fitBounds(bounds, { padding: 48, maxZoom: 14, duration: 0 });
}

async function updateMap() {
  const box = $("map");
  box.hidden = !mapState.open;
  const toggle = $("map-toggle");
  toggle.textContent = mapState.open ? T.mapHide : T.map;
  toggle.setAttribute("aria-pressed", String(mapState.open));
  if (!mapState.open || !state.place) return;
  try {
    const lib = await loadMapLibrary();
    if (!mapState.map) {
      mapState.map = new lib.Map({
        container: box,
        style: MAP_STYLE,
        center: [state.place.lon, state.place.lat],
        zoom: 11,
        attributionControl: { compact: true },
        cooperativeGestures: true, // Seite bleibt mit einem Finger scrollbar
      });
      mapState.ready = new Promise((resolve) => mapState.map.once("load", resolve));
      mapState.map.addControl(new lib.NavigationControl({ showCompass: false }), "top-right");
      mapState.map.on("error", () => $("map-note").hidden = false);
    }
    mapState.map.resize();
    drawMarkers(lib);
  } catch {
    mapState.open = false;
    box.hidden = true;
    toggle.textContent = T.map;
    toggle.setAttribute("aria-pressed", "false");
    note(T.mapError, "error");
  }
}

function setupMap() {
  $("map-note").textContent = T.mapNote;
  $("map-toggle").addEventListener("click", () => {
    mapState.open = !mapState.open;
    $("map-note").hidden = true;
    updateMap();
  });
}

const MAX_FAVORITES = 8;
const samePlace = (a, b) => Math.abs(a.lat - b.lat) < 1e-4 && Math.abs(a.lon - b.lon) < 1e-4;

function favorites() {
  const list = store.get("favorites", []);
  return Array.isArray(list) ? list.filter((p) => p && typeof p.lat === "number" && typeof p.lon === "number") : [];
}

function renderFavorites() {
  const list = favorites();
  const box = $("favorites");
  box.hidden = !list.length;
  $("favorites-title").hidden = !list.length;
  box.innerHTML = list
    .map((p, i) => `<button class="chip" type="button" data-favorite="${i}">${esc(p.label)}</button>`)
    .join("");
}

function renderPlaceTools() {
  const place = state.place;
  const star = $("favorite");
  // Der eigene Standort wandert mit; merken lässt sich nur ein fester Ort.
  star.hidden = !place || Boolean(place.gps) || Boolean(state.route);
  if (place && !place.gps) {
    const saved = favorites().some((p) => samePlace(p, place));
    star.setAttribute("aria-pressed", String(saved));
    star.textContent = saved ? T.saved : T.save;
  }
  $("share").hidden = !place || Boolean(state.route); // der Link trägt nur einen Ort
  $("map-toggle").hidden = !place;
}

/** Adresse, die genau diese Suche wieder öffnet. Koordinaten auf etwa 100 m gerundet. */
export function shareUrl(base, place, filters) {
  const url = new URL(base);
  url.search = "";
  url.hash = "";
  const q = url.searchParams;
  q.set("lat", place.lat.toFixed(3));
  q.set("lon", place.lon.toFixed(3));
  if (place.label && !place.gps) q.set("ort", place.label);
  if (filters.radius !== 10) q.set("r", String(filters.radius));
  if (filters.power > 0) q.set("kw", String(filters.power));
  if (filters.operator) q.set("netz", filters.operator);
  if (filters.connector !== "any") q.set("stecker", filters.connector);
  if ((filters.tariff || "adhoc") !== "adhoc") q.set("tarif", filters.tariff);
  if (filters.charge > 0 || filters.charge === "near") q.set("kwh", String(filters.charge));
  if (filters.charge > 0 && filters.detour > 0) q.set("verbrauch", String(filters.detour));
  return url.toString();
}

/** Liest eine geteilte Suche aus der Adresse; null, wenn keine gültige darin steht. */
export function parseShared(search) {
  const q = new URLSearchParams(search);
  const lat = Number(q.get("lat") || NaN);
  const lon = Number(q.get("lon") || NaN);
  if (!(Math.abs(lat) <= 90) || !(Math.abs(lon) <= 180)) return null;
  const pick = (key, allowed, fallback) => (allowed.includes(q.get(key)) ? q.get(key) : fallback);
  const charge = q.get("kwh") === "near" ? "near" : Number(pick("kwh", ["0", "20", "40", "60", "80"], "0"));
  return {
    place: { lat, lon, label: (q.get("ort") || T.sharedSearch).slice(0, 80), gps: false },
    filters: {
      radius: Number(pick("r", ["5", "10", "25", "50"], "10")),
      power: Number(pick("kw", ["0", "22", "50", "150"], "0")),
      operator: (q.get("netz") || "").slice(0, 80),
      connector: pick("stecker", ["any", "ccs", "type2", "chademo"], "any"),
      tariff: pick("tarif", ["adhoc", "contract", "subscription"], "adhoc"),
      charge,
      detour: charge > 0 ? Number(pick("verbrauch", ["0", "15", "18", "21", "25"], "0")) : 0,
    },
  };
}

async function share() {
  if (!state.place) return;
  const url = shareUrl(location.href, state.place, state.filters);
  const title = T.shareTitle(state.place.label);
  try {
    if (navigator.share) {
      await navigator.share({ title, url });
      return;
    }
    await navigator.clipboard.writeText(url);
    note(T.copied);
    setTimeout(() => $("note").textContent === T.copied && note(""), 4000);
  } catch (error) {
    if (error && error.name === "AbortError") return;
    note(T.copyThis(url));
  }
}

function setupPlaceTools() {
  $("share").addEventListener("click", share);
  $("favorite").addEventListener("click", () => {
    const place = state.place;
    if (!place || place.gps) return;
    const list = favorites();
    const index = list.findIndex((p) => samePlace(p, place));
    if (index >= 0) list.splice(index, 1);
    else list.unshift({ lat: place.lat, lon: place.lon, label: place.label, gps: false });
    store.set("favorites", list.slice(0, MAX_FAVORITES));
    renderFavorites();
    renderPlaceTools();
  });
  $("favorites").addEventListener("click", (event) => {
    const button = event.target.closest("[data-favorite]");
    const place = button && favorites()[Number(button.dataset.favorite)];
    if (place) setPlace(place, true);
  });
  renderFavorites();
}

// ---------------------------------------------------------------------------
// Ort wählen
// ---------------------------------------------------------------------------

let locateToken = 0;
function setPlace(place, remember) {
  locateToken += 1; // eine noch laufende Standortbestimmung überschreibt diese Wahl nicht mehr
  routeToken += 1; // ebenso eine laufende Anfrage nach einer Strecke
  state.place = place;
  state.route = null;
  if (remember) store.set("place", place);
  render();
}

/**
 * Bestimmt den eigenen Standort. `auto`: beim Start ohne Tippen; klappt es nicht, gilt der
 * zuletzt gesuchte Ort `fallback`, und die Tastatur springt nicht auf.
 */
function locate({ auto = false, fallback = null } = {}) {
  const failed = (text) => {
    if (fallback) {
      setPlace(fallback, false);
      return;
    }
    note(text, "error");
    if (!auto) $("q").focus();
  };
  if (!("geolocation" in navigator)) {
    failed(T.noGeo);
    return;
  }
  const token = ++locateToken;
  note(T.locating);
  navigator.geolocation.getCurrentPosition(
    async ({ coords }) => {
      if (token !== locateToken) return;
      note("");
      const place = { lat: coords.latitude, lon: coords.longitude, label: T.nearYou, gps: true };
      state.located = Date.now();
      setPlace(place, false);
      store.set("place", null);
      const index = await loadPlaces();
      const city = index && nearestCity(index, place.lat, place.lon);
      if (city && state.place === place) {
        place.label = T.nearCity(city);
        $("place-title").textContent = titleText();
      }
    },
    (error) => {
      if (token === locateToken) failed(error.code === error.PERMISSION_DENIED ? T.geoDenied : T.geoFailed);
    },
    { enableHighAccuracy: false, timeout: 15000, maximumAge: 120000 },
  );
}

async function geolocationGranted() {
  try {
    return (await navigator.permissions?.query({ name: "geolocation" }))?.state === "granted";
  } catch {
    return false;
  }
}

/**
 * Nach einer Fahrt zurück in der App: den eigenen Standort still nachführen. Fragt nie um
 * Erlaubnis und lässt die Anzeige stehen, wenn es nicht klappt oder sich kaum etwas bewegt hat.
 */
async function followPosition() {
  const before = state.place;
  if (!before?.gps || state.route || Date.now() - state.located < GPS_MAX_AGE_MS || !(await geolocationGranted())) return;
  const token = locateToken;
  navigator.geolocation.getCurrentPosition(
    async ({ coords }) => {
      const index = await loadPlaces();
      if (token !== locateToken || state.place !== before || state.route) return;
      state.located = Date.now();
      const { latitude: lat, longitude: lon } = coords;
      if (distanceKm(before.lat, before.lon, lat, lon) < GPS_MOVED_KM) return;
      const city = index && nearestCity(index, lat, lon);
      setPlace({ lat, lon, label: city ? T.nearCity(city) : T.nearYou, gps: true }, false);
    },
    () => {},
    { enableHighAccuracy: false, timeout: 15000, maximumAge: 60000 },
  );
}

/** Ortssuche mit Vorschlägen für das Feld `input`; `pick` bekommt den gewählten Ort. */
function setupSearch(input, list, pick) {
  let items = [];
  let active = -1;

  const close = () => {
    list.hidden = true;
    input.setAttribute("aria-expanded", "false");
    input.removeAttribute("aria-activedescendant");
    active = -1;
  };
  const choose = (item) => {
    input.value = "";
    close();
    input.blur();
    pick({ lat: item.lat, lon: item.lon, label: item.label, gps: false });
  };
  const highlight = (index) => {
    active = index;
    [...list.children].forEach((li, i) => li.setAttribute("aria-selected", String(i === index)));
    if (index >= 0) input.setAttribute("aria-activedescendant", `${list.id}-${index}`);
  };

  const update = async () => {
    const query = input.value;
    const index = await loadPlaces();
    if (query !== input.value) return;
    if (!index) {
      note(T.searchDown, "error");
      return;
    }
    items = searchPlaces(index, query);
    if (!items.length) {
      if (query.trim().length >= 3) {
        list.innerHTML = '<li role="option" aria-disabled="true"></li>';
        list.firstChild.textContent = T.noPlace;
        list.hidden = false;
        input.setAttribute("aria-expanded", "true");
      } else close();
      return;
    }
    list.innerHTML = items
      .map((item, i) => `<li role="option" id="${list.id}-${i}" data-i="${i}" aria-selected="false">${esc(item.label)}${item.hint ? `<small>${esc(item.hint)}</small>` : ""}</li>`)
      .join("");
    list.hidden = false;
    input.setAttribute("aria-expanded", "true");
    active = -1;
  };

  // Zurück im Feld steht der alte Text noch da: dann auch wieder Vorschläge zeigen.
  input.addEventListener("focus", () => (input.value.trim() ? update() : loadPlaces()));
  input.addEventListener("input", update);
  input.addEventListener("keydown", async (event) => {
    if (event.key === "Enter" && list.hidden && input.value.trim()) {
      // Enter vor den Vorschlägen, etwa weil das Ortsverzeichnis noch lädt
      event.preventDefault();
      const query = input.value;
      await update();
      if (query === input.value && items.length) choose(items[0]);
      return;
    }
    if (list.hidden || !items.length) return;
    if (event.key === "ArrowDown") {
      event.preventDefault();
      highlight((active + 1) % items.length);
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      highlight((active - 1 + items.length) % items.length);
    } else if (event.key === "Enter") {
      event.preventDefault();
      choose(items[Math.max(active, 0)]);
    } else if (event.key === "Escape") {
      close();
    }
  });
  list.addEventListener("pointerdown", (event) => {
    const li = event.target.closest("li[data-i]");
    if (!li) return;
    event.preventDefault();
    choose(items[Number(li.dataset.i)]);
  });
  input.addEventListener("blur", () => setTimeout(() => document.activeElement !== input && close(), 150));
}

// ---------------------------------------------------------------------------
// Günstig entlang der Strecke (fragt den Routendienst erst, wenn ein Ziel gewählt ist)
// ---------------------------------------------------------------------------

const SECTION_KM = 100;
const ROUTE_GAP_MS = 1100; // der Dienst erlaubt höchstens eine Anfrage pro Sekunde
let routeToken = 0;
let routeAsked = 0;

const titleText = () => (state.route ? `${state.place.label} → ${state.route.to.label}` : state.place.label);

async function askRoute(from, to) {
  const abort = new AbortController();
  const timer = setTimeout(() => abort.abort(), LOAD_TIMEOUT_MS);
  try {
    const response = await fetch(routeRequest(from, to), { signal: abort.signal });
    // „Keine Strecke“ kommt mit Status 400 und einer lesbaren Antwort
    if (!response.ok && response.status !== 400) throw new Error(`Route: ${response.status}`);
    return parseRoute(await response.json());
  } finally {
    clearTimeout(timer);
  }
}

async function planRoute(to) {
  const from = state.place;
  if (!from) return;
  const token = ++routeToken;
  note(T.routeLoading);
  try {
    const wait = routeAsked + ROUTE_GAP_MS - Date.now();
    if (wait > 0) await new Promise((resolve) => setTimeout(resolve, wait));
    if (token !== routeToken) return;
    routeAsked = Date.now();
    const route = await askRoute(from, to);
    if (token !== routeToken) return;
    if (!route) {
      note(T.routeNone, "error");
      return;
    }
    note("");
    state.route = { ...route, to };
    state.section = 0;
    render();
  } catch {
    if (token === routeToken) note(T.routeError, "error", () => planRoute(to));
  }
}

function renderRouteBox() {
  const { route } = state;
  $("route-options").hidden = !route;
  $("route-info").hidden = !route;
  $("route-toggle").classList.toggle("set", Boolean(route));
  if (!route) return;
  const minutes = Math.round(route.minutes);
  $("route-info").textContent = T.routeInfo(whole.format(Math.round(route.km)), Math.floor(minutes / 60), minutes % 60);
  $("f-corridor").value = String(state.filters.corridor);
  const count = Math.ceil(route.km / SECTION_KM);
  const options = Array.from({ length: count }, (_, i) =>
    `<option value="${i + 1}">${esc(T.section(i * SECTION_KM, Math.min((i + 1) * SECTION_KM, Math.ceil(route.km))))}</option>`);
  setHtml($("f-section"), `<option value="0">${esc(T.wholeRoute)}</option>${options.join("")}`);
  $("f-section").value = String(state.section);
  $("f-section").closest("label").hidden = count < 2;
}

function setupRoute() {
  setupSearch($("goal"), $("goal-suggestions"), planRoute);
  $("route-toggle").addEventListener("click", () => {
    const box = $("route");
    box.hidden = !box.hidden;
    $("route-toggle").setAttribute("aria-expanded", String(!box.hidden));
    if (!box.hidden && !state.route) $("goal").focus();
  });
  $("route-end").addEventListener("click", () => {
    routeToken += 1;
    state.route = null;
    render();
  });
  $("f-corridor").addEventListener("change", (event) => {
    state.filters.corridor = Number(event.target.value);
    store.set("filters", state.filters);
    render();
  });
  $("f-section").addEventListener("change", (event) => {
    state.section = Number(event.target.value);
    render();
  });
}

// ---------------------------------------------------------------------------
// Eigene Tarife (nur auf diesem Gerät, nie im Teilen-Link)
// ---------------------------------------------------------------------------

const MAX_OWN_TARIFFS = 10;
const splitNames = (text) => text.split(",").map((part) => part.trim()).filter(Boolean);

/** Prüft einen eigenen Tarif; null, wenn Name oder Preis nicht passen. */
export function cleanTariff(raw) {
  const name = String(raw?.name ?? "").trim().slice(0, 40);
  const kwh = Number(String(raw?.kwh ?? "").replace("€", "").replace(",", ".").trim() || NaN);
  if (!name || !(kwh >= 0.01 && kwh <= 2)) return null;
  let networks = Array.isArray(raw.networks) ? raw.networks.map(String) : splitNames(String(raw.networks ?? ""));
  if (networks.some((n) => ["alle", "all"].includes(n.toLowerCase()))) networks = [];
  return { name, kwh, networks, current: ["ac", "dc"].includes(raw.current) ? raw.current : "any" };
}

function ownTariffs() {
  const list = store.get("tariffs", []);
  return Array.isArray(list) ? list.map(cleanTariff).filter(Boolean) : [];
}

function renderOwnTariffs() {
  const list = ownTariffs();
  $("own").querySelector("summary").textContent = T.ownCount(list.length);
  $("own-list").innerHTML = list
    .map((t, i) => {
      const where = [t.networks.join(", ") || T.ownAll, t.current === "any" ? "" : t.current.toUpperCase()].filter(Boolean).join(" · ");
      return `<li><span>${esc(t.name)}: ${euro.format(t.kwh)} €/kWh<small>${esc(where)}</small></span>
        <button class="chip" type="button" data-own="${i}" aria-label="${esc(T.ownRemove(t.name))}">✕</button></li>`;
    })
    .join("");
  $("own-form").hidden = list.length >= MAX_OWN_TARIFFS;
}

function setupOwnTariffs() {
  const save = (list) => {
    store.set("tariffs", list);
    renderOwnTariffs();
    render();
  };
  $("own-form").addEventListener("submit", (event) => {
    event.preventDefault();
    const tariff = cleanTariff({
      name: $("own-name").value, kwh: $("own-price").value, networks: $("own-networks").value, current: $("own-current").value,
    });
    $("own-error").textContent = tariff ? "" : T.ownInvalid;
    $("own-error").hidden = Boolean(tariff);
    if (!tariff) return;
    event.target.reset();
    save([...ownTariffs(), tariff]);
  });
  $("own-list").addEventListener("click", (event) => {
    const button = event.target.closest("[data-own]");
    if (button) save(ownTariffs().filter((_, i) => i !== Number(button.dataset.own)));
  });
  renderOwnTariffs();
}

function setupFilters() {
  const bind = (id, key, parse, also = () => {}) =>
    $(id).addEventListener("change", (event) => {
      state.filters[key] = parse(event.target.value);
      also(state.filters);
      store.set("filters", state.filters);
      render();
    });
  bind("f-power", "power", Number);
  bind("f-radius", "radius", Number);
  bind("f-operator", "operator", String);
  bind("f-connector", "connector", String);
  bind("f-tariff", "tariff", String);
  bind("f-charge", "charge", (value) => (value === "near" ? "near" : Number(value)), (f) => {
    if (!(f.charge > 0)) f.detour = 0; // der Umweg zählt nur mit den Kosten einer Ladung
  });
  bind("f-detour", "detour", Number, (f) => {
    if (f.detour > 0 && !(f.charge > 0)) f.charge = 40;
  });
  $("filters-toggle").addEventListener("click", () => {
    const box = $("filters");
    box.hidden = !box.hidden;
    $("filters-toggle").setAttribute("aria-expanded", String(!box.hidden));
  });
  $("winner").addEventListener("input", (event) => {
    if (event.target.id !== "monthly-fee" || !state.check) return;
    const fee = Number(event.target.value.replace(",", ".")) || 0;
    store.set("monthlyFee", fee);
    const even = breakEvenKwh(fee, state.check.adhoc, state.check.tariff);
    $("check-result").textContent = even === null ? T.enterFee : T.worthFrom(whole.format(Math.ceil(even)));
  });
  $("winner").addEventListener("click", (event) => {
    if (event.target.closest("[data-reset]")) {
      Object.assign(state.filters, { power: 0, operator: "", connector: "any", tariff: "adhoc", charge: 0, detour: 0 });
    } else {
      const button = event.target.closest("[data-radius]");
      if (!button) return;
      state.filters.radius = Number(button.dataset.radius);
    }
    store.set("filters", state.filters);
    render();
  });
}

// ---------------------------------------------------------------------------
// Installieren, offline, Start
// ---------------------------------------------------------------------------

function setupInstall() {
  let deferred = null;
  window.addEventListener("beforeinstallprompt", (event) => {
    event.preventDefault();
    deferred = event;
    $("install").hidden = false;
  });
  $("install").addEventListener("click", async () => {
    if (!deferred) return;
    deferred.prompt();
    await deferred.userChoice;
    deferred = null;
    $("install").hidden = true;
  });
  const standalone = window.matchMedia("(display-mode: standalone)").matches || navigator.standalone;
  const ios = /iPad|iPhone|iPod/.test(navigator.userAgent);
  if (ios && !standalone) {
    $("install-hint").textContent = T.iosHint;
    $("install-hint").hidden = false;
  }
  if ("serviceWorker" in navigator) navigator.serviceWorker.register("sw.js").catch(() => {});
}

/** Setzt die Texte der Seite in der gewählten Sprache und richtet den Sprachwechsel ein. */
function setupLanguage() {
  document.documentElement.lang = lang;
  const page = T.page;
  if (page) {
    document.title = page.title;
    document.querySelector('meta[name="description"]')?.setAttribute("content", page.description);
    for (const [key, text] of Object.entries(page.text)) {
      const el = document.querySelector(`[data-t="${key}"]`);
      if (el) el.textContent = text;
    }
    for (const [key, html] of Object.entries(page.html)) {
      const el = document.querySelector(`[data-t="${key}"]`);
      if (el) el.innerHTML = html; // feste Texte aus i18n.js, keine fremden Daten
    }
    for (const [key, attrs] of Object.entries(page.attrs)) {
      const el = document.querySelector(`[data-t="${key}"]`) || $(key);
      if (el) for (const [name, value] of Object.entries(attrs)) el.setAttribute(name, value);
    }
    for (const [id, options] of Object.entries(page.options)) {
      for (const option of $(id)?.options || []) {
        if (option.value in options) option.textContent = options[option.value];
      }
    }
  }
  const button = $("lang");
  if (!button) return; // ältere Seite aus dem Cache: ohne Sprachwechsel weiterlaufen
  button.textContent = T.otherLang;
  button.lang = lang === "de" ? "en" : "de";
  button.addEventListener("click", () => {
    store.set("lang", lang === "de" ? "en" : "de");
    location.reload();
  });
}

async function start() {
  setupLanguage();
  setupSearch($("q"), $("suggestions"), (place) => setPlace(place, true));
  setupRoute();
  setupFilters();
  setupOwnTariffs();
  setupInstall();
  setupPlaceTools();
  setupMap();
  $("locate").addEventListener("click", () => locate());
  // Mit gewähltem Ort meldet render() den Fehler selbst, samt passendem „Erneut versuchen“.
  const meta = () => loadMeta().catch(() => state.place || note(T.loadErrorShort, "error", meta));
  meta();

  const stored = store.get("place", null);
  const saved = stored && typeof stored.lat === "number" && typeof stored.lon === "number" ? stored : null;
  const granted = await geolocationGranted();
  const shared = parseShared(location.search);
  if (shared) {
    // Eine geteilte Suche gilt nur für diesen Besuch und überschreibt nichts Gemerktes.
    Object.assign(state.filters, shared.filters);
    state.place = shared.place;
    history.replaceState(null, "", location.pathname);
    render();
  } else if (granted) locate({ auto: true, fallback: saved });
  else if (saved) setPlace(saved, false);

  // Preise wechseln zur Viertelstunde (z. B. Nachttarif): dann neu rechnen.
  setInterval(() => {
    if (state.place && Math.floor(Date.now() / 900000) !== state.quarter) render();
  }, 30000);
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState !== "visible" || !state.place) return;
    render();
    followPosition();
  });
}

if (typeof document !== "undefined") start();
