"""Veolia Eau France & delegated regional portals (*.monespace.eau.veolia.fr) async driver."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import logging
from typing import Any
from urllib.parse import urlsplit

import aiohttp

from ..const import PROVIDER_VEOLIA
from ..models import WaterDailyPoint
from .base import BaseWaterDriver, WaterAuthError, WaterDriverError, safe_float

_LOGGER = logging.getLogger(__name__)

VEOLIA_COGNITO_URL = "https://cognito-idp.eu-west-3.amazonaws.com"
VEOLIA_DEFAULT_BACKEND = "https://prd-ael-sirius-backend.istefr.fr"
VEOLIA_REFCOMMUNES_URL = "https://prd-ael-sirius-refcommunes.istefr.fr/communes-nationales"
VEOLIA_DEFAULT_PORTAL = "eau.veolia.fr"
VEOLIA_TYPE_FRONT = "WEB_ORDINATEUR"

_BROWSER_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/140.0.0.0 Safari/537.36"
)


@dataclass(frozen=True)
class VeoliaPortalConfig:
    """Cognito client and Sirius backend metadata for a Veolia regional portal."""

    hostname: str
    label: str
    client_id: str
    backend_url: str = VEOLIA_DEFAULT_BACKEND


VEOLIA_PORTALS: dict[str, VeoliaPortalConfig] = {
    "eau.veolia.fr": VeoliaPortalConfig(
        hostname="eau.veolia.fr",
        label="Veolia Eau France (eau.veolia.fr — portail national)",
        client_id="3kghade1fg54739kj8pkbova8j",
    ),
    "eaudelacall.monespace.eau.veolia.fr": VeoliaPortalConfig(
        hostname="eaudelacall.monespace.eau.veolia.fr",
        label="Calleo — Eau de la CALL (eaudelacall.monespace.eau.veolia.fr)",
        client_id="60di3vchcr6e5mk8iolbm14pn9",
    ),
    "eaudetm.monespace.eau.veolia.fr": VeoliaPortalConfig(
        hostname="eaudetm.monespace.eau.veolia.fr",
        label="Eau de Toulouse Métropole (eaudetm.monespace.eau.veolia.fr)",
        client_id="19bjc8ldefie683n889iiubjc8",
    ),
    "atlantic-eau.monespace.eau.veolia.fr": VeoliaPortalConfig(
        hostname="atlantic-eau.monespace.eau.veolia.fr",
        label="Atlantic'eau — Loire-Atlantique (atlantic-eau.monespace.eau.veolia.fr)",
        client_id="91a3v5b3pef8cjbb3s0pdrnm2",
    ),
    "valyo.monespace.eau.veolia.fr": VeoliaPortalConfig(
        hostname="valyo.monespace.eau.veolia.fr",
        label="Valyo (valyo.monespace.eau.veolia.fr)",
        client_id="r8eglfhksjhp6v1b0qehbb375",
    ),
    "odici.monespace.eau.veolia.fr": VeoliaPortalConfig(
        hostname="odici.monespace.eau.veolia.fr",
        label="Odici (odici.monespace.eau.veolia.fr)",
        client_id="3nf1o8d5bdf243l71m4gb60bg0",
    ),
    "eaux-de-dinan.monespace.eau.veolia.fr": VeoliaPortalConfig(
        hostname="eaux-de-dinan.monespace.eau.veolia.fr",
        label="Eaux de Dinan (eaux-de-dinan.monespace.eau.veolia.fr)",
        client_id="60ou1e3jfbtfo5a5duucf6vu64",
    ),
    "sobass.monespace.eau.veolia.fr": VeoliaPortalConfig(
        hostname="sobass.monespace.eau.veolia.fr",
        label="SOBASS — Bassin d'Arcachon Sud (sobass.monespace.eau.veolia.fr)",
        client_id="433kr2k9n661mnvr0io3g3a3vb",
    ),
    "nantes-metropole.monespace.eau.veolia.fr": VeoliaPortalConfig(
        hostname="nantes-metropole.monespace.eau.veolia.fr",
        label="Nantes Métropole (nantes-metropole.monespace.eau.veolia.fr)",
        client_id="5a4d8q7puddbgli4d2t62f5rh2",
    ),
    "vendee-eau.monespace.eau.veolia.fr": VeoliaPortalConfig(
        hostname="vendee-eau.monespace.eau.veolia.fr",
        label="Vendée Eau (vendee-eau.monespace.eau.veolia.fr)",
        client_id="55q97ufu391iajd22q9ed5qabe",
    ),
    "eauducoquelicot.monespace.eau.veolia.fr": VeoliaPortalConfig(
        hostname="eauducoquelicot.monespace.eau.veolia.fr",
        label="Eau du Coquelicot (eauducoquelicot.monespace.eau.veolia.fr)",
        client_id="690v5rk3r5mmo4830quptunplf",
    ),
    "smaep-ouest-briard.monespace.eau.veolia.fr": VeoliaPortalConfig(
        hostname="smaep-ouest-briard.monespace.eau.veolia.fr",
        label="SMAEP Ouest Briard (smaep-ouest-briard.monespace.eau.veolia.fr)",
        client_id="4bdk3i8pq1ibpva1cahdsgbigm",
    ),
    "cmono.monespace.eau.veolia.fr": VeoliaPortalConfig(
        hostname="cmono.monespace.eau.veolia.fr",
        label="Cmono (cmono.monespace.eau.veolia.fr)",
        client_id="6vut9c2gvaeoeaf9ac7dr0i3jn",
    ),
    "www.ea-pm.fr": VeoliaPortalConfig(
        hostname="www.ea-pm.fr",
        label="Eau de Perpignan Méditerranée Métropole (www.ea-pm.fr)",
        client_id="54e8dri103e65defj6p67eolli",
        backend_url="https://prd-ael-sirius-pmm-backend.istefr.fr",
    ),
}


def normalize_veolia_portal(portal_url: str | None) -> str:
    """Normalize a portal URL or hostname to a canonical Veolia portal key."""
    raw = str(portal_url or "").strip().lower()
    if not raw:
        return VEOLIA_DEFAULT_PORTAL
    if "://" in raw:
        host = (urlsplit(raw).hostname or "").lower()
    else:
        host = raw.split("/", 1)[0].strip()
    if host.startswith("www.") and host != "www.ea-pm.fr":
        host = host[4:]
    return host or VEOLIA_DEFAULT_PORTAL


def get_veolia_portal(portal_url: str | None) -> VeoliaPortalConfig:
    """Return portal configuration for a Veolia hostname (fallback to national portal)."""
    host = normalize_veolia_portal(portal_url)
    return VEOLIA_PORTALS.get(host, VEOLIA_PORTALS[VEOLIA_DEFAULT_PORTAL])


async def async_resolve_veolia_portal(
    session: aiohttp.ClientSession,
    commune_name: str,
) -> str:
    """Resolve a French commune name to its Veolia portal hostname via Veolia refcommunes API."""
    query = str(commune_name or "").strip()
    if not query:
        return VEOLIA_DEFAULT_PORTAL
    try:
        async with session.get(
            VEOLIA_REFCOMMUNES_URL,
            params={"q": query},
            headers={"User-Agent": _BROWSER_UA, "Accept": "application/json"},
            timeout=aiohttp.ClientTimeout(total=10),
        ) as resp:
            if resp.status != 200:
                return VEOLIA_DEFAULT_PORTAL
            entries = await resp.json(content_type=None)
    except Exception as err:
        _LOGGER.debug("Veolia refcommunes lookup failed for %s: %s", query, err)
        return VEOLIA_DEFAULT_PORTAL

    if not isinstance(entries, list):
        return VEOLIA_DEFAULT_PORTAL

    for entry in entries:
        if not isinstance(entry, dict):
            continue
        status = str(entry.get("type_commune") or "").upper()
        if status == "REDIRIGE":
            redir = str(entry.get("url_redirection") or "").strip()
            host = normalize_veolia_portal(redir)
            if host in VEOLIA_PORTALS:
                return host
        elif status == "NON_REDIRIGE":
            return VEOLIA_DEFAULT_PORTAL
    return VEOLIA_DEFAULT_PORTAL


class VeoliaDriver(BaseWaterDriver):
    """Async driver for Veolia Eau France & delegated *.monespace.eau.veolia.fr portals."""

    provider = PROVIDER_VEOLIA

    def __init__(
        self,
        session: aiohttp.ClientSession,
        username: str = "",
        password: str = "",
        portal_url: str | None = None,
    ) -> None:
        super().__init__(session, username=username, password=password)
        self._portal = get_veolia_portal(portal_url)
        self._token: str | None = None
        self._refresh_token: str | None = None
        self._token_exp: float = 0.0
        self._session_warmed: bool = False
        self._auth_lock = asyncio.Lock()

    @property
    def portal(self) -> VeoliaPortalConfig:
        """Return the resolved Veolia portal configuration."""
        return self._portal

    async def _cognito_initiate_auth(self, payload: dict[str, Any]) -> dict[str, Any]:
        headers = {
            "User-Agent": _BROWSER_UA,
            "Accept": "*/*",
            "Content-Type": "application/x-amz-json-1.1",
            "x-amz-target": "AWSCognitoIdentityProviderService.InitiateAuth",
        }
        try:
            async with self._session.post(
                VEOLIA_COGNITO_URL,
                json=payload,
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                data = await resp.json(content_type=None)
                if resp.status != 200:
                    err_type = str((data or {}).get("__type", "")).rsplit("#", 1)[-1]
                    msg = str((data or {}).get("message") or f"HTTP {resp.status}")
                    if err_type in ("NotAuthorizedException", "UserNotFoundException") or resp.status in (401, 403):
                        raise WaterAuthError(f"Veolia ({self._portal.hostname}) rejected credentials: {msg}")
                    raise WaterDriverError(f"Veolia Cognito error ({self._portal.hostname}): {msg}")
        except (WaterAuthError, WaterDriverError):
            raise
        except Exception as err:
            raise WaterDriverError(f"Veolia Cognito request error: {err}") from err

        if not isinstance(data, dict):
            raise WaterDriverError("Veolia Cognito returned empty response")
        if data.get("ChallengeName"):
            raise WaterAuthError(
                f"Veolia ({self._portal.hostname}) requested MFA challenge ({data.get('ChallengeName')})"
            )
        auth_res = data.get("AuthenticationResult")
        if not isinstance(auth_res, dict) or not auth_res.get("AccessToken"):
            raise WaterAuthError("Veolia Cognito returned no access token")
        return auth_res

    async def async_authenticate(self) -> None:
        """Authenticate against Veolia AWS Cognito (eu-west-3) for the selected portal."""
        if not self.username or not self.password:
            raise WaterAuthError("Veolia email and password are required")

        async with self._auth_lock:
            auth_res: dict[str, Any] | None = None
            if self._refresh_token:
                try:
                    auth_res = await self._cognito_initiate_auth(
                        {
                            "ClientId": self._portal.client_id,
                            "AuthFlow": "REFRESH_TOKEN_AUTH",
                            "AuthParameters": {"REFRESH_TOKEN": self._refresh_token},
                        }
                    )
                except WaterAuthError:
                    self._refresh_token = None

            if auth_res is None:
                auth_res = await self._cognito_initiate_auth(
                    {
                        "ClientId": self._portal.client_id,
                        "AuthFlow": "USER_PASSWORD_AUTH",
                        "AuthParameters": {
                            "USERNAME": self.username,
                            "PASSWORD": self.password,
                        },
                    }
                )

            self._token = str(auth_res["AccessToken"])
            self._session_warmed = False
            if auth_res.get("RefreshToken"):
                self._refresh_token = str(auth_res["RefreshToken"])
            expires_in = int(auth_res.get("ExpiresIn") or 3600)
            self._token_exp = datetime.now(timezone.utc).timestamp() + max(60, expires_in - 60)

    async def _get(
        self,
        path: str,
        params: dict[str, Any] | None = None,
        *,
        retry_auth: bool = True,
    ) -> Any:
        if not self._token or datetime.now(timezone.utc).timestamp() >= self._token_exp:
            await self.async_authenticate()

        headers = {
            "User-Agent": _BROWSER_UA,
            "Authorization": f"Bearer {self._token}",
            "Accept": "application/json",
            "Origin": f"https://{self._portal.hostname}",
            "Referer": f"https://{self._portal.hostname}/",
        }
        url = f"{self._portal.backend_url}/{path.lstrip('/')}"
        try:
            async with self._session.get(
                url,
                params=params,
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                if resp.status in (401, 403) and retry_auth:
                    # Force a full fresh Cognito USER_PASSWORD_AUTH login (drop stale refresh_token too)
                    self._token = None
                    self._refresh_token = None
                    self._session_warmed = False
                    await self.async_authenticate()
                    # Re-warm Sirius backend session on espace-client before retrying data endpoints
                    if not path.lstrip("/").startswith("espace-client"):
                        try:
                            await self._get("espace-client", params={"type-front": VEOLIA_TYPE_FRONT}, retry_auth=False)
                            self._session_warmed = True
                        except Exception:
                            pass
                    return await self._get(path, params=params, retry_auth=False)
                if resp.status in (401, 403):
                    # Cognito USER_PASSWORD_AUTH just succeeded, so a 401/403 on a data endpoint
                    # (e.g. nightly Sirius maintenance around 02:40) is transient — never trigger HA reauth!
                    raise WaterDriverError(f"Veolia Sirius transient {resp.status} on {path}")
                if resp.status >= 400:
                    raise WaterDriverError(f"Veolia HTTP {resp.status} on {path}")
                return await resp.json(content_type=None)
        except (WaterAuthError, WaterDriverError):
            raise
        except Exception as err:
            raise WaterDriverError(f"Veolia request failed on {path}: {err}") from err

    async def async_list_contracts(self) -> list[dict[str, str]]:
        """List contracts linked to the Veolia Sirius customer account."""
        data = await self._get("espace-client", params={"type-front": VEOLIA_TYPE_FRONT})
        self._session_warmed = True
        contracts: list[dict[str, str]] = []
        if not isinstance(data, dict):
            return contracts

        for contact in data.get("contacts") or []:
            if not isinstance(contact, dict):
                continue
            for tiers in contact.get("tiers") or []:
                if not isinstance(tiers, dict):
                    continue
                for abo in tiers.get("abonnements") or []:
                    if not isinstance(abo, dict):
                        continue
                    cid = str(abo.get("id_abonnement") or "").strip()
                    if not cid:
                        continue
                    addr = str(abo.get("adresse_de_branchement") or abo.get("libelle_contrat") or "").strip()
                    contracts.append(
                        {
                            "id": cid,
                            "label": addr or f"Contrat Veolia {cid}",
                            "meter_id": str(abo.get("numero_compteur") or ""),
                        }
                    )
        return contracts

    async def async_fetch_consumption(
        self, contract_id: str | None = None, days: int = 90
    ) -> dict[str, Any]:
        """Fetch Veolia daily consumption history via Sirius backend."""
        configured_cid = str(contract_id or "").strip()
        cid = configured_cid
        meter_id: str | None = None
        contracts: list[dict[str, str]] = []
        # Sirius backend requires GET espace-client on a fresh token before abonnements/{cid}/facturation
        if not cid or not self._session_warmed:
            contracts = await self.async_list_contracts()
            if configured_cid:
                matched = next((c for c in contracts if c["id"] == configured_cid), None)
                if matched is None:
                    raise WaterDriverError(
                        f"Configured Veolia contract {configured_cid} not found on account"
                    )
                cid = matched["id"]
                meter_id = matched.get("meter_id") or None
            elif contracts:
                cid = contracts[0]["id"]
                meter_id = contracts[0].get("meter_id") or None
        if not cid:
            raise WaterDriverError("No Veolia subscription contract found")

        try:
            facturation = await self._get(f"abonnements/{cid}/facturation")
        except (WaterAuthError, WaterDriverError):
            # Re-warm Sirius session via espace-client once and retry the same contract
            contracts = await self.async_list_contracts()
            if configured_cid:
                matched = next((c for c in contracts if c["id"] == configured_cid), None)
                if matched is None:
                    raise WaterDriverError(
                        f"Configured Veolia contract {configured_cid} not found on account"
                    )
                meter_id = matched.get("meter_id") or meter_id
                facturation = await self._get(f"abonnements/{cid}/facturation")
            elif contracts:
                cid = contracts[0]["id"]
                meter_id = contracts[0].get("meter_id") or meter_id
                facturation = await self._get(f"abonnements/{cid}/facturation")
            else:
                raise
        fact_dict = facturation if isinstance(facturation, dict) else {}
        numero_pds = str(fact_dict.get("numero_pds") or "").strip()
        date_debut = str(fact_dict.get("date_debut_abonnement") or "").strip()
        latest_index = safe_float(fact_dict.get("dernier_index_releve"))
        last_reading_date = str(fact_dict.get("date_index_releve") or "")[:10] or None

        history_by_date: dict[str, WaterDailyPoint] = {}
        partial_failure = False
        if numero_pds and date_debut:
            today = datetime.now(timezone.utc).date()
            start_dt = today - timedelta(days=max(1, days))
            months_to_fetch: list[tuple[int, int]] = []
            cur_y, cur_m = start_dt.year, start_dt.month
            while (cur_y, cur_m) <= (today.year, today.month):
                months_to_fetch.append((cur_y, cur_m))
                cur_m += 1
                if cur_m > 12:
                    cur_m = 1
                    cur_y += 1

            for yr, mo in months_to_fetch:
                try:
                    rows = await self._get(
                        f"consommations/{cid}/journalieres",
                        params={
                            "annee": yr,
                            "mois": mo,
                            "numero-pds": numero_pds,
                            "date-debut-abonnement": date_debut,
                        },
                    )
                except WaterDriverError as err:
                    _LOGGER.debug("Veolia daily fetch %s-%02d skipped: %s", yr, mo, err)
                    partial_failure = True
                    continue

                if not isinstance(rows, list):
                    continue
                for r in rows:
                    if not isinstance(r, dict):
                        continue
                    dt_str = str(r.get("dateReleve") or r.get("date") or r.get("jour") or "")[:10]
                    if not dt_str:
                        continue
                    raw_l = (
                        r.get("volumeLitre")
                        if r.get("volumeLitre") is not None
                        else (
                            r.get("liters")
                            if r.get("liters") is not None
                            else r.get("consommationLitre")
                        )
                    )
                    liters = safe_float(raw_l)
                    if liters is None:
                        raw_m3 = (
                            r.get("volume")
                            if r.get("volume") is not None
                            else (
                                r.get("consommation")
                                if r.get("consommation") is not None
                                else (
                                    r.get("volume_m3")
                                    if r.get("volume_m3") is not None
                                    else r.get("value")
                                )
                            )
                        )
                        m3 = safe_float(raw_m3)
                        liters = m3 * 1000.0 if m3 is not None else None
                    idx = safe_float(
                        r.get("index")
                        if r.get("index") is not None
                        else (
                            r.get("indexReleve")
                            if r.get("indexReleve") is not None
                            else r.get("index_m3")
                        )
                    )
                    if idx is not None:
                        latest_index = idx
                    if liters is None:
                        continue
                    history_by_date[dt_str] = WaterDailyPoint(
                        date=dt_str,
                        liters=round(liters, 1),
                        index_m3=idx,
                        estimated=str(r.get("typeReleve") or "").lower() in ("estime", "estimated")
                        or bool(r.get("estimated", False)),
                    )

        history = sorted(history_by_date.values(), key=lambda p: p.date)
        if history and not last_reading_date:
            last_reading_date = history[-1].date

        return {
            "contract_id": cid,
            "meter_id": meter_id,
            "index_m3": latest_index,
            "last_reading_date": last_reading_date,
            "price_per_m3": None,
            "history": history,
            "history_incomplete": partial_failure,
        }
