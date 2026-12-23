"""Preislogik: Zeitfenster auswerten und günstigste Ladepunkte finden.

Reines Python ohne Home-Assistant-Abhängigkeiten, damit es sich gut testen lässt.
Alle Uhrzeiten aus den Daten sind Ortszeit (Europe/Berlin). Feiertage zählen nach
dem Bundesland der Station (``bl``), ohne Bundesland nur die bundesweiten.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, time, timedelta
from functools import lru_cache
from typing import Any
from zoneinfo import ZoneInfo

from .const import PRICE_STALE_AFTER
from .holidays import holiday_name, is_special_day

LOCAL_TZ = ZoneInfo("Europe/Berlin")
EARTH_RADIUS_KM = 6371.0088
# Straßen sind im Schnitt etwa 30 % länger als die Luftlinie
ROAD_FACTOR = 1.3
STEP = timedelta(minutes=15)
HORIZON = timedelta(hours=24)

CONNECTOR_ALIASES = {
    "ccs": {"ccs"},
    "type2": {"type2"},
    "chademo": {"chademo"},
}

# Suchgebiet-Auswahl -> DATEX ratePolicy. Ad-hoc ist der Standard und hat keinen Eintrag.
TARIFF_POLICIES = {
    "contract": "contract",
    "subscription": "subscription",
}


# ``tariff`` eines Angebots, bei dem ein eigener Tarif gilt
OWN_TARIFF = "own"
MAX_OWN_PRICE = 2.0


@dataclass(frozen=True)
class OwnTariff:
    """Tarif einer eigenen Ladekarte oder eines Abos, vom Nutzer eingetragen."""

    name: str
    kwh: float
    networks: tuple[str, ...] = ()  # leer = alle Ladenetze
    current: str = "any"  # any | ac | dc


def parse_own_tariffs(text: str | None) -> tuple[OwnTariff, ...]:
    """Liest Tarife aus Zeilen der Form ``Name; Preis; Ladenetze; Stromart``.

    Ladenetze stehen mit Komma getrennt; ``alle`` oder nichts heißt überall. Die
    Stromart (AC oder DC) darf fehlen. Unlesbare Zeilen lösen ``ValueError`` aus.
    """
    tariffs: list[OwnTariff] = []
    for line in (text or "").splitlines():
        if not line.strip():
            continue
        name, *rest = [part.strip() for part in line.split(";")]
        if not name or not 1 <= len(rest) <= 3:
            raise ValueError(line)
        price = float(rest[0].replace("€", "").replace(",", ".").strip())
        if not 0 < price <= MAX_OWN_PRICE:
            raise ValueError(line)
        names = tuple(n.strip() for n in (rest[1] if len(rest) > 1 else "").split(",") if n.strip())
        if any(n.casefold() in ("alle", "all") for n in names):
            names = ()
        current = rest[2].casefold() if len(rest) > 2 and rest[2] else "any"
        if current not in ("any", "ac", "dc"):
            raise ValueError(line)
        tariffs.append(OwnTariff(name, price, names, current))
    return tuple(tariffs)


@dataclass(frozen=True)
class Filters:
    """Suchkriterien aus der Konfiguration."""

    min_power_kw: float = 0
    current: str = "any"  # any | ac | dc
    connector: str = "any"  # any | ccs | type2 | chademo
    operators: tuple[str, ...] = ()
    # Ladenetze aus einer Entität, z. B. „Ladenetze, an denen die Ladekarte funktioniert hat“.
    # Sie werden großzügiger verglichen als die eingetippten (siehe _network_matches).
    networks: tuple[str, ...] = ()
    # True: ohne bekannte Ladenetze passt keine Station (statt alle).
    only_listed: bool = False
    # adhoc | contract | subscription. Zusatztarif nur, wo der Betreiber ihn veröffentlicht.
    tariff: str = "adhoc"
    # Größe einer typischen Ladung in kWh. Größer 0: Rangfolge nach den Kosten
    # dieser Ladung (Energie, Startgebühr, Zeitgebühr) statt nach dem kWh-Preis.
    charge_kwh: float = 0
    # Verbrauch in kWh/100 km. Größer 0 (und mit charge_kwh): Auch der Strom für
    # Hin- und Rückweg zählt, siehe detour_cost.
    consumption: float = 0
    # Eigene Tarife: Wo einer gilt und günstiger ist, ersetzt er den gemeldeten Preis.
    own_tariffs: tuple[OwnTariff, ...] = ()


@dataclass
class Price:
    """Aktuell gültiger Ad-hoc-Preis eines Tarifs."""

    kwh: float
    minute_fee: float | None = None
    minute_fee_from: int | None = None
    minute_fee_cap: float | None = None
    session_fee: float | None = None
    updated: str | None = None
    tariff: str = "adHoc"
    tariff_name: str | None = None


@dataclass
class Offer:
    """Günstigstes passendes Angebot einer Station."""

    station_id: str
    operator: str | None
    address: str | None
    latitude: float
    longitude: float
    distance_km: float
    price: Price
    power_kw: float | None
    current: str | None
    connectors: list[str] = field(default_factory=list)
    points: int = 0
    until: datetime | None = None
    next_price: float | None = None
    charge_kwh: float = 0
    total_cost: float | None = None
    # Strom für Hin- und Rückweg, geschätzt; nur mit Filters.consumption
    detour_km: float | None = None
    detour_cost: float | None = None
    # Gilt ein eigener Tarif: der Ad-hoc-Preis je kWh an derselben Säule, wenn bekannt
    adhoc_kwh: float | None = None
    # Letzte Preisänderung laut Verlauf des Datensammlers
    previous_price: float | None = None
    price_since: str | None = None
    # Die Station meldet eingeschränkte Öffnungszeiten (und ist gerade offen)
    limited_hours: bool = False
    # So viele gemeldete Stationen desselben Standorts stecken in diesem Angebot
    merged: int = 1

    @property
    def rank(self) -> float:
        """Sortierwert: Kosten der Ladung samt Umweg, sonst der kWh-Preis."""
        if self.total_cost is None:
            return self.price.kwh
        return self.total_cost + (self.detour_cost or 0)

    def as_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "operator": self.operator,
            "address": self.address,
            "distance_km": round(self.distance_km, 1),
            "price": round(self.price.kwh, 2),
            "power_kw": self.power_kw,
            "current_type": self.current,
            "connectors": self.connectors,
            "points": self.points,
            "latitude": self.latitude,
            "longitude": self.longitude,
        }
        if self.price.minute_fee is not None:
            data["minute_fee"] = round(self.price.minute_fee, 2)
            data["minute_fee_from"] = self.price.minute_fee_from
        if self.price.session_fee is not None:
            data["session_fee"] = round(self.price.session_fee, 2)
        if self.total_cost is not None and self.charge_kwh > 0:
            data["charge_kwh"] = self.charge_kwh
            data["total_cost"] = round(self.total_cost, 2)
            data["effective_price"] = round(self.total_cost / self.charge_kwh, 3)
        if self.detour_cost is not None and self.detour_km is not None:
            data["detour_km"] = round(self.detour_km, 1)
            data["detour_cost"] = round(self.detour_cost, 2)
        if self.limited_hours:
            data["limited_hours"] = True
        if self.merged > 1:
            data["stations"] = self.merged
        if self.previous_price is not None:
            data["previous_price"] = round(self.previous_price, 2)
            data["price_since"] = self.price_since
        data["tariff"] = self.price.tariff
        if self.price.tariff_name:
            data["tariff_name"] = self.price.tariff_name
        if self.adhoc_kwh is not None:
            data["adhoc_price"] = round(self.adhoc_kwh, 2)
        if self.until is not None:
            data["until"] = self.until
            data["next_price"] = round(self.next_price, 2) if self.next_price is not None else None
        return data


# --------------------------------------------------------------------------
# Geometrie
# --------------------------------------------------------------------------


def distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = phi2 - phi1
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(min(1.0, math.sqrt(a)))


def tiles_for_radius(lat: float, lon: float, radius_km: float, tile_deg: float) -> list[str]:
    """Alle Kachelschlüssel, die den Suchkreis berühren."""
    dlat = radius_km / 111.32
    dlon = radius_km / (111.32 * max(0.01, math.cos(math.radians(lat))))
    lat_min, lat_max = math.floor((lat - dlat) / tile_deg), math.floor((lat + dlat) / tile_deg)
    lon_min, lon_max = math.floor((lon - dlon) / tile_deg), math.floor((lon + dlon) / tile_deg)
    return [f"{y}_{x}" for y in range(lat_min, lat_max + 1) for x in range(lon_min, lon_max + 1)]


# --------------------------------------------------------------------------
# Zeitliche Gültigkeit
# --------------------------------------------------------------------------


def _parse_clock(value: str) -> time | None:
    try:
        hour, minute = (int(part) for part in value.split(":")[:2])
    except (ValueError, AttributeError):
        return None
    if hour == 24 and minute == 0:
        return time(23, 59, 59, 999999)
    if not (0 <= hour < 24 and 0 <= minute < 60):
        return None
    return time(hour, minute)


def _in_window(now: time, start: time, end: time) -> bool:
    if start == end:
        return True
    if start < end:
        return start <= now < end
    return now >= start or now < end  # über Mitternacht


def _parse_dt(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=LOCAL_TZ)
    return parsed


def _letters(text: str) -> str:
    return "".join(ch for ch in text.casefold() if ch.isalnum())


def _special_matches(entry: dict, local: datetime, state: str | None) -> bool:
    """Ein Sondertag aus ``sp``: ``k`` Art, ``r`` Bundesland, ``n`` Name des Feiertags."""
    region = entry.get("r") or state
    if region == "-":  # Gebiet außerhalb Deutschlands
        return False
    if not is_special_day(entry.get("k"), local.date(), region):
        return False
    wanted = entry.get("n")
    if not wanted:
        return True
    # Ein bestimmter Feiertag: nur bei eindeutig gleichem Namen
    name = holiday_name(local.date(), region) or ""
    a, b = _letters(wanted), _letters(name)
    return bool(a and b) and (a in b or b in a)


def _day_matches(period: dict, local: datetime, state: str | None) -> bool:
    """Wochentage und Sondertage einer Periode.

    Mit ``intersectWithApplicableDays`` (``x``) gilt die Periode nur an Sondertagen,
    die auf die angegebenen Wochentage fallen; ohne kommen die Sondertage zu den
    Wochentagen hinzu. Sondertage, die sich nicht bestimmen lassen (Ferien,
    Veranstaltungen), treffen nie zu.
    """
    days = period.get("d")
    matched: bool | None = (local.weekday() in days) if days else None
    raw = period.get("sp")
    special = [e for e in raw if isinstance(e, dict)] if isinstance(raw, list) else []
    if raw and not special:
        special = [{}]  # nur als vorhanden gekennzeichnet, Art unbekannt
    unions = [e for e in special if not e.get("x")]
    intersections = [e for e in special if e.get("x")]
    if unions:
        matched = bool(matched) or any(_special_matches(e, local, state) for e in unions)
    if intersections:
        matched = matched is not False and all(
            _special_matches(e, local, state) for e in intersections
        )
    return matched is not False


def period_matches(period: dict, local: datetime, state: str | None = None) -> bool:
    """Alle angegebenen Kriterien einer Periode müssen zutreffen."""
    absolute = period.get("a")
    if absolute:
        start, end = _parse_dt(absolute[0]), _parse_dt(absolute[1])
        if start and local < start:
            return False
        if end and local >= end:
            return False
    if not _day_matches(period, local, state):
        return False
    if (months := period.get("m")) and local.month not in months:
        return False
    windows = period.get("t")
    if windows:
        now = local.time()
        matched = False
        for start_raw, end_raw in windows:
            start, end = _parse_clock(start_raw), _parse_clock(end_raw)
            if start is not None and end is not None and _in_window(now, start, end):
                matched = True
                break
        if not matched:
            return False
    return True


def validity_matches(validity: dict | None, local: datetime, state: str | None = None) -> bool:
    if not validity:
        return True
    start, end = _parse_dt(validity.get("s")), _parse_dt(validity.get("e"))
    if start and local < start:
        return False
    if end and local > end:
        return False
    valid = validity.get("in")
    if valid and not any(period_matches(p, local, state) for p in valid):
        return False
    return not any(period_matches(p, local, state) for p in validity.get("ex") or [])


def _restricted(component: dict) -> bool:
    validity = component.get("w") or {}
    return bool(validity.get("in") or validity.get("ex"))


def current_price(rate: dict, local: datetime, state: str | None = None) -> Price | None:
    """Ermittelt den zum Zeitpunkt gültigen Preis eines Ad-hoc-Tarifs.

    Mehrere kWh-Preise werden über ihre Zeitfenster aufgelöst. Greifen
    mehrere gleichzeitig, gewinnt der zeitlich eingeschränkte und davon der
    höhere – lieber etwas zu teuer anzeigen als zu günstig.
    """
    if rate.get("cur", "EUR") != "EUR" or not validity_matches(rate.get("w"), local, state):
        return None
    active = [c for c in rate.get("p", []) if validity_matches(c.get("w"), local, state)]

    kwh = [c for c in active if c["t"] == "kwh" and not (c.get("f") or 0)]
    if not kwh:
        kwh = [c for c in active if c["t"] == "kwh"]
    free = any(c["t"] == "free" for c in active)
    if kwh:
        restricted = [c for c in kwh if _restricted(c)]
        energy_price = max(c["v"] for c in (restricted or kwh))
    elif free:
        energy_price = 0.0
    else:
        return None

    price = Price(kwh=energy_price, updated=rate.get("u"))
    minute = [c for c in active if c["t"] == "min"]
    if minute:
        fee = min(minute, key=lambda c: c.get("f") or 0)
        price.minute_fee = fee["v"]
        price.minute_fee_from = fee.get("f")
        price.minute_fee_cap = fee.get("cap")
    session = [c["v"] for c in active if c["t"] in ("base", "flat")]
    if session:
        price.session_fee = sum(session)
    return price


def charge_cost(price: Price, kwh: float, power_kw: float | None) -> float:
    """Kosten einer Ladung mit ``kwh``: Energie, Startgebühr und Zeitgebühr.

    Die Ladedauer wird aus der Leistung des Ladepunkts geschätzt; das Auto kann
    langsamer laden. Die Zeitgebühr zählt erst ab ihrer Freiminute und höchstens
    bis zu ihrer Obergrenze.
    """
    total = price.kwh * kwh + (price.session_fee or 0)
    if price.minute_fee and power_kw and power_kw > 0:
        minutes = kwh / power_kw * 60
        fee = max(0.0, minutes - (price.minute_fee_from or 0)) * price.minute_fee
        if price.minute_fee_cap is not None:
            fee = min(fee, price.minute_fee_cap)
        total += fee
    return total


def last_change(station: dict, price: Price) -> tuple[float | None, str | None]:
    """Vorheriger Preis und Datum der Änderung, wenn der Verlauf zum Preis passt.

    Der Verlauf (``h``) hält den regulären Ad-hoc-Preis fest. Gilt gerade ein
    anderer Preis (Nachttarif, Vertragstarif), sagt er über diesen nichts aus.
    """
    history = station.get("h")
    if price.tariff != "adHoc" or not isinstance(history, list) or len(history) < 2:
        return None, None
    try:
        (_, before), (since, current) = history[-2], history[-1]
        if abs(float(current) - price.kwh) > 1e-9 or float(before) == float(current):
            return None, None
        return float(before), str(since)
    except (TypeError, ValueError):
        return None, None


def detour_km(distance: float) -> float:
    """Hin- und Rückweg in Straßenkilometern, geschätzt aus der Luftlinie."""
    return 2 * distance * ROAD_FACTOR


def detour_cost(price: Price, distance: float, consumption: float) -> float:
    """Strom für Hin- und Rückweg zum kWh-Preis der Station: Dort wird er nachgeladen."""
    return detour_km(distance) * consumption / 100 * price.kwh


def _rank(price: Price, group: dict, filters: Filters, distance: float) -> float:
    if filters.charge_kwh > 0:
        cost = charge_cost(price, filters.charge_kwh, group.get("kw"))
        return cost + detour_cost(price, distance, filters.consumption)
    return price.kwh


# --------------------------------------------------------------------------
# Suche
# --------------------------------------------------------------------------


def _group_matches(group: dict, filters: Filters) -> bool:
    if filters.min_power_kw > 0:
        power = group.get("kw")
        if power is None or power < filters.min_power_kw:
            return False
    if filters.current != "any" and group.get("c") != filters.current:
        return False
    if filters.connector != "any":
        wanted = CONNECTOR_ALIASES.get(filters.connector, {filters.connector})
        if not wanted & set(group.get("k", [])):
            return False
    return True


# Erste Wörter, die allein nichts über ein Ladenetz sagen
GENERIC_WORDS = frozenset(
    {
        "stadtwerke",
        "mobility",
        "energie",
        "energy",
        "charging",
        "charge",
        "laden",
        "ladenetz",
        "strom",
        "power",
        "e",
        "the",
        "die",
        "der",
    }
)


@lru_cache(maxsize=8192)
def _words(text: str) -> str:
    """' aral pulse ' – nur Buchstaben und Ziffern, mit Leerzeichen an den Rändern."""
    return " " + " ".join(re.findall(r"[^\W_]+", text.casefold())) + " "


def _network_matches(name: str, station_words: str) -> bool:
    """Ladenetz aus einer Liste wie „Aral pulse“ gegen den gemeldeten Betreiber.

    Passt, wenn der ganze Name als Wortfolge vorkommt, oder wenn sein erstes Wort
    (mindestens drei Zeichen, nicht allgemein wie „Stadtwerke“) als Wort vorkommt.
    So findet „Aral pulse“ auch „Aral AG“ und „E.ON Drive“ „E.ON Drive Infrastructure“.
    """
    words = _words(name)
    parts = words.split()
    if not parts:
        return False
    if words in station_words:
        return True
    first = parts[0]
    return len(first) >= 3 and first not in GENERIC_WORDS and f" {first} " in station_words


def _operator_matches(station: dict, filters: Filters) -> bool:
    if not filters.operators and not filters.networks:
        return not filters.only_listed
    raw = " ".join(filter(None, (station.get("o"), station.get("b"))))
    haystack = raw.casefold()
    if any(op.casefold() in haystack for op in filters.operators):
        return True
    if filters.networks:
        station_words = _words(raw)
        return any(_network_matches(name, station_words) for name in filters.networks)
    return False


def _best_indexed(
    rates: list[dict],
    indexes: list[int],
    local: datetime,
    state: str | None,
    policy: str | None,
    rank: Callable[[Price], float],
) -> Price | None:
    """Günstigster gerade gültiger Tarif aus ``indexes``. ``policy`` filtert ``pol``."""
    best: Price | None = None
    for index in indexes:
        if not 0 <= index < len(rates):
            continue
        rate = rates[index]
        if policy is not None and rate.get("pol") != policy:
            continue
        price = current_price(rate, local, state)
        if price is None:
            continue
        price.tariff = rate.get("pol") or "adHoc"
        price.tariff_name = rate.get("n")
        if best is None or rank(price) < rank(best):
            best = price
    return best


def _own_price(
    station: dict, group: dict, filters: Filters, rank: Callable[[Price], float]
) -> Price | None:
    """Günstigster eigener Tarif, der an dieser Säule gilt.

    Ladenetze werden als ganze Wörter verglichen, damit „EWE“ nicht auch „Gewerbe“ trifft.
    Gebühren kennt ein eigener Tarif nicht.
    """
    best: Price | None = None
    station_words = _words(" ".join(filter(None, (station.get("o"), station.get("b")))))
    for tariff in filters.own_tariffs:
        if tariff.current != "any" and group.get("c") != tariff.current:
            continue
        names = [_words(name) for name in tariff.networks]
        if names and not any(words.strip() and words in station_words for words in names):
            continue
        price = Price(kwh=tariff.kwh, tariff=OWN_TARIFF, tariff_name=tariff.name)
        if best is None or rank(price) < rank(best):
            best = price
    return best


def best_offer(
    station: dict, lat: float, lon: float, filters: Filters, local: datetime
) -> Offer | None:
    """Günstigstes passendes Angebot einer gerade offenen Station oder None.

    Ist ein Zusatztarif gewählt und der Betreiber hat ihn veröffentlicht, gilt der.
    Sonst der Ad-hoc-Preis; das Angebot ist dann mit ``tariff`` ``adHoc`` markiert.
    Ein eigener Tarif gilt, wo er günstiger ist oder die Station keinen Preis meldet.
    """
    if not _operator_matches(station, filters):
        return None
    prefer = TARIFF_POLICIES.get(filters.tariff)
    state = station.get("bl")
    if not validity_matches(station.get("oh"), local, state):
        return None  # gerade geschlossen
    distance = distance_km(lat, lon, station["la"], station["lo"])
    best: tuple[Price, dict, float, float | None] | None = None
    for group in station.get("g", []):
        if not _group_matches(group, filters):
            continue
        price = None

        def rank(candidate: Price, group: dict = group) -> float:
            return _rank(candidate, group, filters, distance)

        if prefer:
            price = _best_indexed(
                station.get("x") or [], group.get("x") or [], local, state, prefer, rank
            )
        if price is None:
            price = _best_indexed(
                station.get("r") or [], group.get("r") or [], local, state, None, rank
            )
        adhoc = None
        own = _own_price(station, group, filters, rank) if filters.own_tariffs else None
        if own is not None and (price is None or rank(own) < rank(price)):
            adhoc = price.kwh if price is not None and price.tariff == "adHoc" else None
            price = own
        if price is None:
            continue
        value = rank(price)
        if (
            best is None
            or value < best[2]
            or (value == best[2] and (group.get("kw") or 0) > (best[1].get("kw") or 0))
        ):
            best = (price, group, value, adhoc)
    if best is None:
        return None
    price, group, _value, adhoc = best
    with_cost = filters.charge_kwh > 0
    with_detour = with_cost and filters.consumption > 0
    previous, since = last_change(station, price)
    return Offer(
        station_id=station["id"],
        operator=station.get("o") or station.get("b"),
        address=station.get("a"),
        latitude=station["la"],
        longitude=station["lo"],
        distance_km=distance,
        price=price,
        power_kw=group.get("kw"),
        current=group.get("c"),
        connectors=list(group.get("k", [])),
        points=group.get("n", 0),
        charge_kwh=filters.charge_kwh,
        total_cost=charge_cost(price, filters.charge_kwh, group.get("kw")) if with_cost else None,
        detour_km=detour_km(distance) if with_detour else None,
        detour_cost=detour_cost(price, distance, filters.consumption) if with_detour else None,
        adhoc_kwh=adhoc,
        previous_price=previous,
        price_since=since,
        limited_hours=bool(station.get("oh")),
    )


def is_stale(price: Price, now: datetime) -> bool:
    """Ob der Betreiber den Preis seit mehr als ``PRICE_STALE_AFTER`` nicht gemeldet hat.

    Ohne Zeitstempel gilt ein Preis nicht als alt.
    """
    updated = _parse_dt(price.updated)
    return updated is not None and now - updated > PRICE_STALE_AFTER


def find_offers(
    stations: list[dict],
    lat: float,
    lon: float,
    radius_km: float,
    filters: Filters,
    now: datetime,
) -> list[Offer]:
    """Alle passenden Angebote im Umkreis, nach Preis (oder Ladekosten) und Entfernung.

    Veraltete Preise (siehe ``is_stale``) stehen hinter allen aktuellen; sie zählen
    nur, wenn es im Umkreis keinen aktuellen gibt.
    """
    local = now.astimezone(LOCAL_TZ)
    offers: list[Offer] = []
    for station in stations:
        try:
            if distance_km(lat, lon, station["la"], station["lo"]) > radius_km:
                continue
            offer = best_offer(station, lat, lon, filters, local)
        except (KeyError, TypeError, ValueError):
            continue
        if offer is not None:
            offers.append(offer)
    offers.sort(key=lambda o: (is_stale(o.price, now), round(o.rank, 4), o.distance_km))
    return offers


def _site_key(offer: Offer) -> tuple:
    address = " ".join((offer.address or "").lower().split())
    place = address or (round(offer.latitude, 4), round(offer.longitude, 4))
    return (
        (offer.operator or "").strip().lower(),
        place,
        offer.current,
        offer.price.tariff,
        # ohne Umweg: Säulen eines Standorts liegen ein paar Meter auseinander
        round(offer.price.kwh if offer.total_cost is None else offer.total_cost, 4),
        round(offer.price.kwh, 4),
    )


def merge_sites(offers: list[Offer]) -> list[Offer]:
    """Fasst Angebote desselben Standorts zum selben Preis zusammen.

    Manche Ladenetze melden jede Säule als eigene Station. Gleiches Ladenetz,
    gleiche Adresse, gleiche Stromart und gleicher Preis ergeben ein Angebot:
    das erste der Rangfolge, mit der höchsten Leistung, allen Steckern und der
    Summe der Ladepunkte. Die Reihenfolge bleibt erhalten.
    """
    sites: dict[tuple, Offer] = {}
    for offer in offers:
        key = _site_key(offer)
        first = sites.get(key)
        if first is None:
            sites[key] = replace(offer, connectors=list(offer.connectors))
            continue
        first.merged += offer.merged
        first.points += offer.points
        if (offer.power_kw or 0) > (first.power_kw or 0):
            first.power_kw = offer.power_kw
        for connector in offer.connectors:
            if connector not in first.connectors:
                first.connectors.append(connector)
    return list(sites.values())


def count_stations(
    stations: list[dict], lat: float, lon: float, radius_km: float, filters: Filters
) -> int:
    """Passende Stationen im Umkreis, mit oder ohne gemeldeten Preis."""
    total = 0
    for station in stations:
        try:
            if distance_km(lat, lon, station["la"], station["lo"]) > radius_km:
                continue
        except (KeyError, TypeError):
            continue
        if _operator_matches(station, filters) and any(
            _group_matches(g, filters) for g in station.get("g", [])
        ):
            total += 1
    return total


def stations_in_radius(
    stations: list[dict], lat: float, lon: float, radius_km: float
) -> list[dict]:
    """Stationen innerhalb des Suchkreises."""
    nearby: list[dict] = []
    for station in stations:
        try:
            if distance_km(lat, lon, station["la"], station["lo"]) <= radius_km:
                nearby.append(station)
        except (KeyError, TypeError):
            continue
    return nearby


# --------------------------------------------------------------------------
# Vorschau: Preiswechsel in den nächsten 24 Stunden
# --------------------------------------------------------------------------


def _has_time(validity: dict | None) -> bool:
    return bool(
        validity
        and (validity.get("in") or validity.get("ex") or validity.get("s") or validity.get("e"))
    )


def is_time_dependent(station: dict) -> bool:
    """True, wenn sich der Preis einer Station mit der Zeit ändern kann oder sie schließt."""
    if _has_time(station.get("oh")):
        return True
    for rate in [*(station.get("r") or []), *(station.get("x") or [])]:
        if _has_time(rate.get("w")):
            return True
        if any(_has_time(c.get("w")) for c in rate.get("p", [])):
            return True
    return False


def future_steps(now: datetime, horizon: timedelta = HORIZON) -> list[datetime]:
    """Viertelstunden-Zeitpunkte ab der nächsten vollen Viertelstunde (UTC).

    Gerechnet wird in UTC, damit die Zeitumstellung keine Schritte verschluckt
    oder doppelt; ausgewertet wird jeweils in Ortszeit.
    """
    base = now.astimezone(UTC).replace(second=0, microsecond=0)
    step_min = int(STEP.total_seconds() // 60)
    first = base.replace(minute=0) + timedelta(minutes=(base.minute // step_min + 1) * step_min)
    return [first + i * STEP for i in range(int(horizon / STEP))]


def _price_at(
    station: dict, lat: float, lon: float, filters: Filters, when: datetime
) -> Offer | None:
    return best_offer(station, lat, lon, filters, when.astimezone(LOCAL_TZ))


def next_change(
    station: dict,
    lat: float,
    lon: float,
    filters: Filters,
    current_kwh: float,
    steps: list[datetime],
) -> tuple[datetime | None, float | None]:
    """Erster Zeitpunkt, an dem sich der Preis ändert, und der neue Preis.

    Ein neuer Preis None heißt: Ab dann gibt es dort keinen Ad-hoc-Preis mehr, oder
    die Station schließt.
    """
    for when in steps:
        offer = _price_at(station, lat, lon, filters, when)
        price = offer.price.kwh if offer else None
        if price is None or round(price, 4) != round(current_kwh, 4):
            return when, price
    return None, None


def annotate_changes(
    offers: list[Offer],
    stations_by_id: dict[str, dict],
    lat: float,
    lon: float,
    filters: Filters,
    steps: list[datetime],
) -> None:
    """Ergänzt bei zeitabhängigen Angeboten, bis wann der Preis gilt."""
    for offer in offers:
        station = stations_by_id.get(offer.station_id)
        if station is None or not is_time_dependent(station):
            continue
        offer.until, offer.next_price = next_change(
            station, lat, lon, filters, offer.price.kwh, steps
        )


@dataclass
class Outlook:
    """Günstigstes Angebot in den nächsten 24 Stunden."""

    offer: Offer
    start: datetime
    end: datetime | None


def cheapest_ahead(
    nearby: list[dict],
    current: Offer | None,
    lat: float,
    lon: float,
    filters: Filters,
    now: datetime,
    steps: list[datetime] | None = None,
) -> Outlook | None:
    """Sucht das günstigste Angebot bis 24 Stunden im Voraus.

    Stationen mit festem Preis können später nicht günstiger werden als jetzt;
    durchgerechnet werden deshalb nur die zeitabhängigen. Veraltete Preise
    zählen wie in ``find_offers`` nur, wenn es keinen aktuellen gibt.
    """
    steps = steps if steps is not None else future_steps(now)
    best, start = current, now
    only_stale = current is None or is_stale(current.price, now)
    old, old_start = current, now
    dependent = [s for s in nearby if is_time_dependent(s)]
    for when in steps:
        for station in dependent:
            try:
                offer = _price_at(station, lat, lon, filters, when)
            except (KeyError, TypeError, ValueError):
                continue
            if offer is None:
                continue
            if is_stale(offer.price, now):
                if only_stale and (old is None or offer.rank < old.rank - 1e-9):
                    old, old_start = offer, when
                continue
            if best is None or offer.rank < best.rank - 1e-9:
                best, start = offer, when
    if best is current:
        best, start = old, old_start
    if best is None:
        return None
    station = next((s for s in nearby if s.get("id") == best.station_id), None)
    end = None
    if station is not None and is_time_dependent(station):
        end, _ = next_change(
            station, lat, lon, filters, best.price.kwh, [t for t in steps if t > start]
        )
    return Outlook(best, start, end)
