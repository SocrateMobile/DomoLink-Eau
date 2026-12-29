"""Saur (apib2c.azure.saurclient.fr) async driver."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import logging
from typing import Any
from urllib.parse import urlparse

import aiohttp

from ..const import PROVIDER_SAUR
from ..models import WaterDailyPoint
from .base import BaseWaterDriver, WaterAuthError, WaterDriverError, safe_float

_LOGGER = logging.getLogger(__name__)

BASE_SAUR = "https://apib2c.azure.saurclient.fr"
SAUR_DEFAULT_PORTAL = "mon-espace.saurclient.fr"

SAUR_PORTALS: dict[str, str] = {
    "mon-espace.saurclient.fr": "Saur France (mon-espace.saurclient.fr)",
    "mon-espace.saur-atlantic-eau.fr": "Saur Atlantic'eau — Loire-Atlantique (mon-espace.saur-atlantic-eau.fr)",
    "mon-espace.cise-reunion.re": "CISE Réunion — Saur (mon-espace.cise-reunion.re)",
    "mon-espace.saur-vendee.fr": "Saur Vendée (mon-espace.saur-vendee.fr)",
}


def normalize_saur_portal(portal: str | None) -> str:
    """Normalize a Saur portal URL or hostname to a clean lowercase host."""
    raw = (portal or "").strip()
    if not raw:
        return SAUR_DEFAULT_PORTAL
    if "://" in raw:
        parsed = urlparse(raw)
        host = (parsed.hostname or "").strip().lower()
    else:
        host = raw.split("/", 1)[0].strip().lower()
    return host or SAUR_DEFAULT_PORTAL


def resolve_saur_portal(
    postal_code: str = "",
    distributor_raw: str = "",
    network_name: str = "",
) -> str:
    """Auto-select the regional Saur customer portal from postal code / Hub'Eau metadata."""
    cp = "".join(ch for ch in str(postal_code or "") if ch.isdigit())
    hint = f"{distributor_raw} {network_name}".lower()
    if cp.startswith("44") or "atlantic" in hint or "machecoul" in hint or "retz" in hint:
        return "mon-espace.saur-atlantic-eau.fr"
    if cp.startswith("974") or "cise" in hint or "reunion" in hint or "réunion" in hint:
        return "mon-espace.cise-reunion.re"
    if cp.startswith("85") or "vendee" in hint or "vendée" in hint:
        return "mon-espace.saur-vendee.fr"
    return SAUR_DEFAULT_PORTAL


class SaurDriver(BaseWaterDriver):
    """Async driver for Saur customer portal B2C API (France & regional portals)."""

    provider = PROVIDER_SAUR

    def __init__(
        self,
        session: aiohttp.ClientSession,
        username: str = "",
        password: str = "",
        portal_url: str = "",
    ) -> None:
        super().__init__(session, username=username, password=password)
        self.portal = normalize_saur_portal(portal_url)
        self._access_token: str | None = None
        self._default_section_id: str | None = None
        self._auth_lock = asyncio.Lock()

    @property
    def _origin(self) -> str:
        return f"https://{self.portal}"

    async def async_authenticate(self) -> None:
        """Authenticate against POST /admin/v2/auth."""
        if not self.username or not self.password:
            raise WaterAuthError("Saur email and password are required")

        async with self._auth_lock:
            headers = {
                "Origin": self._origin,
                "Referer": f"{self._origin}/",
                "Accept": "application/json",
            }
            payload = {
                "username": self.username.strip(),
                "password": self.password,
                "client_id": "frontjs-client",
                "grant_type": "password",
                "scope": "api-scope",
                "isRecaptchaV3": False,
                "captchaToken": False,
            }
            try:
                async with self._session.post(
                    f"{BASE_SAUR}/admin/v2/auth",
                    json=payload,
                    headers=headers,
                    timeout=aiohttp.ClientTimeout(total=15),
                ) as resp:
                    if resp.status in (401, 403):
                        raise WaterAuthError("Saur rejected email or password")
                    if resp.status >= 400:
                        raise WaterDriverError(f"Saur auth HTTP {resp.status}")
                    data = await resp.json(content_type=None)
            except (WaterAuthError, WaterDriverError):
                raise
            except Exception as err:
                raise WaterDriverError(f"Saur auth failed: {err}") from err

            tok = str(((data or {}).get("token") or {}).get("access_token") or "")
            if not tok:
                raise WaterAuthError("Saur auth response missing access_token")
            self._access_token = tok
            sec_id = (data or {}).get("defaultSectionId")
            if sec_id:
                self._default_section_id = str(sec_id)

    async def _get(self, path: str, *, retry_auth: bool = True) -> Any:
        if not self._access_token:
            await self.async_authenticate()

        headers = {
            "Authorization": f"Bearer {self._access_token}",
            "Origin": self._origin,
            "Referer": f"{self._origin}/",
            "Accept": "application/json",
        }
        try:
            async with self._session.get(
                f"{BASE_SAUR}/{path.lstrip('/')}",
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                if resp.status == 401 and retry_auth:
                    self._access_token = None
                    await self.async_authenticate()
                    return await self._get(path, retry_auth=False)
                if resp.status in (401, 403):
                    raise WaterAuthError(f"Saur unauthorized on {path}")
                if resp.status >= 400:
                    raise WaterDriverError(f"Saur HTTP {resp.status} on {path}")
                return await resp.json(content_type=None)
        except (WaterAuthError, WaterDriverError):
            raise
        except Exception as err:
            raise WaterDriverError(f"Saur request error on {path}: {err}") from err

    async def _post(
        self,
        path: str,
        payload: dict[str, Any],
        *,
        retry_auth: bool = True,
    ) -> Any:
        if not self._access_token:
            await self.async_authenticate()

        headers = {
            "Authorization": f"Bearer {self._access_token}",
            "Origin": self._origin,
            "Referer": f"{self._origin}/",
            "Accept": "application/json",
        }
        try:
            async with self._session.post(
                f"{BASE_SAUR}/{path.lstrip('/')}",
                json=payload,
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                if resp.status == 401 and retry_auth:
                    self._access_token = None
                    await self.async_authenticate()
                    return await self._post(path, payload, retry_auth=False)
                if resp.status in (401, 403):
                    raise WaterAuthError(f"Saur unauthorized on POST {path}")
                if resp.status >= 400:
                    raise WaterDriverError(f"Saur HTTP {resp.status} on POST {path}")
                return await resp.json(content_type=None)
        except (WaterAuthError, WaterDriverError):
            raise
        except Exception as err:
            raise WaterDriverError(f"Saur POST error on {path}: {err}") from err

    async def async_list_contracts(self) -> list[dict[str, str]]:
        """List Saur section_subscription contracts."""
        if not self._access_token:
            await self.async_authenticate()
        if self._default_section_id:
            return [
                {
                    "id": self._default_section_id,
                    "label": f"Contrat Saur {self._default_section_id}",
                    "meter_id": self._default_section_id,
                }
            ]
        data = await self._get("deli/section_subscriptions")
        items = data if isinstance(data, list) else (data.get("items") if isinstance(data, dict) else []) or []
        out: list[dict[str, str]] = []
        for it in items:
            if isinstance(it, dict) and it.get("id"):
                sid = str(it["id"])
                out.append({"id": sid, "label": str(it.get("label") or f"Contrat Saur {sid}"), "meter_id": sid})
        return out

    async def async_fetch_consumption(
        self, contract_id: str | None = None, days: int = 90
    ) -> dict[str, Any]:
        """Fetch Saur daily/weekly consumption and last known index."""
        sec_id = contract_id or self._default_section_id
        if not sec_id:
            contracts = await self.async_list_contracts()
            if contracts:
                sec_id = contracts[0]["id"]
        if not sec_id:
            raise WaterDriverError("Saur section_subscription ID not found")

        end_dt = datetime.now(timezone.utc).date()
        start_dt = end_dt - timedelta(days=days)
        prev_month_dt = (end_dt.replace(day=1) - timedelta(days=1))
        data: Any = None
        rows: list[Any] = []
        latest_index: float | None = None

        def _find_index_recursive(obj: Any, depth: int = 0) -> float | None:
            if depth > 4 or obj is None:
                return None
            if isinstance(obj, dict):
                for ik in (
                    "lastMeterIndexValue",
                    "lastIndex",
                    "meterIndex",
                    "lastReadingIndex",
                    "currentIndex",
                    "indexValue",
                    "index",
                ):
                    if obj.get(ik) is not None and not isinstance(obj.get(ik), (dict, list, bool)):
                        val = safe_float(obj.get(ik))
                        if val is not None and val >= 0:
                            return val
                for v in obj.values():
                    if isinstance(v, (dict, list)):
                        found = _find_index_recursive(v, depth + 1)
                        if found is not None:
                            return found
            elif isinstance(obj, list):
                for item in obj:
                    found = _find_index_recursive(item, depth + 1)
                    if found is not None:
                        return found
            return None

        def _extract_rows(payload: Any) -> tuple[list[Any], float | None]:
            found_rows: list[Any] = []
            found_idx = _find_index_recursive(payload)
            if isinstance(payload, dict):
                for key in ("consumptions", "data", "items", "readings", "meterReadings"):
                    val = payload.get(key)
                    if isinstance(val, list) and val:
                        found_rows = val
                        break
            elif isinstance(payload, list):
                if payload and isinstance(payload[0], dict) and "consumptions" in payload[0]:
                    for blk in payload:
                        if isinstance(blk, dict):
                            c_list = blk.get("consumptions")
                            if isinstance(c_list, list):
                                found_rows.extend(c_list)
                else:
                    found_rows = payload
            return found_rows, found_idx

        # 1. Official Saur widget endpoint: POST /deli/section_subscriptions/consumptions/monthly
        # Uses _post() with automatic 401 token refresh & retry
        for target_dt in (prev_month_dt, end_dt):
            try:
                post_data = await self._post(
                    "deli/section_subscriptions/consumptions/monthly",
                    {
                        "sectionSubscriptionIds": [sec_id],
                        "year": target_dt.year,
                        "month": target_dt.month,
                        "day": target_dt.day,
                    },
                )
                c_rows, c_idx = _extract_rows(post_data)
                if c_idx is not None and latest_index is None:
                    latest_index = c_idx
                if c_rows:
                    data = post_data
                    rows.extend(c_rows)
            except WaterDriverError as err:
                _LOGGER.debug("Saur POST monthly (%s-%s) skipped: %s", target_dt.year, target_dt.month, err)

        # 2. Fallback to GET endpoints (weekly, monthly, yearly, bare consumptions)
        if not rows:
            get_candidates = (
                f"deli/section_subscription/{sec_id}/consumptions/monthly?year={end_dt.year}&month={end_dt.month}",
                f"deli/section_subscription/{sec_id}/consumptions/weekly?year={end_dt.year}&month={end_dt.month}&day={end_dt.day}",
                f"deli/section_subscription/{sec_id}/consumptions/weekly?startDate={start_dt.isoformat()}&endDate={end_dt.isoformat()}",
                f"deli/section_subscription/{sec_id}/consumptions/yearly?year={end_dt.year}",
                f"deli/section_subscription/{sec_id}/consumptions",
            )
            for path in get_candidates:
                try:
                    cand = await self._get(path)
                    c_rows, c_idx = _extract_rows(cand)
                    if c_idx is not None and latest_index is None:
                        latest_index = c_idx
                    if c_rows:
                        data = cand
                        rows = c_rows
                        break
                except WaterDriverError as err:
                    _LOGGER.debug("Saur GET %s skipped: %s", path, err)

        # 3. Fetch official meter index from /meter_indexes/last (confirmed on Saur B2C API) + fallbacks
        if latest_index is None:
            for meta_path in (
                f"deli/section_subscriptions/{sec_id}/meter_indexes/last",
                f"deli/section_subscriptions/{sec_id}/delivery_points",
                f"deli/section_subscriptions/{sec_id}/meters",
                f"deli/section_subscription/{sec_id}/meter_readings",
                f"deli/section_subscriptions/{sec_id}",
                f"deli/section_subscription/{sec_id}",
            ):
                try:
                    m_data = await self._get(meta_path)
                    m_idx = _find_index_recursive(m_data)
                    if m_idx is not None:
                        latest_index = m_idx
                        break
                except WaterDriverError:
                    continue

        by_date: dict[str, WaterDailyPoint] = {}
        if latest_index is None and isinstance(data, dict):
            latest_index = safe_float(
                data.get("lastMeterIndexValue")
                if data.get("lastMeterIndexValue") is not None
                else data.get("lastIndex")
            )

        today_iso = end_dt.isoformat()
        for r in rows:
            if not isinstance(r, dict):
                continue
            dt_str = str(
                r.get("startDate")
                or r.get("date")
                or r.get("consumptionDate")
                or r.get("readingDate")
                or r.get("endDate")
                or ""
            )[:10]
            if not dt_str or dt_str > today_iso:
                continue

            # Official Saur Consumption model: realConsumptionValue / value / estimateConsumptionValue (in m³)
            raw_m3 = None
            for mk in ("realConsumptionValue", "value", "volume", "consumption", "estimateConsumptionValue"):
                if r.get(mk) is not None:
                    cand_val = safe_float(r.get(mk))
                    if cand_val is not None:
                        raw_m3 = cand_val
                        if cand_val > 0 or mk in ("realConsumptionValue", "value"):
                            break

            raw_liters = safe_float(r.get("liters"))
            if raw_m3 is None and raw_liters is None:
                continue
            liters = raw_liters if raw_liters is not None else (raw_m3 * 1000.0)
            idx = safe_float(r.get("index") if r.get("index") is not None else r.get("meterIndex"))
            if idx is not None:
                latest_index = idx
            by_date[dt_str] = WaterDailyPoint(
                date=dt_str,
                liters=round(max(0.0, liters), 1),
                index_m3=idx,
            )

        history = sorted(by_date.values(), key=lambda p: p.date)
        # Drop trailing zero-only placeholder days that Saur emits for today/yesterday before télérelève arrives
        while len(history) > 1 and history[-1].liters == 0.0 and history[-1].index_m3 is None:
            history.pop()

        # For annual-reading meters (no daily télérelève), fetch yearly bar totals (e.g. 2024/2025/2026)
        year_m3_fallback: float | None = None
        if not history or all(p.liters == 0.0 for p in history):
            yearly_rows: list[Any] = []
            try:
                y_data = await self._post(
                    "deli/section_subscriptions/consumptions/yearly",
                    {"sectionSubscriptionIds": [sec_id], "year": end_dt.year},
                )
                y_rows, y_idx = _extract_rows(y_data)
                if y_idx is not None and latest_index is None:
                    latest_index = y_idx
                yearly_rows = y_rows
            except WaterDriverError as err:
                _LOGGER.debug("Saur POST yearly skipped: %s", err)

            if not yearly_rows:
                for y_path in (
                    f"deli/section_subscription/{sec_id}/consumptions/yearly",
                    f"deli/section_subscription/{sec_id}/consumptions/yearly?year={end_dt.year}",
                ):
                    try:
                        y_data = await self._get(y_path)
                        y_rows, y_idx = _extract_rows(y_data)
                        if y_idx is not None and latest_index is None:
                            latest_index = y_idx
                        if y_rows:
                            yearly_rows = y_rows
                            break
                    except WaterDriverError:
                        continue

            cur_year = str(end_dt.year)
            for yr in yearly_rows:
                if not isinstance(yr, dict):
                    continue
                y_dt = str(yr.get("startDate") or yr.get("date") or yr.get("year") or "")[:4]
                if y_dt == cur_year:
                    for mk in ("realConsumptionValue", "value", "volume", "consumption", "estimateConsumptionValue"):
                        if yr.get(mk) is not None:
                            val = safe_float(yr.get(mk))
                            if val is not None and val > 0:
                                year_m3_fallback = round(val, 3)
                                break
                if year_m3_fallback is not None:
                    break

        if not history and latest_index is None and year_m3_fallback is None:
            _LOGGER.warning(
                "Saur (%s, contrat %s) : authentification OK mais aucune donnée de consommation retournée.",
                self.portal,
                sec_id,
            )

        return {
            "contract_id": sec_id,
            "meter_id": sec_id,
            "index_m3": latest_index,
            "last_reading_date": history[-1].date if history else None,
            "year_m3": year_m3_fallback,
            "price_per_m3": None,
            "history": sorted(history, key=lambda p: p.date),
        }
