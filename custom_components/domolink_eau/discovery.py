"""Postal code -> Commune INSEE -> Water distributor auto-detection for France."""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Any, Literal

import aiohttp

from .const import (
    PROVIDER_LOCAL,
    PROVIDER_OMEGA,
    PROVIDER_SAUR,
    PROVIDER_SEDIF,
    PROVIDER_STGS,
    PROVIDER_SUEZ,
    PROVIDER_VEOLIA,
)
from .models import ProviderType

_LOGGER = logging.getLogger(__name__)

GEO_COMMUNES_URL = "https://geo.api.gouv.fr/communes"
HUBEAU_DIS_URL = "https://hubeau.eaufrance.fr/api/v1/qualite_eau_potable/resultats_dis"
HUBEAU_UDI_URL = "https://hubeau.eaufrance.fr/api/v1/qualite_eau_potable/communes_udi"


@dataclass(slots=True)
class CommuneOption:
    """French commune returned by geo.api.gouv.fr."""

    code_insee: str
    nom: str
    postal_code: str

    @property
    def label(self) -> str:
        """Human-readable label for ConfigFlow selection."""
        return f"{self.nom} ({self.postal_code})"


@dataclass(slots=True)
class DetectedWaterProvider:
    """Resolved distributor and suggested DomoLink Eau driver for a commune."""

    commune: CommuneOption
    raw_distributor: str | None
    raw_uge: str | None
    network_name: str | None
    suggested_provider: ProviderType
    confidence: Literal["high", "medium", "fallback"]


def map_distributor_to_provider(
    raw_distributor: str | None,
    raw_uge: str | None = None,
    network_name: str | None = None,
) -> tuple[ProviderType, Literal["high", "medium", "fallback"]]:
    """Map Hub'Eau distributor/UGE strings to a DomoLink Eau driver."""
    blob = " ".join(
        str(x or "").upper() for x in (raw_distributor, raw_uge, network_name)
    )

    if any(k in blob for k in ("SEDIF", "FRANCILIANE", "VEDIF", "EAU D'ILE", "EAU D ILE")):
        return PROVIDER_SEDIF, "high"
    if any(k in blob for k in ("VEOLIA", "COMPAGNIE GENERALE DES EAUX", "CGE")):
        return PROVIDER_VEOLIA, "high"
    if any(k in blob for k in ("SUEZ", "LYONNAISE DES EAUX", "TOUT SUR MON EAU", "EAU DE MARSEILLE")):
        return PROVIDER_SUEZ, "high"
    if any(k in blob for k in ("STGS", "STURNO")):
        return PROVIDER_STGS, "high"
    if any(k in blob for k in ("SAUR", "CISN")):
        return PROVIDER_SAUR, "high"
    if any(k in blob for k in ("EAURECA", "CARCASSONNE AGGLO", "CARCASSONNE")):
        return PROVIDER_OMEGA, "high"
    if raw_distributor or raw_uge:
        return PROVIDER_LOCAL, "medium"
    return PROVIDER_LOCAL, "fallback"


async def async_lookup_communes(
    session: aiohttp.ClientSession, postal_code: str
) -> list[CommuneOption]:
    """Resolve a 5-digit French postal code into matching communes via geo.api.gouv.fr."""
    cp = "".join(ch for ch in str(postal_code or "") if ch.isdigit())
    if len(cp) != 5:
        return []

    url = f"{GEO_COMMUNES_URL}?codePostal={cp}&fields=nom,code,codesPostaux"
    try:
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=8)) as resp:
            if resp.status != 200:
                return []
            raw = await resp.text()
            items = json.loads(raw)
    except Exception as err:
        _LOGGER.debug("geo.api.gouv.fr lookup failed for %s: %s", cp, err)
        return []

    if not isinstance(items, list):
        return []

    communes: list[CommuneOption] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        code = str(item.get("code") or "").strip()
        nom = str(item.get("nom") or "").strip()
        if code and nom:
            communes.append(CommuneOption(code_insee=code, nom=nom, postal_code=cp))
    return communes


async def async_detect_provider_for_commune(
    session: aiohttp.ClientSession, commune: CommuneOption
) -> DetectedWaterProvider:
    """Query Hub'Eau to identify the water distributor and network for a commune."""
    raw_dist: str | None = None
    raw_uge: str | None = None
    net_name: str | None = None

    try:
        url_dis = f"{HUBEAU_DIS_URL}?code_commune={commune.code_insee}&size=1"
        async with session.get(
            url_dis,
            headers={"User-Agent": "DomoLink-Eau/1.0"},
            timeout=aiohttp.ClientTimeout(total=8),
        ) as resp:
            if resp.status in (200, 206):
                data: dict[str, Any] = json.loads(await resp.text())
                rows = data.get("data") or []
                if isinstance(rows, list) and rows and isinstance(rows[0], dict):
                    raw_dist = str(rows[0].get("nom_distributeur") or "").strip() or None
                    raw_uge = str(rows[0].get("nom_uge") or "").strip() or None
                    net_name = str(rows[0].get("nom_reseau") or "").strip() or None
    except Exception as err:
        _LOGGER.debug("Hub'Eau resultats_dis lookup failed for %s: %s", commune.code_insee, err)

    if not net_name:
        try:
            url_udi = f"{HUBEAU_UDI_URL}?code_commune={commune.code_insee}&size=1"
            async with session.get(
                url_udi,
                headers={"User-Agent": "DomoLink-Eau/1.0"},
                timeout=aiohttp.ClientTimeout(total=8),
            ) as resp:
                if resp.status in (200, 206):
                    data = json.loads(await resp.text())
                    rows = data.get("data") or []
                    if isinstance(rows, list) and rows and isinstance(rows[0], dict):
                        net_name = str(rows[0].get("nom_reseau") or "").strip() or None
        except Exception as err:
            _LOGGER.debug("Hub'Eau communes_udi lookup failed for %s: %s", commune.code_insee, err)

    provider, confidence = map_distributor_to_provider(raw_dist, raw_uge, net_name)
    return DetectedWaterProvider(
        commune=commune,
        raw_distributor=raw_dist,
        raw_uge=raw_uge,
        network_name=net_name,
        suggested_provider=provider,
        confidence=confidence,
    )
