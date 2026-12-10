"""Suez — Tout Sur Mon Eau (toutsurmoneau.fr) async driver."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import re
from typing import Any

import aiohttp

from ..const import PROVIDER_SUEZ
from ..models import WaterDailyPoint
from .base import BaseWaterDriver, WaterAuthError, WaterDriverError, safe_float

SUEZ_BASE = "https://www.toutsurmoneau.fr"


class SuezDriver(BaseWaterDriver):
    """Async driver for Suez Tout Sur Mon Eau customer portal."""

    provider = PROVIDER_SUEZ

    def __init__(
        self,
        session: aiohttp.ClientSession,
        username: str = "",
        password: str = "",
    ) -> None:
        super().__init__(session, username=username, password=password)
        self._cookies: dict[str, str] = {}
        self._authenticated = False
        self._auth_lock = asyncio.Lock()

    async def async_authenticate(self) -> None:
        """Log into toutsurmoneau.fr and retain session cookies."""
        if not self.username or not self.password:
            raise WaterAuthError("Tout Sur Mon Eau email and password are required")

        async with self._auth_lock:
            try:
                async with self._session.post(
                    f"{SUEZ_BASE}/mon-compte-en-ligne/je-me-connecte",
                    data={"_username": self.username, "_password": self.password},
                    timeout=aiohttp.ClientTimeout(total=15),
                ) as resp:
                    for k, m in resp.cookies.items():
                        self._cookies[k] = m.value
                    if resp.status in (401, 403):
                        raise WaterAuthError("Tout Sur Mon Eau rejected credentials")
                    text = await resp.text()
                    if "identifiant ou mot de passe incorrect" in text.lower():
                        raise WaterAuthError("Tout Sur Mon Eau rejected credentials")
            except (WaterAuthError, WaterDriverError):
                raise
            except Exception as err:
                raise WaterDriverError(f"Suez login failed: {err}") from err

            self._authenticated = True

    async def _get_json(self, path: str, *, retry_auth: bool = True) -> Any:
        if not self._authenticated:
            await self.async_authenticate()

        url = f"{SUEZ_BASE}/{path.lstrip('/')}"
        try:
            async with self._session.get(
                url,
                cookies=self._cookies or None,
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                if resp.status in (401, 403) and retry_auth:
                    self._authenticated = False
                    await self.async_authenticate()
                    return await self._get_json(path, retry_auth=False)
                if resp.status >= 400:
                    raise WaterDriverError(f"Suez HTTP {resp.status} on {path}")
                return await resp.json(content_type=None)
        except (WaterAuthError, WaterDriverError):
            raise
        except Exception as err:
            raise WaterDriverError(f"Suez request error on {path}: {err}") from err

    async def async_list_contracts(self) -> list[dict[str, str]]:
        """Discover 10-digit PDS meter IDs on the Suez account."""
        if not self._authenticated:
            await self.async_authenticate()

        try:
            async with self._session.get(
                f"{SUEZ_BASE}/mon-compte-en-ligne/historique-de-consommation-tr",
                cookies=self._cookies or None,
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                html = await resp.text()
        except Exception as err:
            raise WaterDriverError(f"Suez contract discovery failed: {err}") from err

        ids = sorted(set(re.findall(r"id_PDS[=:\"'\s]+(\d{8,12})", html)))
        return [
            {"id": pds, "label": f"Compteur PDS {pds}", "meter_id": pds}
            for pds in ids
        ]

    async def async_fetch_consumption(
        self, contract_id: str | None = None, days: int = 90
    ) -> dict[str, Any]:
        """Fetch Suez daily consumption series."""
        pds = contract_id
        if not pds:
            contracts = await self.async_list_contracts()
            if contracts:
                pds = contracts[0]["id"]
        if not pds:
            raise WaterDriverError("No Suez PDS meter ID found on account")

        end_dt = datetime.now(timezone.utc).date()
        start_dt = end_dt - timedelta(days=days)
        data = await self._get_json(
            f"mon-compte-en-ligne/statJournaliere/{start_dt.year}/{start_dt.month}/{pds}"
        )

        # Support both list-of-arrays [[date, m3, index], ...] and dict-of-records
        raw_rows = data if isinstance(data, list) else (data.get("data") if isinstance(data, dict) else []) or []
        history: list[WaterDailyPoint] = []
        latest_index: float | None = None

        for row in raw_rows:
            if isinstance(row, dict):
                dt_str = str(row.get("date") or "")[:10]
                m3_val = safe_float(row.get("volume") or row.get("m3"), 0.0) or 0.0
                idx_val = safe_float(row.get("index"))
            elif isinstance(row, list) and len(row) >= 2:
                dt_str = str(row[0])[:10]
                m3_val = safe_float(row[1], 0.0) or 0.0
                idx_val = safe_float(row[2]) if len(row) >= 3 else None
            else:
                continue

            if not dt_str:
                continue
            if idx_val is not None:
                latest_index = idx_val
            history.append(
                WaterDailyPoint(
                    date=dt_str,
                    liters=round(m3_val * 1000.0, 1),
                    index_m3=idx_val,
                )
            )

        return {
            "contract_id": pds,
            "meter_id": pds,
            "index_m3": latest_index,
            "last_reading_date": history[-1].date if history else None,
            "price_per_m3": None,
            "history": sorted(history, key=lambda p: p.date),
        }
