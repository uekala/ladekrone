"""Tests für Einrichtung und Optionen."""

from __future__ import annotations

from unittest.mock import patch

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.ladekrone.const import DOMAIN

LOCATION = {"latitude": 50.1101, "longitude": 8.6801, "radius": 10000}


async def test_user_flow_creates_entry(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"

    with patch("custom_components.ladekrone.async_setup_entry", return_value=True):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                "name": "Supercharger zuhause",
                "location": LOCATION,
                "min_power": "50",
                "current_type": "dc",
                "connector": "ccs",
                "operators": " Tesla ",
            },
        )
        await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Supercharger zuhause"
    assert result["data"] == {
        "location": LOCATION,
        "min_power": "50",
        "current_type": "dc",
        "connector": "ccs",
        "operators": "Tesla",
        "tariff": "adhoc",
    }


async def test_radius_limits(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            "name": "Zu groß",
            "location": {**LOCATION, "radius": 80000},
            "min_power": "0",
            "current_type": "any",
            "connector": "any",
        },
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"location": "radius_too_large"}


async def test_options_flow_updates_filters(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Ladekrone",
        data={
            "location": LOCATION,
            "min_power": "0",
            "current_type": "any",
            "connector": "any",
            "operators": "",
        },
    )
    entry.add_to_hass(hass)

    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.FORM

    with patch("custom_components.ladekrone.async_setup_entry", return_value=True):
        result = await hass.config_entries.options.async_configure(
            result["flow_id"],
            {
                "location": {**LOCATION, "radius": 5000},
                "min_power": "150",
                "current_type": "dc",
                "connector": "any",
                "operators": "EnBW",
                "data_url": "https://example.invalid/v1",
            },
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options["min_power"] == "150"
    assert entry.options["location"]["radius"] == 5000
    assert entry.options["data_url"] == "https://example.invalid/v1"


async def test_user_flow_with_location_entity(hass: HomeAssistant) -> None:
    hass.states.async_set("device_tracker.auto", "home", {"latitude": 50.1, "longitude": 8.6})
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    with patch("custom_components.ladekrone.async_setup_entry", return_value=True):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                "name": "Unterwegs",
                "location": LOCATION,
                "min_power": "0",
                "current_type": "dc",
                "connector": "any",
                "operators": "Tesla",
                "location_entity": "device_tracker.auto",
            },
        )
        await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"]["location_entity"] == "device_tracker.auto"


async def test_options_flow_does_not_pin_default_data_url(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Ladekrone",
        data={
            "location": LOCATION,
            "min_power": "0",
            "current_type": "any",
            "connector": "any",
            "operators": "",
        },
    )
    entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    with patch("custom_components.ladekrone.async_setup_entry", return_value=True):
        result = await hass.config_entries.options.async_configure(
            result["flow_id"],
            {
                "location": LOCATION,
                "min_power": "0",
                "current_type": "any",
                "connector": "any",
                "operators": "",
                "data_url": "https://uekala.github.io/ladekrone/v1/",
            },
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert "data_url" not in entry.options


async def test_options_flow_sets_and_clears_operators_entity(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Ladekrone",
        data={
            "location": LOCATION,
            "min_power": "150",
            "current_type": "dc",
            "connector": "ccs",
            "operators": "",
            "operators_entity": "sensor.alt",
        },
    )
    entry.add_to_hass(hass)
    base = {
        "location": LOCATION,
        "min_power": "150",
        "current_type": "dc",
        "connector": "ccs",
        "operators": "",
    }
    with patch("custom_components.ladekrone.async_setup_entry", return_value=True):
        result = await hass.config_entries.options.async_init(entry.entry_id)
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {**base, "operators_entity": "sensor.ladecockpit_multipass"}
        )
        assert entry.options["operators_entity"] == "sensor.ladecockpit_multipass"
        result = await hass.config_entries.options.async_init(entry.entry_id)
        result = await hass.config_entries.options.async_configure(result["flow_id"], base)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    # Geleert heißt geleert, auch wenn die Einrichtung noch einen Wert hatte
    assert entry.options["operators_entity"] is None


async def test_options_flow_sets_and_clears_charge_and_limit(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Ladekrone",
        data={
            "location": LOCATION,
            "min_power": "0",
            "current_type": "any",
            "connector": "any",
            "operators": "",
            "charge_kwh": 30,
        },
    )
    entry.add_to_hass(hass)
    base = {
        "location": LOCATION,
        "min_power": "0",
        "current_type": "any",
        "connector": "any",
        "tariff": "adhoc",
    }
    with patch("custom_components.ladekrone.async_setup_entry", return_value=True):
        result = await hass.config_entries.options.async_init(entry.entry_id)
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {**base, "charge_kwh": 45, "price_limit": 0.42}
        )
        assert result["type"] is FlowResultType.CREATE_ENTRY
        assert entry.options["charge_kwh"] == 45
        assert entry.options["price_limit"] == 0.42

        # Geleerte Felder dürfen nicht auf den Wert aus der Einrichtung zurückfallen
        result = await hass.config_entries.options.async_init(entry.entry_id)
        result = await hass.config_entries.options.async_configure(result["flow_id"], base)
        assert entry.options["charge_kwh"] is None
        assert entry.options["price_limit"] is None


async def test_detour_needs_typical_charge(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(domain=DOMAIN, title="Ladekrone", data={"location": LOCATION})
    entry.add_to_hass(hass)
    base = {
        "location": LOCATION,
        "min_power": "0",
        "current_type": "any",
        "connector": "any",
        "tariff": "adhoc",
        "consumption": 18.5,
    }
    with patch("custom_components.ladekrone.async_setup_entry", return_value=True):
        result = await hass.config_entries.options.async_init(entry.entry_id)
        result = await hass.config_entries.options.async_configure(result["flow_id"], base)
        assert result["type"] is FlowResultType.FORM
        assert result["errors"] == {"charge_kwh": "charge_needed"}
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {**base, "charge_kwh": 40}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options["consumption"] == 18.5


async def test_own_tariffs_are_checked(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(domain=DOMAIN, title="Ladekrone", data={"location": LOCATION})
    entry.add_to_hass(hass)
    base = {
        "location": LOCATION,
        "min_power": "0",
        "current_type": "any",
        "connector": "any",
        "tariff": "adhoc",
    }
    with patch("custom_components.ladekrone.async_setup_entry", return_value=True):
        result = await hass.config_entries.options.async_init(entry.entry_id)
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {**base, "own_tariffs": "Karte ohne Preis"}
        )
        assert result["errors"] == {"own_tariffs": "own_tariffs_invalid"}
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {**base, "own_tariffs": "Karte; 0,39; EnBW"}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options["own_tariffs"] == "Karte; 0,39; EnBW"
