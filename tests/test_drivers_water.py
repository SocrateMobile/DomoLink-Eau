"""Unit tests for all 5 DomoLink Eau water drivers."""
from __future__ import annotations

import asyncio
import json

from custom_components.domolink_eau.drivers.local_only import LocalOnlyDriver
from custom_components.domolink_eau.drivers.saur import SaurDriver
from custom_components.domolink_eau.drivers.sedif import SedifDriver
from custom_components.domolink_eau.drivers.suez import SuezDriver
from custom_components.domolink_eau.drivers.veolia import VeoliaDriver
from tests.conftest import FakeClientSession, FakeHttpResponse


def test_sedif_aura_driver() -> None:
    """Verify SEDIF (95880) Salesforce Aura login, contract listing, and daily consumption."""

    def handler(method: str, url: str, kwargs: dict) -> FakeHttpResponse:
        if url.endswith("/s/login/"):
            return FakeHttpResponse(200, '{"fwuid":"fw123","APPLICATION@markup://siteforce:loginApp2":"app456"}')
        if "aura.ApexAction.execute=1" in url:
            body = str(kwargs.get("data"))
            if "LightningLoginFormController" in body:
                return FakeHttpResponse(
                    200,
                    'while(1);{"events":[{"attributes":{"values":{"url":"/s/frontdoor"}}}]}',
                )
            if "getActiveContracts" in body:
                return FakeHttpResponse(
                    200,
                    json.dumps({"actions": [{"state": "SUCCESS", "returnValue": [{"id": "CTR_95880", "meterId": "M_001", "label": "Enghien"}]}]}),
                )
            if "getDailyConsumption" in body:
                return FakeHttpResponse(
                    200,
                    json.dumps({
                        "actions": [{
                            "state": "SUCCESS",
                            "returnValue": [
                                {"date": "2026-12-07", "liters": 240, "indexM3": 142.240},
                                {"date": "2026-12-08", "liters": 310, "indexM3": 142.550},
                            ],
                        }]
                    }),
                )
        if "/s/frontdoor" in url:
            return FakeHttpResponse(200, '{"csrfToken":"csrf_sedif_ok"}')
        return FakeHttpResponse(404, {})

    drv = SedifDriver(FakeClientSession(handler), "user@example.com", "secret")  # type: ignore[arg-type]
    res = asyncio.run(drv.async_fetch_consumption())
    assert res["contract_id"] == "CTR_95880"
    assert res["index_m3"] == 142.550
    assert len(res["history"]) == 2
    assert res["history"][-1].liters == 310.0


def test_veolia_driver() -> None:
    """Verify Veolia Cognito + Sirius login & consumption on Calleo regional portal."""
    from custom_components.domolink_eau.drivers.veolia import (
        async_resolve_veolia_portal,
    )

    seen_client_ids: list[str] = []

    def handler(method: str, url: str, kwargs: dict) -> FakeHttpResponse:
        if "communes-nationales" in url:
            return FakeHttpResponse(
                200,
                [{"type_commune": "REDIRIGE", "url_redirection": "https://eaudelacall.monespace.eau.veolia.fr/"}],
            )
        if "cognito-idp.eu-west-3.amazonaws.com" in url:
            seen_client_ids.append((kwargs.get("json") or {}).get("ClientId", ""))
            return FakeHttpResponse(
                200,
                {"AuthenticationResult": {"AccessToken": "veo_jwt", "RefreshToken": "veo_ref", "ExpiresIn": 3600}},
            )
        if "/espace-client" in url:
            return FakeHttpResponse(
                200,
                {
                    "contacts": [
                        {
                            "id_contact": "C1",
                            "tiers": [
                                {
                                    "id": "T1",
                                    "abonnements": [
                                        {
                                            "id_abonnement": "ABO_CALL_1",
                                            "numero_compteur": "CALL_MTR_1",
                                            "adresse_de_branchement": "Lens (Calleo)",
                                        }
                                    ],
                                }
                            ],
                        }
                    ]
                },
            )
        if "/abonnements/ABO_CALL_1/facturation" in url:
            return FakeHttpResponse(
                200,
                {
                    "numero_pds": "PDS_62",
                    "date_debut_abonnement": "2024-01-01",
                    "dernier_index_releve": 88.0,
                    "date_index_releve": "2026-12-08",
                },
            )
        if "/consommations/ABO_CALL_1/journalieres" in url:
            return FakeHttpResponse(
                200,
                [{"dateReleve": "2026-12-08", "volumeLitre": 195, "index": 88.195, "typeReleve": "REEL"}],
            )
        return FakeHttpResponse(404, {})

    sess = FakeClientSession(handler)
    resolved = asyncio.run(async_resolve_veolia_portal(sess, "Lens"))  # type: ignore[arg-type]
    assert resolved == "eaudelacall.monespace.eau.veolia.fr"

    drv = VeoliaDriver(sess, "u@ex.fr", "pw", portal_url="https://eaudelacall.monespace.eau.veolia.fr/")  # type: ignore[arg-type]
    res = asyncio.run(drv.async_fetch_consumption(days=7))
    assert seen_client_ids == ["60di3vchcr6e5mk8iolbm14pn9"]
    assert res["contract_id"] == "ABO_CALL_1"
    assert res["index_m3"] == 88.195
    assert res["history"][-1].liters == 195.0


def test_veolia_two_contracts_never_switches_on_error() -> None:
    """Verify Veolia retries the configured contract on error and never switches to contracts[0]."""
    from custom_components.domolink_eau.drivers.base import WaterDriverError
    import pytest

    facturation_calls: list[str] = []
    fail_once = True

    def handler(method: str, url: str, kwargs: dict) -> FakeHttpResponse:
        nonlocal fail_once
        if "cognito-idp.eu-west-3.amazonaws.com" in url:
            return FakeHttpResponse(
                200,
                {"AuthenticationResult": {"AccessToken": "veo_jwt", "RefreshToken": "veo_ref", "ExpiresIn": 3600}},
            )
        if "/espace-client" in url:
            return FakeHttpResponse(
                200,
                {
                    "contacts": [
                        {
                            "tiers": [
                                {
                                    "abonnements": [
                                        {"id_abonnement": "ABO_1", "numero_compteur": "MTR_1", "adresse_de_branchement": "A"},
                                        {"id_abonnement": "ABO_2", "numero_compteur": "MTR_2", "adresse_de_branchement": "B"},
                                    ]
                                }
                            ]
                        }
                    ]
                },
            )
        if "/abonnements/" in url and "/facturation" in url:
            facturation_calls.append(url)
            if fail_once:
                fail_once = False
                return FakeHttpResponse(500, {"error": "temporary"})
            assert "/abonnements/ABO_2/facturation" in url
            return FakeHttpResponse(
                200,
                {
                    "numero_pds": "PDS_2",
                    "date_debut_abonnement": "2024-01-01",
                    "dernier_index_releve": 222.0,
                    "date_index_releve": "2026-12-08",
                },
            )
        if "/consommations/ABO_2/journalieres" in url:
            return FakeHttpResponse(
                200,
                [{"dateReleve": "2026-12-08", "volumeLitre": 120, "index": 222.12}],
            )
        return FakeHttpResponse(404, {})

    drv = VeoliaDriver(FakeClientSession(handler), "u@ex.fr", "pw")  # type: ignore[arg-type]
    res = asyncio.run(drv.async_fetch_consumption(contract_id="ABO_2", days=7))
    assert res["contract_id"] == "ABO_2"
    assert res["index_m3"] == 222.12
    assert all("/abonnements/ABO_2/" in u for u in facturation_calls)

    # Configured contract absent from list must raise WaterDriverError, not pick ABO_1
    with pytest.raises(WaterDriverError):
        asyncio.run(drv.async_fetch_consumption(contract_id="ABO_MISSING", days=7))


def test_suez_toutsurmoneau_driver() -> None:
    """Verify Suez escaped-JSON CSRF login, tsme_user_login fields, telemetry API, and expired-session re-auth."""
    from custom_components.domolink_eau.drivers.base import WaterAuthError, WaterDriverError
    import pytest

    seen_payloads: list[dict] = []
    seen_telemetry_calls: list[dict] = []
    login_count = 0
    expired_once = False

    def handler(method: str, url: str, kwargs: dict) -> FakeHttpResponse:
        nonlocal login_count, expired_once
        if "je-me-connecte" in url and method == "GET":
            return FakeHttpResponse(
                200,
                r'<script>var cfg = "{\u0022csrfToken\u0022\u003A\u0022csrf_suez_123\u0022,\u0022targetUrl\u0022\u003A\u0022/mon-compte-en-ligne\u0022}";</script>',
                cookies={"PHPSESSID": "suez_init"},
            )
        if "je-me-connecte" in url and method == "POST":
            login_count += 1
            data = kwargs.get("data") or {}
            seen_payloads.append(dict(data))
            return FakeHttpResponse(
                200,
                '<a href="/mon-compte-en-ligne/deconnexion">Déconnexion</a>',
                cookies={"eZSESSID": f"suez_sess_{login_count}"},
            )
        if "meters-list" in url:
            if not expired_once:
                # Simulate an expired session redirected to je-me-connecte
                expired_once = True
                resp = FakeHttpResponse(200, "<html>login page</html>")
                resp.url = "https://www.toutsurmoneau.fr/mon-compte-en-ligne/je-me-connecte"
                return resp
            return FakeHttpResponse(
                200,
                {
                    "code": "00",
                    "message": "OK",
                    "content": {
                        "clientCompteursPro": [
                            {"compteursPro": [{"idPDS": "1234567890"}]}
                        ]
                    },
                },
            )
        if "cel-consumption/telemetry" in url:
            seen_telemetry_calls.append(dict(kwargs.get("params") or {}))
            return FakeHttpResponse(
                200,
                {
                    "code": "00",
                    "message": "OK",
                    "content": {
                        "measures": [
                            {"date": "2026-12-08 00:00:00", "volume": 0.285, "index": 310.285},
                            {"date": "2026-12-09 00:00:00", "volume": None, "index": None},
                        ]
                    },
                },
            )
        return FakeHttpResponse(404, {})

    drv = SuezDriver(FakeClientSession(handler), "u@ex.fr", "pw")  # type: ignore[arg-type]
    res = asyncio.run(drv.async_fetch_consumption(days=90))
    assert login_count == 2  # initial login + automatic re-login after redirect to je-me-connecte
    assert seen_payloads[0] == {
        "_csrf_token": "csrf_suez_123",
        "tsme_user_login[_username]": "u@ex.fr",
        "tsme_user_login[_password]": "pw",
    }
    assert len(seen_telemetry_calls) >= 3  # fetched every month from start_dt up to today
    assert res["contract_id"] == "1234567890"
    assert res["index_m3"] == 310.285
    # Missing-volume day (2026-12-09) must be omitted, not turned into 0 L
    assert len(res["history"]) == 1
    assert res["history"][0].date == "2026-12-08"
    assert res["history"][0].liters == 285.0

    # Verify missing CSRF token raises WaterDriverError (not WaterAuthError)
    def no_token_handler(method: str, url: str, kwargs: dict) -> FakeHttpResponse:
        return FakeHttpResponse(200, "<html>no token here</html>")

    no_tok_drv = SuezDriver(FakeClientSession(no_token_handler), "u@ex.fr", "pw")  # type: ignore[arg-type]
    with pytest.raises(WaterDriverError):
        asyncio.run(no_tok_drv.async_authenticate())

    # Verify a failed login (200 with eZSESSID cookie still set on login page) raises WaterAuthError
    def bad_handler(method: str, url: str, kwargs: dict) -> FakeHttpResponse:
        assert "cookies" not in kwargs  # session cookie jar handles cookies, never overridden
        if "je-me-connecte" in url and method == "GET":
            return FakeHttpResponse(
                200,
                r'{"csrfToken":"tok_abc"}',
                cookies={"eZSESSID": "pre_login_cookie"},
            )
        if "je-me-connecte" in url and method == "POST":
            resp = FakeHttpResponse(
                200,
                '<form><input type="password" name="tsme_user_login[_password]"/></form>',
                cookies={"eZSESSID": "pre_login_cookie"},
            )
            resp.url = "https://www.toutsurmoneau.fr/mon-compte-en-ligne/je-me-connecte"
            return resp
        return FakeHttpResponse(404, {})

    bad_drv = SuezDriver(FakeClientSession(bad_handler), "u@ex.fr", "wrong")  # type: ignore[arg-type]
    with pytest.raises(WaterAuthError):
        asyncio.run(bad_drv.async_authenticate())


def test_saur_driver() -> None:
    """Verify Saur B2C Azure API auth and weekly consumption parsing."""

    def handler(method: str, url: str, kwargs: dict) -> FakeHttpResponse:
        if url.endswith("/admin/v2/auth"):
            return FakeHttpResponse(200, {"token": {"access_token": "saur_jwt"}, "defaultSectionId": "SEC_42"})
        if "section_subscription/SEC_42/consumptions/weekly" in url:
            return FakeHttpResponse(200, {"lastIndex": 55.4, "consumptions": [{"date": "2026-12-08", "value": 0.410}]})
        return FakeHttpResponse(404, {})

    drv = SaurDriver(FakeClientSession(handler), "u@ex.fr", "pw")  # type: ignore[arg-type]
    res = asyncio.run(drv.async_fetch_consumption())
    assert res["contract_id"] == "SEC_42"
    assert res["index_m3"] == 55.4
    assert res["history"][0].liters == 410.0


def test_local_only_driver_reads_ha_sensor() -> None:
    """Verify LocalOnlyDriver reads optional local HA sensor state safely."""
    import types

    hass = types.SimpleNamespace(
        states=types.SimpleNamespace(get=lambda eid: types.SimpleNamespace(state="123,456") if eid == "sensor.water_pulse" else None)
    )
    drv = LocalOnlyDriver(FakeClientSession(lambda *a: FakeHttpResponse(200, {})), local_entity_id="sensor.water_pulse", hass=hass)  # type: ignore[arg-type]
    res = asyncio.run(drv.async_fetch_consumption())
    assert res["index_m3"] == 123.456


def test_saur_regional_portal_atlantic_eau() -> None:
    """Loire-Atlantique (44) / Villeneuve-en-Retz auto-resolves to mon-espace.saur-atlantic-eau.fr."""
    from unittest.mock import MagicMock

    from custom_components.domolink_eau.drivers.saur import (
        SaurDriver,
        normalize_saur_portal,
        resolve_saur_portal,
    )

    assert resolve_saur_portal(postal_code="44580", distributor_raw="SAUR", network_name="SECTEUR MACHECOUL-ST MÊME") == "mon-espace.saur-atlantic-eau.fr"
    assert normalize_saur_portal("https://mon-espace.saur-atlantic-eau.fr/") == "mon-espace.saur-atlantic-eau.fr"
    drv = SaurDriver(MagicMock(), username="u@e.fr", password="p", portal_url="https://mon-espace.saur-atlantic-eau.fr")
    assert drv.portal == "mon-espace.saur-atlantic-eau.fr"
    assert drv._origin == "https://mon-espace.saur-atlantic-eau.fr"


def test_omega_eaureca_carcassonne_driver() -> None:
    """Eaureca Carcassonne Agglo (JVS OMEGA JSON:API) auth, contracts, teleindex2, and discovery."""
    import asyncio
    from custom_components.domolink_eau.const import PROVIDER_OMEGA
    from custom_components.domolink_eau.discovery import map_distributor_to_provider
    from custom_components.domolink_eau.drivers.omega import OmegaDriver, resolve_omega_portal

    assert map_distributor_to_provider("REGIE EAURECA CARCASSONNE AGGLO")[0] == PROVIDER_OMEGA
    assert resolve_omega_portal(postal_code="11000", distributor_raw="EAURECA") == "eaureca.carcassonne-agglo.fr"

    class _FakeResp:
        def __init__(self, status: int, data: dict, headers: dict | None = None) -> None:
            self.status = status
            self._data = data
            self.headers = headers or {}

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def json(self, content_type=None):
            return self._data

    class _FakeSession:
        def post(self, url: str, json=None, headers=None, **kwargs):
            assert url.endswith("/api/v1/iclients/signin")
            assert json["data"]["type"] == "POICL_Signin"
            return _FakeResp(
                200,
                {
                    "data": {"id": "usr_1", "type": "POICL_User"},
                    "included": [
                        {
                            "id": "C11000",
                            "type": "POICL_Contrat",
                            "attributes": {"reference": "11000-42", "adresse": "Carcassonne"},
                        }
                    ],
                },
                headers={"Authorization": "Bearer omega_jwt_123", "App-Id": "eaureca-app"},
            )

        def get(self, url: str, headers=None, **kwargs):
            assert headers["Authorization"] == "Bearer omega_jwt_123"
            assert headers["App-Id"] == "eaureca-app"
            if "/teleindex2/" in url:
                return _FakeResp(
                    200,
                    {
                        "data": [
                            {
                                "id": "1",
                                "type": "PORLV_Teleconso2",
                                "attributes": {"date": "2026-12-26", "conso": 0.35, "index": 142.5},
                            }
                        ]
                    },
                )
            return _FakeResp(200, {"data": []})

    async def _run() -> None:
        drv = OmegaDriver(
            _FakeSession(),  # type: ignore[arg-type]
            username="abon@carcassonne.fr",
            password="secret",
            portal_url="https://eaureca.carcassonne-agglo.fr/public",
        )
        assert drv.portal == "eaureca.carcassonne-agglo.fr"
        await drv.async_authenticate()
        contracts = await drv.async_list_contracts()
        assert len(contracts) == 1
        assert contracts[0]["id"] == "C11000"

        res = await drv.async_fetch_consumption("C11000")
        assert res["index_m3"] == 142.5
        assert len(res["history"]) == 1
        assert res["history"][0].liters == 350.0

    asyncio.run(_run())
