"""Preise, die eine Quelle fälschlich als netto meldet (Aral pulse über Eco-Movement)."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from ladekrone_collector.datex import TAX_FIXED, parse_document
from ladekrone_collector.history import empty_state, update

SOURCES = Path(__file__).parents[2] / "collector" / "sources.json"


def _limits() -> dict:
    sources = json.loads(SOURCES.read_text(encoding="utf-8"))["sources"]
    return next(s["max_gross"] for s in sources if s["key"] == "eco_movement")


def _record(value: float, current: str = "dc", operator: str = "Aral pulse", **price) -> dict:
    name = {"values": [{"lang": "de", "value": operator}]}
    energy_price = {
        "priceType": {"value": "pricePerKWh"},
        "value": value,
        "taxIncluded": False,
        "taxRate": 19,
        **price,
    }
    rate = {"idG": "r", "ratePolicy": {"value": "adHoc"}, "energyPrice": [energy_price]}
    point = {
        "idG": "p",
        "currentType": {"value": current},
        "electricEnergy": [{"energyRate": [rate]}],
    }
    station = {
        "idG": "s",
        "locationReference": {
            "locPointLocation": {"coordinatesForDisplay": {"latitude": 51.6, "longitude": 7.1}}
        },
        "operator": {"afacAnOrganisation": {"name": name}},
        "refillPoint": [{"aegiElectricChargingPoint": point}],
    }
    table = {"energyInfrastructureSite": [{"energyInfrastructureStation": [station]}]}
    document = {"aegiEnergyInfrastructureTablePublication": {"energyInfrastructureTable": [table]}}
    [(record, _evse)] = parse_document(document, "eco_movement", None, _limits())
    return record


def _price(record: dict) -> float:
    return record["r"][0]["p"][0]["v"]


@pytest.mark.parametrize(
    ("value", "current"),
    [(0.805, "dc"), (0.705, "dc"), (0.605, "ac"), (0.775, "dc"), (0.675, "dc"), (0.575, "ac")],
)
def test_tax_is_not_added_twice(value: float, current: str) -> None:
    record = _record(value, current)
    assert _price(record) == value
    assert record[TAX_FIXED] is True
    assert set(record["r"][0]) == {"p"}
    assert set(record["r"][0]["p"][0]) == {"t", "v"}


@pytest.mark.parametrize(
    ("net", "current", "gross"),
    [(0.6639, "dc", 0.79), (0.5798, "dc", 0.69), (0.4958, "ac", 0.59), (0.6387, "dc", 0.76)],
)
def test_real_net_prices_still_become_gross(net: float, current: str, gross: float) -> None:
    record = _record(net, current)
    assert _price(record) == pytest.approx(gross, abs=0.0002)
    assert TAX_FIXED not in record


def test_other_operators_and_gross_prices_are_untouched() -> None:
    assert _price(_record(0.805, operator="Allego")) == pytest.approx(0.958, abs=0.0002)
    assert _price(_record(0.79, taxIncluded=True)) == 0.79


def test_correction_is_not_a_price_drop() -> None:
    state = empty_state()
    state["stations"]["eco_movement:s"] = {"p": [["2026-11-18", 0.9579]], "s": "2026-12-22"}
    record = _record(0.805)
    update(state, [record], date(2026, 12, 23))
    assert "h" not in record
    assert TAX_FIXED not in record
    # Eine echte Änderung danach zählt wieder
    record = _record(0.775)
    update(state, [record], date(2027, 1, 1))
    assert record["h"] == [["2026-11-18", 0.805], ["2027-01-01", 0.775]]
