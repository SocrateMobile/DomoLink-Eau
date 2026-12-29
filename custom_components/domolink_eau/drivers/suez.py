"""Suez — Tout Sur Mon Eau (toutsurmoneau.fr) async driver."""
from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta, timezone
import re
from typing import Any

import aiohttp

from ..const import PROVIDER_SUEZ
from ..models import WaterDailyPoint
from .base import BaseWaterDriver, WaterAuthError, WaterDriverError, safe_float

SUEZ_BASE = "https://www.toutsurmoneau.fr"
SUEZ_LOGIN_PATH = "/mon-compte-en-ligne/je-me-connecte"
SUEZ_METERS_PATH = "/public-api/cel-consumption/meters-list"
SUEZ_TELEMETRY_PATH = "/public-api/cel-consumption/telemetry"


def extract_suez_csrf_token(html: str) -> str | None:
    """Extract the Suez login CSRF token from escaped or plain JSON in the login page."""
    m_escaped = re.search(
        r'csrfToken\\u0022\\u003A\\u0022(.*?)\\u0022',
        html,
    )
    if m_escaped:
        token = m_escaped.group(1).encode("utf-8").decode("unicode_escape").strip()
        if token:
            return token

    m_plain = re.search(r'"csrfToken"\s*:\s*"([^"]+)"', html)
    if m_plain:
        token = m_plain.group(1).strip()
        if token:
            return token

    return None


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

        login_url = f"{SUEZ_BASE}{SUEZ_LOGIN_PATH}"
        async with self._auth_lock:
            self._authenticated = False
            try:
                # 1. Fetch login page to obtain session cookies and CSRF token
                async with self._session.get(
                    login_url,
                    timeout=aiohttp.ClientTimeout(total=15),
                ) as get_resp:
                    for k, m in getattr(get_resp, "cookies", {}).items():
                        self._cookies[k] = m.value
                    if get_resp.status >= 400:
                        raise WaterDriverError(f"Suez login page HTTP {get_resp.status}")
                    login_html = await get_resp.text()
                    csrf_token = extract_suez_csrf_token(login_html)

                if not csrf_token:
                    raise WaterDriverError("Suez CSRF token not found on login page")

                payload: dict[str, str] = {
                    "_csrf_token": csrf_token,
                    "tsme_user_login[_username]": self.username,
                    "tsme_user_login[_password]": self.password,
                }

                # 2. Submit credentials with CSRF token
                async with self._session.post(
                    login_url,
                    data=payload,
                    cookies=self._cookies or None,
                    timeout=aiohttp.ClientTimeout(total=15),
                ) as resp:
                    for k, m in getattr(resp, "cookies", {}).items():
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

                    has_ezsessid = "eZSESSID" in self._cookies
                    if not has_ezsessid:
                        jar = getattr(self._session, "cookie_jar", None)
                        resp_url = getattr(resp, "url", None)
                        if jar is not None and resp_url is not None and hasattr(resp_url, "origin"):
                            try:
                                has_ezsessid = jar.filter_cookies(resp_url.origin()).get("eZSESSID") is not None
                            except Exception:
                                has_ezsessid = False

                    still_on_login = (
                        "je-me-connecte" in final_url
                        and (
                            "tsme_user_login" in text_low
                            or 'name="_password"' in text_low
                            or 'type="password"' in text_low
                        )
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
                    has_positive_sign = (
                        has_ezsessid
                        or redirected_to_account
                        or any(marker in text_low for marker in positive_markers)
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

    def _is_login_redirect(self, resp: Any) -> bool:
        """Return True if the response redirected to or landed on the Suez login page."""
        headers = getattr(resp, "headers", None) or {}
        location = str(headers.get("Location") or headers.get("location") or "").lower()
        final_url = str(getattr(resp, "url", "") or "").lower()
        if 300 <= getattr(resp, "status", 200) < 400 and "je-me-connecte" in location:
            return True
        return "je-me-connecte" in final_url

    async def _get_json(
        self,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        retry_auth: bool = True,
    ) -> Any:
        if not self._authenticated:
            await self.async_authenticate()

        url = f"{SUEZ_BASE}/{path.lstrip('/')}"
        try:
            async with self._session.get(
                url,
                params=params,
                cookies=self._cookies or None,
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                if resp.status in (401, 403) or self._is_login_redirect(resp):
                    if retry_auth:
                        self._authenticated = False
                        await self.async_authenticate()
                        return await self._get_json(path, params=params, retry_auth=False)
                    raise WaterAuthError("Tout Sur Mon Eau session expired")
                if resp.status == 204:
                    return None
                if resp.status >= 400:
                    raise WaterDriverError(f"Suez HTTP {resp.status} on {path}")
                return await resp.json(content_type=None)
        except (WaterAuthError, WaterDriverError):
            raise
        except Exception as err:
            raise WaterDriverError(f"Suez request error on {path}: {err}") from err

    async def async_list_contracts(self) -> list[dict[str, str]]:
        """Discover PDS meter IDs on the Suez account via public API (with HTML fallback)."""
        if not self._authenticated:
            await self.async_authenticate()

        ids: set[str] = set()
        try:
            meters_payload = await self._get_json(SUEZ_METERS_PATH)
            if isinstance(meters_payload, dict):
                content = meters_payload.get("content") or {}
                clients = content.get("clientCompteursPro") if isinstance(content, dict) else []
                for client in clients or []:
                    if not isinstance(client, dict):
                        continue
                    for meter in client.get("compteursPro") or []:
                        if isinstance(meter, dict) and meter.get("idPDS"):
                            ids.add(str(meter["idPDS"]).strip())
        except WaterAuthError:
            raise
        except WaterDriverError:
            pass

        if not ids:
            for attempt in range(2):
                try:
                    async with self._session.get(
                        f"{SUEZ_BASE}/mon-compte-en-ligne/historique-de-consommation-tr",
                        cookies=self._cookies or None,
                        timeout=aiohttp.ClientTimeout(total=15),
                    ) as resp:
                        if (resp.status in (401, 403) or self._is_login_redirect(resp)) and attempt == 0:
                            self._authenticated = False
                            await self.async_authenticate()
                            continue
                        html = await resp.text()
                        ids.update(re.findall(r"id_PDS[=:\"'\s]+(\d{8,12})", html))
                        break
                except WaterAuthError:
                    raise
                except Exception as err:
                    raise WaterDriverError(f"Suez contract discovery failed: {err}") from err

        return [
            {"id": pds, "label": f"Compteur PDS {pds}", "meter_id": pds}
            for pds in sorted(ids)
        ]

    @staticmethod
    def _next_month_start(year: int, month: int) -> date:
        if month == 12:
            return date(year + 1, 1, 1)
        return date(year, month + 1, 1)

    async def async_fetch_consumption(
        self, contract_id: str | None = None, days: int = 90
    ) -> dict[str, Any]:
        """Fetch Suez daily consumption series via /public-api/cel-consumption/telemetry."""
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
            month_start = date(year, month, 1)
            month_end = min(end_dt, self._next_month_start(year, month) - timedelta(days=1))
            data: Any = None
            try:
                data = await self._get_json(
                    SUEZ_TELEMETRY_PATH,
                    params={
                        "id_PDS": pds,
                        "mode": "daily",
                        "start_date": month_start.isoformat(),
                        "end_date": month_end.isoformat(),
                    },
                )
            except WaterAuthError:
                raise
            except WaterDriverError as err:
                last_err = err
                # Fallback to legacy statJournaliere endpoint if telemetry endpoint is unavailable
                try:
                    data = await self._get_json(
                        f"mon-compte-en-ligne/statJournaliere/{year}/{month}/{pds}"
                    )
                except WaterAuthError:
                    raise
                except WaterDriverError as legacy_err:
                    last_err = legacy_err
                    continue

            any_month_ok = True
            if not data:
                continue

            if isinstance(data, dict) and str(data.get("code") or "") == "02":
                continue

            # Parse telemetry response {"content": {"measures": [...]}} or legacy list/dict
            raw_rows: list[Any] = []
            if isinstance(data, dict):
                content = data.get("content")
                if isinstance(content, dict) and isinstance(content.get("measures"), list):
                    raw_rows = content["measures"]
                elif isinstance(data.get("data"), list):
                    raw_rows = data["data"]
            elif isinstance(data, list):
                raw_rows = data

            for row in raw_rows:
                if isinstance(row, dict):
                    dt_str = str(row.get("date") or "")[:10]
                    raw_vol = row.get("volume") if row.get("volume") is not None else row.get("m3")
                    m3_val = safe_float(raw_vol)
                    idx_val = safe_float(row.get("index"))
                elif isinstance(row, list) and len(row) >= 2:
                    dt_str = str(row[0])[:10]
                    m3_val = safe_float(row[1])
                    idx_val = safe_float(row[2]) if len(row) >= 3 else None
                else:
                    continue

                if not dt_str or m3_val is None:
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
