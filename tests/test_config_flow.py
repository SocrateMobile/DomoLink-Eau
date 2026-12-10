"""Unit tests for DomoLinkEauConfigFlow (95880 postal code flow) and OptionsFlow."""
from __future__ import annotations

import asyncio
import json
import types

from homeassistant.config_entries import ConfigEntry

from custom_components.domolink_eau.config_flow import DomoLinkEauConfigFlow
from custom_components.domolink_eau.const import (
    CONF_PASSWORD,
    CONF_POSTAL_CODE,
    CONF_PROVIDER,
    CONF_USERNAME,
    PROVIDER_SEDIF,
)
from tests.conftest import FakeClientSession, FakeHttpResponse


def test_config_flow_95880_auto_detect_sedif_to_entry() -> None:
    """Verify 95880 -> Enghien-les-Bains -> SEDIF Franciliane -> login -> ConfigEntry."""

    def handler(method: str, url: str, kwargs: dict) -> FakeHttpResponse:
        if "geo.api.gouv.fr/communes?codePostal=95880" in url:
            return FakeHttpResponse(200, [{"nom": "Enghien-les-Bains", "code": "95210", "codesPostaux": ["95880"]}])
        if "resultats_dis?code_commune=95210" in url:
            return FakeHttpResponse(200, {"data": [{"nom_distributeur": "FRANCILIANE DE VEOLIA", "nom_uge": "SEDIF"}]})
        if "communes_udi?code_commune=95210" in url:
            return FakeHttpResponse(200, {"data": [{"nom_reseau": "SEDIF 95 EAU DE MERY/OISE"}]})
        if url.endswith("/s/login/"):
            return FakeHttpResponse(200, '{"fwuid":"fw123"}')
        if "aura.ApexAction.execute=1" in url:
            body = str(kwargs.get("data"))
            if "LightningLoginFormController" in body:
                return FakeHttpResponse(200, 'while(1);{"events":[{"attributes":{"values":{"url":"/s/frontdoor"}}}]}')
            if "getActiveContracts" in body:
                return FakeHttpResponse(200, json.dumps({"actions": [{"state": "SUCCESS", "returnValue": [{"id": "CTR_95880", "meterId": "M1", "label": "Enghien"}]}]}))
        if "/s/frontdoor" in url:
            return FakeHttpResponse(200, '{"csrfToken":"csrf_ok"}')
        return FakeHttpResponse(404, {})

    flow = DomoLinkEauConfigFlow()
    flow.hass = types.SimpleNamespace(data={}, _session=FakeClientSession(handler))

    # Step 1: enter postal code 95880 -> skips commune step (only 1 match) -> provider step
    r1 = asyncio.run(flow.async_step_user({CONF_POSTAL_CODE: "95880"}))
    assert r1["type"] == "form"
    assert r1["step_id"] == "provider"

    # Step 2: confirm suggested provider SEDIF -> credentials step
    r2 = asyncio.run(flow.async_step_provider({CONF_PROVIDER: PROVIDER_SEDIF}))
    assert r2["type"] == "form"
    assert r2["step_id"] == "credentials"

    # Step 3: submit credentials -> creates entry
    r3 = asyncio.run(flow.async_step_credentials({CONF_USERNAME: "jf@example.com", CONF_PASSWORD: "pwd"}))
    assert r3["type"] == "create_entry"
    assert r3["title"] == "Eau — Enghien-les-Bains"
    assert r3["data"][CONF_PROVIDER] == PROVIDER_SEDIF
    assert r3["data"]["contract_id"] == "CTR_95880"


def test_options_flow_without_readonly_config_entry_crash() -> None:
    """Ensure OptionsFlow reads self.config_entry safely without __init__ assignment."""
    entry = ConfigEntry(entry_id="e1", data={CONF_PROVIDER: PROVIDER_SEDIF}, options={"price_per_m3": 4.35})
    opt_flow = DomoLinkEauConfigFlow.async_get_options_flow(entry)
    opt_flow._config_entry = entry

    form = asyncio.run(opt_flow.async_step_init())
    assert form["type"] == "form"

    saved = asyncio.run(
        opt_flow.async_step_init(
            {"price_per_m3": 4.5, "leak_daily_threshold_liters": 900.0, "leak_ratio_vs_avg": 2.5, "auto_import_stats": True}
        )
    )
    assert saved["type"] == "create_entry"
    assert saved["data"]["price_per_m3"] == 4.5
