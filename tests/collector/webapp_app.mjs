// Prüft die reinen Funktionen der Web-App (für test_webapp_app.py).
import { pathToFileURL } from "node:url";

const appUrl = pathToFileURL(process.argv[2]);
const { shareUrl, parseShared, breakEvenKwh, loadTiles, priceLevels, buildPlaceIndex, searchPlaces, cleanTariff } = await import(appUrl.href);
const { tilesForRadius, changesBetween } = await import(new URL("./pricing.js", appUrl).href);
const base = "https://example.org/ladekrone/app/?alt=1#x";
const place = { lat: 51.33456789, lon: 6.56712345, label: "Krefeld & Umgebung", gps: false };
const filters = { radius: 25, power: 150, operator: "Netz A/B", connector: "ccs", tariff: "subscription", charge: 40, detour: 18 };
const url = shareUrl(base, place, filters);
const plain = shareUrl(base, { ...place, gps: true, label: "In deiner Nähe" },
  { radius: 10, power: 0, operator: "", connector: "any", tariff: "adhoc", charge: 0 });

// Datenstand: meta.json nach 15 Minuten neu holen, ein neuer Stand verwirft die Kacheln.
const HOME = [50.11, 8.68, 5];
let clock = Date.parse("2026-11-12T10:00:00Z");
Date.now = () => clock;
const server = { generated: "2026-11-12T09:00:00+00:00", price: 0.49, down: false, cached: false };
const calls = { meta: 0, tiles: 0 };
globalThis.document = { getElementById: () => ({}) };
globalThis.fetch = async (url) => {
  if (server.down) throw new TypeError("offline");
  const isMeta = String(url).endsWith("meta.json");
  calls[isMeta ? "meta" : "tiles"] += 1;
  const body = isMeta
    ? { v: 1, generated: server.generated, tile_deg: 0.25, tiles: tilesForRadius(...HOME, 0.25) }
    : { stations: [{ id: "s", price: server.price }] };
  return { ok: true, status: 200, headers: { get: () => (server.cached ? "1" : null) }, json: async () => body };
};
const load = async () => {
  const { stations, failed } = await loadTiles(...HOME);
  return { price: stations[0]?.price ?? null, failed, meta: calls.meta, tiles: calls.tiles };
};
const refresh = [await load()];
Object.assign(server, { generated: "2026-11-12T15:00:00+00:00", price: 0.29 });
clock += 5 * 60000; // noch frisch: kein Abruf
refresh.push(await load());
clock += 11 * 60000; // älter als 15 Minuten: neuer Datenstand
refresh.push(await load());
clock += 16 * 60000; // Datenstand unverändert: Kacheln bleiben
refresh.push(await load());
clock += 16 * 60000; // ohne Netz: bisheriger Stand
server.down = true;
refresh.push(await load());

// Gleichzeitige Suchen teilen sich einen Abruf von meta.json; Kacheln aus dem
// Zwischenspeicher des Service Workers gelten nur eine Minute.
Object.assign(server, { down: false, cached: true, generated: "2026-11-12T18:00:00+00:00", price: 0.33 });
clock += 16 * 60000;
const before = calls.meta;
await Promise.all([load(), load()]);
const spare = [calls.meta - before];
Object.assign(server, { cached: false, price: 0.31 });
spare.push((await load()).price);
clock += 61000;
spare.push((await load()).price);

const places = buildPlaceIndex([["47798", "Krefeld", 51.33, 6.56, 9], ["50667", "Köln", 50.94, 6.96, 20]]);
const search = ["47798", "47798 Krefeld", "D-47798", "477", "koeln", "Köln", "123456", "xyz"].map((q) =>
  searchPlaces(places, q).map((p) => p.label));

const DAY = 86400000;
const iso = (ms) => new Date(ms).toISOString();
const changes = [{ s: iso(clock - DAY) }, { s: iso(clock - DAY), e: iso(clock + 9 * DAY) }, { e: iso(clock - 1) },
  { s: iso(clock + 60000) }, { e: iso(clock + 60000) }, { in: [{ t: [["22:00", "06:00"]] }] }]
  .map((w) => changesBetween({ r: [{ p: [{ t: "kwh", v: 0.5, w }] }] }, clock, clock + DAY));

process.stdout.write(JSON.stringify({
  refresh,
  spare,
  search,
  changes,
  url,
  plain,
  back: parseShared(new URL(url).search),
  defaults: parseShared(new URL(plain).search),
  near: shareUrl(base, place, { ...filters, charge: "near" }),
  tariffs: [{ name: " Karte ", kwh: "0,39 €", networks: "EnBW, , Aral", current: "dc" }, { name: "A", kwh: 0.5, networks: ["alle"] },
    { name: "", kwh: 0.5 }, { name: "x", kwh: "abc" }, { name: "x", kwh: "" }, { name: "x", kwh: 39 }, null].map(cleanTariff),
  lonelyDetour: parseShared("?lat=51&lon=6&verbrauch=18").filters.detour,
  nearBack: parseShared("?lat=51&lon=6&kwh=near").filters.charge,
  levels: (() => {
    const level = priceLevels([0.39, 0.45, 0.49, 0.59, 0.69, 0.79]);
    return [0.39, 0.52, 0.53, 0.65, 0.66, 0.79].map(level);
  })(),
  flat: [priceLevels([0.5, 0.52, 0.54])(0.5), priceLevels([0.4, 0.8])(0.4), priceLevels([])(0.4)],
  none: parseShared("?foo=1"),
  bad: [parseShared("?lat=abc&lon=6"), parseShared("?lat=95&lon=6"), parseShared("?lat=51&lon=600"), parseShared("?lat=&lon=")],
  hostile: parseShared("?lat=51&lon=6&r=999&kw=7&stecker=%3Cscript%3E&tarif=x&kwh=-1&ort=" + "A".repeat(500)),
  even: [breakEvenKwh(9.99, 0.59, 0.39), breakEvenKwh(0, 0.59, 0.39), breakEvenKwh(9.99, 0.39, 0.39), breakEvenKwh(5, 0.4, 0.5)],
}));
