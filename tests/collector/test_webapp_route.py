"""Streckensuche der Web-App: Abstand zur Strecke, Kacheln und Anfrage an den Routendienst."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent.parent
WEBAPP = ROOT / "collector" / "ladekrone_collector" / "webapp"
RUNNER = Path(__file__).parent / "webapp_route.mjs"

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="Node.js fehlt")


@pytest.fixture(scope="module")
def result() -> dict:
    done = subprocess.run(
        ["node", str(RUNNER), str(WEBAPP / "route.js")], capture_output=True, text=True, check=True
    )
    return json.loads(done.stdout)


def test_route_is_read(result: dict) -> None:
    # Beispiel aus der Beschreibung des Polyline-Formats
    assert result["sample"] == [[38.5, -120.2], [40.7, -120.95], [43.252, -126.453]]
    assert result["km"] == pytest.approx(35 + 111.2, abs=0.5)
    assert result["minutes"] == 90
    assert result["none"] == [None, None, None]


def test_stations_along_the_route(result: dict) -> None:
    """„fern“ liegt 20 km daneben, „davor“ 7 km vor dem Start; beide sind günstiger."""
    assert result["along"] == [["nah", 17, 1.1], ["spaet", 124, 1.4], ["hinter", 146, 2.2]]
    assert result["section"] == ["nah"]
    assert result["cheapest"] == ["spaet", "hinter", "nah"]
    assert result["order"] == ["nah", "spaet", "hinter"]


def test_no_station_is_missed(result: dict) -> None:
    assert result["picked"] > 100
    assert result["wrong"] == 0
    assert result["missing"] == 0
    assert result["tiles"] < 60


def test_only_rounded_points_leave_the_device(result: dict) -> None:
    assert result["request"] == (
        "https://routing.openstreetmap.de/routed-car/route/v1/driving/"
        "6.567,51.335;13.400,52.500?overview=full&geometries=polyline"
    )


def test_service_is_named_and_asked_only_on_request() -> None:
    app = (WEBAPP / "app.js").read_text(encoding="utf-8")
    assert app.count("askRoute(") == 2  # Definition und der Aufruf in planRoute
    assert "routed-car" not in app
    for name in ("index.html", "i18n.js"):
        text = (WEBAPP / name).read_text(encoding="utf-8")
        assert "openstreetmap.org/copyright" in text
        assert "openstreetmap.org/fixthemap" in text
    for name in ("datenschutz.html", "privacy.html"):
        assert "routing.openstreetmap.de" in (WEBAPP / name).read_text(encoding="utf-8")
