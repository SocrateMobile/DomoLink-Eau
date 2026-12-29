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


def _coerce_utc_datetime(value: Any) -> datetime | None:
    """Convert a Recorder timestamp (epoch float/int or datetime) to UTC datetime."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)
    try:
        return datetime.fromtimestamp(float(value), tz=timezone.utc)
    except (TypeError, ValueError, OSError):
        return None


def build_cumulative_m3_statistics(
    history: list[WaterDailyPoint],
    current_index_m3: float | None = None,
    last_start: datetime | None = None,
    last_sum: float | None = None,
) -> list[dict[str, Any]]:
    """Build hourly-aligned cumulative m³ statistics points for HA Recorder.

    When ``last_start`` and ``last_sum`` are provided (from ``get_last_statistics``),
    only days strictly newer than ``last_start`` are emitted and the running sum
    continues monotonically from ``last_sum`` so a moving fetch window never
    corrupts existing Recorder history.
    """
    if not history:
        return []

    ordered = sorted(history, key=lambda p: p.date)

    if last_start is not None and last_sum is not None:
        running_sum = float(last_sum)
        points: list[dict[str, Any]] = []
        for p in ordered:
            dt = datetime.strptime(p.date, "%Y-%m-%d").replace(tzinfo=timezone.utc)
            if dt <= last_start:
                continue
            delta_m3 = max(0.0, p.liters) / 1000.0
            running_sum += delta_m3
            sum_val = round(running_sum, 4)
            state_val = round(float(p.index_m3), 4) if p.index_m3 is not None else sum_val
            points.append(
                {"start": dt, "state": state_val, "sum": sum_val, "delta_m3": delta_m3}
            )
        return points

    # First import (no prior stored statistics): use absolute meter index if all points have it
    has_abs = all(p.index_m3 is not None for p in ordered)
    points = []

    if has_abs:
        for p in ordered:
            dt = datetime.strptime(p.date, "%Y-%m-%d").replace(tzinfo=timezone.utc)
            val = round(float(p.index_m3), 4)
            delta_m3 = max(0.0, p.liters) / 1000.0
            points.append({"start": dt, "state": val, "sum": val, "delta_m3": delta_m3})
        return points

    total_m3 = sum(max(0.0, p.liters) / 1000.0 for p in ordered)
    running_sum = max(0.0, (current_index_m3 or total_m3) - total_m3)
    for p in ordered:
        delta_m3 = max(0.0, p.liters) / 1000.0
        running_sum += delta_m3
        dt = datetime.strptime(p.date, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        val = round(running_sum, 4)
        points.append({"start": dt, "state": val, "sum": val, "delta_m3": delta_m3})
    return points


async def _async_get_last_stat(
    hass: HomeAssistant, statistic_id: str
) -> tuple[datetime | None, float | None]:
    """Read the last stored row for ``statistic_id`` via Recorder get_last_statistics."""
    try:
        from homeassistant.components.recorder import get_instance
        from homeassistant.components.recorder.statistics import get_last_statistics
    except ImportError:
        return None, None

    try:
        recorder = get_instance(hass)
        last_stats = await recorder.async_add_executor_job(
            get_last_statistics, hass, 1, statistic_id, True, {"sum", "state"}
        )
    except Exception as err:
        _LOGGER.debug("Could not read last statistics for %s: %s", statistic_id, err)
        return None, None

    entries = last_stats.get(statistic_id) if isinstance(last_stats, dict) else None
    if not entries:
        return None, None
    last_row = entries[0]
    last_start = _coerce_utc_datetime(last_row.get("start"))
    raw_sum = last_row.get("sum")
    if raw_sum is None:
        raw_sum = last_row.get("state")
    last_sum = float(raw_sum) if raw_sum is not None else None
    return last_start, last_sum


async def async_import_water_statistics(
    hass: HomeAssistant,
    statistic_id: str,
    name: str,
    history: list[WaterDailyPoint],
    current_index_m3: float | None = None,
    price_per_m3: float | None = None,
) -> int:
    """Import daily water volume (m³) and optional cost (EUR) into HA Recorder for Energy Dashboard."""
    if not history:
        return 0

    try:
        from homeassistant.components.recorder.models import StatisticData, StatisticMetaData
        from homeassistant.components.recorder.statistics import async_add_external_statistics
        from homeassistant.const import UnitOfVolume
    except ImportError:
        _LOGGER.debug("Recorder statistics API unavailable in current environment")
        return 0

    last_start, last_sum = await _async_get_last_stat(hass, statistic_id)
    rows = build_cumulative_m3_statistics(
        history,
        current_index_m3=current_index_m3,
        last_start=last_start,
        last_sum=last_sum,
    )

    source = statistic_id.split(":")[0]
    imported_count = 0

    if rows:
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
        imported_count = len(stat_data)

    # Also import external EUR cost statistic continuing from its own last stored sum
    if price_per_m3 is not None and price_per_m3 > 0:
        cost_stat_id = (
            statistic_id.replace("_water_index", "_water_cost")
            if "_water_index" in statistic_id
            else f"{statistic_id}_cost"
        )
        cost_last_start, cost_last_sum = await _async_get_last_stat(hass, cost_stat_id)
        cost_data: list[StatisticData] = []
        if cost_last_start is not None and cost_last_sum is not None:
            cost_running = float(cost_last_sum)
            for p in sorted(history, key=lambda pt: pt.date):
                dt = datetime.strptime(p.date, "%Y-%m-%d").replace(tzinfo=timezone.utc)
                if dt <= cost_last_start:
                    continue
                delta_eur = (max(0.0, p.liters) / 1000.0) * price_per_m3
                cost_running += delta_eur
                val_eur = round(cost_running, 4)
                cost_data.append(StatisticData(start=dt, state=val_eur, sum=val_eur))
        elif rows:
            cost_data = [
                StatisticData(
                    start=r["start"],
                    state=round(r["state"] * price_per_m3, 4),
                    sum=round(r["sum"] * price_per_m3, 4),
                )
                for r in rows
            ]

        if cost_data:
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

            async_add_external_statistics(hass, cost_meta, cost_data)

    return imported_count
