"""Tests für Abruf und Sensoren."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)

from custom_components.ladekrone.const import DOMAIN

from .conftest import DATA_URL

LOCATION = {"latitude": 50.1101, "longitude": 8.6801, "radius": 10000}


def _entry(hass: HomeAssistant, **extra) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Ladekrone",
        data={
            "location": LOCATION,
            "min_power": "0",
            "current_type": "any",
            "connector": "any",
            "operators": "",
            **extra,
        },
        options={"data_url": DATA_URL},
    )
    entry.add_to_hass(hass)
    return entry


def _mock_data(aioclient_mock: AiohttpClientMocker, published_data) -> None:
    meta, tiles = published_data
    aioclient_mock.get(f"{DATA_URL}/meta.json", json=meta)
    for key, tile in tiles.items():
        aioclient_mock.get(f"{DATA_URL}/tiles/{key}.json", json=tile)


async def test_sensors_show_cheapest_offer(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
    published_data,
) -> None:
    freezer.move_to(datetime(2026, 10, 27, 11, 0, tzinfo=UTC))  # 12:00 Ortszeit
    _mock_data(aioclient_mock, published_data)
    entry = _entry(hass)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED

    price = hass.states.get("sensor.ladekrone_cheapest_price")
    assert price is not None
    assert float(price.state) == 0.49
    assert price.attributes["unit_of_measurement"] == "€/kWh"
    assert price.attributes["operator"] == "Stadtwerke Musterstadt"
    assert len(price.attributes["offers"]) == 3
    assert "Tesla Germany GmbH" in price.attributes["attribution"]

    count = hass.states.get("sensor.ladekrone_charging_stations_in_area")
    assert count.state == "4"
    assert count.attributes["with_price"] == 3

    average = hass.states.get("sensor.ladekrone_average_price")
    prices = [offer["price"] for offer in price.attributes["offers"]]
    assert float(average.state) == pytest.approx(sum(prices) / len(prices), abs=1e-3)
    assert average.attributes["stations"] == 3
    assert average.attributes["min_price"] == min(prices)
    assert average.attributes["max_price"] == max(prices)

    stamp = hass.states.get("sensor.ladekrone_data_timestamp")
    assert stamp.state == "2026-10-27T03:00:00+00:00"

    # 23:00 Ortszeit Berlin = 22:00 UTC, Nachttarif bis 07:00 = 06:00 UTC
    night = datetime(2026, 10, 27, 22, 0, tzinfo=UTC)
    morning = datetime(2026, 10, 28, 6, 0, tzinfo=UTC)
    tesla = next(o for o in price.attributes["offers"] if o["operator"] == "Tesla")
    assert dt_util.parse_datetime(tesla["until"]) == night
    assert tesla["next_price"] == 0.39

    ahead = hass.states.get("sensor.ladekrone_cheapest_price_within_24_h")
    assert float(ahead.state) == 0.39
    assert ahead.attributes["operator"] == "Tesla"
    assert dt_util.parse_datetime(ahead.attributes["from"]) == night
    assert dt_util.parse_datetime(ahead.attributes["until"]) == morning
    assert ahead.attributes["now"] is False


async def test_price_follows_time_of_day_without_refetch(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
    published_data,
) -> None:
    # weniger als eine Stunde vor dem Tarifwechsel: bis dahin wird nicht neu geladen
    freezer.move_to(datetime(2026, 10, 27, 21, 40, tzinfo=UTC))  # 22:40 Ortszeit
    _mock_data(aioclient_mock, published_data)
    entry = _entry(hass, operators="Tesla")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert float(hass.states.get("sensor.ladekrone_cheapest_price").state) == 0.59
    calls = aioclient_mock.call_count

    freezer.move_to(datetime(2026, 10, 27, 22, 10, tzinfo=UTC))  # 23:10 Ortszeit
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=6))
    await hass.async_block_till_done(wait_background_tasks=True)

    assert float(hass.states.get("sensor.ladekrone_cheapest_price").state) == 0.39
    assert aioclient_mock.call_count == calls  # nur neu bewertet, nicht neu geladen


async def test_unavailable_source_retries_setup(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(f"{DATA_URL}/meta.json", status=500)
    entry = _entry(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_RETRY


async def test_keeps_old_data_when_refetch_fails(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
    published_data,
) -> None:
    freezer.move_to(datetime(2026, 10, 27, 11, 0, tzinfo=UTC))
    _mock_data(aioclient_mock, published_data)
    entry = _entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{DATA_URL}/meta.json", status=503)
    freezer.tick(timedelta(hours=7))
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=6))
    await hass.async_block_till_done(wait_background_tasks=True)

    assert aioclient_mock.call_count == 1  # Neuabruf wurde versucht
    state = hass.states.get("sensor.ladekrone_cheapest_price")
    assert state.state != "unavailable"
    assert float(state.state) == 0.49


async def test_source_outage_is_logged_once_and_recovery_is_noted(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
    published_data,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Fällt die Quelle aus, steht die Warnung einmal im Log, nicht alle 5 Minuten."""
    caplog.set_level(logging.INFO, logger="custom_components.ladekrone.coordinator")
    freezer.move_to(datetime(2026, 10, 27, 11, 0, tzinfo=UTC))
    _mock_data(aioclient_mock, published_data)
    entry = _entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{DATA_URL}/meta.json", status=503)
    for _ in range(4):  # erster Versuch nach einer Stunde, dann alle 5 Minuten
        freezer.tick(timedelta(hours=1, minutes=1) if _ == 0 else timedelta(minutes=5))
        async_fire_time_changed(hass, dt_util.utcnow())
        await hass.async_block_till_done(wait_background_tasks=True)

    failed = [r for r in caplog.records if "Abruf fehlgeschlagen" in r.getMessage()]
    assert aioclient_mock.call_count == 4  # jeder Versuch wurde gemacht
    assert [r.levelno for r in failed] == [logging.WARNING]
    assert float(hass.states.get("sensor.ladekrone_cheapest_price").state) == 0.49

    aioclient_mock.clear_requests()
    _mock_data(aioclient_mock, published_data)
    freezer.tick(timedelta(minutes=5))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done(wait_background_tasks=True)

    assert sum("wieder abrufbar" in r.getMessage() for r in caplog.records) == 1

    # Ein neuer Ausfall meldet sich wieder mit einer Warnung.
    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{DATA_URL}/meta.json", status=503)
    freezer.tick(timedelta(hours=1, minutes=1))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done(wait_background_tasks=True)

    failed = [r for r in caplog.records if "Abruf fehlgeschlagen" in r.getMessage()]
    assert [r.levelno for r in failed] == [logging.WARNING, logging.WARNING]


def _mock_etag_data(aioclient_mock: AiohttpClientMocker, published_data, served: dict) -> None:
    """Meta und Kacheln mit ETag; passt If-None-Match, antwortet der Server mit 304."""
    _meta, tiles = published_data

    def _respond(payload, etag):
        async def _handler(method, url, data):
            current = etag()
            sent = aioclient_mock.mock_calls[-1][3] or {}
            if sent.get("If-None-Match") == current:
                return AiohttpClientMockResponse(method, url, status=304)
            return AiohttpClientMockResponse(method, url, json=payload(), headers={"ETag": current})

        return _handler

    aioclient_mock.get(
        f"{DATA_URL}/meta.json",
        side_effect=_respond(lambda: served["meta"], lambda: served["meta_etag"]),
    )
    for key, tile in tiles.items():
        aioclient_mock.get(
            f"{DATA_URL}/tiles/{key}.json",
            side_effect=_respond(lambda tile=tile: tile, lambda key=key: f'"{key}-1"'),
        )


def _tile_requests(aioclient_mock: AiohttpClientMocker) -> int:
    return sum("/tiles/" in str(call[1]) for call in aioclient_mock.mock_calls)


async def test_unchanged_meta_skips_tile_requests(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
    published_data,
) -> None:
    """Ist meta.json unverändert (304), fragt der stündliche Abruf die Kacheln nicht erneut an."""
    freezer.move_to(datetime(2026, 10, 27, 11, 0, tzinfo=UTC))
    meta, _tiles = published_data
    served = {"meta": meta, "meta_etag": '"meta-1"'}
    _mock_etag_data(aioclient_mock, published_data, served)
    entry = _entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = entry.runtime_data
    first_load = _tile_requests(aioclient_mock)
    assert first_load > 0
    stamp = "sensor.ladekrone_data_timestamp"
    price = "sensor.ladekrone_cheapest_price"

    async def _next_hour() -> None:
        freezer.tick(timedelta(hours=1, minutes=1))
        async_fire_time_changed(hass, dt_util.utcnow())
        await hass.async_block_till_done(wait_background_tasks=True)

    # meta.json unverändert, alle Kacheln mit Inhalt und ETag im Speicher: keine Kachel-Anfrage
    await _next_hour()
    assert _tile_requests(aioclient_mock) == first_load
    assert coordinator.diagnostics()["last_fetch"] == "2026-10-27T12:01:00+00:00"
    assert coordinator.diagnostics()["tiles_missing"] == 0
    assert hass.states.get(stamp).state == "2026-10-27T03:00:00+00:00"
    assert float(hass.states.get(price).state) == 0.49

    # Eine Lücke (hier: ein ETag fehlt): der bisherige Abruf aller gebrauchten Kacheln
    coordinator._etags.pop(next(iter(coordinator._tiles)))
    await _next_hour()
    assert _tile_requests(aioclient_mock) == 2 * first_load
    assert float(hass.states.get(price).state) == 0.49

    # Danach ist der Speicher wieder vollständig: wieder keine Kachel-Anfrage
    await _next_hour()
    assert _tile_requests(aioclient_mock) == 2 * first_load

    # Neuer Datenstand (meta.json geändert): alle Kacheln werden angefragt wie bisher
    served["meta"] = {**meta, "generated": "2026-10-27T13:00:00+00:00"}
    served["meta_etag"] = '"meta-2"'
    await _next_hour()
    assert _tile_requests(aioclient_mock) == 3 * first_load
    assert hass.states.get(stamp).state == "2026-10-27T13:00:00+00:00"


async def test_failed_tile_does_not_freeze_old_data(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
    published_data,
) -> None:
    """Scheitert beim stündlichen Abruf eine Kachel, kommt der neue Stand beim nächsten Versuch.

    Bisher merkte sich Ladekrone die ETags der schon geladenen Dateien, obwohl der
    Abruf als Ganzes scheiterte. Der nächste Versuch bekam darauf ein 304, und der
    alte Stand galt bis zum nächsten Datenlauf als aktuell.
    """
    freezer.move_to(datetime(2026, 10, 27, 11, 0, tzinfo=UTC))
    meta, tiles = published_data
    newer = {**meta, "generated": "2026-10-27T09:00:00+00:00"}
    served: dict = {"meta": (meta, '"meta-1"'), "tiles_fail": False}

    async def _meta(method, url, data):
        payload, etag = served["meta"]
        sent = aioclient_mock.mock_calls[-1][3] or {}
        if sent.get("If-None-Match") == etag:
            return AiohttpClientMockResponse(method, url, status=304)
        return AiohttpClientMockResponse(method, url, json=payload, headers={"ETag": etag})

    def _tile(payload: dict, etag: str):
        async def _respond(method, url, data):
            if served["tiles_fail"]:
                return AiohttpClientMockResponse(method, url, status=503)
            sent = aioclient_mock.mock_calls[-1][3] or {}
            if sent.get("If-None-Match") == etag:
                return AiohttpClientMockResponse(method, url, status=304)
            return AiohttpClientMockResponse(method, url, json=payload, headers={"ETag": etag})

        return _respond

    aioclient_mock.get(f"{DATA_URL}/meta.json", side_effect=_meta)
    for key, tile in tiles.items():
        aioclient_mock.get(f"{DATA_URL}/tiles/{key}.json", side_effect=_tile(tile, f'"{key}-1"'))

    entry = _entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    stamp = "sensor.ladekrone_data_timestamp"
    assert hass.states.get(stamp).state == "2026-10-27T03:00:00+00:00"

    # Neuer Datenstand, aber beim stündlichen Abruf scheitern die Kacheln
    served["meta"] = (newer, '"meta-2"')
    served["tiles_fail"] = True
    freezer.tick(timedelta(hours=1, minutes=1))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.states.get(stamp).state == "2026-10-27T03:00:00+00:00"

    # Beim nächsten Versuch klappt alles: jetzt muss der neue Stand da sein
    served["tiles_fail"] = False
    freezer.tick(timedelta(minutes=6))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.states.get(stamp).state == "2026-10-27T09:00:00+00:00"
    assert float(hass.states.get("sensor.ladekrone_cheapest_price").state) == 0.49


async def test_unload(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, published_data
) -> None:
    _mock_data(aioclient_mock, published_data)
    entry = _entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert entry.state is ConfigEntryState.NOT_LOADED


async def test_search_follows_location_entity(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
    published_data,
) -> None:
    freezer.move_to(datetime(2026, 10, 27, 11, 0, tzinfo=UTC))
    _mock_data(aioclient_mock, published_data)
    # Fester Ort weit weg (Berlin), das Auto steht aber in Frankfurt bei den Stationen
    hass.states.async_set(
        "device_tracker.auto", "not_home", {"latitude": 50.1101, "longitude": 8.6801}
    )
    entry = _entry(
        hass,
        location={"latitude": 52.52, "longitude": 13.405, "radius": 10000},
        location_entity="device_tracker.auto",
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    price = hass.states.get("sensor.ladekrone_cheapest_price")
    assert float(price.state) == 0.49
    count = hass.states.get("sensor.ladekrone_charging_stations_in_area")
    assert count.attributes["center_source"] == "device_tracker.auto"

    # Auto fährt nach Berlin: dort gibt es keine Stationen im Beispiel
    hass.states.async_set(
        "device_tracker.auto", "not_home", {"latitude": 52.52, "longitude": 13.405}
    )
    freezer.tick(timedelta(seconds=15))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.ladekrone_cheapest_price").state == "unknown"

    # Ohne Position gilt der feste Ort
    hass.states.async_set("device_tracker.auto", "unavailable", {})
    freezer.tick(timedelta(seconds=15))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    count = hass.states.get("sensor.ladekrone_charging_stations_in_area")
    assert count.attributes["center_source"] == "fixed"


async def test_tiles_reload_after_trip_away_and_back(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
    published_data,
) -> None:
    """Zurück im alten Gebiet dürfen die Kacheln nicht leer bleiben.

    Der Server antwortet wie GitHub Pages mit ETag und auf If-None-Match mit 304.
    Fährt das Auto weg, verwirft der stündliche Abruf die Kacheln von zu Hause.
    Kommt es zurück, muss Ladekrone sie vollständig neu laden; ein 304 darauf
    hätte sie bisher als leere Kacheln gespeichert.
    """
    freezer.move_to(datetime(2026, 10, 27, 11, 0, tzinfo=UTC))
    meta, tiles = published_data

    def _conditional(payload: dict, etag: str):
        async def _respond(method, url, data):
            sent = aioclient_mock.mock_calls[-1][3] or {}
            if sent.get("If-None-Match") == etag:
                return AiohttpClientMockResponse(method, url, status=304)
            return AiohttpClientMockResponse(method, url, json=payload, headers={"ETag": etag})

        return _respond

    aioclient_mock.get(f"{DATA_URL}/meta.json", side_effect=_conditional(meta, '"meta-1"'))
    for key, tile in tiles.items():
        aioclient_mock.get(
            f"{DATA_URL}/tiles/{key}.json", side_effect=_conditional(tile, f'"{key}-1"')
        )

    frankfurt = {"latitude": 50.1101, "longitude": 8.6801}
    hass.states.async_set("device_tracker.auto", "not_home", frankfurt)
    entry = _entry(hass, location_entity="device_tracker.auto")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert float(hass.states.get("sensor.ladekrone_cheapest_price").state) == 0.49

    # Ausflug nach Berlin; dort läuft der stündliche Abruf und behält nur Berlins Kacheln
    hass.states.async_set(
        "device_tracker.auto", "not_home", {"latitude": 52.52, "longitude": 13.405}
    )
    freezer.tick(timedelta(seconds=15))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    freezer.tick(timedelta(hours=2))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.states.get("sensor.ladekrone_cheapest_price").state == "unknown"

    # Zurück in Frankfurt: Stationen und Preise sind wieder da
    hass.states.async_set("device_tracker.auto", "not_home", frankfurt)
    freezer.tick(timedelta(seconds=15))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert float(hass.states.get("sensor.ladekrone_cheapest_price").state) == 0.49
    assert hass.states.get("sensor.ladekrone_charging_stations_in_area").state == "4"


async def test_operators_follow_entity_and_survive_restart(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
    published_data,
) -> None:
    freezer.move_to(datetime(2026, 10, 27, 11, 0, tzinfo=UTC))
    _mock_data(aioclient_mock, published_data)
    # So liefert Ladecockpit die Ladenetze, an denen MultiPass funktioniert hat
    hass.states.async_set(
        "sensor.multipass", "1", {"operators": [{"name": "Tesla", "stations": 1}]}
    )
    entry = _entry(hass, operators_entity="sensor.multipass")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    price = hass.states.get("sensor.ladekrone_cheapest_price")
    assert price.attributes["operator"] == "Tesla"
    assert float(price.state) == 0.59

    # Neues Ladenetz in der Liste: wird ohne Neustart berücksichtigt
    hass.states.async_set(
        "sensor.multipass", "2", {"operators": [{"name": "Tesla"}, {"name": "Stadtwerke"}]}
    )
    freezer.tick(timedelta(seconds=15))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    price = hass.states.get("sensor.ladekrone_cheapest_price")
    assert price.attributes["operator"] == "Stadtwerke Musterstadt"
    count = hass.states.get("sensor.ladekrone_charging_stations_in_area")
    assert count.state == "2"
    assert count.attributes["networks"] == ["Tesla", "Stadtwerke"]

    # Kurz nicht verfügbar: die bekannte Liste gilt weiter
    hass.states.async_set("sensor.multipass", "unavailable", {})
    freezer.tick(timedelta(minutes=6))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.ladekrone_cheapest_price").attributes["operator"] == (
        "Stadtwerke Musterstadt"
    )

    # Nach einem Neustart ist die Entität erst einmal weg: die gemerkte Liste gilt
    assert await hass.config_entries.async_unload(entry.entry_id)
    hass.states.async_remove("sensor.multipass")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert float(hass.states.get("sensor.ladekrone_cheapest_price").state) == 0.49


async def test_operators_entity_without_list_shows_nothing(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
    published_data,
) -> None:
    freezer.move_to(datetime(2026, 10, 27, 11, 0, tzinfo=UTC))
    _mock_data(aioclient_mock, published_data)
    entry = _entry(hass, operators_entity="sensor.gibt_es_nicht")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.ladekrone_cheapest_price").state == "unknown"
    assert hass.states.get("sensor.ladekrone_charging_stations_in_area").state == "0"


async def test_operators_entity_appears_after_setup(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
    published_data,
) -> None:
    """Nach einem Neustart von HA schreibt Ladecockpit seinen Sensor erst Minuten später."""
    freezer.move_to(datetime(2026, 10, 27, 11, 0, tzinfo=UTC))
    _mock_data(aioclient_mock, published_data)
    entry = _entry(hass, operators_entity="sensor.ladecockpit_multipass")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    count = hass.states.get("sensor.ladekrone_charging_stations_in_area")
    assert count.attributes["networks"] == []

    hass.states.async_set(
        "sensor.ladecockpit_multipass",
        "1",
        {
            "text": "MultiPass hat bisher an 1 Station funktioniert – Anbieter: Tesla.",
            "stations": [{"site": "Tesla - Musterstadt", "operator": "Tesla", "sessions": 1}],
            "operators": [{"name": "Tesla", "stations": 1, "sessions": 1, "last": "2026-10-27"}],
            "sessions": 1,
        },
    )
    await hass.async_block_till_done()
    freezer.tick(timedelta(seconds=15))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    count = hass.states.get("sensor.ladekrone_charging_stations_in_area")
    assert count.attributes["networks"] == ["Tesla"]
    assert hass.states.get("sensor.ladekrone_cheapest_price").attributes["operator"] == "Tesla"


async def test_cheap_now_with_price_limit(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
    published_data,
) -> None:
    freezer.move_to(datetime(2026, 10, 27, 11, 0, tzinfo=UTC))  # günstigster Preis 0,49
    _mock_data(aioclient_mock, published_data)
    entry = _entry(hass, price_limit=0.5)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    cheap = hass.states.get("binary_sensor.ladekrone_cheap_now")
    assert cheap.state == "on"
    assert cheap.attributes["mode"] == "price_limit"
    assert cheap.attributes["price_limit"] == 0.5
    assert cheap.attributes["price"] == 0.49
    assert cheap.attributes["operator"] == "Stadtwerke Musterstadt"

    hass.config_entries.async_update_entry(entry, data={**entry.data, "price_limit": 0.45})
    await hass.async_block_till_done()
    assert hass.states.get("binary_sensor.ladekrone_cheap_now").state == "off"


async def test_cheap_now_without_limit_follows_outlook(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
    published_data,
) -> None:
    # Mittags wird es nachts noch günstiger (Tesla 0,39 ab 23 Uhr)
    freezer.move_to(datetime(2026, 10, 27, 11, 0, tzinfo=UTC))
    _mock_data(aioclient_mock, published_data)
    entry = _entry(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    cheap = hass.states.get("binary_sensor.ladekrone_cheap_now")
    assert cheap.state == "off"
    assert cheap.attributes["mode"] == "cheapest_in_24h"

    # 23:30 Ortszeit: der Nachttarif gilt, günstiger wird es nicht
    freezer.move_to(datetime(2026, 10, 27, 22, 30, tzinfo=UTC))
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=6))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.states.get("binary_sensor.ladekrone_cheap_now").state == "on"


async def test_sensor_ranks_by_charge_cost(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
    published_data,
) -> None:
    freezer.move_to(datetime(2026, 10, 27, 11, 0, tzinfo=UTC))
    _mock_data(aioclient_mock, published_data)
    entry = _entry(hass, charge_kwh=40)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    price = hass.states.get("sensor.ladekrone_cheapest_price")
    assert price.attributes["ranked_by"] == "total_cost"
    totals = [offer["total_cost"] for offer in price.attributes["offers"]]
    assert totals == sorted(totals)
    assert price.attributes["charge_kwh"] == 40
    assert price.attributes["total_cost"] == totals[0]


async def test_sensor_ranks_with_detour(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    freezer: FrozenDateTimeFactory,
    published_data,
) -> None:
    freezer.move_to(datetime(2026, 10, 27, 11, 0, tzinfo=UTC))
    _mock_data(aioclient_mock, published_data)
    entry = _entry(hass, charge_kwh=40, consumption=18)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    price = hass.states.get("sensor.ladekrone_cheapest_price")
    assert price.attributes["ranked_by"] == "total_cost_with_detour"
    ranks = [o["total_cost"] + o["detour_cost"] for o in price.attributes["offers"]]
    assert ranks == sorted(ranks)
