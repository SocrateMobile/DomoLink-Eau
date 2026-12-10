"""Button platform for DomoLink Eau (Refresh & Energy History Import)."""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from homeassistant.components.button import ButtonEntity, ButtonEntityDescription
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import DomoLinkEauCoordinator


@dataclass(frozen=True, kw_only=True)
class DomoLinkEauButtonDescription(ButtonEntityDescription):
    """Describe a DomoLink Eau button."""

    press_fn: Callable[[DomoLinkEauCoordinator], Awaitable[None]]


async def _do_refresh(coord: DomoLinkEauCoordinator) -> None:
    await coord.async_request_refresh()


async def _do_import(coord: DomoLinkEauCoordinator) -> None:
    await coord.async_import_history()


BUTTON_DESCRIPTIONS: tuple[DomoLinkEauButtonDescription, ...] = (
    DomoLinkEauButtonDescription(
        key="refresh_now",
        name="Actualiser Télérelève & Qualité",
        icon="mdi:refresh",
        entity_category=EntityCategory.DIAGNOSTIC,
        press_fn=_do_refresh,
    ),
    DomoLinkEauButtonDescription(
        key="import_energy_history",
        name="Importer Historique (Dashboard Énergie)",
        icon="mdi:database-import",
        entity_category=EntityCategory.CONFIG,
        press_fn=_do_import,
    ),
)


class DomoLinkEauButton(CoordinatorEntity[DomoLinkEauCoordinator], ButtonEntity):
    """Representation of a DomoLink Eau action button."""

    _attr_has_entity_name = True
    entity_description: DomoLinkEauButtonDescription

    def __init__(
        self,
        coordinator: DomoLinkEauCoordinator,
        description: DomoLinkEauButtonDescription,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{coordinator.unique_water_id}_{description.key}"
        self._attr_device_info = coordinator.device_info

    async def async_press(self) -> None:
        await self.entity_description.press_fn(self.coordinator)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up DomoLink Eau buttons."""
    coord: DomoLinkEauCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([DomoLinkEauButton(coord, desc) for desc in BUTTON_DESCRIPTIONS])
