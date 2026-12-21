import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

from custom_components.ladekrone.const import PRICE_STALE_AFTER
from custom_components.ladekrone.pricing import Offer, Price
from custom_components.ladekrone.sensor import _offer_dict


def make_offer(updated):
    return Offer(
        station_id="test:station",
        operator="Testnetz",
        address=None,
        latitude=51.0,
        longitude=6.0,
        distance_km=1.0,
        price=Price(kwh=0.44, updated=updated),
        power_kw=50.0,
        current="dc",
        connectors=["ccs"],
        points=2,
    )


def test_recent_price_is_current():
    updated = datetime.now(UTC).isoformat()
    data = _offer_dict(make_offer(updated))
    assert data["price_updated"] == updated
    assert data["price_freshness"] == "current"
    assert data["price_age_hours"] == 0.0


def test_unchanged_tariff_stays_current_for_30_days():
    # Betreiber melden einen Tarif meist nur, wenn er sich ändert.
    updated = (datetime.now(UTC) - timedelta(days=29)).isoformat()
    data = _offer_dict(make_offer(updated))
    assert data["price_freshness"] == "current"
    assert data["price_age_hours"] >= 29 * 24


def test_old_price_is_stale():
    updated = (datetime.now(UTC) - timedelta(days=31)).isoformat()
    data = _offer_dict(make_offer(updated))
    assert data["price_freshness"] == "stale"
    assert data["price_age_hours"] >= 31 * 24


def test_missing_timestamp_is_unknown():
    data = _offer_dict(make_offer(None))
    assert data["price_freshness"] == "unknown"
    assert "price_age_hours" not in data


def test_web_app_uses_same_stale_limit():
    # Sensor, Karte und Web-App sollen denselben Preis als veraltet zeigen.
    app = Path(__file__).parent.parent / "collector/ladekrone_collector/webapp/pricing.js"
    match = re.search(r"export const PRICE_STALE_MS = ([\d\s*]+);", app.read_text(encoding="utf-8"))
    assert match, "PRICE_STALE_MS fehlt in pricing.js"
    milliseconds = 1
    for factor in match.group(1).split("*"):
        milliseconds *= int(factor)
    assert milliseconds == PRICE_STALE_AFTER.total_seconds() * 1000
