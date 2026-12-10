"""Universal local-only driver (ARS Hub'Eau quality + optional local HA water index entity)."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import aiohttp

from ..const import PROVIDER_LOCAL
from .base import BaseWaterDriver, safe_float


class LocalOnlyDriver(BaseWaterDriver):
    """Driver for municipal water utilities without cloud tele-reading."""

    provider = PROVIDER_LOCAL

    def __init__(
        self,
        session: aiohttp.ClientSession,
        local_entity_id: str = "",
        hass: Any = None,
    ) -> None:
        super().__init__(session)
        self.local_entity_id = local_entity_id.strip()
        self._hass = hass

    async def async_authenticate(self) -> None:
        """No cloud authentication required."""
        return None

    async def async_list_contracts(self) -> list[dict[str, str]]:
        """No cloud contracts."""
        return []

    async def async_fetch_consumption(
        self, contract_id: str | None = None, days: int = 90
    ) -> dict[str, Any]:
        """Read optional local HA sensor state (m³) when configured."""
        idx: float | None = None
        reading_date: str | None = None
        if self._hass is not None and self.local_entity_id:
            st = self._hass.states.get(self.local_entity_id)
            if st is not None:
                idx = safe_float(getattr(st, "state", None))
                if idx is not None:
                    reading_date = datetime.now(timezone.utc).date().isoformat()

        return {
            "contract_id": None,
            "meter_id": self.local_entity_id or None,
            "index_m3": idx,
            "last_reading_date": reading_date,
            "price_per_m3": None,
            "history": [],
        }
