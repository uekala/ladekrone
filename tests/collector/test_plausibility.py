"""Preisprüfung je Ladenetz."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from ladekrone_collector.build import _report_prices, load_sources
from ladekrone_collector.history import empty_state
from ladekrone_collector.plausibility import check, describe

TODAY = date(2026, 12, 23)
SOURCES = Path(__file__).parents[2] / "collector" / "sources.json"


def _network(operator: str, prices: list[float], current: str = "dc") -> list[dict]:
    return [
        {
            "id": f"x:{operator}-{i}",
            "s": "x",
            "o": operator,
            "g": [{"n": 1, "c": current, "r": [0]}],
            "r": [{"p": [{"t": "kwh", "v": price}]}],
        }
        for i, price in enumerate(prices)
    ]


def _market() -> list[dict]:
    """Drei Netze mit üblichen Preisen."""
    return [
        station
        for name, price in (("A", 0.55), ("B", 0.59), ("C", 0.64))
        for station in _network(name, [price] * 6)
    ]


def _kinds(findings: list[dict]) -> list[tuple[str, str]]:
    return [(f["kind"], f["operator"]) for f in findings]


def test_usual_prices_are_quiet() -> None:
    state = empty_state()
    assert check(state, _market(), TODAY) == []
    assert check(state, _market(), TODAY) == []


def test_aral_case_is_found_and_warns_once() -> None:
    state = empty_state()
    stations = _market() + _network("Aral pulse", [0.9579] * 606 + [0.8389] * 3)
    [finding] = check(state, stations, TODAY)
    assert (finding["kind"], finding["operator"]) == ("double_tax", "Aral pulse")
    assert finding["net"] == pytest.approx(0.805, abs=0.0001)
    assert finding["new"] is True
    state = json.loads(json.dumps(state))
    [again] = check(state, stations, date(2026, 12, 24))
    assert again["new"] is False
    assert again["since"] == "2026-12-23"


@pytest.mark.parametrize("price", [0.7616, 0.7854, 0.833, 0.8925])
def test_net_price_rounded_to_cents_is_quiet(price: float) -> None:
    # Netto 0,64, 0,66, 0,70 und 0,75 €: von der Quelle gerundet, nicht doppelt besteuert
    assert check(empty_state(), _market() + _network("Gerundet", [price] * 20), TODAY) == []


@pytest.mark.parametrize("price", [0.79, 0.89, 0.8412])
def test_expensive_but_plausible_network_is_quiet(price: float) -> None:
    assert check(empty_state(), _market() + _network("Teuer", [price] * 20), TODAY) == []


@pytest.mark.parametrize(("after", "tax"), [(0.7021, True), (0.4958, True), (0.75, False)])
def test_jump_of_a_network(after: float, tax: bool) -> None:
    state = empty_state()
    check(state, _market() + _network("N", [0.59] * 6), TODAY)
    stations = _market() + _network("N", [after] * 6)
    findings = [f for f in check(state, stations, TODAY) if f["kind"] == "jump"]
    assert [(f["from"], f["to"], f["tax"], f["new"]) for f in findings] == [
        (0.59, after, tax, True)
    ]
    assert ("Mehrwertsteuer" in describe(findings[0])) is tax
    # Bleibt eine Woche sichtbar, warnt aber nicht noch einmal
    later = [f for f in check(state, stations, date(2026, 12, 29)) if f["kind"] == "jump"]
    assert [(f["since"], f["new"]) for f in later] == [("2026-12-23", False)]
    assert not [f for f in check(state, stations, date(2026, 12, 30)) if f["kind"] == "jump"]


def test_jump_disappears_when_the_price_returns() -> None:
    state = empty_state()
    before, after = _network("N", [0.50] * 6), _network("N", [0.75] * 6)
    check(state, before, TODAY)
    assert _kinds(check(state, after, TODAY)) == [("jump", "N")]
    # Der Rücksprung ist selbst eine Änderung und wird als solche gemeldet
    [back] = check(state, before, TODAY)
    assert (back["from"], back["to"], back["new"]) == (0.75, 0.50, True)


def test_small_change_is_no_jump() -> None:
    state = empty_state()
    check(state, _network("N", [0.59] * 6), TODAY)
    assert check(state, _network("N", [0.64] * 6), TODAY) == []


def test_outliers_and_impossible_prices() -> None:
    stations = _network("N", [0.50] * 12 + [1.2, 0.0, 39.0, 0.005])
    findings = {f["kind"]: f for f in check(empty_state(), stations, TODAY)}
    assert set(findings) == {"outlier", "range"}
    assert [e["price"] for e in findings["outlier"]["examples"]] == [1.2]
    # Kostenloses Laden ist kein Fehler
    assert [e["price"] for e in findings["range"]["examples"]] == [39.0, 0.005]
    assert "39,00 €" in describe(findings["range"])


def test_stations_without_price_or_operator_are_ignored() -> None:
    stations = [
        {"id": "a", "s": "x", "g": [{"n": 1, "c": "dc"}], "o": "N"},
        {**_network("N", [99.0])[0], "o": None},
    ]
    assert check(empty_state(), stations, TODAY) == []


def test_report_warns_only_for_new_findings(tmp_path: Path, monkeypatch, capsys) -> None:
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    stations = _network("N|\n::error::x", [39.0])
    state = empty_state()
    _report_prices(check(state, stations, TODAY))
    out = capsys.readouterr().out
    assert out.count("::warning title=Auffälliger Preis::") == 1
    assert "\n::error" not in out
    _report_prices(check(state, stations, TODAY))
    assert "::warning" not in capsys.readouterr().out
    assert summary.read_text(encoding="utf-8").count("39,00 €") == 2
    assert "N\\|" in summary.read_text(encoding="utf-8")


def test_report_caps_warnings_and_names_the_rest(monkeypatch, capsys) -> None:
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    stations = [station for i in range(8) for station in _network(f"N{i}", [39.0])]
    _report_prices(check(empty_state(), stations, TODAY))
    out = capsys.readouterr().out
    assert out.count("::warning") == 6
    assert "3 weitere" in out


def test_tesla_dynamic_feed_is_off() -> None:
    tesla = next(s for s in load_sources(SOURCES) if s["key"] == "tesla")
    assert "dynamic" not in tesla


def test_dynamic_feed_needs_entry_in_sources(tmp_path: Path) -> None:
    from ladekrone_collector.build import _fetch_updates

    result = _fetch_updates({"key": "tesla"}, {"tesla_dyn": "9"}, object(), tmp_path, {})
    assert result == (None, None, None)
