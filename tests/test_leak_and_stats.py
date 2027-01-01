"""Unit tests for leak detection and cumulative m³ Energy statistics."""
from __future__ import annotations

from custom_components.domolink_eau.models import WaterDailyPoint
from custom_components.domolink_eau.statistics_importer import (
    build_cumulative_m3_statistics,
    evaluate_leak_alert,
)


def test_evaluate_leak_alert_detects_spike_and_threshold() -> None:
    """Verify leak alert triggers on high daily volume or 2.5x spike vs 14-day average."""
    history = [
        WaterDailyPoint(date=f"2026-12-{day:02d}", liters=220.0)
        for day in range(1, 15)
    ]
    normal = evaluate_leak_alert(history, daily_threshold_liters=800.0, ratio_threshold=2.5)
    assert normal.alert_active is False

    spike_history = history + [WaterDailyPoint(date="2026-12-15", liters=920.0)]
    alert = evaluate_leak_alert(spike_history, daily_threshold_liters=800.0, ratio_threshold=2.5)
    assert alert.alert_active is True
    assert alert.rolling_avg_liters == 220.0
    assert alert.ratio_vs_avg is not None and alert.ratio_vs_avg > 4.0


def test_build_cumulative_m3_statistics() -> None:
    """Verify cumulative m³ series reconstruction for HA Energy Dashboard."""
    history = [
        WaterDailyPoint(date="2026-12-01", liters=200.0),
        WaterDailyPoint(date="2026-12-02", liters=300.0),
    ]
    stats = build_cumulative_m3_statistics(history, current_index_m3=100.5)
    assert len(stats) == 2
    assert stats[0]["sum"] == 100.2
    assert stats[1]["sum"] == 100.5


def test_build_cumulative_m3_statistics_continues_from_last_stat() -> None:
    """When last_start/last_sum are provided, only newer days are emitted continuing monotonically from last_sum."""
    from datetime import datetime, timezone

    history = [
        WaterDailyPoint(date="2026-12-01", liters=200.0, index_m3=None),
        WaterDailyPoint(date="2026-12-02", liters=300.0, index_m3=None),
        WaterDailyPoint(date="2026-12-03", liters=150.0, index_m3=None),
        WaterDailyPoint(date="2026-12-04", liters=250.0, index_m3=None),
    ]
    last_start = datetime(2026, 12, 2, tzinfo=timezone.utc)
    rows = build_cumulative_m3_statistics(history, last_start=last_start, last_sum=100.5)
    assert len(rows) == 2
    assert rows[0]["start"] == datetime(2026, 12, 3, tzinfo=timezone.utc)
    assert rows[0]["sum"] == 100.65
    assert rows[1]["start"] == datetime(2026, 12, 4, tzinfo=timezone.utc)
    assert rows[1]["sum"] == 100.9


def test_build_cumulative_m3_statistics_stops_at_first_missing_day() -> None:
    """Recent missing days (<=7 days old) pause import; older gaps / weekly readings continue."""
    from datetime import datetime, timezone

    # Reference date = 2026-12-05 -> 2026-12-03 is only 2 days old (recent gap)
    ref_now = datetime(2026, 12, 5, tzinfo=timezone.utc)
    history = [
        WaterDailyPoint(date="2026-12-01", liters=200.0),
        WaterDailyPoint(date="2026-12-02", liters=300.0),
        WaterDailyPoint(date="2026-12-04", liters=250.0),
    ]
    last_start = datetime(2026, 12, 2, tzinfo=timezone.utc)
    rows = build_cumulative_m3_statistics(
        history, last_start=last_start, last_sum=100.5, now=ref_now
    )
    assert rows == []

    # First import also pauses at a recent gap
    first_rows = build_cumulative_m3_statistics(history, current_index_m3=100.5, now=ref_now)
    assert [r["start"] for r in first_rows] == [
        datetime(2026, 12, 1, tzinfo=timezone.utc),
        datetime(2026, 12, 2, tzinfo=timezone.utc),
    ]

    # Once the gap is older than 7 days (ref_now = 2026-12-20), import continues past it
    later_now = datetime(2026, 12, 20, tzinfo=timezone.utc)
    resumed = build_cumulative_m3_statistics(
        history, last_start=last_start, last_sum=100.5, now=later_now
    )
    assert len(resumed) == 1
    assert resumed[0]["start"] == datetime(2026, 12, 4, tzinfo=timezone.utc)
    assert resumed[0]["sum"] == 100.75

    # Weekly readings (e.g., Saur) older than 7 days are all imported, not blocked on the first point
    weekly = [
        WaterDailyPoint(date="2026-11-01", liters=1400.0),
        WaterDailyPoint(date="2026-11-08", liters=1500.0),
        WaterDailyPoint(date="2026-11-15", liters=1600.0),
    ]
    weekly_rows = build_cumulative_m3_statistics(weekly, current_index_m3=200.0, now=later_now)
    assert len(weekly_rows) == 3
    assert weekly_rows[-1]["sum"] == 200.0


def test_async_import_skips_when_last_stat_read_fails() -> None:
    """If get_last_statistics fails, skip import instead of rewriting from a new baseline."""
    import asyncio
    import sys
    import types

    from custom_components.domolink_eau.statistics_importer import async_import_water_statistics

    added: list[object] = []

    rec_mod = types.ModuleType("homeassistant.components.recorder")

    class _BadRecorder:
        async def async_add_executor_job(self, fn, *args):
            raise RuntimeError("DB busy")

    rec_mod.get_instance = lambda hass: _BadRecorder()

    models_mod = types.ModuleType("homeassistant.components.recorder.models")
    models_mod.StatisticData = lambda **kw: kw
    models_mod.StatisticMetaData = lambda **kw: kw

    stats_mod = types.ModuleType("homeassistant.components.recorder.statistics")
    stats_mod.get_last_statistics = lambda *a, **kw: {}
    stats_mod.async_add_external_statistics = lambda hass, meta, data: added.append((meta, data))

    saved = {
        k: sys.modules.get(k)
        for k in (
            "homeassistant.components.recorder",
            "homeassistant.components.recorder.models",
            "homeassistant.components.recorder.statistics",
        )
    }
    try:
        sys.modules["homeassistant.components.recorder"] = rec_mod
        sys.modules["homeassistant.components.recorder.models"] = models_mod
        sys.modules["homeassistant.components.recorder.statistics"] = stats_mod

        count = asyncio.run(
            async_import_water_statistics(
                object(),  # type: ignore[arg-type]
                "domolink_eau:test_water_index",
                "Test",
                [WaterDailyPoint(date="2026-12-01", liters=200.0)],
                price_per_m3=4.5,
            )
        )
        assert count == 0
        assert added == []
    finally:
        for k, v in saved.items():
            if v is None:
                sys.modules.pop(k, None)
            else:
                sys.modules[k] = v


def test_manual_import_history_skips_when_history_incomplete() -> None:
    """Coordinator.async_import_history must skip importing when snapshot.history_incomplete is True."""
    import asyncio
    from types import SimpleNamespace

    from custom_components.domolink_eau.coordinator import DomoLinkEauCoordinator
    from custom_components.domolink_eau.models import WaterContractInfo, WaterSnapshot

    coord = object.__new__(DomoLinkEauCoordinator)
    coord.entry = SimpleNamespace(entry_id="test_id", data={"commune_name": "Test"}, options={})
    coord.hass = SimpleNamespace()
    coord.data = WaterSnapshot(
        contract=WaterContractInfo(
            provider="veolia",
            provider_label="Veolia",
            commune_name="Test",
            commune_code_insee="00000",
            postal_code="00000",
        ),
        daily_history=[WaterDailyPoint(date="2026-12-01", liters=200.0)],
        history_incomplete=True,
    )
    assert asyncio.run(coord.async_import_history()) == 0
