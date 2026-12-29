"""SEDIF — L'Eau d'Île-de-France (Franciliane) Salesforce Aura driver (covers 95880)."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import json
import re
from typing import Any
from urllib.parse import urlencode

import aiohttp

from ..const import PROVIDER_SEDIF
from ..models import WaterDailyPoint
from .base import BaseWaterDriver, WaterAuthError, WaterDriverError, safe_float

BASE_URL = "https://connexion.leaudiledefrance.fr"
LOGIN_URL = f"{BASE_URL}/s/login/"
AURA_URL = f"{BASE_URL}/s/sfsites/aura"
LOGIN_APP = "siteforce:loginApp2"


class SedifDriver(BaseWaterDriver):
    """Async driver for L'Eau d'Île-de-France / Franciliane (connexion.leaudiledefrance.fr)."""

    provider = PROVIDER_SEDIF

    def __init__(
        self,
        session: aiohttp.ClientSession,
        username: str = "",
        password: str = "",
    ) -> None:
        super().__init__(session, username=username, password=password)
        self._fwuid: str | None = None
        self._app_markup: str | None = None
        self._csrf_token: str | None = None
        self._cookies: dict[str, str] = {}
        self._auth_lock = asyncio.Lock()

    async def _fetch_login_context(self) -> None:
        headers = {"User-Agent": "Mozilla/5.0", "Origin": BASE_URL}
        try:
            async with self._session.get(
                LOGIN_URL, headers=headers, timeout=aiohttp.ClientTimeout(total=15)
            ) as resp:
                for k, m in resp.cookies.items():
                    self._cookies[k] = m.value
                html = await resp.text()
        except Exception as err:
            raise WaterDriverError(f"SEDIF login page unreachable: {err}") from err

        fw_match = re.search(r'"fwuid"\s*:\s*"([^"]+)"', html)
        app_match = re.search(
            r'"APPLICATION@markup://siteforce:loginApp2"\s*:\s*"([^"]+)"', html
        )
        if not fw_match:
            raise WaterDriverError("SEDIF Aura fwuid not found on login page")
        self._fwuid = fw_match.group(1)
        self._app_markup = app_match.group(1) if app_match else "1"

    def _build_aura_context(self, app_name: str = LOGIN_APP) -> str:
        loaded = {f"APPLICATION@markup://{app_name}": self._app_markup or "1"}
        return json.dumps(
            {"mode": "PROD", "fwuid": self._fwuid or "", "app": app_name, "loaded": loaded}
        )

    async def _aura_call(
        self,
        message: dict[str, Any],
        page_uri: str = "/s/login/",
        app_name: str = LOGIN_APP,
        *,
        retry_auth: bool = True,
    ) -> dict[str, Any]:
        url = f"{AURA_URL}?aura.ApexAction.execute=1"
        body_encoded = urlencode(
            {
                "message": json.dumps(message),
                "aura.context": self._build_aura_context(app_name),
                "aura.pageURI": page_uri,
                "aura.token": self._csrf_token or "null",
            }
        )

        headers = {
            "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
            "Origin": BASE_URL,
            "Referer": f"{BASE_URL}{page_uri}",
            "User-Agent": "Mozilla/5.0",
        }
        try:
            async with self._session.post(
                url,
                data=body_encoded,
                headers=headers,
                cookies=self._cookies or None,
                timeout=aiohttp.ClientTimeout(total=20),
            ) as resp:
                for k, m in resp.cookies.items():
                    self._cookies[k] = m.value
                raw = await resp.text()
        except Exception as err:
            raise WaterDriverError(f"SEDIF Aura call failed: {err}") from err

        # Strip Salesforce anti-XSSI prefix while(1); or /*ERROR*/
        cleaned = re.sub(r"^\s*(?:while\(1\);|/\*ERROR\*/)", "", raw).strip()
        try:
            data: dict[str, Any] = json.loads(cleaned)
        except ValueError as err:
            raise WaterDriverError(f"SEDIF invalid JSON response: {err}") from err

        if data.get("exceptionEvent") and retry_auth and self._csrf_token:
            self._csrf_token = None
            await self.async_authenticate()
            return await self._aura_call(message, page_uri, app_name, retry_auth=False)

        return data

    async def async_authenticate(self) -> None:
        """Authenticate against connexion.leaudiledefrance.fr Aura portal."""
        if not self.username or not self.password:
            raise WaterAuthError("SEDIF email and password are required")

        async with self._auth_lock:
            await self._fetch_login_context()
            msg = {
                "actions": [
                    {
                        "id": "1;a",
                        "descriptor": "apex://LightningLoginFormController/ACTION$login",
                        "callingDescriptor": "UNKNOWN",
                        "params": {
                            "username": self.username,
                            "password": self.password,
                            "startUrl": "/s/",
                        },
                    }
                ]
            }
            resp = await self._aura_call(msg, page_uri="/s/login/", retry_auth=False)
            events = resp.get("events") or []
            redirect_url = None
            for ev in events:
                if isinstance(ev, dict):
                    url = ((ev.get("attributes") or {}).get("values") or {}).get("url")
                    if url:
                        redirect_url = str(url)
                        break

            if not redirect_url:
                actions = resp.get("actions") or []
                err_msg = ""
                if actions and isinstance(actions[0], dict):
                    err_msg = str(actions[0].get("returnValue") or actions[0].get("error") or "")
                raise WaterAuthError(f"SEDIF login rejected: {err_msg or 'invalid credentials'}")

            # Follow frontdoor redirect to capture authenticated session + CSRF token
            full_redir = redirect_url if redirect_url.startswith("http") else f"{BASE_URL}{redirect_url}"
            try:
                async with self._session.get(
                    full_redir,
                    cookies=self._cookies or None,
                    timeout=aiohttp.ClientTimeout(total=15),
                ) as r2:
                    for k, m in r2.cookies.items():
                        self._cookies[k] = m.value
                    page_html = await r2.text()
            except Exception as err:
                raise WaterDriverError(f"SEDIF redirect failed: {err}") from err

            csrf_m = re.search(r'"csrfToken"\s*:\s*"([^"]+)"', page_html) or re.search(
                r'"token"\s*:\s*"([^"]{20,})"', page_html
            )
            self._csrf_token = csrf_m.group(1) if csrf_m else "authenticated"

    async def _apex_execute(self, classname: str, method: str, params: dict[str, Any] | None = None) -> Any:
        if not self._csrf_token:
            await self.async_authenticate()

        msg = {
            "actions": [
                {
                    "id": "1;a",
                    "descriptor": "aura://ApexActionController/ACTION$execute",
                    "callingDescriptor": "UNKNOWN",
                    "params": {
                        "namespace": "",
                        "classname": classname,
                        "method": method,
                        "params": params or {},
                        "cacheable": False,
                        "isContinuation": False,
                    },
                }
            ]
        }
        res = await self._aura_call(msg, page_uri="/s/")
        actions = res.get("actions") or []
        if not actions or not isinstance(actions[0], dict):
            raise WaterDriverError(f"SEDIF empty response for {classname}.{method}")
        act = actions[0]
        if act.get("state") != "SUCCESS":
            raise WaterDriverError(f"SEDIF {classname}.{method} error: {act.get('error')}")
        rv = act.get("returnValue")
        if isinstance(rv, dict) and "returnValue" in rv:
            return rv["returnValue"]
        return rv

    async def async_list_contracts(self) -> list[dict[str, str]]:
        """List active SEDIF water contracts."""
        raw = await self._apex_execute("EC_ContractController", "getActiveContracts")
        items = raw if isinstance(raw, list) else ([raw] if isinstance(raw, dict) else [])
        contracts: list[dict[str, str]] = []
        for it in items:
            if not isinstance(it, dict):
                continue
            cid = str(it.get("id") or it.get("contractId") or it.get("Id") or "").strip()
            if not cid:
                continue
            meter = str(it.get("meterId") or it.get("numeroCompteur") or "").strip()
            label = str(it.get("label") or it.get("address") or f"Contrat SEDIF {cid[-6:]}")
            contracts.append({"id": cid, "label": label, "meter_id": meter})
        return contracts

    async def async_fetch_consumption(
        self, contract_id: str | None = None, days: int = 90
    ) -> dict[str, Any]:
        """Fetch SEDIF daily tele-reading history and latest meter index."""
        cid = contract_id
        meter_id: str | None = None
        if not cid:
            contracts = await self.async_list_contracts()
            if contracts:
                cid = contracts[0]["id"]
                meter_id = contracts[0].get("meter_id") or None

        end_dt = datetime.now(timezone.utc).date()
        start_dt = end_dt - timedelta(days=days)
        raw = await self._apex_execute(
            "EC_ConsumptionController",
            "getDailyConsumption",
            {
                "contractId": cid or "",
                "startDate": start_dt.isoformat(),
                "endDate": end_dt.isoformat(),
            },
        )

        rows = raw if isinstance(raw, list) else (raw.get("records") if isinstance(raw, dict) else []) or []
        history: list[WaterDailyPoint] = []
        latest_index: float | None = None

        for r in rows:
            if not isinstance(r, dict):
                continue
            dt_str = str(r.get("date") or r.get("readingDate") or "")[:10]
            if not dt_str:
                continue
            liters = safe_float(r.get("liters") if r.get("liters") is not None else r.get("volumeLiters"))
            if liters is None:
                raw_m3 = r.get("volumeM3") if r.get("volumeM3") is not None else r.get("consumption")
                m3_day = safe_float(raw_m3)
                liters = m3_day * 1000.0 if m3_day is not None else None
            idx_m3 = safe_float(r.get("indexM3") if r.get("indexM3") is not None else r.get("index"))
            if idx_m3 is not None:
                latest_index = idx_m3
            if liters is None:
                continue
            history.append(
                WaterDailyPoint(
                    date=dt_str,
                    liters=round(liters, 1),
                    index_m3=idx_m3,
                    estimated=bool(r.get("estimated", False)),
                )
            )

        return {
            "contract_id": cid,
            "meter_id": meter_id,
            "index_m3": latest_index,
            "last_reading_date": history[-1].date if history else None,
            "price_per_m3": safe_float(raw.get("pricePerM3") if isinstance(raw, dict) else None),
            "history": sorted(history, key=lambda p: p.date),
        }
