"""Datenabruf und Auswertung für Ladekrone."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any

import aiohttp
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import (
    CONF_CHARGE_KWH,
    CONF_CONNECTOR,
    CONF_CONSUMPTION,
    CONF_CURRENT,
    CONF_DATA_URL,
    CONF_LOCATION,
    CONF_LOCATION_ENTITY,
    CONF_MIN_POWER,
    CONF_OPERATORS,
    CONF_OPERATORS_ENTITY,
    CONF_OWN_TARIFFS,
    CONF_PRICE_LIMIT,
    CONF_TARIFF,
    DEFAULT_DATA_URL,
    DEFAULT_RADIUS_M,
    DOMAIN,
    FETCH_INTERVAL,
    MAX_CACHED_TILES,
    MOVE_THRESHOLD_KM,
    REQUEST_TIMEOUT,
    SUPPORTED_FORMAT,
    TOP_OFFERS,
    UPDATE_INTERVAL,
)
from .pricing import (
    Filters,
    Offer,
    Outlook,
    annotate_changes,
    cheapest_ahead,
    count_stations,
    distance_km,
    find_offers,
    future_steps,
    merge_sites,
    parse_own_tariffs,
    stations_in_radius,
    tiles_for_radius,
)

_LOGGER = logging.getLogger(__name__)


@dataclass
class SearchSettings:
    """Aufbereitete Einstellungen eines Eintrags."""

    latitude: float
    longitude: float
    radius_km: float
    filters: Filters
    data_url: str
    location_entity: str | None = None
    operators_entity: str | None = None
    # Preisgrenze in €/kWh für „Jetzt günstig“; None = günstigster Zeitpunkt in 24 h.
    price_limit: float | None = None

    @classmethod
    def from_entry(cls, entry: ConfigEntry) -> SearchSettings:
        config: dict[str, Any] = {**entry.data, **entry.options}
        location = config.get(CONF_LOCATION) or {}
        operators = tuple(
            part.strip()
            for part in str(config.get(CONF_OPERATORS) or "").split(",")
            if part.strip()
        )
        operators_entity = config.get(CONF_OPERATORS_ENTITY) or None
        return cls(
            latitude=float(location["latitude"]),
            longitude=float(location["longitude"]),
            radius_km=float(location.get("radius", DEFAULT_RADIUS_M)) / 1000,
            filters=Filters(
                min_power_kw=float(config.get(CONF_MIN_POWER) or 0),
                current=config.get(CONF_CURRENT) or "any",
                connector=config.get(CONF_CONNECTOR) or "any",
                operators=operators,
                only_listed=operators_entity is not None,
                tariff=config.get(CONF_TARIFF) or "adhoc",
                charge_kwh=float(config.get(CONF_CHARGE_KWH) or 0),
                consumption=float(config.get(CONF_CONSUMPTION) or 0),
                own_tariffs=parse_own_tariffs(config.get(CONF_OWN_TARIFFS)),
            ),
            data_url=str(config.get(CONF_DATA_URL) or DEFAULT_DATA_URL).rstrip("/"),
            location_entity=config.get(CONF_LOCATION_ENTITY) or None,
            operators_entity=operators_entity,
            price_limit=float(limit) if (limit := config.get(CONF_PRICE_LIMIT)) else None,
        )


def operator_names(state: State | None) -> tuple[str, ...] | None:
    """Ladenetze aus dem Attribut ``operators`` einer Entität.

    Erlaubt sind eine Liste aus Namen oder aus Einträgen mit ``name`` (so liefert es
    z. B. Ladecockpit) und ein kommagetrennter Text. None heißt: gerade nichts
    Verwertbares, die zuletzt bekannte Liste gilt weiter.
    """
    if state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
        return None
    raw = state.attributes.get("operators")
    if isinstance(raw, str):
        raw = raw.split(",")
    if not isinstance(raw, (list, tuple)):
        return None
    names: list[str] = []
    for item in raw:
        name = item.get("name") if isinstance(item, dict) else item
        if isinstance(name, str) and name.strip():
            names.append(name.strip())
    return tuple(dict.fromkeys(names))


@dataclass
class LadekroneData:
    """Ergebnis einer Auswertung."""

    offers: list[Offer]
    station_count: int
    generated: datetime | None
    attribution: str
    sources: list[dict[str, Any]] = field(default_factory=list)
    outlook: Outlook | None = None
    center: tuple[float, float] | None = None
    center_source: str | None = None
    networks: tuple[str, ...] | None = None


def evaluate(
    stations: list[dict], settings: SearchSettings, now: datetime, with_outlook: bool = True
) -> tuple[list[Offer], int, Outlook | None]:
    """Preise jetzt und (optional) für die nächsten 24 Stunden (läuft im Executor)."""
    lat, lon, filters = settings.latitude, settings.longitude, settings.filters
    nearby = stations_in_radius(stations, lat, lon, settings.radius_km)
    # Je Standort ein Angebot; Offer.merged zählt die zusammengefassten Stationen.
    offers = merge_sites(find_offers(nearby, lat, lon, settings.radius_km, filters, now))
    steps = future_steps(now)
    by_id = {station["id"]: station for station in nearby if "id" in station}
    annotate_changes(offers[:TOP_OFFERS], by_id, lat, lon, filters, steps)
    outlook = None
    if with_outlook:
        current = offers[0] if offers else None
        outlook = cheapest_ahead(nearby, current, lat, lon, filters, now, steps)
    count = count_stations(nearby, lat, lon, settings.radius_km, filters)
    return offers, count, outlook


class LadekroneCoordinator(DataUpdateCoordinator[LadekroneData]):
    """Lädt die Kacheln selten neu und wertet die Preise alle paar Minuten aus,
    damit tageszeitabhängige Preise (z. B. Nachttarife) rechtzeitig wechseln."""

    config_entry: ConfigEntry

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=UPDATE_INTERVAL,
        )
        self.settings = SearchSettings.from_entry(entry)
        self._session = async_get_clientsession(hass)
        self._meta: dict[str, Any] | None = None
        self._tiles: dict[str, list[dict]] = {}
        self._etags: dict[str, str] = {}
        self._last_fetch: datetime | None = None
        # Für die Diagnose: letzter Abrufversuch und sein Fehler (None = erfolgreich).
        self.last_fetch_attempt: datetime | None = None
        self.last_fetch_error: str | None = None
        self._outlook_key: tuple | None = None
        self._outlook: Outlook | None = None
        # Ladenetze aus einer Entität; gemerkt, damit sie einen Neustart überstehen,
        # auch wenn die Entität erst später wieder einen Wert hat.
        self._entity_operators: tuple[str, ...] = ()
        self._operators_store: Store[dict[str, Any]] = Store(
            hass, 1, f"{DOMAIN}.{entry.entry_id}.operators"
        )

    async def async_load_operators(self) -> None:
        """Zuletzt bekannte Ladenetze der Entität laden."""
        if not self.settings.operators_entity:
            return
        stored = await self._operators_store.async_load() or {}
        names = stored.get("operators")
        if isinstance(names, list):
            self._entity_operators = tuple(str(name) for name in names)
        self._refresh_entity_operators()

    def _refresh_entity_operators(self) -> bool:
        """Liste aus der Entität übernehmen; True, wenn sie sich geändert hat."""
        entity_id = self.settings.operators_entity
        if not entity_id:
            return False
        names = operator_names(self.hass.states.get(entity_id))
        if names is None or names == self._entity_operators:
            return False
        self._entity_operators = names
        self._operators_store.async_delay_save(
            lambda: {"operators": list(self._entity_operators)}, 1
        )
        return True

    def operators_changed(self) -> bool:
        """Für den Listener: hat die Entität eine neue Liste?"""
        return self._refresh_entity_operators()

    @property
    def entity_operators(self) -> tuple[str, ...]:
        return self._entity_operators

    def _current_filters(self) -> Filters:
        filters = self.settings.filters
        if not self.settings.operators_entity:
            return filters
        self._refresh_entity_operators()
        return replace(filters, networks=self._entity_operators)

    def center(self) -> tuple[float, float, str]:
        """Mittelpunkt der Suche: Standort-Entität, sonst der feste Ort."""
        settings = self.settings
        if settings.location_entity and (state := self.hass.states.get(settings.location_entity)):
            lat = state.attributes.get("latitude")
            lon = state.attributes.get("longitude")
            if isinstance(lat, (int, float)) and isinstance(lon, (int, float)):
                return float(lat), float(lon), settings.location_entity
        return settings.latitude, settings.longitude, "fixed"

    def moved_far(self) -> bool:
        """True, wenn sich der Mittelpunkt seit der letzten Auswertung merklich bewegt hat."""
        if self.data is None or self.data.center is None:
            return True
        lat, lon, source = self.center()
        if source != self.data.center_source:
            return True
        return distance_km(lat, lon, *self.data.center) >= MOVE_THRESHOLD_KM

    async def _async_update_data(self) -> LadekroneData:
        now = dt_util.utcnow()
        lat, lon, center_source = self.center()
        if self._last_fetch is None or now - self._last_fetch >= FETCH_INTERVAL:
            self.last_fetch_attempt = now
            try:
                await self._async_fetch(lat, lon)
            except (aiohttp.ClientError, TimeoutError, ValueError) as err:
                first_failure = self.last_fetch_error is None
                self.last_fetch_error = f"{type(err).__name__}: {err}"
                if self._meta is None:
                    raise UpdateFailed(f"Ladepreise nicht abrufbar: {err}") from err
                # Eine Störung kann Stunden dauern und der Abruf wird alle paar Minuten
                # wiederholt: Die Warnung kommt nur beim ersten Fehlschlag, nicht bei jedem.
                log = _LOGGER.warning if first_failure else _LOGGER.debug
                log("Abruf fehlgeschlagen, nutze vorhandene Daten: %s", err)
            else:
                self._last_fetch = now
                if self.last_fetch_error is not None:
                    _LOGGER.info("Ladepreise sind wieder abrufbar")
                self.last_fetch_error = None
        else:
            try:
                await self._async_fetch_missing(lat, lon)
            except (aiohttp.ClientError, TimeoutError, ValueError) as err:
                _LOGGER.warning("Kacheln für den neuen Standort nicht abrufbar: %s", err)

        stations = [station for tile in self._tiles.values() for station in tile]
        # Die 24-Stunden-Vorschau ändert sich nur zur nächsten Viertelstunde oder
        # mit neuen Daten; dazwischen wird sie nicht neu berechnet.
        settings = replace(
            self.settings, latitude=lat, longitude=lon, filters=self._current_filters()
        )
        outlook_key = (future_steps(now)[0], self._last_fetch, settings, len(self._tiles))
        fresh = outlook_key != self._outlook_key
        offers, count, outlook = await self.hass.async_add_executor_job(
            evaluate, stations, settings, now, fresh
        )
        if fresh:
            self._outlook_key, self._outlook = outlook_key, outlook
        outlook = self._outlook
        meta = self._meta or {}
        return LadekroneData(
            offers=offers,
            station_count=count,
            generated=dt_util.parse_datetime(meta.get("generated") or ""),
            attribution=_attribution(meta),
            sources=list(meta.get("sources") or []),
            outlook=outlook,
            center=(lat, lon),
            center_source=center_source,
            networks=settings.filters.networks if settings.operators_entity else None,
        )

    def diagnostics(self) -> dict[str, Any]:
        """Zustand von Abruf und Kacheln für die Diagnosedaten (ohne Koordinaten)."""
        meta = self._meta or {}
        lat, lon, _source = self.center()
        wanted = self._wanted_tiles(lat, lon, meta) if meta else []
        return {
            "format": meta.get("v"),
            "last_fetch": self._last_fetch.isoformat() if self._last_fetch else None,
            "last_fetch_attempt": (
                self.last_fetch_attempt.isoformat() if self.last_fetch_attempt else None
            ),
            "last_fetch_error": self.last_fetch_error,
            "fetch_interval_hours": FETCH_INTERVAL.total_seconds() / 3600,
            "tiles_published": len(meta.get("tiles") or []),
            "tiles_wanted": len(wanted),
            "tiles_loaded": len(self._tiles),
            # Nur die Anzahl: Kachel-Schlüssel verraten die Gegend des Suchgebiets.
            "tiles_missing": sum(1 for key in wanted if key not in self._tiles),
            "stations_loaded": sum(len(stations) for stations in self._tiles.values()),
        }

    def _wanted_tiles(self, lat: float, lon: float, meta: dict[str, Any]) -> list[str]:
        available = set(meta.get("tiles") or [])
        return [
            key
            for key in tiles_for_radius(
                lat, lon, self.settings.radius_km, float(meta.get("tile_deg", 0.25))
            )
            if key in available
        ]

    async def _async_fetch_missing(self, lat: float, lon: float) -> None:
        """Lädt nur die Kacheln nach, die für einen neuen Standort fehlen."""
        if self._meta is None:
            return
        missing = [k for k in self._wanted_tiles(lat, lon, self._meta) if k not in self._tiles]
        if not missing:
            return
        url = self.settings.data_url
        results = await asyncio.gather(
            *(self._async_get_json(f"{url}/tiles/{key}.json", key) for key in missing)
        )
        for key, (payload, etag) in zip(missing, results, strict=True):
            self._tiles[key] = list((payload or {}).get("stations") or [])
            self._remember_etag(key, etag)
        if len(self._tiles) > MAX_CACHED_TILES:
            keep = set(self._wanted_tiles(lat, lon, self._meta))
            for key in [k for k in self._tiles if k not in keep]:
                self._tiles.pop(key, None)
                self._etags.pop(key, None)

    async def _async_fetch(self, lat: float, lon: float) -> None:
        settings = self.settings
        meta, meta_etag = await self._async_get_json(f"{settings.data_url}/meta.json", "meta")
        meta_unchanged = meta is None
        if meta is None:
            if self._meta is None:
                raise ValueError("meta.json nicht verfügbar")
            meta = self._meta
        if int(meta.get("v", 0)) != SUPPORTED_FORMAT:
            raise ValueError(f"Datenformat v{meta.get('v')} wird nicht unterstützt")

        wanted = self._wanted_tiles(lat, lon, meta)
        # Der Sammler veröffentlicht meta.json und die Kacheln zusammen: Ist meta.json
        # unverändert (304), gibt es keinen neuen Stand. Dann genügt der Speicher, sofern
        # zu jeder gebrauchten Kachel Inhalt und ETag vorliegen. Eine Kachel ohne ETag
        # (z. B. eine fehlende, die als leer geladen wurde) gilt als Lücke und wird geholt.
        if meta_unchanged and all(key in self._tiles and key in self._etags for key in wanted):
            self._tiles = {key: self._tiles[key] for key in wanted}
            self._etags = {
                key: etag for key, etag in self._etags.items() if key == "meta" or key in wanted
            }
            return
        results = await asyncio.gather(
            *(self._async_get_json(f"{settings.data_url}/tiles/{key}.json", key) for key in wanted)
        )
        tiles: dict[str, list[dict]] = {}
        etags: dict[str, str] = {"meta": meta_etag} if meta_etag else {}
        for key, (payload, etag) in zip(wanted, results, strict=True):
            if payload is None:
                tiles[key] = self._tiles.get(key, [])
            else:
                tiles[key] = list(payload.get("stations") or [])
            if etag:
                etags[key] = etag
        # Inhalte und ETags erst übernehmen, wenn alles da ist. Scheitert eine
        # Kachel, bleiben die alten ETags; sonst hielte ein 304 beim nächsten
        # Versuch den alten Stand für aktuell. ETags verworfener Kacheln fallen weg.
        self._meta = meta
        self._tiles = tiles
        self._etags = etags

    def _has_cached(self, cache_key: str) -> bool:
        """Liegt der Inhalt zu diesem Schlüssel noch im Speicher?"""
        return self._meta is not None if cache_key == "meta" else cache_key in self._tiles

    def _remember_etag(self, cache_key: str, etag: str | None) -> None:
        if etag:
            self._etags[cache_key] = etag
        else:
            self._etags.pop(cache_key, None)

    async def _async_get_json(
        self, url: str, cache_key: str
    ) -> tuple[dict[str, Any] | None, str | None]:
        """Lädt JSON und liefert es mit seinem ETag.

        None als Inhalt bedeutet 'unverändert' (304), eine fehlende Kachel (404) ist
        leer. If-None-Match geht nur mit, solange der Inhalt noch im Speicher liegt;
        nur dann darf ein 304 'nimm den vorhandenen Stand' heißen. Die ETags merkt
        sich erst der Aufrufer, zusammen mit dem Inhalt.
        """
        headers = {}
        sent = self._etags.get(cache_key) if self._has_cached(cache_key) else None
        if sent:
            headers["If-None-Match"] = sent
        async with asyncio.timeout(REQUEST_TIMEOUT):
            async with self._session.get(url, headers=headers) as response:
                if response.status == 304:
                    return None, sent
                if response.status == 404 and cache_key != "meta":
                    return {"stations": []}, None
                response.raise_for_status()
                payload = await response.json(content_type=None)
                etag = response.headers.get("ETag")
        if not isinstance(payload, dict):
            raise ValueError(f"Unerwartete Antwort von {url}")
        return payload, etag


def _attribution(meta: dict[str, Any]) -> str:
    parts = [
        f"{source.get('attribution') or source.get('name')} ({source.get('license')})"
        for source in meta.get("sources") or []
        if source.get("stations")
    ]
    text = "Daten: Mobilithek / AFIR-Angebote der Betreiber"
    return f"{text}: {', '.join(parts)}" if parts else text
