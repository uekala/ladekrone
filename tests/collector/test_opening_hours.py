"""Öffnungszeiten aus DATEX II (operatingHours)."""

from __future__ import annotations

import pytest

from ladekrone_collector.datex import diagnose, parse_document

WEEK = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
OPEN = {"afacOpenAllHours": {}}


def _spec(*periods: dict, **overall) -> dict:
    return {
        "afacOperatingHoursSpecification": {
            "idG": "h",
            "versionG": "1",
            "overallPeriod": {
                "overallStartTime": "2025-01-01T00:00:00Z",
                "validPeriod": list(periods),
                **overall,
            },
        }
    }


def _period(days: list[str], start: str, end: str) -> dict:
    return {
        "recurringTimePeriodOfDay": [{"startTimeOfPeriod": start, "endTimeOfPeriod": end}],
        "recurringDayWeekMonthPeriod": [
            {"comDayWeekMonth": {"applicableDay": [{"value": day} for day in days]}}
        ],
    }


def _document(site: dict | None, station: dict | None) -> dict:
    record = {
        "idG": "s",
        "locationReference": {
            "locPointLocation": {"coordinatesForDisplay": {"latitude": 51.3, "longitude": 6.5}}
        },
        "refillPoint": [{"aegiElectricChargingPoint": {"idG": "p"}}],
    }
    if station is not None:
        record["operatingHours"] = station
    place = {"energyInfrastructureStation": [record]}
    if site is not None:
        place["operatingHours"] = site
    table = {"energyInfrastructureTable": [{"energyInfrastructureSite": [place]}]}
    return {"aegiEnergyInfrastructureTablePublication": table}


def _hours(site: dict | None = None, station: dict | None = None) -> dict | None:
    [(record, _evse)] = parse_document(_document(site, station), "x")
    return record.get("oh")


SHOP = _spec(_period(WEEK[:6], "08:00", "20:00"))
SHOP_HOURS = {"in": [{"t": [["08:00", "20:00"]], "d": [0, 1, 2, 3, 4, 5]}]}


def test_limited_hours_from_station_or_site() -> None:
    assert _hours(station=SHOP) == SHOP_HOURS
    assert _hours(site=SHOP) == SHOP_HOURS
    # Die Angabe der Station geht vor
    assert _hours(site=SHOP, station=OPEN) is None
    assert _hours(site=OPEN, station=SHOP) == SHOP_HOURS


@pytest.mark.parametrize(
    "hours",
    [
        None,
        {},
        OPEN,
        _spec(),
        _spec(_period(WEEK, "00:00", "23:59")),
        _spec(_period(WEEK, "00:00", "00:00")),
        _spec(*[_period([day], "00:00", "24:00") for day in WEEK]),
        _spec(_period([], "kaputt", "20:00")),
        # abgelaufene Gesamtgültigkeit schließt die Station nicht
        _spec(overallEndTime="2025-02-01T00:00:00Z"),
    ],
)
def test_always_open_or_unknown_counts_as_open(hours: dict | None) -> None:
    assert _hours(station=hours) is None


def test_diagnosis_counts_kinds() -> None:
    diag = diagnose(_document(OPEN, SHOP))
    assert diag["operating_hours"] == {
        "afacOpenAllHours": 1,
        "afacOperatingHoursSpecification": 1,
    }
    assert "afacOperatingHoursSpecification" in diag["hours_sample"]
