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
