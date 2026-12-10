"""Veolia Eau France (eau.veolia.fr) async driver."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Any

import aiohttp

from ..const import PROVIDER_VEOLIA
from ..models import WaterDailyPoint
from .base import BaseWaterDriver, WaterAuthError, WaterDriverError, safe_float

VEOLIA_API_BASE = "https://www.eau.veolia.fr/api/v1"


class VeoliaDriver(BaseWaterDriver):
    """Async driver for Veolia Eau France customer portal."""

    provider = PROVIDER_VEOLIA

    def __init__(
        self,
        session: aiohttp.ClientSession,
        username: str = "",
        password: str = "",
    ) -> None:
        super().__init__(session, username=username, password=password)
        self._token: str | None = None
        self._auth_lock = asyncio.Lock()

    async def async_authenticate(self) -> None:
        """Authenticate against eau.veolia.fr API."""
        if not self.username or not self.password:
            raise WaterAuthError("Veolia email and password are required")

        async with self._auth_lock:
            try:
                async with self._session.post(
                    f"{VEOLIA_API_BASE}/auth/login",
                    json={"username": self.username, "password": self.password},
                    timeout=aiohttp.ClientTimeout(total=15),
                ) as resp:
                    if resp.status in (401, 403):
                        raise WaterAuthError("Veolia rejected email or password")
                    if resp.status >= 400:
                        raise WaterDriverError(f"Veolia auth HTTP {resp.status}")
                    data = await resp.json(content_type=None)
            except (WaterAuthError, WaterDriverError):
                raise
            except Exception as err:
                raise WaterDriverError(f"Veolia auth error: {err}") from err

            tok = str((data or {}).get("access_token") or (data or {}).get("token") or "")
            if not tok:
                raise WaterAuthError("Veolia login returned no access token")
            self._token = tok

    async def _get(self, path: str, params: dict[str, str] | None = None, *, retry_auth: bool = True) -> Any:
        if not self._token:
            await self.async_authenticate()

        headers = {"Authorization": f"Bearer {self._token}", "Accept": "application/json"}
        try:
            async with self._session.get(
                f"{VEOLIA_API_BASE}/{path.lstrip('/')}",
                params=params,
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                if resp.status == 401 and retry_auth:
                    self._token = None
                    await self.async_authenticate()
                    return await self._get(path, params=params, retry_auth=False)
                if resp.status in (401, 403):
                    raise WaterAuthError(f"Veolia unauthorized on {path}")
                if resp.status >= 400:
                    raise WaterDriverError(f"Veolia HTTP {resp.status} on {path}")
                return await resp.json(content_type=None)
        except (WaterAuthError, WaterDriverError):
            raise
        except Exception as err:
            raise WaterDriverError(f"Veolia request failed on {path}: {err}") from err

    async def async_list_contracts(self) -> list[dict[str, str]]:
        """List contracts linked to the Veolia customer account."""
        data = await self._get("contracts")
        raw_list = data if isinstance(data, list) else (data.get("contracts") if isinstance(data, dict) else []) or []
        contracts: list[dict[str, str]] = []
        for it in raw_list:
            if not isinstance(it, dict):
                continue
            cid = str(it.get("id") or it.get("contractId") or "").strip()
            if not cid:
                continue
            contracts.append(
                {
                    "id": cid,
                    "label": str(it.get("address") or it.get("label") or f"Contrat Veolia {cid}"),
                    "meter_id": str(it.get("meterSerial") or it.get("meterId") or ""),
                }
            )
        return contracts

    async def async_fetch_consumption(
        self, contract_id: str | None = None, days: int = 90
    ) -> dict[str, Any]:
        """Fetch Veolia daily consumption history."""
        cid = contract_id
        meter_id: str | None = None
        if not cid:
            contracts = await self.async_list_contracts()
            if contracts:
                cid = contracts[0]["id"]
                meter_id = contracts[0].get("meter_id") or None

        end_dt = datetime.now(timezone.utc).date()
        start_dt = end_dt - timedelta(days=days)
        data = await self._get(
            f"contracts/{cid}/consumption",
            params={"start": start_dt.isoformat(), "end": end_dt.isoformat(), "granularity": "day"},
        )
        rows = data if isinstance(data, list) else (data.get("consumptions") if isinstance(data, dict) else []) or []
        history: list[WaterDailyPoint] = []
        latest_index: float | None = None

        for r in rows:
            if not isinstance(r, dict):
                continue
            dt_str = str(r.get("date") or r.get("timestamp") or "")[:10]
            if not dt_str:
                continue
            liters = safe_float(r.get("liters"))
            if liters is None:
                m3 = safe_float(r.get("volume_m3") or r.get("value"))
                liters = m3 * 1000.0 if m3 is not None else 0.0
            idx = safe_float(r.get("index_m3") or r.get("index"))
            if idx is not None:
                latest_index = idx
            history.append(
                WaterDailyPoint(
                    date=dt_str,
                    liters=round(liters, 1),
                    index_m3=idx,
                    estimated=bool(r.get("estimated", False)),
                )
            )

        return {
            "contract_id": cid,
            "meter_id": meter_id,
            "index_m3": latest_index,
            "last_reading_date": history[-1].date if history else None,
            "price_per_m3": safe_float(data.get("price_per_m3") if isinstance(data, dict) else None),
            "history": sorted(history, key=lambda p: p.date),
        }
