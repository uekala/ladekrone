"""Sensoren für Ladekrone."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from . import LadekroneConfigEntry
from .const import DOMAIN, PRICE_STALE_AFTER, TOP_OFFERS
from .coordinator import LadekroneCoordinator, LadekroneData
from .pricing import Offer

PRICE_UNIT = "€/kWh"


@dataclass(frozen=True, kw_only=True)
class LadekroneSensorDescription(SensorEntityDescription):
    """Beschreibt einen Ladekrone-Sensor."""

    value_fn: Callable[[LadekroneData], float | int | datetime | None]
    attrs_fn: Callable[[LadekroneData], dict[str, Any]] | None = None


def _cheapest_value(data: LadekroneData) -> float | None:
    return round(data.offers[0].price.kwh, 4) if data.offers else None


def _offer_dict(offer: Offer) -> dict[str, Any]:
    """Angebot als Attribut; Zeitpunkte in der Zeitzone von Home Assistant."""
    data = offer.as_dict()
    if isinstance(data.get("until"), datetime):
        data["until"] = dt_util.as_local(data["until"]).isoformat()

    # Der Preis-Zeitstempel stammt aus dem einzelnen DATEX-Tarif, nicht
    # aus dem Zeitpunkt, zu dem der gesamte Datensatz erzeugt wurde.
    updated = dt_util.parse_datetime(offer.price.updated or "")
    data["price_updated"] = offer.price.updated
    if updated is None:
        data["price_freshness"] = "unknown"
    else:
        age = max(timedelta(0), dt_util.utcnow() - updated)
        data["price_age_hours"] = round(age.total_seconds() / 3600, 1)
        data["price_freshness"] = "current" if age <= PRICE_STALE_AFTER else "stale"
    return data


def _cheapest_attrs(data: LadekroneData) -> dict[str, Any]:
    if not data.offers:
        return {"offers": []}
    best = data.offers[0]
    attrs = _offer_dict(best)
    attrs.pop("price", None)
    if best.total_cost is None:
        attrs["ranked_by"] = "price"
    else:
        attrs["ranked_by"] = "total_cost" if best.detour_cost is None else "total_cost_with_detour"
    attrs["offers"] = [_offer_dict(offer) for offer in data.offers[:TOP_OFFERS]]
    return attrs


def _average_value(data: LadekroneData) -> float | None:
    """Mittlerer aktueller Ad-hoc-Preis aller passenden Stationen mit Preis."""
    if not data.offers:
        return None
    stations = sum(offer.merged for offer in data.offers)
    return round(sum(offer.price.kwh * offer.merged for offer in data.offers) / stations, 4)


def _average_attrs(data: LadekroneData) -> dict[str, Any]:
    prices = [offer.price.kwh for offer in data.offers]
    return {
        "stations": len(prices),
        "min_price": round(min(prices), 4) if prices else None,
        "max_price": round(max(prices), 4) if prices else None,
    }


def _ahead_value(data: LadekroneData) -> float | None:
    return round(data.outlook.offer.price.kwh, 4) if data.outlook else None


def _ahead_attrs(data: LadekroneData) -> dict[str, Any]:
    outlook = data.outlook
    if outlook is None:
        return {}
    attrs = _offer_dict(outlook.offer)
    attrs.pop("price", None)
    attrs.pop("until", None)
    attrs.pop("next_price", None)
    attrs["from"] = dt_util.as_local(outlook.start).isoformat()
    attrs["until"] = dt_util.as_local(outlook.end).isoformat() if outlook.end else None
    attrs["now"] = outlook.start <= dt_util.utcnow()
    return attrs


SENSORS: tuple[LadekroneSensorDescription, ...] = (
    LadekroneSensorDescription(
        key="cheapest_price",
        translation_key="cheapest_price",
        native_unit_of_measurement=PRICE_UNIT,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        value_fn=_cheapest_value,
        attrs_fn=_cheapest_attrs,
    ),
    LadekroneSensorDescription(
        key="cheapest_ahead",
        translation_key="cheapest_ahead",
        native_unit_of_measurement=PRICE_UNIT,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        value_fn=_ahead_value,
        attrs_fn=_ahead_attrs,
    ),
    LadekroneSensorDescription(
        key="average_price",
        translation_key="average_price",
        native_unit_of_measurement=PRICE_UNIT,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        value_fn=_average_value,
        attrs_fn=_average_attrs,
    ),
    LadekroneSensorDescription(
        key="station_count",
        translation_key="station_count",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda data: data.station_count,
        attrs_fn=lambda data: {
            "with_price": sum(offer.merged for offer in data.offers),
            "center_source": data.center_source,
            "center_latitude": data.center[0] if data.center else None,
            "center_longitude": data.center[1] if data.center else None,
            **({"networks": list(data.networks)} if data.networks is not None else {}),
        },
    ),
    LadekroneSensorDescription(
        key="data_updated",
        translation_key="data_updated",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda data: data.generated,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: LadekroneConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(LadekroneSensor(coordinator, description) for description in SENSORS)


class LadekroneSensor(CoordinatorEntity[LadekroneCoordinator], SensorEntity):
    """Ein Ladekrone-Sensor."""

    _attr_has_entity_name = True
    # Das Alter des Preises ändert sich bei jeder Auswertung, die Liste der Angebote
    # ist groß. Beide stehen weiter am Sensor, gehen aber nicht in den Verlauf;
    # sonst schriebe die Datenbank alle paar Minuten einen neuen Attributsatz.
    _unrecorded_attributes = frozenset({"offers", "price_age_hours"})
    entity_description: LadekroneSensorDescription

    def __init__(
        self, coordinator: LadekroneCoordinator, description: LadekroneSensorDescription
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        entry = coordinator.config_entry
        self._attr_unique_id = f"{entry.entry_id}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            manufacturer="Ladekrone",
            model="AFIR-Ad-hoc-Preise (Mobilithek)",
            entry_type=DeviceEntryType.SERVICE,
            configuration_url="https://github.com/uekala/ladekrone",
        )

    @property
    def native_value(self) -> float | int | datetime | None:
        return self.entity_description.value_fn(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self.entity_description.attrs_fn is None:
            return None
        return self.entity_description.attrs_fn(self.coordinator.data)

    @property
    def attribution(self) -> str | None:
        return self.coordinator.data.attribution
