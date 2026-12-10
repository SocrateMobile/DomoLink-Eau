"""Unit tests for Hub'Eau official ARS sanitary water quality parsing."""
from __future__ import annotations

import asyncio

from custom_components.domolink_eau.hubeau_quality import (
    async_fetch_water_quality,
    classify_hardness,
    parse_hubeau_quality_rows,
)
from tests.conftest import FakeClientSession, FakeHttpResponse


def test_parse_hubeau_quality_rows_handles_french_commas_and_lt_values() -> None:
    """Verify hardness °f, pH, chlorine, nitrates, nitrites (<0,01), and conformity flags."""
    rows = [
        {
            "date_prelevement": "2026-06-04T11:57:00Z",
            "conclusion_conformite_prelevement": "Eau d'alimentation conforme aux exigences de qualité en vigueur.",
            "conformite_limites_bact_prelevement": "C",
            "conformite_limites_pc_prelevement": "C",
            "libelle_parametre": "Titre hydrotimétrique",
            "code_parametre": "1345",
            "resultat_numerique": 26.4,
            "resultat_alphanumerique": "26,4",
        },
        {
            "libelle_parametre": "Chlore total",
            "code_parametre": "1398",
            "resultat_alphanumerique": "0,29",
        },
        {
            "libelle_parametre": "Nitrites (en NO2)",
            "code_parametre": "1339",
            "resultat_alphanumerique": "<0,01",
        },
        {
            "libelle_parametre": "Nitrates (en NO3)",
            "code_parametre": "1340",
            "resultat_alphanumerique": "18,5",
        },
        {
            "libelle_parametre": "pH",
            "code_parametre": "1302",
            "resultat_alphanumerique": "7,42",
        },
    ]

    q = parse_hubeau_quality_rows(rows)
    assert q.sample_date == "2026-06-04"
    assert q.conform_bacterio is True
    assert q.conform_physico is True
    assert q.hardness_f == 26.4
    assert q.hardness_label == "Dure"
    assert q.chlorine_mg_l == 0.29
    assert q.nitrites_mg_l == 0.01
    assert q.nitrates_mg_l == 18.5
    assert q.ph == 7.42
    assert classify_hardness(10.0) == "Douce"
    assert classify_hardness(38.0) == "Très dure"


def test_async_fetch_water_quality_accepts_http_206_partial_content() -> None:
    """Hub'Eau returns HTTP 206 when size < total count; verify we parse it cleanly."""

    def handler(method: str, url: str, kwargs: dict) -> FakeHttpResponse:
        return FakeHttpResponse(
            206,
            {
                "count": 2869,
                "data": [
                    {
                        "date_prelevement": "2026-06-04T11:57:00Z",
                        "conformite_limites_bact_prelevement": "C",
                        "conformite_limites_pc_prelevement": "C",
                        "libelle_parametre": "Titre hydrotimétrique",
                        "code_parametre": "1345",
                        "resultat_numerique": 24.5,
                    }
                ],
            },
        )

    sess = FakeClientSession(handler)
    q = asyncio.run(async_fetch_water_quality(sess, "95210"))  # type: ignore[arg-type]
    assert q.hardness_f == 24.5
    assert q.hardness_label == "Moyennement dure"
    assert q.conform_bacterio is True
