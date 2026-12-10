"""Security, privacy, and HACS/Hassfest compliance tests for DomoLink Eau."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
import struct
import types

from homeassistant.config_entries import ConfigEntry

from custom_components.domolink_eau import _async_register_frontend, _register_websocket_commands
from custom_components.domolink_eau.binary_sensor import BINARY_DESCRIPTIONS
from custom_components.domolink_eau.const import DOMAIN, PROVIDER_SEDIF
from custom_components.domolink_eau.coordinator import DomoLinkEauCoordinator
from custom_components.domolink_eau.diagnostics import async_get_config_entry_diagnostics
from custom_components.domolink_eau.models import (
    LeakAlertStatus,
    WaterContractInfo,
    WaterDailyPoint,
    WaterQualityInfo,
    WaterSnapshot,
)
from custom_components.domolink_eau.sensor import SENSOR_DESCRIPTIONS

REPO_ROOT = Path(__file__).resolve().parent.parent
COMP_DIR = REPO_ROOT / "custom_components" / "domolink_eau"


def _sample_snapshot() -> WaterSnapshot:
    return WaterSnapshot(
        contract=WaterContractInfo(
            provider=PROVIDER_SEDIF,
            provider_label="SEDIF — L'Eau d'Île-de-France (Franciliane)",
            commune_name="Enghien-les-Bains",
            commune_code_insee="95210",
            postal_code="95880",
            network_name="SEDIF 95 EAU DE MERY/OISE",
            contract_id="SECRET_CONTRACT_888",
            meter_id="SECRET_METER_777",
            price_per_m3=4.25,
        ),
        index_m3=150.250,
        last_reading_date="2026-12-08",
        daily_liters=240.0,
        month_m3=3.8,
        year_m3=92.4,
        estimated_month_cost_eur=16.15,
        daily_history=[WaterDailyPoint(date="2026-12-08", liters=240.0, index_m3=150.250)],
        quality=WaterQualityInfo(sample_date="2026-06-04", conform_bacterio=True, conform_physico=True, hardness_f=26.4, hardness_label="Dure"),
        leak=LeakAlertStatus(alert_active=False, daily_threshold_liters=800.0, rolling_avg_liters=220.0, ratio_vs_avg=1.09),
    )


def test_panel_and_websocket_commands_enforce_require_admin() -> None:
    """Verify panel is require_admin=True and all admin WS commands enforce @require_admin."""
    hass = types.SimpleNamespace(
        data={},
        http=types.SimpleNamespace(async_register_static_paths=lambda _: asyncio.sleep(0)),
        async_add_executor_job=lambda fn, *a: asyncio.sleep(0, result=fn(*a)),
    )
    asyncio.run(_async_register_frontend(hass))  # type: ignore[arg-type]
    _register_websocket_commands(hass)  # type: ignore[arg-type]

    panels = hass.data.get("_panels", [])
    assert len(panels) == 1
    assert panels[0]["require_admin"] is True

    ws_cmds = {fn.__name__: fn for fn in hass.data.get("_ws_cmds", [])}
    for fn_name in ("ws_get_snapshot", "ws_refresh_now", "ws_import_history"):
        assert getattr(ws_cmds[fn_name], "_ws_require_admin", False) is True
    assert getattr(ws_cmds["ws_get_card_data"], "_ws_require_admin", False) is False


def test_no_pii_leaked_in_card_data_or_sensor_attributes() -> None:
    """Ensure contract_id, meter_id, and postal_code never leak in card data or attributes."""
    snap = _sample_snapshot()
    forbidden = ["SECRET_CONTRACT_888", "SECRET_METER_777", "95880"]

    card_blob = json.dumps(snap.to_card_dict())
    for secret in forbidden:
        assert secret not in card_blob

    for desc in SENSOR_DESCRIPTIONS:
        if desc.attrs_fn:
            blob = json.dumps(desc.attrs_fn(snap))
            for secret in forbidden:
                assert secret not in blob

    for bdesc in BINARY_DESCRIPTIONS:
        if bdesc.attrs_fn:
            blob = json.dumps(bdesc.attrs_fn(snap))
            for secret in forbidden:
                assert secret not in blob


def test_diagnostics_redacts_secrets_and_identifiers() -> None:
    """Ensure diagnostics masks passwords, emails, contract_id, meter_id, and postal_code."""
    snap = _sample_snapshot()
    entry = ConfigEntry(
        entry_id="e1",
        data={
            "provider": PROVIDER_SEDIF,
            "username": "user_secret@example.com",
            "password": "PWD_SECRET_123",
            "contract_id": "SECRET_CONTRACT_888",
            "meter_id": "SECRET_METER_777",
            "postal_code": "95880",
        },
    )
    coord = object.__new__(DomoLinkEauCoordinator)
    coord.data = snap

    hass = types.SimpleNamespace(data={DOMAIN: {"e1": coord}})
    diag = asyncio.run(async_get_config_entry_diagnostics(hass, entry))  # type: ignore[arg-type]
    blob = json.dumps(diag)

    for secret in ("user_secret@example.com", "PWD_SECRET_123", "SECRET_CONTRACT_888", "SECRET_METER_777", "95880"):
        assert secret not in blob


def test_hassfest_brand_images_and_zero_external_cdn() -> None:
    """Verify exact Hassfest PNG dimensions and zero external CDN calls in frontend JS."""
    expected_dims = {
        "icon.png": (256, 256),
        "icon@2x.png": (512, 512),
        "logo.png": (750, 240),
        "logo@2x.png": (1500, 480),
    }
    brand_dir = COMP_DIR / "brand"
    assert {p.name for p in brand_dir.iterdir() if not p.name.startswith(".")} == set(expected_dims.keys())

    for fname, (exp_w, exp_h) in expected_dims.items():
        data = (brand_dir / fname).read_bytes()
        assert data[:8] == b"\x89PNG\r\n\x1a\n"
        w, h = struct.unpack(">II", data[16:24])
        assert (w, h) == (exp_w, exp_h)

    for js_file in (COMP_DIR / "frontend").glob("*.js"):
        txt = js_file.read_text(encoding="utf-8")
        for cdn in ("jsdelivr", "unpkg.com", "cdnjs.cloudflare.com", "https://", "http://"):
            assert cdn not in txt
