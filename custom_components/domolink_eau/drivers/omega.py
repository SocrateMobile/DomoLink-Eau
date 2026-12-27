"""JVS-Mairistem OMEGA Portail Abonnés driver (Eaureca Carcassonne Agglo & municipal utilities)."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlparse

import aiohttp

from ..const import PROVIDER_OMEGA
from ..models import WaterDailyPoint
from .base import BaseWaterDriver, WaterAuthError, WaterDriverError, safe_float

OMEGA_DEFAULT_PORTAL = "eaureca.carcassonne-agglo.fr"

OMEGA_PORTALS: dict[str, str] = {
    "eaureca.carcassonne-agglo.fr": "Eaureca — Carcassonne Agglo (eaureca.carcassonne-agglo.fr)",
}

_JSONAPI_HEADERS = {
    "Content-Type": "application/vnd.api+json",
    "Accept": "application/vnd.api+json",
    "Cache-Control": "no-cache",
}


def normalize_omega_portal(portal: str | None) -> str:
    """Normalize an OMEGA portal URL or hostname to a clean lowercase host."""
    raw = (portal or "").strip()
    if not raw:
        return OMEGA_DEFAULT_PORTAL
    if "://" in raw:
        parsed = urlparse(raw)
        host = (parsed.hostname or "").strip().lower()
    else:
        host = raw.split("/", 1)[0].strip().lower()
    return host or OMEGA_DEFAULT_PORTAL


def resolve_omega_portal(
    postal_code: str = "",
    distributor_raw: str = "",
    network_name: str = "",
) -> str:
    """Resolve default OMEGA portal hostname for a commune."""
    hint = f"{distributor_raw} {network_name}".lower()
    cp = "".join(ch for ch in str(postal_code or "") if ch.isdigit())
    if cp.startswith("11") or "carcassonne" in hint or "eaureca" in hint:
        return "eaureca.carcassonne-agglo.fr"
    return OMEGA_DEFAULT_PORTAL


class OmegaDriver(BaseWaterDriver):
    """Async driver for JVS-Mairistem OMEGA Portail Abonnés (/api/v1/iclients/*)."""

    provider = PROVIDER_OMEGA

    def __init__(
        self,
        session: aiohttp.ClientSession,
        username: str = "",
        password: str = "",
        portal_url: str = "",
    ) -> None:
        super().__init__(session, username=username, password=password)
        self.portal = normalize_omega_portal(portal_url)
        self._auth_header: str | None = None
        self._app_id: str | None = None
        self._user_id: str | None = None
        self._cached_contracts: list[dict[str, str]] = []
        self._auth_lock = asyncio.Lock()

    @property
    def api_base(self) -> str:
        return f"https://{self.portal}/api"

    def _headers(self, with_auth: bool = True) -> dict[str, str]:
        h = dict(_JSONAPI_HEADERS)
        h["Origin"] = f"https://{self.portal}"
        h["Referer"] = f"https://{self.portal}/"
        if with_auth and self._auth_header:
            h["Authorization"] = self._auth_header
        if with_auth and self._app_id:
            h["App-Id"] = self._app_id
        return h

    def _extract_contracts_from_jsonapi(self, payload: Any) -> list[dict[str, str]]:
        """Extract contract IDs and labels from a JSON:API response (data or included)."""
        if not isinstance(payload, dict):
            return []
        out: list[dict[str, str]] = []
        seen: set[str] = set()

        def _add(cid: str, label: str = "", meter: str = "") -> None:
            clean = str(cid or "").strip()
            if not clean or clean in seen:
                return
            seen.add(clean)
            out.append(
                {
                    "id": clean,
                    "label": label.strip() or f"Contrat {clean}",
                    "meter_id": meter.strip() or clean,
                }
            )

        items: list[dict[str, Any]] = []
        for bucket in (payload.get("included"), payload.get("data")):
            if isinstance(bucket, list):
                items.extend(x for x in bucket if isinstance(x, dict))
            elif isinstance(bucket, dict):
                items.append(bucket)

        for item in items:
            itype = str(item.get("type") or "").lower()
            attrs = item.get("attributes") if isinstance(item.get("attributes"), dict) else {}
            if "contrat" in itype:
                cid = str(item.get("id") or attrs.get("contrat_id") or attrs.get("id") or "")
                ref = str(attrs.get("reference") or attrs.get("num_contrat") or attrs.get("numero") or cid)
                addr = str(attrs.get("adresse") or attrs.get("libelle") or "").strip()
                meter = str(attrs.get("compteur_num") or attrs.get("num_compteur") or cid)
                lbl = f"Contrat {ref}" + (f" — {addr}" if addr else "")
                _add(cid, lbl, meter)
            rels = item.get("relationships") if isinstance(item.get("relationships"), dict) else {}
            for rel_k, rel_v in rels.items():
                if "contrat" not in str(rel_k).lower() or not isinstance(rel_v, dict):
                    continue
                rdata = rel_v.get("data")
                if isinstance(rdata, list):
                    for r in rdata:
                        if isinstance(r, dict) and r.get("id"):
                            _add(str(r["id"]))
                elif isinstance(rdata, dict) and rdata.get("id"):
                    _add(str(rdata["id"]))

        return out

    async def async_authenticate(self) -> None:
        """Sign in against POST /api/v1/iclients/signin (JSON:API POICL_Signin)."""
        if not self.username or not self.password:
            raise WaterAuthError("OMEGA email and password are required")

        async with self._auth_lock:
            body = {
                "data": {
                    "type": "POICL_Signin",
                    "attributes": {
                        "login": self.username,
                        "password": self.password,
                    },
                }
            }
            try:
                async with self._session.post(
                    f"{self.api_base}/v1/iclients/signin",
                    json=body,
                    headers=self._headers(with_auth=False),
                    timeout=aiohttp.ClientTimeout(total=15),
                ) as resp:
                    if resp.status in (401, 403):
                        raise WaterAuthError("OMEGA portal rejected email or password")
                    if resp.status >= 400:
                        raise WaterDriverError(f"OMEGA auth HTTP {resp.status}")
                    auth_hdr = resp.headers.get("Authorization") or resp.headers.get("authorization")
                    app_id = resp.headers.get("App-Id") or resp.headers.get("app-id")
                    data = await resp.json(content_type=None)
            except (WaterAuthError, WaterDriverError):
                raise
            except Exception as err:
                raise WaterDriverError(f"OMEGA auth failed: {err}") from err

            if not auth_hdr:
                # Some portals return token inside JSON:API attributes (POICL_UserToken)
                d_obj = data.get("data") if isinstance(data, dict) else None
                attrs = d_obj.get("attributes") if isinstance(d_obj, dict) else {}
                tok = str((attrs or {}).get("utok_token") or (attrs or {}).get("token") or "")
                if tok:
                    auth_hdr = tok if tok.lower().startswith("bearer ") else f"Bearer {tok}"

            if not auth_hdr:
                raise WaterAuthError("OMEGA signin succeeded without Authorization token")

            self._auth_header = auth_hdr
            if app_id:
                self._app_id = app_id

            if isinstance(data, dict):
                d_obj = data.get("data")
                if isinstance(d_obj, dict) and d_obj.get("id"):
                    self._user_id = str(d_obj["id"])
                contracts = self._extract_contracts_from_jsonapi(data)
                if contracts:
                    self._cached_contracts = contracts

    async def _get(self, path: str, *, retry_auth: bool = True) -> Any:
        if not self._auth_header:
            await self.async_authenticate()

        url = f"{self.api_base}/{path.lstrip('/')}"
        try:
            async with self._session.get(
                url,
                headers=self._headers(with_auth=True),
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                if resp.status == 401 and retry_auth:
                    self._auth_header = None
                    await self.async_authenticate()
                    return await self._get(path, retry_auth=False)
                if resp.status in (401, 403):
                    raise WaterAuthError(f"OMEGA unauthorized on {path}")
                if resp.status >= 400:
                    raise WaterDriverError(f"OMEGA HTTP {resp.status} on {path}")
                return await resp.json(content_type=None)
        except (WaterAuthError, WaterDriverError):
            raise
        except Exception as err:
            raise WaterDriverError(f"OMEGA request error on {path}: {err}") from err

    async def async_list_contracts(self) -> list[dict[str, str]]:
        """List contracts associated with the OMEGA subscriber account."""
        if not self._auth_header:
            await self.async_authenticate()
        if self._cached_contracts:
            return list(self._cached_contracts)

        for candidate in (
            f"v1/iclients/contrats/{self._user_id}" if self._user_id else "",
            "v1/iclients/user?include=contrats",
        ):
            if not candidate:
                continue
            try:
                data = await self._get(candidate)
                contracts = self._extract_contracts_from_jsonapi(data)
                if contracts:
                    self._cached_contracts = contracts
                    return list(contracts)
            except WaterDriverError:
                continue
        return []

    async def async_fetch_consumption(
        self, contract_id: str | None = None, days: int = 90
    ) -> dict[str, Any]:
        """Fetch daily remote meter readings (teleindex2) and latest meter index (releve)."""
        cid = str(contract_id or "").strip()
        if not cid:
            contracts = await self.async_list_contracts()
            if contracts:
                cid = contracts[0]["id"]
        if not cid:
            raise WaterDriverError("OMEGA contract_id not found")

        end_dt = datetime.now(timezone.utc).date()
        start_dt = end_dt - timedelta(days=days)

        tele_data: Any = None
        try:
            tele_data = await self._get(
                f"v1/iclients/teleindex2/{cid}/{start_dt.isoformat()}/{end_dt.isoformat()}"
                "?option[sort]=asc&option[algorithm]=day"
            )
        except WaterDriverError:
            tele_data = None

        history: list[WaterDailyPoint] = []
        latest_index: float | None = None
        last_date: str | None = None

        tele_rows = (
            tele_data.get("data")
            if isinstance(tele_data, dict) and isinstance(tele_data.get("data"), list)
            else (tele_data if isinstance(tele_data, list) else [])
        )
        for row in tele_rows:
            if not isinstance(row, dict):
                continue
            attrs = row.get("attributes") if isinstance(row.get("attributes"), dict) else row
            dt_raw = (
                attrs.get("date")
                or attrs.get("telc_date")
                or attrs.get("date_releve")
                or attrs.get("dateni")
                or ""
            )
            dt_str = str(dt_raw)[:10]
            if not dt_str:
                continue
            val_m3 = safe_float(
                attrs.get("conso")
                if attrs.get("conso") is not None
                else (
                    attrs.get("telc_conso")
                    if attrs.get("telc_conso") is not None
                    else (attrs.get("volume") if attrs.get("volume") is not None else attrs.get("consommation"))
                )
            )
            val_l = safe_float(attrs.get("litres") if attrs.get("litres") is not None else attrs.get("liters"))
            liters = val_l if val_l is not None else ((val_m3 * 1000.0) if val_m3 is not None else 0.0)
            idx = safe_float(
                attrs.get("index")
                if attrs.get("index") is not None
                else (attrs.get("telc_index") if attrs.get("telc_index") is not None else attrs.get("ni"))
            )
            if idx is not None:
                latest_index = idx
            history.append(
                WaterDailyPoint(
                    date=dt_str,
                    liters=round(max(0.0, liters), 1),
                    index_m3=idx,
                )
            )

        # Fallback / complement from official meter readings (/v1/iclients/releve/contrat/{cid})
        if latest_index is None or not history:
            try:
                rel_data = await self._get(
                    f"v1/iclients/releve/contrat/{cid}?include=pconso,compteur&sort=-dateni,-dateai,-releve_id"
                )
                rel_rows = (
                    rel_data.get("data")
                    if isinstance(rel_data, dict) and isinstance(rel_data.get("data"), list)
                    else []
                )
                for r in rel_rows:
                    if not isinstance(r, dict):
                        continue
                    attrs = r.get("attributes") if isinstance(r.get("attributes"), dict) else r
                    idx = safe_float(
                        attrs.get("ni")
                        if attrs.get("ni") is not None
                        else (attrs.get("nouvel_index") if attrs.get("nouvel_index") is not None else attrs.get("index"))
                    )
                    dt_s = str(attrs.get("dateni") or attrs.get("date_releve") or "")[:10]
                    if idx is not None and latest_index is None:
                        latest_index = idx
                        if dt_s:
                            last_date = dt_s
                        break
            except WaterDriverError:
                pass

        history.sort(key=lambda p: p.date)
        if history:
            last_date = history[-1].date

        return {
            "contract_id": cid,
            "meter_id": cid,
            "index_m3": latest_index,
            "last_reading_date": last_date,
            "price_per_m3": None,
            "history": history,
        }
