// Strecke zwischen zwei Orten: Anfrage an den Routendienst, Abstand der Stationen zur
// Strecke und die Kacheln, die dafür nötig sind.
import { distanceKm, tilesForRadius } from "./pricing.js";

// Kostenloser Dienst des FOSSGIS e. V.: höchstens eine Anfrage pro Sekunde, Herkunft nennen.
const SERVICE = "https://routing.openstreetmap.de/routed-car/route/v1/driving/";
const KM_PER_DEG = 111.32;
const CELL = 0.1; // Grad, Raster für die Suche nach dem nächsten Streckenstück

/** Adresse der Anfrage; Start und Ziel auf etwa 100 m gerundet. */
export function routeRequest(from, to) {
  const point = (p) => `${p.lon.toFixed(3)},${p.lat.toFixed(3)}`;
  return `${SERVICE}${point(from)};${point(to)}?overview=full&geometries=polyline`;
}

/** Entpackt das Polyline-Format (Genauigkeit 5) zu [[lat, lon], …]. */
export function decodePolyline(text) {
  const points = [];
  let index = 0;
  let lat = 0;
  let lon = 0;
  const next = () => {
    let value = 0;
    let shift = 0;
    let byte;
    do {
      byte = text.charCodeAt(index++) - 63;
      if (!(byte >= 0)) throw new Error("polyline");
      value |= (byte & 31) << shift;
      shift += 5;
    } while (byte >= 32);
    return value & 1 ? ~(value >> 1) : value >> 1;
  };
  while (index < text.length) {
    lat += next();
    lon += next();
    points.push([lat / 1e5, lon / 1e5]);
  }
  return points;
}

/** Strecke aus der Antwort des Dienstes; null, wenn es keine gibt. */
export function parseRoute(answer) {
  const found = answer?.code === "Ok" ? answer.routes?.[0] : null;
  if (!found) return null;
  const line = decodePolyline(found.geometry);
  if (line.length < 2) return null;
  const at = [0]; // Kilometer ab Start je Punkt
  for (let i = 1; i < line.length; i++) at.push(at[i - 1] + distanceKm(...line[i - 1], ...line[i]));
  return { line, at, km: at[at.length - 1], minutes: found.duration / 60 };
}

/** Alle Kacheln, die näher als `km` an der Strecke liegen können. */
export function tilesAlong({ line }, km, tileDeg) {
  const step = 2; // nicht jeder Punkt nötig: Lücken bis 2 km deckt der größere Umkreis ab
  const keys = new Set();
  const add = (lat, lon) => tilesForRadius(lat, lon, km + step, tileDeg).forEach((key) => keys.add(key));
  let last = line[0];
  add(...last);
  for (const point of line) {
    const gap = distanceKm(...last, ...point);
    if (gap < step) continue;
    const parts = Math.ceil(gap / step);
    for (let i = 1; i <= parts; i++) {
      add(last[0] + ((point[0] - last[0]) * i) / parts, last[1] + ((point[1] - last[1]) * i) / parts);
    }
    last = point;
  }
  return [...keys];
}

/**
 * Stationen höchstens `km` neben der Strecke, zwischen Kilometer `from` und `to`.
 * Jede bekommt `offKm` (Luftlinie zur Strecke) und `atKm` (Kilometer ab Start).
 */
export function stationsAlong(stations, { line, at }, km, from = 0, to = Infinity) {
  // Jedes Streckenstück in alle Rasterfelder eintragen, von denen aus es nah genug sein kann.
  const grid = new Map();
  for (let i = 1; i < line.length; i++) {
    const [a, b] = [line[i - 1], line[i]];
    const dlat = km / KM_PER_DEG;
    const widest = Math.min(80, Math.max(Math.abs(a[0]), Math.abs(b[0])) + dlat);
    const dlon = km / (KM_PER_DEG * Math.cos((widest * Math.PI) / 180));
    const cells = (x, y, reach) => [Math.floor((Math.min(x, y) - reach) / CELL), Math.floor((Math.max(x, y) + reach) / CELL)];
    const [south, north] = cells(a[0], b[0], dlat);
    const [west, east] = cells(a[1], b[1], dlon);
    for (let y = south; y <= north; y++) {
      for (let x = west; x <= east; x++) {
        const key = `${y}_${x}`;
        if (!grid.has(key)) grid.set(key, []);
        grid.get(key).push(i);
      }
    }
  }
  const result = [];
  for (const station of stations) {
    const { la, lo } = station;
    const near = grid.get(`${Math.floor(la / CELL)}_${Math.floor(lo / CELL)}`);
    if (!near) continue;
    const kx = KM_PER_DEG * Math.cos((la * Math.PI) / 180);
    let offKm = Infinity;
    let atKm = 0;
    for (const i of near) {
      // Lotfußpunkt auf dem Streckenstück, in Kilometern um die Station herum gerechnet
      const ax = (line[i - 1][1] - lo) * kx;
      const ay = (line[i - 1][0] - la) * KM_PER_DEG;
      const dx = (line[i][1] - line[i - 1][1]) * kx;
      const dy = (line[i][0] - line[i - 1][0]) * KM_PER_DEG;
      const length = dx * dx + dy * dy;
      const t = length ? Math.min(1, Math.max(0, -(ax * dx + ay * dy) / length)) : 0;
      const off = Math.hypot(ax + t * dx, ay + t * dy);
      if (off < offKm) {
        offKm = off;
        atKm = at[i - 1] + t * (at[i] - at[i - 1]);
      }
    }
    if (offKm <= km && atKm >= from && atKm <= to) result.push({ ...station, offKm, atKm });
  }
  return result;
}
