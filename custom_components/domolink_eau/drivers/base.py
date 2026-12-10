"""Abstract water provider driver interface and common helpers."""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

import aiohttp

from ..models import ProviderType, WaterDailyPoint


class WaterDriverError(Exception):
    """Generic water portal communication error."""


class WaterAuthError(WaterDriverError):
    """Authentication or invalid credential failure."""


def safe_float(val: Any, default: float | None = None) -> float | None:
    """Safely convert portal numeric values (including French decimal commas)."""
    if val is None or val == "":
        return default
    try:
        return float(str(val).replace(",", ".").strip())
    except (TypeError, ValueError):
        return default


class BaseWaterDriver(ABC):
    """Abstract base driver implemented by each French water provider adapter."""

    provider: ProviderType

    def __init__(
        self,
        session: aiohttp.ClientSession,
        username: str = "",
        password: str = "",
    ) -> None:
        self._session = session
        self.username = username
        self.password = password

    @abstractmethod
    async def async_authenticate(self) -> None:
        """Authenticate against the provider portal."""

    @abstractmethod
    async def async_list_contracts(self) -> list[dict[str, str]]:
        """Return list of contracts: [{id, label, meter_id}]."""

    @abstractmethod
    async def async_fetch_consumption(
        self, contract_id: str | None = None, days: int = 90
    ) -> dict[str, Any]:
        """Fetch index, daily history (list[WaterDailyPoint]), and optional unit price.

        Expected return shape:
        {
            "contract_id": str | None,
            "meter_id": str | None,
            "index_m3": float | None,
            "last_reading_date": str | None,
            "price_per_m3": float | None,
            "history": list[WaterDailyPoint],
        }
        """

    @staticmethod
    def summarize_history(history: list[WaterDailyPoint]) -> tuple[float | None, float | None, float | None, str | None]:
        """Compute (daily_liters, month_m3, year_m3, last_reading_date) from daily points."""
        if not history:
            return None, None, None, None
        ordered = sorted(history, key=lambda p: p.date)
        latest = ordered[-1]
        cur_month = latest.date[:7]
        cur_year = latest.date[:4]
        month_m3 = round(sum(p.liters for p in ordered if p.date.startswith(cur_month)) / 1000.0, 3)
        year_m3 = round(sum(p.liters for p in ordered if p.date.startswith(cur_year)) / 1000.0, 3)
        return round(latest.liters, 1), month_m3, year_m3, latest.date
