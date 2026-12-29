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
        """Log into toutsurmoneau.fr with CSRF token and verify positive authentication."""
        if not self.username or not self.password:
            raise WaterAuthError("Tout Sur Mon Eau email and password are required")

        login_url = f"{SUEZ_BASE}/mon-compte-en-ligne/je-me-connecte"
        async with self._auth_lock:
            self._authenticated = False
            try:
                # 1. Fetch login page to obtain session cookies and CSRF token
                csrf_field: str | None = None
                csrf_value: str | None = None
                async with self._session.get(
                    login_url,
                    timeout=aiohttp.ClientTimeout(total=15),
                ) as get_resp:
                    for k, m in get_resp.cookies.items():
                        self._cookies[k] = m.value
                    if get_resp.status >= 400:
                        raise WaterDriverError(f"Suez login page HTTP {get_resp.status}")
                    login_html = await get_resp.text()
                    m_csrf = re.search(
                        r'<input[^>]*name=["\']([^"\']*(?:csrf|_token)[^"\']*)["\'][^>]*value=["\']([^"\']+)["\']',
                        login_html,
                        re.IGNORECASE,
                    ) or re.search(
                        r'<input[^>]*value=["\']([^"\']+)["\'][^>]*name=["\']([^"\']*(?:csrf|_token)[^"\']*)["\']',
                        login_html,
                        re.IGNORECASE,
                    )
                    if m_csrf:
                        g1, g2 = m_csrf.group(1), m_csrf.group(2)
                        if "csrf" in g1.lower() or "token" in g1.lower():
                            csrf_field, csrf_value = g1, g2
                        else:
                            csrf_field, csrf_value = g2, g1

                payload: dict[str, str] = {
                    "_username": self.username,
                    "_password": self.password,
                }
                if csrf_field and csrf_value:
                    payload[csrf_field] = csrf_value

                # 2. Submit credentials with CSRF token
                async with self._session.post(
                    login_url,
                    data=payload,
                    cookies=self._cookies or None,
                    timeout=aiohttp.ClientTimeout(total=15),
                ) as resp:
                    for k, m in resp.cookies.items():
                        self._cookies[k] = m.value
                    if resp.status in (401, 403):
                        raise WaterAuthError("Tout Sur Mon Eau rejected credentials")
                    if resp.status >= 400:
                        raise WaterDriverError(f"Suez login HTTP {resp.status}")
                    text = await resp.text()
                    text_low = text.lower()
                    final_url = str(getattr(resp, "url", "") or "").lower()

                    if (
                        "identifiant ou mot de passe incorrect" in text_low
                        or "erreur d'authentification" in text_low
                        or "invalid credentials" in text_low
                    ):
                        raise WaterAuthError("Tout Sur Mon Eau rejected credentials")

                    still_on_login = (
                        "je-me-connecte" in final_url
                        and ('name="_password"' in text_low or 'type="password"' in text_low)
                    )
                    positive_markers = (
                        "deconnexion",
                        "déconnexion",
                        "se-deconnecter",
                        "tableau-de-bord",
                        "historique-de-consommation",
                        "id_pds",
                        "mon-compte-en-ligne/accueil",
                    )
                    redirected_to_account = (
                        "mon-compte-en-ligne" in final_url
                        and "je-me-connecte" not in final_url
                    )
                    has_positive_sign = redirected_to_account or any(
                        marker in text_low for marker in positive_markers
                    )
                    if still_on_login or not has_positive_sign:
                        raise WaterAuthError(
                            "Tout Sur Mon Eau login failed (no authenticated session confirmed)"
                        )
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

        # Build list of every (year, month) from start_dt up to today (inclusive)
        months: list[tuple[int, int]] = []
        y, m = start_dt.year, start_dt.month
        while (y, m) <= (end_dt.year, end_dt.month):
            months.append((y, m))
            if m == 12:
                y, m = y + 1, 1
            else:
                m += 1

        by_date: dict[str, WaterDailyPoint] = {}
        last_err: Exception | None = None
        any_month_ok = False

        for year, month in months:
            try:
                data = await self._get_json(
                    f"mon-compte-en-ligne/statJournaliere/{year}/{month}/{pds}"
                )
            except WaterAuthError:
                raise
            except WaterDriverError as err:
                last_err = err
                continue
            any_month_ok = True

            # Support both list-of-arrays [[date, m3, index], ...] and dict-of-records
            raw_rows = data if isinstance(data, list) else (data.get("data") if isinstance(data, dict) else []) or []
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
                by_date[dt_str] = WaterDailyPoint(
                    date=dt_str,
                    liters=round(m3_val * 1000.0, 1),
                    index_m3=idx_val,
                )

        if not any_month_ok and last_err is not None:
            raise last_err

        history = sorted(by_date.values(), key=lambda p: p.date)
        latest_index: float | None = None
        for pt in history:
            if pt.index_m3 is not None:
                latest_index = pt.index_m3

        return {
            "contract_id": pds,
            "meter_id": pds,
            "index_m3": latest_index,
            "last_reading_date": history[-1].date if history else None,
            "price_per_m3": None,
            "history": history,
        }
