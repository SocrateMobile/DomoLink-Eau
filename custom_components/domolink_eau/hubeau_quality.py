"""Hub'Eau official ARS sanitary water quality client (Open Data, no API key required)."""
from __future__ import annotations

import json
import logging
import re
from typing import Any

import aiohttp

from .models import WaterQualityInfo

_LOGGER = logging.getLogger(__name__)

HUBEAU_DIS_URL = "https://hubeau.eaufrance.fr/api/v1/qualite_eau_potable/resultats_dis"


def _parse_numeric(row: dict[str, Any]) -> float | None:
    """Extract numeric result from Hub'Eau row, handling '<0,01' or French commas."""
    val = row.get("resultat_numerique")
    if val is not None:
        try:
            return float(val)
        except (TypeError, ValueError):
            pass

    alpha = str(row.get("resultat_alphanumerique") or "").strip()
    if not alpha:
        return None
    cleaned = alpha.lstrip("<> ").replace(",", ".")
    m = re.search(r"[-+]?\d+(?:\.\d+)?", cleaned)
    if not m:
        return None
    try:
        return float(m.group(0))
    except ValueError:
        return None


def classify_hardness(hardness_f: float | None) -> str | None:
    """Classify French water hardness (°f) into standard categories."""
    if hardness_f is None:
        return None
    if hardness_f < 15.0:
        return "Douce"
    if hardness_f < 25.0:
        return "Moyennement dure"
    if hardness_f < 35.0:
        return "Dure"
    return "Très dure"


def parse_hubeau_quality_rows(rows: list[dict[str, Any]]) -> WaterQualityInfo:
    """Normalize Hub'Eau ARS analysis rows into WaterQualityInfo."""
    if not rows:
        return WaterQualityInfo()

    info = WaterQualityInfo()
    latest = rows[0]
    raw_date = str(latest.get("date_prelevement") or "")
    info.sample_date = raw_date[:10] if raw_date else None
    info.conclusion = str(latest.get("conclusion_conformite_prelevement") or "").strip() or None

    bact = str(latest.get("conformite_limites_bact_prelevement") or "").strip().upper()
    phys = str(latest.get("conformite_limites_pc_prelevement") or "").strip().upper()

    def _map_conformity(code: str) -> bool | None:
        """Map Hub'Eau conformity code: C -> True, N/D -> False, S/empty -> None."""
        if code == "C":
            return True
        if code in ("N", "D"):
            return False
        # "S" (Sans objet / not tested in this sample) or empty -> not applicable
        return None

    info.conform_bacterio = _map_conformity(bact)
    info.conform_physico = _map_conformity(phys)

    for row in rows:
        if not isinstance(row, dict):
            continue
        label = str(row.get("libelle_parametre") or "").lower()
        code = str(row.get("code_parametre") or "")
        num = _parse_numeric(row)
        if num is None:
            continue

        if info.hardness_f is None and ("titre hydrotim" in label or "duret" in label or code == "1345"):
            info.hardness_f = round(num, 1)
            info.hardness_label = classify_hardness(info.hardness_f)
        elif info.ph is None and (label == "ph" or "potentiel en hydrog" in label or code == "1302"):
            info.ph = round(num, 2)
        elif info.chlorine_mg_l is None and ("chlore total" in label or "chlore libre" in label or code in ("1398", "1399")):
            info.chlorine_mg_l = round(num, 3)
        elif info.nitrates_mg_l is None and ("nitrate" in label or code == "1340"):
            info.nitrates_mg_l = round(num, 2)
        elif info.nitrites_mg_l is None and ("nitrite" in label or code == "1339"):
            info.nitrites_mg_l = round(num, 3)

    return info


async def async_fetch_water_quality(
    session: aiohttp.ClientSession, commune_code: str
) -> WaterQualityInfo:
    """Fetch recent ARS water quality samples for a French commune INSEE code."""
    if not commune_code:
        return WaterQualityInfo()

    url = f"{HUBEAU_DIS_URL}?code_commune={commune_code}&size=100"
    try:
        async with session.get(
            url,
            headers={"User-Agent": "DomoLink-Eau/1.0"},
            timeout=aiohttp.ClientTimeout(total=10),
        ) as resp:
            if resp.status not in (200, 206):
                return WaterQualityInfo()
            data: dict[str, Any] = json.loads(await resp.text())
    except Exception as err:
        _LOGGER.debug("Hub'Eau quality fetch error for %s: %s", commune_code, err)
        return WaterQualityInfo()

    rows = data.get("data")
    if not isinstance(rows, list):
        return WaterQualityInfo()
    return parse_hubeau_quality_rows(rows)
