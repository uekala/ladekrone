// Prüft die Streckensuche der Web-App (für test_webapp_route.py).
import { pathToFileURL } from "node:url";

const url = pathToFileURL(process.argv[2]);
const { decodePolyline, parseRoute, routeRequest, stationsAlong, tilesAlong } = await import(url.href);
const { distanceKm, evaluate, tilesForRadius } = await import(new URL("./pricing.js", url).href);

// Gegenstück zu decodePolyline
function encode(points) {
  let last = [0, 0];
  let text = "";
  for (const point of points) {
    const now = point.map((v) => Math.round(v * 1e5));
    for (const i of [0, 1]) {
      const delta = now[i] - last[i];
      let value = delta < 0 ? ~(delta << 1) : delta << 1;
      while (value >= 32) {
        text += String.fromCharCode((32 | (value & 31)) + 63);
        value >>= 5;
      }
      text += String.fromCharCode(value + 63);
    }
    last = now;
  }
  return text;
}

const answer = (line) => ({ code: "Ok", routes: [{ geometry: encode(line), duration: 5400 }] });
// 0,5 Grad nach Osten, dann 1 Grad nach Norden, mit langen Stücken
const route = parseRoute(answer([[51, 6], [51, 6.5], [51.6, 6.5], [52, 6.5]]));
const rate = (v) => [{ u: "2026-11-12T09:00:00Z", p: [{ t: "kwh", v }] }];
const station = (id, la, lo, v = 0.5) => ({ id, la, lo, o: id, a: id, g: [{ n: 1, c: "dc", kw: 150, k: ["ccs"], r: [0] }], r: rate(v) });
const stations = [
  station("nah", 51.01, 6.25, 0.6), station("fern", 51.2, 6.25, 0.1), station("spaet", 51.8, 6.52, 0.4),
  station("hinter", 52.02, 6.5, 0.45), station("davor", 51, 5.9, 0.2),
];
const along = stationsAlong(stations, route, 5);
const now = Date.parse("2026-11-12T10:00:00Z");
const result = (near) => evaluate(along, 51, 6, Infinity, {}, now, 5, near);

// Zufällige Punkte: gleiche Auswahl wie der Vergleich mit dicht gesetzten Punkten der Strecke
let seed = 7;
const random = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
const line = [[50, 8]];
for (let i = 0; i < 300; i++) line.push([line[i][0] + random() * 0.01, line[i][1] + (random() - 0.4) * 0.03]);
const long = parseRoute(answer(line));
const cloud = Array.from({ length: 3000 }, (_, i) => ({ id: i, la: 49.8 + random() * 2, lo: 7.8 + random() * 2.5 }));
const dense = line.slice(1).flatMap((b, i) => Array.from({ length: 40 }, (_, k) =>
  [line[i][0] + ((b[0] - line[i][0]) * k) / 40, line[i][1] + ((b[1] - line[i][1]) * k) / 40]));
const picked = new Map(stationsAlong(cloud, long, 5).map((s) => [s.id, s.offKm]));
const wrong = cloud.filter((s) => {
  const real = Math.min(...dense.map((p) => distanceKm(s.la, s.lo, ...p)));
  return Math.abs(real - 5) > 0.1 && (real < 5) !== picked.has(s.id);
}).length;
const tiles = new Set(tilesAlong(long, 5, 0.25));
const missing = cloud.filter((s) => picked.has(s.id) && !tiles.has(tilesForRadius(s.la, s.lo, 0, 0.25)[0])).length;

process.stdout.write(JSON.stringify({
  sample: decodePolyline("_p~iF~ps|U_ulLnnqC_mqNvxq`@"),
  km: route.km,
  minutes: route.minutes,
  along: along.map((s) => [s.id, Math.round(s.atKm), Math.round(s.offKm * 10) / 10]),
  section: stationsAlong(stations, route, 5, 0, 100).map((s) => s.id),
  cheapest: result(false).offers.map((o) => o.stationId),
  order: result(true).nearest.map((o) => o.stationId),
  picked: picked.size,
  wrong,
  missing,
  tiles: tiles.size,
  request: routeRequest({ lat: 51.33456789, lon: 6.56712345 }, { lat: 52.5, lon: 13.4 }),
  none: [parseRoute({ code: "NoRoute", message: "x" }), parseRoute(null), parseRoute({ code: "Ok", routes: [] })],
}));
