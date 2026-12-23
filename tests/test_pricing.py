"""Tests für die Preislogik (Zeitfenster, Filter, Sortierung)."""

from __future__ import annotations

from datetime import UTC, datetime
from itertools import pairwise
from pathlib import Path

import pytest

from custom_components.ladekrone.pricing import (
    LOCAL_TZ,
    Filters,
    OwnTariff,
    annotate_changes,
    charge_cost,
    cheapest_ahead,
    current_price,
    find_offers,
    future_steps,
    merge_sites,
    parse_own_tariffs,
    period_matches,
    tiles_for_radius,
    validity_matches,
)
from ladekrone_collector.build import tile_key
from ladekrone_collector.datex import parse_bytes

FIXTURE = Path(__file__).parent / "fixtures" / "afir_static_sample.json"
HOME = (50.1101, 8.6801)


@pytest.fixture(scope="module")
def stations() -> list[dict]:
    return [record for record, _ in parse_bytes(FIXTURE.read_bytes(), "test")]


def _local(hour: int, minute: int = 0, day: int = 27, month: int = 10) -> datetime:
    return datetime(2026, month, day, hour, minute, tzinfo=LOCAL_TZ)


def _station(stations: list[dict], suffix: str) -> dict:
    return next(s for s in stations if s["id"].endswith(suffix))


@pytest.mark.parametrize(
    ("hour", "expected"),
    [(12, 0.59), (6, 0.39), (7, 0.59), (22, 0.59), (23, 0.39), (2, 0.39)],
)
def test_tesla_time_windows(stations: list[dict], hour: int, expected: float) -> None:
    rate = _station(stations, "ST-SC-1")["r"][0]
    assert current_price(rate, _local(hour)).kwh == expected


def test_windows_use_local_time_not_utc(stations: list[dict]) -> None:
    rate = _station(stations, "ST-SC-1")["r"][0]
    # 22:30 UTC im Oktober (Winterzeit ab 25.10.) = 23:30 Ortszeit -> Nachtpreis
    utc = datetime(2026, 10, 27, 22, 30, tzinfo=UTC)
    assert current_price(rate, utc.astimezone(LOCAL_TZ)).kwh == 0.39
    # Im Sommer (MESZ) ist 21:30 UTC ebenfalls 23:30 Ortszeit
    summer = datetime(2026, 7, 1, 21, 30, tzinfo=UTC)
    assert current_price(rate, summer.astimezone(LOCAL_TZ)).kwh == 0.39


def test_minute_fee_is_reported(stations: list[dict]) -> None:
    price = current_price(_station(stations, "ST-HPC-1")["r"][0], _local(12))
    assert price.kwh == 0.79
    assert price.minute_fee == pytest.approx(0.24, abs=0.001)
    assert price.minute_fee_from == 30


def test_published_contract_is_used_only_when_selected(stations: list[dict]) -> None:
    now = _local(12).astimezone(UTC)
    adhoc = find_offers(stations, *HOME, 10, Filters(operators=("enbw",)), now)
    assert adhoc[0].price.kwh == 0.79
    assert adhoc[0].price.tariff == "adHoc"
    contract = find_offers(
        stations, *HOME, 10, Filters(operators=("enbw",), tariff="contract"), now
    )
    assert contract[0].price.kwh == 0.39
    assert contract[0].price.tariff == "contract"
    # Ohne veröffentlichten Vertragstarif bleibt der Ad-hoc-Preis, gekennzeichnet.
    city = find_offers(
        stations, *HOME, 10, Filters(operators=("stadtwerke",), tariff="contract"), now
    )
    assert city[0].price.kwh == 0.49
    assert city[0].price.tariff == "adHoc"


def test_exception_periods_and_days() -> None:
    weekend_only = {"in": [{"d": [5, 6]}]}
    assert validity_matches(weekend_only, _local(12, day=31))  # Samstag
    assert not validity_matches(weekend_only, _local(12, day=27))  # Dienstag
    not_at_night = {"ex": [{"t": [["20:00", "08:00"]]}]}
    assert validity_matches(not_at_night, _local(12))
    assert not validity_matches(not_at_night, _local(21))
    assert not period_matches({"sp": True}, _local(12))
    expired = {"s": "2025-01-01T00:00:00+01:00", "e": "2025-12-31T23:59:59+01:00"}
    assert not validity_matches(expired, _local(12))


def test_foreign_currency_is_skipped() -> None:
    rate = {"cur": "DKK", "p": [{"t": "kwh", "v": 3.5}]}
    assert current_price(rate, _local(12)) is None


def test_free_charging_counts_as_zero() -> None:
    rate = {"p": [{"t": "free", "v": 0.0}]}
    assert current_price(rate, _local(12)).kwh == 0.0


def test_offers_sorted_by_price_within_radius(stations: list[dict]) -> None:
    now = _local(12).astimezone(UTC)
    offers = find_offers(stations, *HOME, 10, Filters(), now)
    assert [o.operator for o in offers] == ["Stadtwerke Musterstadt", "Tesla", "EnBW mobility+"]
    assert offers[0].price.kwh == 0.49
    assert offers[0].distance_km == pytest.approx(0.65, abs=0.05)


def test_night_changes_the_winner(stations: list[dict]) -> None:
    now = _local(2).astimezone(UTC)
    offers = find_offers(stations, *HOME, 10, Filters(), now)
    assert offers[0].operator == "Tesla"
    assert offers[0].price.kwh == 0.39


@pytest.mark.parametrize(
    ("filters", "operators"),
    [
        (Filters(min_power_kw=50), ["Tesla", "EnBW mobility+"]),
        (Filters(current="ac"), ["Stadtwerke Musterstadt"]),
        (Filters(connector="type2"), ["Stadtwerke Musterstadt"]),
        (Filters(operators=("enbw",)), ["EnBW mobility+"]),
        (Filters(operators=("supercharger",)), ["Tesla"]),
    ],
)
def test_filters(stations: list[dict], filters: Filters, operators: list[str]) -> None:
    now = _local(12).astimezone(UTC)
    assert [o.operator for o in find_offers(stations, *HOME, 10, filters, now)] == operators


def test_large_radius_includes_far_station(stations: list[dict]) -> None:
    now = _local(12).astimezone(UTC)
    offers = find_offers(stations, *HOME, 150, Filters(), now)
    assert offers[0].operator == "Weit Weg AG"


def test_tiles_for_radius_cover_station_tiles() -> None:
    keys = tiles_for_radius(*HOME, 10, 0.25)
    for lat, lon in [(50.1101, 8.6801), (50.1301, 8.7001), (50.19, 8.80), (50.03, 8.56)]:
        assert tile_key(lat, lon) in keys


# --------------------------------------------------------------------------
# Vorschau auf die nächsten 24 Stunden
# --------------------------------------------------------------------------


def test_future_steps_start_at_next_quarter() -> None:
    from custom_components.ladekrone.pricing import future_steps

    steps = future_steps(_local(20, 7))
    assert steps[0].astimezone(LOCAL_TZ) == _local(20, 15)
    assert len(steps) == 96
    assert steps[1] - steps[0] == steps[-1] - steps[-2]


def test_future_steps_across_dst_change() -> None:
    from custom_components.ladekrone.pricing import future_steps

    # In der Nacht der Zeitumstellung (25.10.2026) keine doppelten oder fehlenden Schritte
    steps = future_steps(_local(1, 50, day=25))
    deltas = {b - a for a, b in pairwise(steps)}
    assert len(deltas) == 1
    assert len(set(steps)) == len(steps)


def test_next_change_finds_night_tariff(stations: list[dict]) -> None:
    from custom_components.ladekrone.pricing import future_steps, next_change

    tesla = _station(stations, "ST-SC-1")
    when, price = next_change(tesla, *HOME, Filters(), 0.59, future_steps(_local(20, 7)))
    assert when.astimezone(LOCAL_TZ) == _local(23)
    assert price == 0.39


def test_cheapest_ahead_finds_cheaper_window(stations: list[dict]) -> None:
    from custom_components.ladekrone.pricing import cheapest_ahead, stations_in_radius

    now = _local(20, 7)
    nearby = stations_in_radius(stations, *HOME, 50)
    offers = find_offers(nearby, *HOME, 50, Filters(), now)
    outlook = cheapest_ahead(nearby, offers[0], *HOME, Filters(), now)
    assert outlook.offer.price.kwh == 0.39
    assert outlook.offer.station_id.endswith("ST-SC-1")
    assert outlook.start.astimezone(LOCAL_TZ) == _local(23)
    assert outlook.end.astimezone(LOCAL_TZ) == _local(7, day=28)


def test_cheapest_ahead_keeps_current_when_nothing_cheaper(stations: list[dict]) -> None:
    from custom_components.ladekrone.pricing import cheapest_ahead, stations_in_radius

    now = _local(23, 30)
    nearby = stations_in_radius(stations, *HOME, 50)
    offers = find_offers(nearby, *HOME, 50, Filters(), now)
    assert offers[0].price.kwh == 0.39
    outlook = cheapest_ahead(nearby, offers[0], *HOME, Filters(), now)
    assert outlook.offer is offers[0]
    assert outlook.start == now
    assert outlook.end.astimezone(LOCAL_TZ) == _local(7, day=28)


def test_only_listed_without_operators_matches_nothing(stations: list[dict]) -> None:
    now = _local(12).astimezone(UTC)
    assert find_offers(stations, *HOME, 10, Filters(only_listed=True), now) == []
    listed = Filters(operators=("tesla",), only_listed=True)
    assert [o.operator for o in find_offers(stations, *HOME, 10, listed, now)] == ["Tesla"]


@pytest.mark.parametrize(
    ("network", "operator", "expected"),
    [
        ("Aral pulse", "Aral AG", True),
        ("E.ON Drive", "E.ON Drive Infrastructure GmbH", True),
        ("EWE Go", "EWE Go GmbH", True),
        ("IONITY", "IONITY GmbH", True),
        ("Allego", "Allego GmbH", True),
        ("Stadtwerke", "Stadtwerke Krefeld AG", True),
        ("Stadtwerke Moers", "Stadtwerke Krefeld AG", False),
        ("bp pulse", "Ebp Energie GmbH", False),
        ("Tesla", "Teslastrom e.K.", False),
        ("Fastned", "EnBW mobility+ AG & Co. KG", False),
    ],
)
def test_networks_from_entity_match_by_words(network: str, operator: str, expected: bool) -> None:
    station = {
        "id": "x",
        "la": HOME[0],
        "lo": HOME[1],
        "o": operator,
        "g": [{"kw": 150, "c": "dc", "k": ["ccs"], "n": 2, "r": [0]}],
        "r": [{"p": [{"t": "kwh", "v": 0.5}]}],
    }
    filters = Filters(networks=(network,), only_listed=True)
    now = _local(12).astimezone(UTC)
    assert bool(find_offers([station], *HOME, 5, filters, now)) is expected


# --------------------------------------------------------------------------
# Rangfolge nach den Kosten einer Ladung
# --------------------------------------------------------------------------


def _plain_station(sid: str, offset: float, kw: float, components: list[dict]) -> dict:
    return {
        "id": sid,
        "la": HOME[0] + offset,
        "lo": HOME[1] + offset,
        "o": sid,
        "g": [{"kw": kw, "c": "dc", "k": ["ccs"], "n": 2, "r": [0]}],
        "r": [{"p": components}],
    }


COST_STATIONS = [
    # billig je kWh, aber 5 € Startgebühr
    _plain_station("start", 0.001, 150, [{"t": "kwh", "v": 0.39}, {"t": "base", "v": 5.0}]),
    # etwas teurer je kWh, sonst nichts
    _plain_station("plain", 0.002, 150, [{"t": "kwh", "v": 0.49}]),
    # langsam: 40 kWh an 50 kW dauern 48 min, ab Minute 30 kostet es 0,20 €/min, höchstens 2 €
    _plain_station(
        "slow", 0.003, 50, [{"t": "kwh", "v": 0.45}, {"t": "min", "v": 0.2, "f": 30, "cap": 2.0}]
    ),
]


def test_charge_cost_adds_session_and_time_fee() -> None:
    now = _local(12)
    start = current_price(COST_STATIONS[0]["r"][0], now)
    slow = current_price(COST_STATIONS[2]["r"][0], now)
    assert charge_cost(start, 40, 150) == pytest.approx(0.39 * 40 + 5.0)
    # 18 Minuten über der Freizeit wären 3,60 €, die Obergrenze kappt auf 2 €
    assert charge_cost(slow, 40, 50) == pytest.approx(0.45 * 40 + 2.0)
    # 20 kWh dauern 24 min: noch in der Freizeit
    assert charge_cost(slow, 20, 50) == pytest.approx(0.45 * 20)
    # ohne bekannte Leistung keine geschätzte Zeitgebühr
    assert charge_cost(slow, 40, None) == pytest.approx(0.45 * 40)


def test_ranking_by_kwh_price_is_the_default() -> None:
    offers = find_offers(COST_STATIONS, *HOME, 5, Filters(), _local(12))
    assert [o.station_id for o in offers] == ["start", "slow", "plain"]
    assert all(o.total_cost is None for o in offers)
    assert "total_cost" not in offers[0].as_dict()


def test_ranking_by_charge_cost() -> None:
    offers = find_offers(COST_STATIONS, *HOME, 5, Filters(charge_kwh=40), _local(12))
    # 19,60 € < 20,00 € < 20,60 €
    assert [o.station_id for o in offers] == ["plain", "slow", "start"]
    assert [round(o.total_cost, 2) for o in offers] == [19.6, 20.0, 20.6]
    data = offers[2].as_dict()
    assert data["price"] == 0.39
    assert data["total_cost"] == 20.6
    assert data["effective_price"] == 0.515
    assert data["charge_kwh"] == 40


def test_small_charge_makes_session_fee_weigh_more() -> None:
    big = find_offers(COST_STATIONS, *HOME, 5, Filters(charge_kwh=80), _local(12))
    # bei 80 kWh lohnt sich der niedrige kWh-Preis trotz Startgebühr
    assert big[0].station_id == "start"


def test_last_change_from_history() -> None:
    station = _plain_station("hist", 0.001, 150, [{"t": "kwh", "v": 0.59}])
    station["h"] = [["2026-10-01", 0.54], ["2026-10-20", 0.59]]
    offer = find_offers([station], *HOME, 5, Filters(), _local(12))[0]
    assert (offer.previous_price, offer.price_since) == (0.54, "2026-10-20")
    data = offer.as_dict()
    assert data["previous_price"] == 0.54
    assert data["price_since"] == "2026-10-20"


def test_history_is_ignored_when_another_price_applies() -> None:
    night = {"in": [{"t": [["23:00", "07:00"]]}]}
    station = _plain_station(
        "night", 0.001, 150, [{"t": "kwh", "v": 0.59}, {"t": "kwh", "v": 0.39, "w": night}]
    )
    station["h"] = [["2026-10-01", 0.54], ["2026-10-20", 0.59]]
    offer = find_offers([station], *HOME, 5, Filters(), _local(2))[0]
    assert offer.price.kwh == 0.39
    assert offer.previous_price is None
    assert "previous_price" not in offer.as_dict()
    # kaputter Verlauf stört nicht
    station["h"] = [["x"], "y"]
    assert find_offers([station], *HOME, 5, Filters(), _local(12))[0].previous_price is None


# --------------------------------------------------------------------------
# Standorte, die ein Ladenetz als mehrere Stationen meldet
# --------------------------------------------------------------------------


def _site(sid: str, kw: float, price: float, address: str, **extra) -> dict:
    station = _plain_station(sid, 0.001, kw, [{"t": "kwh", "v": price}])
    station.update({"o": "ENBW", "a": address}, **extra)
    return station


def test_merge_sites_combines_stations_of_one_site() -> None:
    stations = [
        _site("a", 150, 0.79, "Hof 1, 12345 Ort"),
        _site("b", 300, 0.79, "Hof 1,  12345 ort"),
        _site("c", 300, 0.79, "Hof 1, 12345 Ort"),
        _site("d", 150, 0.79, "Weg 2, 12345 Ort"),  # anderer Standort
        _site("e", 50, 0.59, "Hof 1, 12345 Ort"),  # anderer Preis am selben Standort
        _site("f", 150, 0.79, "Hof 1, 12345 Ort", o="Allego"),  # anderes Ladenetz
    ]
    offers = find_offers(stations, *HOME, 5, Filters(), _local(12))
    assert len(offers) == 6
    sites = merge_sites(offers)
    assert [(o.station_id, o.merged) for o in sites] == [
        ("e", 1),
        ("a", 3),
        ("d", 1),
        ("f", 1),
    ]
    site = sites[1]
    assert (site.power_kw, site.points) == (300, 6)
    assert site.as_dict()["stations"] == 3
    assert "stations" not in sites[0].as_dict()
    # die Eingabe bleibt unverändert, zweimal Zusammenfassen ändert nichts mehr
    assert all(o.merged == 1 and o.points == 2 for o in offers)
    again = merge_sites(sites)
    assert [(o.station_id, o.merged, o.points) for o in again] == [
        (o.station_id, o.merged, o.points) for o in sites
    ]


def test_merge_sites_keeps_ac_and_dc_apart_and_falls_back_to_coordinates() -> None:
    ac = _site("ac", 22, 0.59, "Hof 1, 12345 Ort")
    ac["g"][0].update(c="ac", k=["type2"])
    dc = _site("dc", 150, 0.59, "Hof 1, 12345 Ort")
    no_address = [_site("x", 150, 0.6, ""), _site("y", 300, 0.6, "")]
    offers = find_offers([ac, dc, *no_address], *HOME, 5, Filters(), _local(12))
    sites = merge_sites(offers)
    assert sorted((o.station_id, o.merged) for o in sites) == [("ac", 1), ("dc", 1), ("x", 2)]


def _dated_station(sid: str, lat_offset: float, kwh: float, updated: str) -> dict:
    station = _plain_station(sid, lat_offset, 150, [{"t": "kwh", "v": kwh}])
    station["r"][0]["u"] = updated
    return station


def test_stale_price_ranks_behind_current_ones() -> None:
    # Ein Preis, den der Betreiber seit über 30 Tagen nicht gemeldet hat, ist
    # nicht mehr der günstigste, auch wenn er niedriger ist.
    stations = [
        _dated_station("alt", 0.001, 0.44, "2026-03-03T21:58:25Z"),
        _dated_station("frisch", 0.002, 0.69, "2026-10-20T14:00:00Z"),
        _dated_station("ohne", 0.003, 0.72, ""),
    ]
    offers = find_offers(stations, *HOME, 5, Filters(), _local(12))
    assert [o.station_id for o in offers] == ["frisch", "ohne", "alt"]


def test_stale_price_counts_when_nothing_current() -> None:
    stations = [_dated_station("alt", 0.001, 0.44, "2026-03-03T21:58:25Z")]
    offers = find_offers(stations, *HOME, 5, Filters(), _local(12))
    assert [o.station_id for o in offers] == ["alt"]


def test_cheapest_ahead_skips_stale_prices() -> None:
    from custom_components.ladekrone.pricing import cheapest_ahead

    night = {"in": [{"t": [["23:00", "07:00"]]}]}
    stale_night = _plain_station(
        "alt-nacht", 0.001, 150, [{"t": "kwh", "v": 0.59}, {"t": "kwh", "v": 0.29, "w": night}]
    )
    stale_night["r"][0]["u"] = "2026-03-03T21:58:25Z"
    fresh = _dated_station("frisch", 0.002, 0.49, "2026-10-20T14:00:00Z")
    now = _local(20)
    offers = find_offers([stale_night, fresh], *HOME, 5, Filters(), now)
    assert offers[0].station_id == "frisch"
    outlook = cheapest_ahead([stale_night, fresh], offers[0], *HOME, Filters(), now)
    assert outlook.offer.station_id == "frisch"
    assert outlook.start == now


def test_cheapest_ahead_uses_stale_prices_when_nothing_current() -> None:
    from custom_components.ladekrone.pricing import cheapest_ahead

    night = {"in": [{"t": [["23:00", "07:00"]]}]}
    station = _plain_station(
        "alt-nacht", 0.001, 150, [{"t": "kwh", "v": 0.59}, {"t": "kwh", "v": 0.29, "w": night}]
    )
    station["r"][0]["u"] = "2026-03-03T21:58:25Z"
    now = _local(20)
    offers = find_offers([station], *HOME, 5, Filters(), now)
    outlook = cheapest_ahead([station], offers[0], *HOME, Filters(), now)
    assert outlook.offer.price.kwh == 0.29
    assert outlook.start == _local(23)
    # Ein später günstiger aktueller Preis geht vor, auch wenn der alte niedriger ist.
    fresh = _plain_station("frisch-nacht", 0.002, 150, [{"t": "kwh", "v": 0.35, "w": night}])
    fresh["r"][0]["u"] = "2026-10-20T14:00:00Z"
    both = [station, fresh]
    offers = find_offers(both, *HOME, 5, Filters(), now)
    assert offers[0].station_id == "alt-nacht"
    outlook = cheapest_ahead(both, offers[0], *HOME, Filters(), now)
    assert outlook.offer.station_id == "frisch-nacht"


def test_detour_moves_far_station_back() -> None:
    price = [{"t": "kwh", "v": 0.50}]
    near, far = _plain_station("near", 0.001, 150, price), _plain_station("far", 0.18, 150, price)
    far["r"] = [{"p": [{"t": "kwh", "v": 0.47}]}]
    stations = [near, far]
    without = find_offers(stations, *HOME, 50, Filters(charge_kwh=40), _local(12))
    assert [o.station_id for o in without] == ["far", "near"]
    assert "detour_cost" not in without[0].as_dict()

    filters = Filters(charge_kwh=40, consumption=18)
    offers = find_offers(stations, *HOME, 50, filters, _local(12))
    assert [o.station_id for o in offers] == ["near", "far"]
    offer = offers[1]
    # Hin und zurück, Straße 30 % länger als Luftlinie, zum Preis der Station
    assert offer.detour_km == pytest.approx(offer.distance_km * 2.6)
    assert offer.detour_cost == pytest.approx(offer.detour_km * 0.18 * 0.47)
    # Die Kosten der Ladung selbst bleiben ohne Umweg
    assert offer.total_cost == pytest.approx(40 * 0.47)
    assert offer.as_dict()["detour_cost"] == round(offer.detour_cost, 2)


def test_consumption_without_charge_changes_nothing() -> None:
    offers = find_offers(COST_STATIONS, *HOME, 5, Filters(consumption=18), _local(12))
    assert [o.station_id for o in offers] == ["start", "slow", "plain"]
    assert offers[0].detour_cost is None


def test_parse_own_tariffs() -> None:
    text = "Karte; 0,39 €; EnBW, Aral; DC\n\nAbo;0.45;alle\nKurz; 0,5"
    assert parse_own_tariffs(text) == (
        OwnTariff("Karte", 0.39, ("EnBW", "Aral"), "dc"),
        OwnTariff("Abo", 0.45),
        OwnTariff("Kurz", 0.5),
    )
    assert parse_own_tariffs(None) == ()


@pytest.mark.parametrize(
    "line",
    ["Karte", "; 0,39", "Karte; abc", "Karte; 39", "Karte; 0", "K; 0,3; A; XX", "a;1;b;ac;c"],
)
def test_parse_own_tariffs_rejects(line: str) -> None:
    with pytest.raises(ValueError):
        parse_own_tariffs(line)


def test_own_tariff_applies_where_cheaper_or_without_price() -> None:
    stations = [
        {**_plain_station("a", 0.001, 150, [{"t": "kwh", "v": 0.59}]), "o": "EWE Go"},
        {**_plain_station("b", 0.002, 150, [{"t": "kwh", "v": 0.35}]), "o": "EWE Go"},
        {**_plain_station("c", 0.003, 150, []), "o": "EWE Go"},
        # „EWE“ steckt in „Gewerbe“, ist dort aber kein eigenes Wort
        {**_plain_station("d", 0.004, 150, [{"t": "kwh", "v": 0.70}]), "o": "Gewerbepark"},
    ]
    filters = Filters(own_tariffs=(OwnTariff("Karte", 0.40, ("ewe",)),))
    offers = {o.station_id: o for o in find_offers(stations, *HOME, 5, filters, _local(12))}
    assert (offers["a"].price.tariff, offers["a"].price.kwh) == ("own", 0.40)
    assert offers["a"].as_dict()["adhoc_price"] == 0.59
    assert offers["a"].as_dict()["tariff_name"] == "Karte"
    assert offers["b"].price.tariff == "adHoc"
    assert offers["c"].price.kwh == 0.40
    assert "adhoc_price" not in offers["c"].as_dict()
    assert offers["d"].price.tariff == "adHoc"


def test_closed_station_is_skipped_and_returns_when_open() -> None:
    shop = {
        **_plain_station("shop", 0.001, 150, [{"t": "kwh", "v": 0.29}]),
        "oh": {"in": [{"d": [0, 1, 2, 3, 4, 5], "t": [["08:00", "20:00"]]}]},
    }
    always = _plain_station("always", 0.002, 150, [{"t": "kwh", "v": 0.49}])
    stations = [shop, always]

    def ids(now: datetime) -> list[str]:
        return [o.station_id for o in find_offers(stations, *HOME, 5, Filters(), now)]

    assert ids(_local(12)) == ["shop", "always"]
    assert ids(_local(21)) == ["always"]
    assert ids(_local(12, day=25)) == ["always"]  # Sonntag

    # Abends: ab 8 Uhr wieder günstiger. Mittags: offen bis 20 Uhr.
    night = _local(21)
    [current] = find_offers(stations, *HOME, 5, Filters(), night)
    outlook = cheapest_ahead(stations, current, *HOME, Filters(), night)
    assert outlook.offer.station_id == "shop"
    assert outlook.start == _local(8, day=28)
    noon = find_offers(stations, *HOME, 5, Filters(), _local(12))
    annotate_changes(
        noon, {s["id"]: s for s in stations}, *HOME, Filters(), future_steps(_local(12))
    )
    assert (noon[0].until, noon[0].next_price) == (_local(20), None)
    assert noon[0].as_dict()["limited_hours"] is True
    assert "limited_hours" not in noon[1].as_dict()
