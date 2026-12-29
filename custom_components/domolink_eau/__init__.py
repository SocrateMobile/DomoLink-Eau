"""DomoLink Eau integration setup, admin panel, and WebSocket API."""
from __future__ import annotations

import logging
import os
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers.aiohttp_client import async_create_clientsession

from .const import (
    CARD_FILE_NAME,
    CONF_SHOW_SIDEBAR_PANEL,
    DOMAIN,
    FRONTEND_URL_PATH,
    PANEL_FILE_NAME,
    PANEL_ICON,
    PANEL_NAME,
    PANEL_TITLE,
    PANEL_URL_PATH,
    PLATFORMS,
    SERVICE_IMPORT_HISTORY,
    SERVICE_REFRESH,
    VERSION,
    WS_GET_CARD_DATA,
    WS_GET_SNAPSHOT,
    WS_IMPORT_HISTORY,
    WS_REFRESH_NOW,
)
from .coordinator import DomoLinkEauCoordinator
from .drivers import create_water_driver

_LOGGER = logging.getLogger(__name__)


def _iter_coordinators(
    hass: HomeAssistant, target_entry_id: str | None = None
) -> list[tuple[str, DomoLinkEauCoordinator]]:
    items: list[tuple[str, DomoLinkEauCoordinator]] = []
    for eid, val in hass.data.get(DOMAIN, {}).items():
        if isinstance(val, DomoLinkEauCoordinator):
            if target_entry_id and eid != target_entry_id:
                continue
            items.append((eid, val))
    return items


def _is_sidebar_enabled(hass: HomeAssistant, entry: ConfigEntry | None = None) -> bool:
    """Return True if at least one config entry has the sidebar panel enabled."""
    config_entries_mgr = getattr(hass, "config_entries", None)
    entries = config_entries_mgr.async_entries(DOMAIN) if config_entries_mgr else []
    if entries:
        return any(bool(e.options.get(CONF_SHOW_SIDEBAR_PANEL, True)) for e in entries)
    if entry is not None:
        return bool(entry.options.get(CONF_SHOW_SIDEBAR_PANEL, True))
    return True


async def async_sync_sidebar_panel(
    hass: HomeAssistant, entry: ConfigEntry | None = None
) -> None:
    """Idempotently register or remove the DomoLink Eau admin-only sidebar panel."""
    domain_data = hass.data.setdefault(DOMAIN, {})
    frontend_dir = os.path.join(os.path.dirname(__file__), "frontend")
    if not await hass.async_add_executor_job(os.path.isdir, frontend_dir):
        return

    try:
        from homeassistant.components import frontend
        from homeassistant.components.http import StaticPathConfig
    except ImportError:
        return

    try:
        if not domain_data.get("static_registered"):
            if hasattr(hass.http, "async_register_static_paths"):
                await hass.http.async_register_static_paths(
                    [StaticPathConfig(FRONTEND_URL_PATH, frontend_dir, cache_headers=False)]
                )
            if hasattr(frontend, "add_extra_js_url"):
                frontend.add_extra_js_url(
                    hass, f"{FRONTEND_URL_PATH}/{CARD_FILE_NAME}?v={VERSION}"
                )
            domain_data["static_registered"] = True

        if _is_sidebar_enabled(hass, entry):
            if not domain_data.get("panel_registered"):
                frontend.async_register_built_in_panel(
                    hass,
                    component_name="custom",
                    sidebar_title=PANEL_TITLE,
                    sidebar_icon=PANEL_ICON,
                    frontend_url_path=PANEL_URL_PATH,
                    config={
                        "_panel_custom": {
                            "name": PANEL_NAME,
                            "module_url": f"{FRONTEND_URL_PATH}/{PANEL_FILE_NAME}?v={VERSION}",
                        }
                    },
                    require_admin=True,
                    update=True,
                )
                domain_data["panel_registered"] = True
        else:
            if domain_data.get("panel_registered"):
                frontend.async_remove_panel(hass, PANEL_URL_PATH)
                domain_data.pop("panel_registered", None)
    except Exception as err:
        _LOGGER.debug("DomoLink Eau frontend registration notice: %s", err)


async def _async_register_frontend(
    hass: HomeAssistant, entry: ConfigEntry | None = None
) -> None:
    """Register static frontend assets, admin-only sidebar panel, and Lovelace card."""
    await async_sync_sidebar_panel(hass, entry)


def _register_websocket_commands(hass: HomeAssistant) -> None:
    """Register admin-gated WebSocket commands and non-sensitive card data command."""
    domain_data = hass.data.setdefault(DOMAIN, {})
    if domain_data.get("ws_registered"):
        return

    try:
        from homeassistant.components import websocket_api
    except ImportError:
        return

    @websocket_api.websocket_command(
        {
            vol.Required("type"): WS_GET_SNAPSHOT,
            vol.Optional("entry_id"): str,
        }
    )
    @websocket_api.require_admin
    @websocket_api.async_response
    async def ws_get_snapshot(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        meters = []
        for eid, coord in _iter_coordinators(hass, msg.get("entry_id")):
            if coord.data is not None:
                meters.append({"entry_id": eid, **coord.data.to_admin_dict()})
        connection.send_result(msg["id"], {"version": VERSION, "meters": meters})

    @websocket_api.websocket_command(
        {
            vol.Required("type"): WS_GET_CARD_DATA,
            vol.Optional("entry_id"): str,
        }
    )
    @websocket_api.async_response
    async def ws_get_card_data(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        meters = []
        for eid, coord in _iter_coordinators(hass, msg.get("entry_id")):
            if coord.data is not None:
                meters.append({"entry_id": eid, **coord.data.to_card_dict()})
        connection.send_result(msg["id"], {"version": VERSION, "meters": meters})

    @websocket_api.websocket_command(
        {
            vol.Required("type"): WS_REFRESH_NOW,
            vol.Optional("entry_id"): str,
        }
    )
    @websocket_api.require_admin
    @websocket_api.async_response
    async def ws_refresh_now(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        refreshed = 0
        for _, coord in _iter_coordinators(hass, msg.get("entry_id")):
            await coord.async_request_refresh()
            refreshed += 1
        connection.send_result(msg["id"], {"refreshed": refreshed})

    @websocket_api.websocket_command(
        {
            vol.Required("type"): WS_IMPORT_HISTORY,
            vol.Optional("entry_id"): str,
        }
    )
    @websocket_api.require_admin
    @websocket_api.async_response
    async def ws_import_history(
        hass: HomeAssistant,
        connection: websocket_api.ActiveConnection,
        msg: dict[str, Any],
    ) -> None:
        imported = 0
        for _, coord in _iter_coordinators(hass, msg.get("entry_id")):
            imported += await coord.async_import_history()
        connection.send_result(msg["id"], {"imported_points": imported})

    websocket_api.async_register_command(hass, ws_get_snapshot)
    websocket_api.async_register_command(hass, ws_get_card_data)
    websocket_api.async_register_command(hass, ws_refresh_now)
    websocket_api.async_register_command(hass, ws_import_history)
    domain_data["ws_registered"] = True


def _register_services(hass: HomeAssistant) -> None:
    domain_data = hass.data.setdefault(DOMAIN, {})
    if domain_data.get("services_registered"):
        return

    async def handle_refresh(call: ServiceCall) -> None:
        for _, coord in _iter_coordinators(hass, call.data.get("entry_id")):
            await coord.async_request_refresh()

    async def handle_import_history(call: ServiceCall) -> None:
        for _, coord in _iter_coordinators(hass, call.data.get("entry_id")):
            await coord.async_import_history()

    hass.services.async_register(DOMAIN, SERVICE_REFRESH, handle_refresh)
    hass.services.async_register(DOMAIN, SERVICE_IMPORT_HISTORY, handle_import_history)
    domain_data["services_registered"] = True


async def _async_options_updated(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await async_sync_sidebar_panel(hass, entry)
    await hass.config_entries.async_reload(entry.entry_id)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up DomoLink Eau from a ConfigEntry."""
    hass.data.setdefault(DOMAIN, {})
    session = async_create_clientsession(hass)
    driver = create_water_driver(session, entry.data, hass=hass)

    coordinator = DomoLinkEauCoordinator(hass, entry, driver, session)
    try:
        await coordinator.async_config_entry_first_refresh()
    except Exception:
        if hasattr(session, "close") and not getattr(session, "closed", False):
            await session.close()
        raise

    hass.data[DOMAIN][entry.entry_id] = coordinator
    await async_sync_sidebar_panel(hass, entry)
    _register_websocket_commands(hass)
    _register_services(hass)

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a DomoLink Eau ConfigEntry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        coordinator = hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)
        session = getattr(coordinator, "_session", None) or getattr(coordinator, "session", None)
        if session is not None and hasattr(session, "close") and not getattr(session, "closed", False):
            await session.close()
        if not _iter_coordinators(hass):
            domain_data = hass.data.get(DOMAIN, {})
            if domain_data.get("panel_registered"):
                try:
                    from homeassistant.components import frontend

                    frontend.async_remove_panel(hass, PANEL_URL_PATH)
                except Exception:
                    pass
                domain_data.pop("panel_registered", None)
    return unload_ok
