"""Leak detection & Home Assistant Energy Dashboard long-term statistics importer."""
from __future__ import annotations

from datetime import datetime, timezone
import logging
from typing import Any

from homeassistant.core import HomeAssistant

from .models import LeakAlertStatus, WaterDailyPoint

_LOGGER = logging.getLogger(__name__)


def evaluate_leak_alert(
    history: list[WaterDailyPoint],
    daily_threshold_liters: float = 800.0,
    ratio_threshold: float = 2.5,
) -> LeakAlertStatus:
    """Evaluate potential water leak or abnormal overconsumption from daily history."""
    if not history:
        return LeakAlertStatus(
            alert_active=False,
            daily_threshold_liters=daily_threshold_liters,
        )

    sorted_pts = sorted(history, key=lambda p: p.date)
    latest = sorted_pts[-1]
    prev_window = [p.liters for p in sorted_pts[-15:-1] if p.liters >= 0]

    rolling_avg = (
        round(sum(prev_window) / len(prev_window), 1) if prev_window else None
    )
    ratio = (
        round(latest.liters / rolling_avg, 2)
        if rolling_avg is not None and rolling_avg > 10.0
        else None
    )

    reasons: list[str] = []
    if latest.liters >= daily_threshold_liters:
        reasons.append(
            f"Volume du {latest.date} ({latest.liters:.0f} L) ≥ seuil ({daily_threshold_liters:.0f} L)"
        )
    if ratio is not None and ratio >= ratio_threshold and latest.liters >= 150.0:
        reasons.append(
            f"Pic ×{ratio:.1f} vs moyenne 14j ({rolling_avg:.0f} L/j)"
        )

    return LeakAlertStatus(
        alert_active=bool(reasons),
        reason=" • ".join(reasons) if reasons else None,
        daily_threshold_liters=daily_threshold_liters,
        rolling_avg_liters=rolling_avg,
        ratio_vs_avg=ratio,
    )


def build_cumulative_m3_statistics(
    history: list[WaterDailyPoint],
    current_index_m3: float | None = None,
) -> list[dict[str, Any]]:
    """Build hourly-aligned cumulative m³ statistics points for HA Recorder."""
    if not history:
        return []

    ordered = sorted(history, key=lambda p: p.date)
    # If absolute index is known on points, use them directly; otherwise reconstruct backward from current_index_m3
    has_abs = all(p.index_m3 is not None for p in ordered)
    points: list[dict[str, Any]] = []

    if has_abs:
        for p in ordered:
            dt = datetime.strptime(p.date, "%Y-%m-%d").replace(tzinfo=timezone.utc)
            points.append({"start": dt, "state": round(float(p.index_m3), 4), "sum": round(float(p.index_m3), 4)})
        return points

    total_m3 = sum(max(0.0, p.liters) / 1000.0 for p in ordered)
    running_sum = max(0.0, (current_index_m3 or total_m3) - total_m3)
    for p in ordered:
        running_sum += max(0.0, p.liters) / 1000.0
        dt = datetime.strptime(p.date, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        val = round(running_sum, 4)
        points.append({"start": dt, "state": val, "sum": val})
    return points


async def async_import_water_statistics(
    hass: HomeAssistant,
    statistic_id: str,
    name: str,
    history: list[WaterDailyPoint],
    current_index_m3: float | None = None,
    price_per_m3: float | None = None,
) -> int:
    """Import daily water volume (m³) and optional cost (EUR) into HA Recorder for Energy Dashboard."""
    rows = build_cumulative_m3_statistics(history, current_index_m3=current_index_m3)
    if not rows:
        return 0

    try:
        from homeassistant.components.recorder.models import StatisticData, StatisticMetaData
        from homeassistant.components.recorder.statistics import async_add_external_statistics
        from homeassistant.const import UnitOfVolume
    except ImportError:
        _LOGGER.debug("Recorder statistics API unavailable in current environment")
        return 0

    source = statistic_id.split(":")[0]
    meta_kwargs: dict[str, Any] = {
        "has_sum": True,
        "name": name,
        "source": source,
        "statistic_id": statistic_id,
        "unit_of_measurement": UnitOfVolume.CUBIC_METERS,
    }
    try:
        from homeassistant.components.recorder.models import StatisticMeanType

        meta_kwargs["mean_type"] = StatisticMeanType.NONE
        meta_kwargs["unit_class"] = "volume"
    except ImportError:
        meta_kwargs["has_mean"] = False

    try:
        meta = StatisticMetaData(**meta_kwargs)
    except TypeError:
        meta_kwargs.pop("unit_class", None)
        meta = StatisticMetaData(**meta_kwargs)
    stat_data = [
        StatisticData(start=r["start"], state=r["state"], sum=r["sum"])
        for r in rows
    ]
    async_add_external_statistics(hass, meta, stat_data)

    # Also import external EUR cost statistic so Energy Dashboard can track costs with external volume stats
    if price_per_m3 is not None and price_per_m3 > 0:
        cost_stat_id = (
            statistic_id.replace("_water_index", "_water_cost")
            if "_water_index" in statistic_id
            else f"{statistic_id}_cost"
        )
        cost_meta_kwargs: dict[str, Any] = {
            "has_sum": True,
            "name": f"{name} (Coût)",
            "source": source,
            "statistic_id": cost_stat_id,
            "unit_of_measurement": "EUR",
        }
        try:
            from homeassistant.components.recorder.models import StatisticMeanType

            cost_meta_kwargs["mean_type"] = StatisticMeanType.NONE
            cost_meta_kwargs["unit_class"] = None
        except ImportError:
            cost_meta_kwargs["has_mean"] = False

        try:
            cost_meta = StatisticMetaData(**cost_meta_kwargs)
        except TypeError:
            cost_meta_kwargs.pop("unit_class", None)
            cost_meta = StatisticMetaData(**cost_meta_kwargs)

        cost_data = [
            StatisticData(
                start=r["start"],
                state=round(r["state"] * price_per_m3, 2),
                sum=round(r["sum"] * price_per_m3, 2),
            )
            for r in rows
        ]
        async_add_external_statistics(hass, cost_meta, cost_data)

    return len(stat_data)
