"""Die Web-App muss genauso rechnen wie die Home-Assistant-Integration."""

from __future__ import annotations

import json
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest

from custom_components.ladekrone.pricing import (
    Filters,
    OwnTariff,
    annotate_changes,
    cheapest_ahead,
    count_stations,
    find_offers,
    future_steps,
    merge_sites,
    stations_in_radius,
)
from ladekrone_collector.datex import parse_bytes

ROOT = Path(__file__).parents[2]
PRICING_JS = ROOT / "collector" / "ladekrone_collector" / "webapp" / "pricing.js"
RUNNER = Path(__file__).parent / "webapp_runner.mjs"
FIXTURE = ROOT / "tests" / "fixtures" / "afir_static_sample.json"
HOME = (50.1101, 8.6801)
TOP = 5

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="Node.js fehlt")


def _station(sid: str, offset: float, groups: list[dict], rates: list[dict], **extra) -> dict:
    return {
        "id": sid,
        "la": HOME[0] + offset,
        "lo": HOME[1] + offset,
        "o": extra.pop("o", f"Netz {sid}"),
        "a": f"Teststraße {sid}, 60311 Frankfurt am Main",
        "g": groups,
        "r": rates,
        **extra,
    }


FULL_DAY_AUTUMN = {"t": [["00:00", "24:00"]], "m": [10, 11]}
FRIDAY_NIGHT = {"d": [4], "t": [["22:00", "02:00"]]}
DC = {"kw": 150, "c": "dc", "k": ["ccs"], "n": 2, "r": [0]}
AC = {"kw": 22, "c": "ac", "k": ["type2"], "n": 4, "r": [0]}


def _synthetic() -> list[dict]:
    return [
        _station(
            "night",
            0.010,
            [DC],
            [
                {
                    "p": [
                        {"t": "kwh", "v": 0.59},
                        {"t": "kwh", "v": 0.38, "w": {"in": [{"t": [["23:00", "07:00"]]}]}},
                    ]
                }
            ],
            o="Tesla",
        ),
        _station(
            "weekend",
            0.012,
            [{**DC, "r": [0, 1]}],
            [
                {"w": {"in": [{"d": [5, 6]}]}, "p": [{"t": "kwh", "v": 0.45}]},
                {"p": [{"t": "kwh", "v": 0.69}]},
            ],
        ),
        _station(
            "except",
            -0.008,
            [AC],
            [
                {
                    "p": [
                        {"t": "kwh", "v": 0.30, "w": {"ex": [{"t": [["20:00", "08:00"]]}]}},
                        {"t": "kwh", "v": 0.55},
                    ]
                }
            ],
        ),
        _station(
            "absolute",
            0.020,
            [DC],
            [
                {
                    "p": [
                        {
                            "t": "kwh",
                            "v": 0.25,
                            "w": {"s": "2026-10-27T18:00:00", "e": "2026-10-28T06:00:00+01:00"},
                        },
                        {"t": "kwh", "v": 0.60},
                    ]
                }
            ],
        ),
        _station(
            "from-date",
            -0.015,
            [DC, {**AC, "r": [1]}],
            [
                {
                    "w": {"in": [{"a": ["2026-10-28T00:00:00", None]}]},
                    "p": [{"t": "kwh", "v": 0.33}],
                },
                {"p": [{"t": "kwh", "v": 0.50}]},
            ],
        ),
        _station(
            "fullday",
            0.030,
            [DC],
            [{"p": [{"t": "kwh", "v": 0.41, "w": {"in": [FULL_DAY_AUTUMN]}}]}],
        ),
        _station("dkk", 0.005, [DC], [{"cur": "DKK", "p": [{"t": "kwh", "v": 0.1}]}]),
        _station("free", 0.040, [AC], [{"p": [{"t": "free", "v": 0}]}]),
        _station(
            "fees",
            -0.020,
            [DC],
            [
                {
                    "u": "2026-10-20T08:00:00Z",
                    "p": [
                        {"t": "kwh", "v": 0.79},
                        {"t": "min", "v": 0.24, "f": 30},
                        {"t": "min", "v": 0.10, "f": 45},
                        {"t": "base", "v": 0.5},
                        {"t": "flat", "v": 0.25},
                    ],
                }
            ],
        ),
        _station(
            "holiday", 0.002, [DC], [{"w": {"in": [{"sp": True}]}, "p": [{"t": "kwh", "v": 0.2}]}]
        ),
        _station(
            "friday-night",
            -0.030,
            [{**DC, "kw": 300}],
            [
                {
                    "p": [
                        {"t": "kwh", "v": 0.65},
                        {"t": "kwh", "v": 0.35, "w": {"in": [FRIDAY_NIGHT]}},
                    ]
                }
            ],
            o="Tesla",
        ),
        _station("broken", 0.001, [{**DC, "r": [5]}], [{"p": [{"t": "kwh", "v": 0.1}]}]),
        _station(
            "capped",
            0.011,
            [{**DC, "kw": 50}],
            [{"p": [{"t": "kwh", "v": 0.44}, {"t": "min", "v": 0.2, "f": 20, "cap": 3.0}]}],
        ),
        _station(
            "history",
            0.013,
            [DC],
            [{"p": [{"t": "kwh", "v": 0.57}]}],
            h=[["2026-09-01", 0.52], ["2026-10-01", 0.57]],
        ),
        # ein Standort, vom Ladenetz als drei Stationen gemeldet
        _station(
            "site-1",
            0.02,
            [{**DC, "kw": 150}],
            [{"p": [{"t": "kwh", "v": 0.61}]}],
            a="Hof 1, 12345 Ort",
            o="Hofnetz",
        ),
        _station(
            "site-2",
            0.02,
            [{**DC, "kw": 300}],
            [{"p": [{"t": "kwh", "v": 0.61}]}],
            a="Hof 1,  12345 ort",
            o="hofnetz ",
        ),
        _station(
            "site-3",
            0.02,
            [{**DC, "kw": 50, "k": ["chademo"], "n": 1}],
            [{"p": [{"t": "kwh", "v": 0.61}]}],
            a="Hof 1, 12345 Ort",
            o="Hofnetz",
        ),
        _station("history-stale", 0.014, [DC], [{"p": [{"t": "kwh", "v": 0.58}]}], h=[["x"], 7]),
        _station(
            "history-other",
            0.016,
            [DC],
            [{"p": [{"t": "kwh", "v": 0.56}]}],
            h=[["2026-09-01", 0.5], ["2026-10-01", 0.6]],
        ),
        *_holiday_stations(),
        *_tariff_stations(),
        *_broken_time_stations(),
        *_limited_stations(),
        *_stale_stations(),
    ]


def _stale_stations() -> list[dict]:
    """Netze, die ihre Nachttarife seit Langem nicht gemeldet haben."""

    def rates(day: float, night: float) -> list[dict]:
        prices = [{"t": "kwh", "v": day}, {"t": "kwh", "v": night, "w": AT_NIGHT}]
        return [{"p": prices, "u": "2025-06-01T00:00:00Z"}]

    return [
        _station("old-near", 0.005, [DC], rates(0.62, 0.41), o="Altnetz"),
        _station("old-far", 0.012, [DC], rates(0.66, 0.36), o="Altnetz"),
    ]


HOLIDAY = [{"k": "publicHoliday"}]


def _two_prices(special: dict, low: float, high: float) -> list[dict]:
    return [{"p": [{"t": "kwh", "v": high}, {"t": "kwh", "v": low, "w": {"in": [special]}}]}]


def _holiday_stations() -> list[dict]:
    """Feiertagstarife in mehreren Bundesländern, teils mit Uhrzeit."""
    return [
        _station(
            "hol-except-nw",
            0.004,
            [DC],
            [
                {
                    "p": [
                        {"t": "kwh", "v": 0.49, "w": {"ex": [{"sp": HOLIDAY}]}},
                        {"t": "kwh", "v": 0.28, "w": {"in": [{"sp": HOLIDAY}]}},
                    ]
                }
            ],
            bl="NW",
        ),
        _station(
            "hol-weekend-night-ni",
            -0.004,
            [DC],
            _two_prices({"d": [5, 6], "sp": HOLIDAY, "t": [["20:00", "06:00"]]}, 0.31, 0.58),
            bl="NI",
        ),
        _station(
            "hol-workday-sn",
            0.006,
            [DC],
            _two_prices(
                {"d": [0, 1, 2, 3, 4], "sp": [{"k": "publicHoliday", "x": True}]}, 0.27, 0.6
            ),
            bl="SN",
        ),
        _station(
            "hol-before",
            -0.006,
            [AC],
            _two_prices({"sp": [{"k": "dayBeforePublicHoliday"}]}, 0.26, 0.62),
        ),
        _station(
            "hol-named-nw",
            0.007,
            [DC],
            _two_prices({"sp": [{"k": "publicHoliday", "n": "Allerheiligen"}]}, 0.21, 0.66),
            bl="NW",
        ),
        _station(
            "hol-region",
            -0.007,
            [DC],
            _two_prices({"sp": [{"k": "publicHoliday", "r": "BY"}]}, 0.23, 0.64),
            bl="HE",
        ),
        _station(
            "hol-foreign",
            0.008,
            [DC],
            _two_prices({"sp": [{"k": "publicHoliday", "r": "-"}]}, 0.1, 0.7),
        ),
        _station(
            "hol-school",
            -0.009,
            [DC],
            _two_prices({"d": [6], "sp": [{"k": "schoolHolidays"}]}, 0.22, 0.68),
        ),
    ]


CONTRACT = {"pol": "contract", "n": "Vertrag Plus", "p": [{"t": "kwh", "v": 0.39}]}
SUBSCRIPTION = {
    "pol": "subscription",
    "n": "Abo Max",
    "p": [{"t": "kwh", "v": 0.33}, {"t": "base", "v": 0.4}],
}
AT_NIGHT = {"in": [{"t": [["22:00", "06:00"]]}]}


def _tariff_stations() -> list[dict]:
    """Vertrags- und Abo-Tarife neben dem Ad-hoc-Preis."""
    adhoc = [{"p": [{"t": "kwh", "v": 0.7}]}]
    return [
        # beide Zusatztarife; je nach Auswahl gilt der passende
        _station("tar-both", 0.003, [{**DC, "x": [0, 1]}], adhoc, x=[CONTRACT, SUBSCRIPTION]),
        # Zusatztarif nur nachts: tagsüber bleibt es beim Ad-hoc-Preis
        _station(
            "tar-night",
            -0.003,
            [{**DC, "x": [0]}],
            adhoc,
            x=[{**CONTRACT, "n": "Nachtvertrag", "w": AT_NIGHT}],
        ),
        # Tarif mit Zeitfenster im Preis selbst
        _station(
            "tar-window",
            0.006,
            [{**DC, "x": [0]}],
            adhoc,
            x=[
                {
                    "pol": "subscription",
                    "p": [
                        {"t": "kwh", "v": 0.45},
                        {"t": "kwh", "v": 0.29, "w": AT_NIGHT},
                    ],
                }
            ],
        ),
        # Der gewählte Tarif fehlt, nur der andere ist veröffentlicht, dazu ein
        # Verweis ins Leere und eine Gruppe ganz ohne Zusatztarife.
        _station(
            "tar-other-only",
            -0.006,
            [{**DC, "x": [0, 9]}, {**AC, "kw": 11}],
            adhoc,
            x=[SUBSCRIPTION],
        ),
        # Der Zusatztarif ist teurer als Ad-hoc und gilt trotzdem, wenn gewählt.
        _station(
            "tar-dearer",
            0.009,
            [{**DC, "x": [0]}],
            adhoc,
            x=[{"pol": "contract", "p": [{"t": "kwh", "v": 0.95}]}],
        ),
        # Zusatztarif mit Minuten- und Startgebühr, wichtig für die Ladekosten
        _station(
            "tar-fees",
            -0.009,
            [{**DC, "kw": 100, "x": [0]}],
            adhoc,
            x=[
                {
                    "pol": "contract",
                    "n": "Vertrag Fix",
                    "p": [
                        {"t": "kwh", "v": 0.42},
                        {"t": "min", "v": 0.1, "f": 20},
                        {"t": "flat", "v": 1.0},
                    ],
                }
            ],
        ),
    ]


def _broken_time_stations() -> list[dict]:
    """Unlesbare Uhrzeiten und Zeitpunkte: beide Rechner müssen gleich damit umgehen.

    Ein Zeitfenster mit ungültiger Uhrzeit trifft nie zu, der normale Preis bleibt.
    """
    broken_clock = [["25:00", "08:00"], ["ab", "cd"], ["07", "09:61"], ["-1:00", "23:00"]]
    return [
        _station(
            "bad-clock",
            0.0015,
            [DC],
            [
                {
                    "p": [
                        {"t": "kwh", "v": 0.58},
                        {"t": "kwh", "v": 0.1, "w": {"in": [{"t": broken_clock}]}},
                    ]
                }
            ],
        ),
        _station(
            "bad-instant",
            -0.0015,
            [DC],
            [
                {
                    "p": [
                        {"t": "kwh", "v": 0.61},
                        {"t": "kwh", "v": 0.2, "w": {"s": "kaputt", "e": "2026-13-45T06:00:00"}},
                    ]
                }
            ],
        ),
    ]


def _limited_stations() -> list[dict]:
    """Stationen mit Öffnungszeiten, auch über Mitternacht und mit Feiertag."""
    shop = {"in": [{"d": [0, 1, 2, 3, 4, 5], "t": [["08:00", "20:00"]]}], "ex": [{"sp": HOLIDAY}]}
    rates = [{"p": [{"t": "kwh", "v": 0.19}]}]
    return [
        _station("open-shop", 0.0025, [DC], rates, oh=shop, bl="NW"),
        _station("open-late", -0.0025, [AC], rates, oh={"in": [{"t": [["18:00", "02:00"]]}]}),
    ]


def _python(stations: list[dict], case: dict) -> dict:
    lat, lon, radius = case["lat"], case["lon"], case["radius"]
    raw = case["filters"]
    filters = Filters(
        min_power_kw=raw.get("minPowerKw", 0),
        current=raw.get("current", "any"),
        connector=raw.get("connector", "any"),
        operators=tuple(raw.get("operators", ())),
        charge_kwh=raw.get("chargeKwh", 0),
        own_tariffs=tuple(
            OwnTariff(t["name"], t["kwh"], tuple(t["networks"]), t["current"])
            for t in raw.get("ownTariffs", ())
        ),
        consumption=raw.get("consumption", 0),
        tariff=raw.get("tariff", "adhoc"),
    )
    now = datetime.fromtimestamp(case["now"] / 1000, UTC)
    nearby = stations_in_radius(stations, lat, lon, radius)
    offers = merge_sites(find_offers(nearby, lat, lon, radius, filters, now))
    steps = future_steps(now)
    by_id = {s["id"]: s for s in nearby}
    annotate_changes(offers[:TOP], by_id, lat, lon, filters, steps)
    outlook = cheapest_ahead(nearby, offers[0] if offers else None, lat, lon, filters, now, steps)

    def ms(value: datetime | None) -> int | None:
        return None if value is None else round(value.timestamp() * 1000)

    return {
        "offers": [
            [
                o.station_id,
                o.price.kwh,
                o.distance_km,
                ms(o.until),
                o.next_price,
                o.price.minute_fee,
                o.price.session_fee,
                o.total_cost,
                o.previous_price,
                o.price_since,
                o.merged,
                o.points,
                o.power_kw,
                o.connectors,
                o.price.tariff,
                o.price.tariff_name,
                o.adhoc_kwh,
                o.limited_hours,
                None if o.detour_cost is None else round(o.detour_cost, 9),
                None if o.detour_km is None else round(o.detour_km, 9),
            ]
            for o in offers
        ],
        "outlook": outlook
        and [outlook.offer.station_id, outlook.offer.price.kwh, ms(outlook.start), ms(outlook.end)],
        "count": count_stations(nearby, lat, lon, radius, filters),
    }


MOMENTS = [
    datetime(2026, 10, 27, 11, 0, tzinfo=UTC),  # Dienstag, Mittag
    datetime(2026, 10, 27, 21, 50, tzinfo=UTC),  # kurz vor dem Nachttarif
    datetime(2026, 10, 24, 21, 59, tzinfo=UTC),  # Samstagnacht vor der Zeitumstellung
    datetime(2026, 10, 25, 0, 55, tzinfo=UTC),  # in der doppelten Stunde
    datetime(2026, 3, 28, 22, 0, tzinfo=UTC),  # vor der Sommerzeit
    datetime(2026, 3, 29, 0, 40, tzinfo=UTC),  # mitten in der Umstellung
    datetime(2026, 10, 30, 21, 7, 31, tzinfo=UTC),  # Freitagabend
    datetime(2026, 10, 31, 5, 0, tzinfo=UTC),  # Reformationstag, Allerheiligen folgt
    datetime(2026, 6, 3, 21, 50, tzinfo=UTC),  # kurz vor Fronleichnam
    datetime(2026, 11, 17, 10, 0, tzinfo=UTC),  # vor dem Buß- und Bettag
    datetime(2026, 12, 24, 15, 0, tzinfo=UTC),  # Heiligabend, Weihnachten folgt
    datetime(2026, 12, 31, 22, 40, tzinfo=UTC),  # Silvester, Neujahr folgt
]


def _own(name: str, kwh: float, networks: list[str], current: str = "any") -> dict:
    return {"name": name, "kwh": kwh, "networks": networks, "current": current}


FILTERS = [
    {},
    {"minPowerKw": 50},
    {"current": "ac"},
    {"connector": "type2"},
    {"connector": "ccs", "minPowerKw": 150},
    {"operators": ["tesla"]},
    {"operators": ["enbw", "stadtwerke"]},
    {"operators": ["altnetz"]},
    {"chargeKwh": 10},
    {"chargeKwh": 40, "minPowerKw": 50},
    {"chargeKwh": 75},
    {"chargeKwh": 20, "consumption": 25},
    {"chargeKwh": 40, "consumption": 18.5, "tariff": "contract"},
    {"consumption": 18},
    {"ownTariffs": [_own("Karte", 0.44, ["Tesla", "hofnetz"]), _own("AC", 0.29, [], "ac")]},
    {"ownTariffs": [_own("Alle", 0.5, [])], "chargeKwh": 40, "tariff": "contract"},
    {"tariff": "contract"},
    {"tariff": "subscription"},
    {"tariff": "contract", "chargeKwh": 20, "minPowerKw": 50},
    {"tariff": "subscription", "operators": ["tesla", "enbw"]},
]


def test_webapp_matches_integration(tmp_path: Path) -> None:
    stations = [r for r, _ in parse_bytes(FIXTURE.read_bytes(), "test")] + _synthetic()
    cases = [
        {
            "lat": HOME[0],
            "lon": HOME[1],
            "radius": radius,
            "filters": filters,
            "now": round(moment.timestamp() * 1000),
        }
        for moment in MOMENTS
        for filters in FILTERS
        for radius in (3, 25)
    ]
    source = tmp_path / "input.json"
    source.write_text(json.dumps({"stations": stations, "cases": cases}), encoding="utf-8")
    run = subprocess.run(
        ["node", str(RUNNER), str(PRICING_JS), str(source)],
        capture_output=True,
        text=True,
        check=True,
    )
    js_results = json.loads(run.stdout)
    assert len(js_results) == len(cases)
    checked_changes = checked_costs = checked_history = checked_merged = 0
    checked_contract = checked_subscription = checked_adhoc_fallback = 0
    checked_bad_clock = checked_detour = checked_own = checked_limited = 0
    for case, js in zip(cases, js_results, strict=True):
        py = _python(stations, case)
        assert js["count"] == py["count"], case
        assert [o[0] for o in js["offers"]] == [o[0] for o in py["offers"]], case
        for js_offer, py_offer in zip(js["offers"], py["offers"], strict=True):
            assert js_offer[1] == pytest.approx(py_offer[1], abs=1e-12), case
            assert js_offer[2] == pytest.approx(py_offer[2], abs=1e-9), case
            assert js_offer[3:7] == py_offer[3:7], (case, js_offer, py_offer)
            if py_offer[7] is None:
                assert js_offer[7] is None, case
            else:
                assert js_offer[7] == pytest.approx(py_offer[7], abs=1e-9), case
                checked_costs += 1
            assert js_offer[8:18] == py_offer[8:18], (case, js_offer, py_offer)
            assert js_offer[18:] == pytest.approx(py_offer[18:], abs=1e-8), case
            checked_own += js_offer[14] == "own"
            checked_limited += js_offer[17]
            checked_detour += js_offer[18] is not None
            checked_history += js_offer[8] is not None
            checked_merged += js_offer[10] > 1
            checked_changes += js_offer[3] is not None
            checked_contract += js_offer[14] == "contract"
            checked_subscription += js_offer[14] == "subscription"
            checked_adhoc_fallback += (
                case["filters"].get("tariff", "adhoc") != "adhoc" and js_offer[14] == "adHoc"
            )
        assert js["outlook"] == py["outlook"], case
        if case["filters"] == {"operators": ["altnetz"]}:
            assert py["outlook"][:2] == ["old-far", 0.36], case
        for offer in py["offers"]:
            if offer[0] == "bad-clock" and offer[14] == "adHoc":
                assert offer[1] == 0.58, case
                checked_bad_clock += 1
    assert checked_changes > 20  # die Zeitfenster wurden wirklich geprüft
    assert checked_costs > 100  # ebenso die Ladekosten
    assert checked_history > 20  # und der Preisverlauf
    assert checked_merged > 20  # und zusammengefasste Standorte
    assert checked_contract > 20  # Vertragstarife
    assert checked_subscription > 20  # Abo-Tarife
    assert checked_adhoc_fallback > 20  # und der Rückfall auf Ad-hoc, wenn der Tarif fehlt
    assert checked_limited > 50  # Öffnungszeiten
    assert checked_own > 50  # eigene Tarife
    assert checked_detour > 100  # und der Umweg
    assert checked_bad_clock > 5  # und die Station mit unlesbaren Uhrzeiten
