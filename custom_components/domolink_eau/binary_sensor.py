"""Binary sensor platform for DomoLink Eau (Leak Alert & ARS Sanitary Compliance)."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import DomoLinkEauCoordinator
from .models import WaterSnapshot


@dataclass(frozen=True, kw_only=True)
class DomoLinkEauBinarySensorDescription(BinarySensorEntityDescription):
    """Describe a DomoLink Eau binary sensor."""

    is_on_fn: Callable[[WaterSnapshot], bool]
    exists_fn: Callable[[WaterSnapshot], bool] = lambda _: True
    attrs_fn: Callable[[WaterSnapshot], dict[str, Any]] | None = None


BINARY_DESCRIPTIONS: tuple[DomoLinkEauBinarySensorDescription, ...] = (
    DomoLinkEauBinarySensorDescription(
        key="water_leak_alert",
        name="Alerte Fuite / Surconsommation",
        device_class=BinarySensorDeviceClass.PROBLEM,
        icon="mdi:pipe-leak",
        exists_fn=lambda s: bool(s.daily_history),
        is_on_fn=lambda s: s.leak.alert_active,
        attrs_fn=lambda s: {
            "daily_threshold_liters": s.leak.daily_threshold_liters,
            "rolling_avg_liters": s.leak.rolling_avg_liters,
            "ratio_vs_avg": s.leak.ratio_vs_avg,
        },
    ),
    DomoLinkEauBinarySensorDescription(
        key="water_quality_issue",
        name="Alerte Qualité Sanitaire ARS",
        device_class=BinarySensorDeviceClass.PROBLEM,
        icon="mdi:water-alert",
        exists_fn=lambda s: s.quality.sample_date is not None,
        is_on_fn=lambda s: (
            s.quality.conform_bacterio is False or s.quality.conform_physico is False
        ),
        attrs_fn=lambda s: {
            "sample_date": s.quality.sample_date,
            "conform_bacterio": s.quality.conform_bacterio,
            "conform_physico": s.quality.conform_physico,
        },
    ),
)


class DomoLinkEauBinarySensor(
    CoordinatorEntity[DomoLinkEauCoordinator], BinarySensorEntity
):
    """Representation of a DomoLink Eau binary sensor."""

    _attr_has_entity_name = True
    entity_description: DomoLinkEauBinarySensorDescription

    def __init__(
        self,
        coordinator: DomoLinkEauCoordinator,
        description: DomoLinkEauBinarySensorDescription,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{coordinator.unique_water_id}_{description.key}"
        self._attr_device_info = coordinator.device_info

    @property
    def is_on(self) -> bool | None:
        snap = self.coordinator.data
        if snap is None:
            return None
        return self.entity_description.is_on_fn(snap)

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
    """Set up DomoLink Eau binary sensors."""
    coord: DomoLinkEauCoordinator = hass.data[DOMAIN][entry.entry_id]
    snap = coord.data
    entities = [
        DomoLinkEauBinarySensor(coord, desc)
        for desc in BINARY_DESCRIPTIONS
        if snap is not None and desc.exists_fn(snap)
    ]
    async_add_entities(entities)
