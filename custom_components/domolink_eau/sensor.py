"""Sensor platform for DomoLink Eau (Energy Dashboard m³ + ARS quality, zero PII)."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory, UnitOfVolume
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, PROVIDER_LOCAL
from .coordinator import DomoLinkEauCoordinator
from .models import WaterSnapshot


@dataclass(frozen=True, kw_only=True)
class DomoLinkEauSensorDescription(SensorEntityDescription):
    """Describe a DomoLink Eau sensor."""

    value_fn: Callable[[WaterSnapshot], Any]
    exists_fn: Callable[[WaterSnapshot], bool] = lambda _: True
    attrs_fn: Callable[[WaterSnapshot], dict[str, Any]] | None = None


def _parse_iso_date(val: str | None) -> date | None:
    if not val:
        return None
    try:
        return date.fromisoformat(val[:10])
    except ValueError:
        return None


SENSOR_DESCRIPTIONS: tuple[DomoLinkEauSensorDescription, ...] = (
    DomoLinkEauSensorDescription(
        key="water_index",
        name="Index Compteur Eau",
        icon="mdi:water-pump",
        device_class=SensorDeviceClass.WATER,
        native_unit_of_measurement=UnitOfVolume.CUBIC_METERS,
        state_class=SensorStateClass.TOTAL_INCREASING,
        suggested_display_precision=3,
        exists_fn=lambda s: s.index_m3 is not None or s.contract.provider != PROVIDER_LOCAL,
        value_fn=lambda s: s.index_m3,
    ),
    DomoLinkEauSensorDescription(
        key="water_daily",
        name="Consommation Eau Journalière",
        icon="mdi:cup-water",
        device_class=SensorDeviceClass.WATER,
        native_unit_of_measurement=UnitOfVolume.LITERS,
        state_class=SensorStateClass.TOTAL,
        suggested_display_precision=0,
        exists_fn=lambda s: s.daily_liters is not None or s.contract.provider != PROVIDER_LOCAL,
        value_fn=lambda s: s.daily_liters,
    ),
    DomoLinkEauSensorDescription(
        key="water_monthly",
        name="Consommation Eau du Mois",
        icon="mdi:water-outline",
        device_class=SensorDeviceClass.WATER,
        native_unit_of_measurement=UnitOfVolume.CUBIC_METERS,
        state_class=SensorStateClass.TOTAL,
        suggested_display_precision=2,
        exists_fn=lambda s: s.month_m3 is not None or s.contract.provider != PROVIDER_LOCAL,
        value_fn=lambda s: s.month_m3,
    ),
    DomoLinkEauSensorDescription(
        key="water_monthly_cost",
        name="Coût Eau Estimé du Mois",
        icon="mdi:currency-eur",
        device_class=SensorDeviceClass.MONETARY,
        native_unit_of_measurement="EUR",
        suggested_display_precision=2,
        exists_fn=lambda s: s.estimated_month_cost_eur is not None or s.contract.provider != PROVIDER_LOCAL,
        value_fn=lambda s: s.estimated_month_cost_eur,
        attrs_fn=lambda s: {"price_per_m3": s.contract.price_per_m3},
    ),
    DomoLinkEauSensorDescription(
        key="water_last_reading_date",
        name="Date Dernier Relevé Eau",
        icon="mdi:calendar-check",
        device_class=SensorDeviceClass.DATE,
        entity_category=EntityCategory.DIAGNOSTIC,
        exists_fn=lambda s: _parse_iso_date(s.last_reading_date) is not None or s.contract.provider != PROVIDER_LOCAL,
        value_fn=lambda s: _parse_iso_date(s.last_reading_date),
    ),
    DomoLinkEauSensorDescription(
        key="water_hardness",
        name="Dureté de l'Eau (Calcaire)",
        icon="mdi:water-percent",
        native_unit_of_measurement="°f",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        exists_fn=lambda s: s.quality.hardness_f is not None,
        value_fn=lambda s: s.quality.hardness_f,
        attrs_fn=lambda s: {
            "hardness_label": s.quality.hardness_label,
            "sample_date": s.quality.sample_date,
        },
    ),
    DomoLinkEauSensorDescription(
        key="water_ph",
        name="pH de l'Eau",
        icon="mdi:ph",
        device_class=SensorDeviceClass.PH,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        exists_fn=lambda s: s.quality.ph is not None,
        value_fn=lambda s: s.quality.ph,
    ),
    DomoLinkEauSensorDescription(
        key="water_chlorine",
        name="Chlore Total",
        icon="mdi:flask-outline",
        native_unit_of_measurement="mg/L",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=2,
        exists_fn=lambda s: s.quality.chlorine_mg_l is not None,
        value_fn=lambda s: s.quality.chlorine_mg_l,
    ),
    DomoLinkEauSensorDescription(
        key="water_nitrates",
        name="Nitrates",
        icon="mdi:molecule",
        native_unit_of_measurement="mg/L",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        exists_fn=lambda s: s.quality.nitrates_mg_l is not None,
        value_fn=lambda s: s.quality.nitrates_mg_l,
    ),
)


class DomoLinkEauSensor(CoordinatorEntity[DomoLinkEauCoordinator], SensorEntity):
    """Representation of a DomoLink Eau sensor."""

    _attr_has_entity_name = True
    entity_description: DomoLinkEauSensorDescription

    def __init__(
        self,
        coordinator: DomoLinkEauCoordinator,
        description: DomoLinkEauSensorDescription,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{coordinator.unique_water_id}_{description.key}"
        self._attr_device_info = coordinator.device_info

    @property
    def native_value(self) -> Any:
        snap = self.coordinator.data
        if snap is None:
            return None
        return self.entity_description.value_fn(snap)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        snap = self.coordinator.data
        if snap is None or self.entity_description.attrs_fn is None:
            return None
        return self.entity_description.attrs_fn(snap)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up DomoLink Eau sensors."""
    coord: DomoLinkEauCoordinator = hass.data[DOMAIN][entry.entry_id]
    snap = coord.data
    entities = [
        DomoLinkEauSensor(coord, desc)
        for desc in SENSOR_DESCRIPTIONS
        if snap is not None and desc.exists_fn(snap)
    ]
    async_add_entities(entities)
