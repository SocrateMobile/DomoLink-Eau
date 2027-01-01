"""DataUpdateCoordinator for DomoLink Eau."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import logging
from typing import Any

import aiohttp

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import (
    CONF_AUTO_IMPORT_STATS,
    CONF_COMMUNE_CODE,
    CONF_COMMUNE_NAME,
    CONF_CONTRACT_ID,
    CONF_LEAK_RATIO,
    CONF_LEAK_THRESHOLD_L,
    CONF_METER_ID,
    CONF_NETWORK_NAME,
    CONF_POSTAL_CODE,
    CONF_PRICE_PER_M3,
    CONF_PROVIDER,
    DEFAULT_AUTO_IMPORT_STATS,
    DEFAULT_LEAK_RATIO,
    DEFAULT_LEAK_THRESHOLD_L,
    DEFAULT_PRICE_PER_M3,
    DEFAULT_SCAN_INTERVAL_HOURS,
    DOMAIN,
    PROVIDER_LOCAL,
    SUPPORTED_PROVIDERS,
)
from .drivers import BaseWaterDriver, WaterAuthError, WaterDriverError
from .hubeau_quality import async_fetch_water_quality
from .models import WaterContractInfo, WaterQualityInfo, WaterSnapshot
from .statistics_importer import async_import_water_statistics, evaluate_leak_alert

_LOGGER = logging.getLogger(__name__)


class DomoLinkEauCoordinator(DataUpdateCoordinator[WaterSnapshot]):
    """Coordinator unifying tele-reading, leak alerts, and Hub'Eau ARS quality."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        driver: BaseWaterDriver,
        session: aiohttp.ClientSession,
    ) -> None:
        self.entry = entry
        self.driver = driver
        self._session = session
        self._last_quality: WaterQualityInfo = WaterQualityInfo()
        self._last_quality_fetch: datetime | None = None
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}_{entry.entry_id}",
            update_interval=timedelta(hours=DEFAULT_SCAN_INTERVAL_HOURS),
        )

    @property
    def provider(self) -> str:
        """Return configured water provider key."""
        return str(self.entry.data.get(CONF_PROVIDER) or PROVIDER_LOCAL)

    @property
    def commune_name(self) -> str:
        """Return configured commune name."""
        return str(self.entry.data.get(CONF_COMMUNE_NAME) or "Ma Commune")

    @property
    def commune_code(self) -> str:
        """Return configured 5-char INSEE commune code."""
        return str(self.entry.data.get(CONF_COMMUNE_CODE) or "")

    @property
    def unique_water_id(self) -> str:
        """Stable unique prefix for entities and Energy statistics."""
        cid = str(self.entry.data.get(CONF_CONTRACT_ID) or "")
        return f"{self.provider}_{self.commune_code}_{cid or self.entry.entry_id}".lower()

    @property
    def price_per_m3(self) -> float:
        """Return configured or default EUR/m³ water rate."""
        raw = (self.entry.options or {}).get(CONF_PRICE_PER_M3, DEFAULT_PRICE_PER_M3)
        try:
            return max(0.0, float(raw))
        except (TypeError, ValueError):
            return DEFAULT_PRICE_PER_M3

    @property
    def device_info(self) -> DeviceInfo:
        """Return Home Assistant DeviceInfo for this water meter / commune."""
        label = SUPPORTED_PROVIDERS.get(self.provider, self.provider)
        return DeviceInfo(
            identifiers={(DOMAIN, self.unique_water_id)},
            name=f"Eau — {self.commune_name}",
            manufacturer=label,
            model=str(self.entry.data.get(CONF_NETWORK_NAME) or label),
        )

    async def async_import_history(self) -> int:
        """Import daily cumulative m³ (+ EUR cost) statistics into HA Recorder for Energy Dashboard."""
        if self.data is None or not self.data.daily_history:
            return 0
        if self.data.history_incomplete:
            _LOGGER.debug(
                "Skipping manual Recorder statistics import for %s due to incomplete monthly history",
                self.commune_name,
            )
            return 0
        stat_id = f"{DOMAIN}:{self.unique_water_id}_water_index"
        return await async_import_water_statistics(
            self.hass,
            statistic_id=stat_id,
            name=f"Eau {self.commune_name}",
            history=self.data.daily_history,
            current_index_m3=self.data.index_m3,
            price_per_m3=self.data.contract.price_per_m3,
        )

    async def _async_update_data(self) -> WaterSnapshot:
        """Fetch provider consumption (or local fallback) and Hub'Eau ARS quality."""
        # 1. Refresh ARS water quality once every 24 hours
        now = datetime.now(timezone.utc)
        if (
            self._last_quality_fetch is None
            or (now - self._last_quality_fetch) >= timedelta(hours=24)
        ) and self.commune_code:
            q = await async_fetch_water_quality(self._session, self.commune_code)
            if q.sample_date or q.conclusion or q.hardness_f is not None:
                self._last_quality = q
                self._last_quality_fetch = now

        # 2. Fetch tele-reading consumption
        contract_id = self.entry.data.get(CONF_CONTRACT_ID)
        try:
            raw: dict[str, Any] = await self.driver.async_fetch_consumption(
                contract_id=str(contract_id) if contract_id else None,
                days=90,
            )
        except WaterAuthError as err:
            raise ConfigEntryAuthFailed(f"Authentication failed on {self.provider}: {err}") from err
        except WaterDriverError as err:
            if self.provider == PROVIDER_LOCAL:
                raw = {"history": [], "index_m3": None}
            else:
                raise UpdateFailed(f"Portal error on {self.provider}: {err}") from err

        history = raw.get("history") or []
        history_incomplete = bool(raw.get("history_incomplete", False))
        prev_snap = self.data
        has_real_history = any(p.liters > 0 for p in history)
        prev_had_real = bool(prev_snap and any(p.liters > 0 for p in (prev_snap.daily_history or [])))

        # Anti-drop guard: never overwrite real monthly/daily telemetry with a transient empty/zero response
        if not has_real_history and prev_had_real and prev_snap is not None:
            _LOGGER.debug(
                "DomoLink Eau (%s): réponse temporaire vide/zéro ignorée, conservation des dernières données réelles (%s)",
                self.provider,
                prev_snap.last_reading_date,
            )
            history = list(prev_snap.daily_history)
            history_incomplete = prev_snap.history_incomplete
            if raw.get("index_m3") is None:
                raw["index_m3"] = prev_snap.index_m3
            if prev_snap.last_reading_date:
                raw["last_reading_date"] = prev_snap.last_reading_date
            has_real_history = True

        daily_l, month_m3, year_m3, last_date = self.driver.summarize_history(history)
        if not has_real_history:
            # Avoid publishing fake 0.0 m³ on total_increasing/total sensors when only placeholder zero rows exist
            daily_l = None
            month_m3 = None
            if year_m3 == 0.0:
                year_m3 = None
        if (year_m3 is None or year_m3 == 0.0) and raw.get("year_m3") is not None:
            year_m3 = float(raw["year_m3"])

        unit_price = raw.get("price_per_m3") or self.price_per_m3
        est_cost = round(month_m3 * unit_price, 2) if month_m3 is not None else None

        opts = self.entry.options or {}
        leak_thresh = float(opts.get(CONF_LEAK_THRESHOLD_L, DEFAULT_LEAK_THRESHOLD_L))
        leak_ratio = float(opts.get(CONF_LEAK_RATIO, DEFAULT_LEAK_RATIO))
        leak_status = evaluate_leak_alert(
            history,
            daily_threshold_liters=leak_thresh,
            ratio_threshold=leak_ratio,
        )

        contract_info = WaterContractInfo(
            provider=self.provider,  # type: ignore[arg-type]
            provider_label=SUPPORTED_PROVIDERS.get(self.provider, self.provider),
            commune_name=self.commune_name,
            commune_code_insee=self.commune_code,
            postal_code=str(self.entry.data.get(CONF_POSTAL_CODE) or ""),
            network_name=self.entry.data.get(CONF_NETWORK_NAME),
            contract_id=raw.get("contract_id") or contract_id,
            meter_id=raw.get("meter_id") or self.entry.data.get(CONF_METER_ID),
            price_per_m3=round(float(unit_price), 3),
        )

        snap = WaterSnapshot(
            contract=contract_info,
            index_m3=raw.get("index_m3"),
            last_reading_date=raw.get("last_reading_date") or last_date,
            daily_liters=daily_l,
            month_m3=month_m3,
            year_m3=year_m3,
            estimated_month_cost_eur=est_cost,
            daily_history=history,
            history_incomplete=history_incomplete,
            quality=self._last_quality,
            leak=leak_status,
        )

        if (
            bool(opts.get(CONF_AUTO_IMPORT_STATS, DEFAULT_AUTO_IMPORT_STATS))
            and history
            and has_real_history
            and not snap.history_incomplete
        ):
            try:
                await async_import_water_statistics(
                    self.hass,
                    statistic_id=f"{DOMAIN}:{self.unique_water_id}_water_index",
                    name=f"Eau {self.commune_name}",
                    history=history,
                    current_index_m3=snap.index_m3,
                    price_per_m3=snap.contract.price_per_m3,
                )
            except Exception as err:
                _LOGGER.debug("Recorder stats import notice: %s", err)
        elif history_incomplete:
            _LOGGER.debug(
                "Skipping Recorder statistics import for %s due to partial month fetch failure",
                self.commune_name,
            )

        return snap
