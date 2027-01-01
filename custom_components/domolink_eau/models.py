"""Normalized data models for DomoLink Eau."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal

ProviderType = Literal["sedif_franciliane", "veolia", "suez", "saur", "omega", "stgs", "local_only"]


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat()


@dataclass(slots=True)
class WaterDailyPoint:
    """One daily consumption data point."""

    date: str  # YYYY-MM-DD
    liters: float
    index_m3: float | None = None
    estimated: bool = False


@dataclass(slots=True)
class WaterContractInfo:
    """Metadata of the water contract and commune."""

    provider: ProviderType
    provider_label: str
    commune_name: str
    commune_code_insee: str
    postal_code: str
    network_name: str | None = None
    contract_id: str | None = None
    meter_id: str | None = None
    price_per_m3: float | None = None


@dataclass(slots=True)
class WaterQualityInfo:
    """Official ARS sanitary water quality summary (Hub'Eau)."""

    sample_date: str | None = None
    conform_bacterio: bool | None = None
    conform_physico: bool | None = None
    hardness_f: float | None = None
    hardness_label: str | None = None
    ph: float | None = None
    chlorine_mg_l: float | None = None
    nitrates_mg_l: float | None = None
    nitrites_mg_l: float | None = None
    conclusion: str | None = None


@dataclass(slots=True)
class LeakAlertStatus:
    """Leak / overconsumption detection status."""

    alert_active: bool = False
    reason: str | None = None
    daily_threshold_liters: float = 800.0
    rolling_avg_liters: float | None = None
    ratio_vs_avg: float | None = None


@dataclass(slots=True)
class WaterSnapshot:
    """Complete normalized snapshot of one water meter & commune quality."""

    contract: WaterContractInfo
    index_m3: float | None = None
    last_reading_date: str | None = None
    daily_liters: float | None = None
    month_m3: float | None = None
    year_m3: float | None = None
    estimated_month_cost_eur: float | None = None
    daily_history: list[WaterDailyPoint] = field(default_factory=list)
    history_incomplete: bool = False
    quality: WaterQualityInfo = field(default_factory=WaterQualityInfo)
    leak: LeakAlertStatus = field(default_factory=LeakAlertStatus)
    last_sync_utc: str = field(default_factory=utc_now_iso)

    def to_admin_dict(self) -> dict[str, Any]:
        """Serialize full snapshot for admin-only panel WebSocket."""
        return asdict(self)

    def to_card_dict(self) -> dict[str, Any]:
        """Serialize strictly non-sensitive summary for Lovelace dashboard cards.

        Excludes contract_id, meter_id, postal_code, and any account identifiers.
        """
        return {
            "provider": self.contract.provider,
            "provider_label": self.contract.provider_label,
            "commune_name": self.contract.commune_name,
            "network_name": self.contract.network_name,
            "price_per_m3": self.contract.price_per_m3,
            "index_m3": self.index_m3,
            "last_reading_date": self.last_reading_date,
            "daily_liters": self.daily_liters,
            "month_m3": self.month_m3,
            "year_m3": self.year_m3,
            "estimated_month_cost_eur": self.estimated_month_cost_eur,
            "recent_history": [
                {"date": p.date, "liters": round(p.liters, 1), "estimated": p.estimated}
                for p in self.daily_history[-14:]
            ],
            "quality": asdict(self.quality),
            "leak": asdict(self.leak),
            "last_sync_utc": self.last_sync_utc,
        }
