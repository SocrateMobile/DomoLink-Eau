"""STGS (Groupe Sturno — nouvel espace abonné stgs.fr) water provider driver."""
from __future__ import annotations

from datetime import datetime
import json
import logging
import re
from typing import Any
from urllib.parse import urljoin

import aiohttp

from ..const import PROVIDER_STGS
from ..models import WaterDailyPoint
from .base import BaseWaterDriver, WaterAuthError, WaterDriverError, safe_float

_LOGGER = logging.getLogger(__name__)

STGS_BASE_URL = "https://stgs.fr"
STGS_LOGIN_URL = f"{STGS_BASE_URL}/user/login"
STGS_DASHBOARD_URL = f"{STGS_BASE_URL}/espace-abonne"

_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def _normalize_date(raw: str) -> str | None:
    """Normalize DD/MM/YYYY or YYYY-MM-DD(T...) into YYYY-MM-DD."""
    s = str(raw or "").strip()
    m_iso = re.search(r"(\d{4})-(\d{2})-(\d{2})", s)
    if m_iso:
        return f"{m_iso.group(1)}-{m_iso.group(2)}-{m_iso.group(3)}"
    m_fr = re.search(r"(\d{2})/(\d{2})/(\d{4})", s)
    if m_fr:
        return f"{m_fr.group(3)}-{m_fr.group(2)}-{m_fr.group(1)}"
    return None


def _extract_login_form_build_id(html: str) -> str | None:
    """Extract Drupal form_build_id belonging to user-login-form."""
    # Prefer the user-login-form block specifically (page also has commune search forms)
    m_form = re.search(
        r'<form[^>]+id=["\']user-login-form["\'][^>]*>(.*?)</form>',
        html,
        re.IGNORECASE | re.DOTALL,
    )
    scope = m_form.group(1) if m_form else html
    m_bid = re.search(
        r'name=["\']form_build_id["\'][^>]*value=["\']([^"\']+)["\']',
        scope,
        re.IGNORECASE,
    )
    if m_bid:
        return m_bid.group(1)
    m_bid_rev = re.search(
        r'value=["\']([^"\']+)["\'][^>]*name=["\']form_build_id["\']',
        scope,
        re.IGNORECASE,
    )
    return m_bid_rev.group(1) if m_bid_rev else None


def _extract_drupal_settings(html: str) -> dict[str, Any]:
    """Parse embedded drupal-settings-json script tag if present."""
    m = re.search(
        r'<script[^>]+data-drupal-selector=["\']drupal-settings-json["\'][^>]*>(.*?)</script>',
        html,
        re.IGNORECASE | re.DOTALL,
    )
    if not m:
        return {}
    try:
        parsed = json.loads(m.group(1).strip())
        return parsed if isinstance(parsed, dict) else {}
    except ValueError:
        return {}


def _walk_for_index_and_points(
    obj: Any,
    points: dict[str, WaterDailyPoint],
    found_meta: dict[str, Any],
) -> None:
    """Recursively scan JSON structures for STGS meter index & consumption history."""
    if isinstance(obj, dict):
        # Check for contract / meter / index fields
        for k, v in obj.items():
            kl = str(k).lower()
            if found_meta.get("index_m3") is None and any(
                tok in kl for tok in ("lastindex", "indexvalue", "index_m3", "dernierindex", "dernier_index")
            ):
                num = safe_float(v)
                if num is not None and num >= 0:
                    found_meta["index_m3"] = round(num, 3)
            if found_meta.get("meter_id") is None and any(
                tok in kl for tok in ("meterid", "numerocompteur", "numero_compteur", "matricule")
            ):
                if isinstance(v, (str, int)) and str(v).strip():
                    found_meta["meter_id"] = str(v).strip()
            if found_meta.get("contract_id") is None and any(
                tok in kl for tok in ("contractid", "numerocontrat", "numero_contrat", "referencecontrat")
            ):
                if isinstance(v, (str, int)) and str(v).strip():
                    found_meta["contract_id"] = str(v).strip()

        # Check if this dict itself is a consumption reading point
        raw_date = (
            obj.get("date")
            or obj.get("dateReleve")
            or obj.get("date_releve")
            or obj.get("readingDate")
            or obj.get("jour")
            or obj.get("day")
        )
        d_iso = _normalize_date(str(raw_date)) if raw_date else None
        if d_iso:
            val_l = safe_float(
                obj.get("liters")
                or obj.get("litres")
                or obj.get("consoLitres")
                or obj.get("volumeLitres")
            )
            val_m3 = safe_float(
                obj.get("m3")
                or obj.get("volume")
                or obj.get("consommation")
                or obj.get("conso")
                or obj.get("value")
            )
            idx_m3 = safe_float(obj.get("index") or obj.get("indexValue") or obj.get("index_m3"))
            if val_l is not None or val_m3 is not None or idx_m3 is not None:
                liters = val_l if val_l is not None else ((val_m3 * 1000.0) if val_m3 is not None and val_m3 < 50 else (val_m3 or 0.0))
                points[d_iso] = WaterDailyPoint(
                    date=d_iso,
                    liters=round(max(0.0, liters), 1),
                    index_m3=round(idx_m3, 3) if idx_m3 is not None else None,
                    estimated=bool(obj.get("estimated") or obj.get("estime")),
                )

        for v in obj.values():
            if isinstance(v, (dict, list)):
                _walk_for_index_and_points(v, points, found_meta)
    elif isinstance(obj, list):
        for item in obj:
            if isinstance(item, (dict, list)):
                _walk_for_index_and_points(item, points, found_meta)


def _extract_from_html(
    html: str,
    points: dict[str, WaterDailyPoint],
    found_meta: dict[str, Any],
) -> None:
    """Extract meter index, contract ID, and reading rows from STGS HTML pages."""
    # 1. Embedded Drupal settings JSON
    settings = _extract_drupal_settings(html)
    if settings:
        _walk_for_index_and_points(settings, points, found_meta)

    # 2. Text patterns for contract / meter / latest index
    clean_txt = re.sub(r"<[^>]+>", " ", html)
    clean_txt = re.sub(r"\s+", " ", clean_txt)

    if not found_meta.get("contract_id"):
        m_c = re.search(
            r"(?:contrat|référence\s+client|n°\s*contrat)\s*[:#]?\s*([A-Z0-9_-]{5,24})",
            clean_txt,
            re.IGNORECASE,
        )
        if m_c:
            found_meta["contract_id"] = m_c.group(1)

    if not found_meta.get("meter_id"):
        m_m = re.search(
            r"(?:compteur|matricule)\s*(?:n°)?\s*[:#]?\s*([A-Z0-9_-]{5,24})",
            clean_txt,
            re.IGNORECASE,
        )
        if m_m:
            found_meta["meter_id"] = m_m.group(1)

    if found_meta.get("index_m3") is None:
        m_idx = re.search(
            r"(?:dernier\s+index|index\s+(?:actuel|compteur|relevé)?)\s*[:\-]?\s*(\d+(?:[.,]\d+)?)\s*m[³3]",
            clean_txt,
            re.IGNORECASE,
        )
        if m_idx:
            val = safe_float(m_idx.group(1))
            if val is not None:
                found_meta["index_m3"] = round(val, 3)

    # 3. HTML table rows containing a date (DD/MM/YYYY or YYYY-MM-DD) and a volume/index in m³ or L
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", html, re.IGNORECASE | re.DOTALL):
        row_txt = re.sub(r"<[^>]+>", " ", tr)
        row_txt = re.sub(r"\s+", " ", row_txt).strip()
        d_iso = _normalize_date(row_txt)
        if not d_iso:
            continue
        m_m3 = re.search(r"(\d+(?:[.,]\d+)?)\s*m[³3]", row_txt, re.IGNORECASE)
        m_l = re.search(r"(\d+(?:[.,]\d+)?)\s*(?:litres?|L)\b", row_txt, re.IGNORECASE)
        if m_l:
            liters = safe_float(m_l.group(1)) or 0.0
            points[d_iso] = WaterDailyPoint(date=d_iso, liters=round(liters, 1))
        elif m_m3:
            val_m3 = safe_float(m_m3.group(1))
            if val_m3 is not None:
                # If row mentions "index", treat as index_m3; otherwise as consumption volume
                if "index" in row_txt.lower() or "relev" in row_txt.lower():
                    points[d_iso] = WaterDailyPoint(date=d_iso, liters=0.0, index_m3=round(val_m3, 3))
                    if found_meta.get("index_m3") is None:
                        found_meta["index_m3"] = round(val_m3, 3)
                else:
                    points[d_iso] = WaterDailyPoint(date=d_iso, liters=round(val_m3 * 1000.0, 1))


class StgsDriver(BaseWaterDriver):
    """Driver for STGS (stgs.fr — nouvel espace abonné Drupal)."""

    provider = PROVIDER_STGS

    def __init__(
        self,
        session: aiohttp.ClientSession,
        username: str = "",
        password: str = "",
    ) -> None:
        super().__init__(session=session, username=username, password=password)
        self._authenticated: bool = False
        self._dashboard_html: str = ""
        self._contract_id: str | None = None
        self._meter_id: str | None = None

    def _headers(self, referer: str = STGS_LOGIN_URL) -> dict[str, str]:
        return {
            "User-Agent": _USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "fr-FR,fr;q=0.9",
            "Referer": referer,
        }

    async def async_authenticate(self) -> None:
        """Sign in to the new STGS customer portal (https://www.stgs.fr/user/login)."""
        if not self.username or not self.password:
            raise WaterAuthError("Identifiants STGS manquants (e-mail et mot de passe requis).")

        try:
            async with self._session.get(
                STGS_LOGIN_URL,
                headers=self._headers(STGS_BASE_URL),
                allow_redirects=True,
                timeout=aiohttp.ClientTimeout(total=20),
            ) as resp:
                if resp.status >= 400:
                    raise WaterDriverError(f"Portail STGS indisponible (HTTP {resp.status})")
                landed_login_url = str(resp.url)
                login_html = await resp.text()
        except aiohttp.ClientError as err:
            raise WaterDriverError(f"Impossible de joindre stgs.fr : {err}") from err

        # Resolve exact form action on canonical host (avoids 301 www.stgs.fr -> stgs.fr dropping POST body)
        post_url = landed_login_url
        m_action = re.search(
            r'<form[^>]+id=["\']user-login-form["\'][^>]*action=["\']([^"\']+)["\']',
            login_html,
            re.IGNORECASE,
        )
        if not m_action:
            m_action = re.search(
                r'<form[^>]+action=["\']([^"\']+)["\'][^>]*id=["\']user-login-form["\']',
                login_html,
                re.IGNORECASE,
            )
        if m_action:
            post_url = urljoin(landed_login_url, m_action.group(1))

        form_build_id = _extract_login_form_build_id(login_html)
        form_data: dict[str, str] = {
            "name": self.username,
            "pass": self.password,
            "form_id": "user_login_form",
            "op": "Se connecter",
        }
        if form_build_id:
            form_data["form_build_id"] = form_build_id

        post_headers = self._headers(landed_login_url)
        post_headers["Origin"] = STGS_BASE_URL

        try:
            async with self._session.post(
                post_url,
                data=form_data,
                headers=post_headers,
                allow_redirects=True,
                timeout=aiohttp.ClientTimeout(total=25),
            ) as resp:
                post_status = resp.status
                final_url = str(resp.url)
                body = await resp.text()
        except aiohttp.ClientError as err:
            raise WaterDriverError(f"Erreur réseau lors de la connexion STGS : {err}") from err

        lower_body = body.lower()
        login_failed = (
            'id="user-login-form"' in lower_body
            or "mot de passe non reconnu" in lower_body
            or "unrecognized username or password" in lower_body
            or "identifiants incorrects" in lower_body
            or final_url.rstrip("/").endswith("/user/login")
        )
        if login_failed:
            m_err = re.search(
                r'class=["\'][^"\']*(?:messages--error|alert-danger)[^"\']*["\'][^>]*>(.*?)</div>',
                body,
                re.IGNORECASE | re.DOTALL,
            )
            err_snippet = ""
            if m_err:
                err_snippet = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", m_err.group(1))).strip()[:200]
            _LOGGER.warning(
                "DomoLink Eau STGS login rejected (HTTP %s, post_url=%s, final_url=%s, form_build_id=%s, banner=%r)",
                post_status,
                post_url,
                final_url,
                bool(form_build_id),
                err_snippet,
            )
            raise WaterAuthError(
                "Identifiants refusés par le nouvel espace abonné STGS (stgs.fr/user/login). "
                "Vérifiez que vous utilisez bien votre compte créé sur le nouvel espace STGS."
            )

        self._authenticated = True
        self._dashboard_html = body
        _LOGGER.debug("DomoLink Eau STGS authenticated cleanly (landed on %s)", final_url)

    async def _fetch_espace_abonne(self) -> str:
        """Fetch /espace-abonne HTML (re-authenticating once if redirected to /user/login)."""
        if not self._authenticated:
            await self.async_authenticate()

        try:
            async with self._session.get(
                STGS_DASHBOARD_URL,
                headers=self._headers(STGS_BASE_URL),
                allow_redirects=True,
                timeout=aiohttp.ClientTimeout(total=25),
            ) as resp:
                final_url = str(resp.url)
                html = await resp.text()
                if final_url.rstrip("/").endswith("/user/login") or 'id="user-login-form"' in html.lower():
                    self._authenticated = False
                    await self.async_authenticate()
                    async with self._session.get(
                        STGS_DASHBOARD_URL,
                        headers=self._headers(STGS_BASE_URL),
                        allow_redirects=True,
                        timeout=aiohttp.ClientTimeout(total=25),
                    ) as resp2:
                        html = await resp2.text()
                self._dashboard_html = html
                return html
        except aiohttp.ClientError as err:
            raise WaterDriverError(f"Erreur lecture espace abonné STGS : {err}") from err

    async def async_list_contracts(self) -> list[dict[str, str]]:
        """Discover STGS water contracts from /espace-abonne."""
        html = await self._fetch_espace_abonne()
        meta: dict[str, Any] = {}
        points: dict[str, WaterDailyPoint] = {}
        _extract_from_html(html, points, meta)

        cid = str(meta.get("contract_id") or "stgs_default")
        mid = str(meta.get("meter_id") or "")
        self._contract_id = cid
        self._meter_id = mid or None
        label = f"STGS — Contrat {cid}" if cid != "stgs_default" else f"STGS ({self.username})"
        return [{"id": cid, "label": label, "meter_id": mid}]

    async def async_fetch_consumption(
        self, contract_id: str | None = None, days: int = 90
    ) -> dict[str, Any]:
        """Fetch latest index and consumption history from STGS espace abonné."""
        html = await self._fetch_espace_abonne()
        points: dict[str, WaterDailyPoint] = {}
        meta: dict[str, Any] = {
            "contract_id": contract_id or self._contract_id,
            "meter_id": self._meter_id,
            "index_m3": None,
        }
        _extract_from_html(html, points, meta)

        # Follow up to 4 internal consumption/meter links discovered on /espace-abonne
        sub_links: list[str] = []
        for href in re.findall(r'href=["\']([^"\']+)["\']', html, re.IGNORECASE):
            hl = href.lower()
            if any(k in hl for k in ("conso", "releve", "compteur", "tele", "suivi", "contrat")):
                if any(skip in hl for skip in ("logout", "deconnexion", "rib", "iban", "assainissement", "contact")):
                    continue
                full = urljoin(STGS_BASE_URL, href)
                if full.startswith(STGS_BASE_URL) and full not in sub_links and full != STGS_DASHBOARD_URL:
                    sub_links.append(full)

        if sub_links:
            _LOGGER.debug("DomoLink Eau STGS discovered sub-routes: %s", sub_links[:6])

        for sub_url in sub_links[:4]:
            try:
                async with self._session.get(
                    sub_url,
                    headers=self._headers(STGS_DASHBOARD_URL),
                    allow_redirects=True,
                    timeout=aiohttp.ClientTimeout(total=15),
                ) as resp:
                    if resp.status != 200:
                        continue
                    ct = (resp.headers.get("Content-Type") or "").lower()
                    body = await resp.text()
                    if "json" in ct:
                        try:
                            _walk_for_index_and_points(json.loads(body), points, meta)
                        except ValueError:
                            pass
                    else:
                        _extract_from_html(body, points, meta)
            except Exception as err:
                _LOGGER.debug("DomoLink Eau STGS sub-route %s skipped: %s", sub_url, err)

        history = sorted(points.values(), key=lambda p: p.date)
        if days > 0 and len(history) > days:
            history = history[-days:]

        index_m3 = meta.get("index_m3")
        last_date: str | None = None
        if history:
            last_date = history[-1].date
            if index_m3 is None:
                for p in reversed(history):
                    if p.index_m3 is not None:
                        index_m3 = p.index_m3
                        break
        elif index_m3 is not None:
            last_date = datetime.now().strftime("%Y-%m-%d")

        return {
            "contract_id": meta.get("contract_id") or contract_id,
            "meter_id": meta.get("meter_id"),
            "index_m3": index_m3,
            "last_reading_date": last_date,
            "price_per_m3": None,
            "history": history,
        }
