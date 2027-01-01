"""Driver factory for DomoLink Eau."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import aiohttp

from ..const import (
    CONF_LOCAL_ENTITY,
    CONF_OMEGA_PORTAL,
    CONF_PASSWORD,
    CONF_PROVIDER,
    CONF_SAUR_PORTAL,
    CONF_USERNAME,
    CONF_VEOLIA_PORTAL,
    PROVIDER_LOCAL,
    PROVIDER_OMEGA,
    PROVIDER_SAUR,
    PROVIDER_SEDIF,
    PROVIDER_STGS,
    PROVIDER_SUEZ,
    PROVIDER_VEOLIA,
)
from .base import BaseWaterDriver, WaterAuthError, WaterDriverError
from .local_only import LocalOnlyDriver
from .omega import OmegaDriver
from .saur import SaurDriver
from .sedif import SedifDriver
from .stgs import StgsDriver
from .suez import SuezDriver
from .veolia import VeoliaDriver

__all__ = [
    "BaseWaterDriver",
    "LocalOnlyDriver",
    "OmegaDriver",
    "SaurDriver",
    "SedifDriver",
    "StgsDriver",
    "SuezDriver",
    "VeoliaDriver",
    "WaterAuthError",
    "WaterDriverError",
    "create_water_driver",
]


def create_water_driver(
    session: aiohttp.ClientSession,
    config: Mapping[str, Any],
    hass: Any = None,
) -> BaseWaterDriver:
    """Instantiate the water provider driver matching ConfigEntry data."""
    provider = str(config.get(CONF_PROVIDER) or PROVIDER_LOCAL).lower()
    username = str(config.get(CONF_USERNAME) or "").strip()
    password = str(config.get(CONF_PASSWORD) or "")

    if provider == PROVIDER_SEDIF:
        return SedifDriver(session=session, username=username, password=password)
    if provider == PROVIDER_VEOLIA:
        return VeoliaDriver(
            session=session,
            username=username,
            password=password,
            portal_url=str(config.get(CONF_VEOLIA_PORTAL) or ""),
        )
    if provider == PROVIDER_SUEZ:
        return SuezDriver(session=session, username=username, password=password)
    if provider == PROVIDER_SAUR:
        return SaurDriver(
            session=session,
            username=username,
            password=password,
            portal_url=str(config.get(CONF_SAUR_PORTAL) or ""),
        )
    if provider == PROVIDER_OMEGA:
        return OmegaDriver(
            session=session,
            username=username,
            password=password,
            portal_url=str(config.get(CONF_OMEGA_PORTAL) or ""),
        )
    if provider == PROVIDER_STGS:
        return StgsDriver(session=session, username=username, password=password)
    if provider == PROVIDER_LOCAL:
        return LocalOnlyDriver(
            session=session,
            local_entity_id=str(config.get(CONF_LOCAL_ENTITY) or ""),
            hass=hass,
        )

    raise WaterDriverError(f"Unsupported water provider: {provider}")
