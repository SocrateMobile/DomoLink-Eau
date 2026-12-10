"""Unit tests for postal-code -> commune -> distributor auto-detection."""
from __future__ import annotations

import asyncio

from custom_components.domolink_eau.const import (
    PROVIDER_LOCAL,
    PROVIDER_SAUR,
    PROVIDER_SEDIF,
    PROVIDER_SUEZ,
    PROVIDER_VEOLIA,
)
from custom_components.domolink_eau.discovery import (
    CommuneOption,
    async_detect_provider_for_commune,
    async_lookup_communes,
    map_distributor_to_provider,
)
from tests.conftest import FakeClientSession, FakeHttpResponse


def test_map_distributor_to_provider_all_operators() -> None:
    """Verify mapping for SEDIF (95880), Veolia, Suez, Saur, and municipal utilities."""
    assert map_distributor_to_provider("FRANCILIANE DE VEOLIA", "SEDIF") == (PROVIDER_SEDIF, "high")
    assert map_distributor_to_provider("VEOLIA EAU - COMPAGNIE GENERALE DES EAUX", "METROPOLE") == (PROVIDER_VEOLIA, "high")
    assert map_distributor_to_provider("SUEZ EAU FRANCE", "LYONNAISE DES EAUX") == (PROVIDER_SUEZ, "high")
    assert map_distributor_to_provider("SAUR", "SYNDICAT MIXTE") == (PROVIDER_SAUR, "high")
    assert map_distributor_to_provider("REGIE DE L'EAU BORDEAUX METROPOLE", "BORDEAUX") == (PROVIDER_LOCAL, "medium")
    assert map_distributor_to_provider(None, None) == (PROVIDER_LOCAL, "fallback")


def test_lookup_and_detect_95880_enghien_les_bains() -> None:
    """Verify 95880 resolves to Enghien-les-Bains (95210) -> SEDIF / Franciliane."""

    def handler(method: str, url: str, kwargs: dict) -> FakeHttpResponse:
        if "geo.api.gouv.fr/communes?codePostal=95880" in url:
            return FakeHttpResponse(200, [{"nom": "Enghien-les-Bains", "code": "95210", "codesPostaux": ["95880"]}])
        if "resultats_dis?code_commune=95210" in url:
            return FakeHttpResponse(
                206,
                {"data": [{"nom_distributeur": "FRANCILIANE DE VEOLIA", "nom_uge": "SEDIF", "nom_reseau": None}]},
            )
        if "communes_udi?code_commune=95210" in url:
            return FakeHttpResponse(206, {"data": [{"nom_reseau": "SEDIF 95 EAU DE MERY/OISE"}]})
        return FakeHttpResponse(404, {})

    sess = FakeClientSession(handler)
    communes = asyncio.run(async_lookup_communes(sess, "95880"))  # type: ignore[arg-type]
    assert len(communes) == 1
    assert communes[0] == CommuneOption(code_insee="95210", nom="Enghien-les-Bains", postal_code="95880")

    detected = asyncio.run(async_detect_provider_for_commune(sess, communes[0]))  # type: ignore[arg-type]
    assert detected.suggested_provider == PROVIDER_SEDIF
    assert detected.confidence == "high"
    assert detected.network_name == "SEDIF 95 EAU DE MERY/OISE"
