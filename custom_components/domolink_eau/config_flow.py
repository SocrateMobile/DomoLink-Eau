"""Guided postal-code ConfigFlow and OptionsFlow for DomoLink Eau."""
from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol

from homeassistant import config_entries
from homeassistant.core import callback
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import (
    async_create_clientsession,
    async_get_clientsession,
)

try:
    from homeassistant.config_entries import ConfigFlowResult
except ImportError:
    ConfigFlowResult = Any  # type: ignore[misc,assignment]

from .const import (
    CONF_AUTO_IMPORT_STATS,
    CONF_COMMUNE_CODE,
    CONF_COMMUNE_NAME,
    CONF_CONTRACT_ID,
    CONF_DISTRIBUTOR_RAW,
    CONF_LEAK_RATIO,
    CONF_LEAK_THRESHOLD_L,
    CONF_LOCAL_ENTITY,
    CONF_METER_ID,
    CONF_NETWORK_NAME,
    CONF_OMEGA_PORTAL,
    CONF_PASSWORD,
    CONF_POSTAL_CODE,
    CONF_PRICE_PER_M3,
    CONF_PROVIDER,
    CONF_SAUR_PORTAL,
    CONF_SHOW_SIDEBAR_PANEL,
    CONF_USERNAME,
    CONF_VEOLIA_PORTAL,
    DEFAULT_AUTO_IMPORT_STATS,
    DEFAULT_LEAK_RATIO,
    DEFAULT_LEAK_THRESHOLD_L,
    DEFAULT_PRICE_PER_M3,
    DOMAIN,
    PROVIDER_LOCAL,
    PROVIDER_OMEGA,
    PROVIDER_SAUR,
    PROVIDER_SUEZ,
    PROVIDER_VEOLIA,
    SUPPORTED_PROVIDERS,
)
from .discovery import (
    CommuneOption,
    DetectedWaterProvider,
    async_detect_provider_for_commune,
    async_lookup_communes,
)
from .drivers import WaterAuthError, WaterDriverError, create_water_driver
from .drivers.omega import (
    OMEGA_DEFAULT_PORTAL,
    OMEGA_PORTALS,
    normalize_omega_portal,
    resolve_omega_portal,
)
from .drivers.saur import (
    SAUR_DEFAULT_PORTAL,
    SAUR_PORTALS,
    normalize_saur_portal,
    resolve_saur_portal,
)
from .drivers.veolia import (
    VEOLIA_DEFAULT_PORTAL,
    VEOLIA_PORTALS,
    async_resolve_veolia_portal,
    normalize_veolia_portal,
)

_LOGGER = logging.getLogger(__name__)


class DomoLinkEauConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle postal-code auto-detection and provider login for DomoLink Eau."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialize transient flow state."""
        self._communes: list[CommuneOption] = []
        self._detected: DetectedWaterProvider | None = None
        self._contracts: list[dict[str, str]] = []
        self._draft: dict[str, Any] = {}

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Step 1: Ask user for 5-digit French postal code (e.g. 95880)."""
        errors: dict[str, str] = {}
        if user_input is not None:
            cp = "".join(ch for ch in str(user_input.get(CONF_POSTAL_CODE) or "") if ch.isdigit())
            if len(cp) != 5:
                errors[CONF_POSTAL_CODE] = "invalid_postal_code"
            else:
                session = async_get_clientsession(self.hass)
                self._communes = await async_lookup_communes(session, cp)
                if not self._communes:
                    errors[CONF_POSTAL_CODE] = "commune_not_found"
                elif len(self._communes) == 1:
                    return await self._select_commune_and_detect(self._communes[0])
                else:
                    return await self.async_step_commune()

        schema = vol.Schema({vol.Required(CONF_POSTAL_CODE): str})
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)

    async def async_step_commune(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Step 2 (when postal code spans multiple communes): select exact commune."""
        if user_input is not None:
            code = str(user_input[CONF_COMMUNE_CODE])
            chosen = next((c for c in self._communes if c.code_insee == code), self._communes[0])
            return await self._select_commune_and_detect(chosen)

        options = [
            selector.SelectOptionDict(value=c.code_insee, label=c.label)
            for c in self._communes
        ]
        schema = vol.Schema(
            {
                vol.Required(CONF_COMMUNE_CODE, default=self._communes[0].code_insee): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=options,
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                )
            }
        )
        return self.async_show_form(step_id="commune", data_schema=schema)

    async def _select_commune_and_detect(self, commune: CommuneOption) -> ConfigFlowResult:
        session = async_get_clientsession(self.hass)
        self._detected = await async_detect_provider_for_commune(session, commune)
        self._draft = {
            CONF_POSTAL_CODE: commune.postal_code,
            CONF_COMMUNE_CODE: commune.code_insee,
            CONF_COMMUNE_NAME: commune.nom,
            CONF_NETWORK_NAME: self._detected.network_name or "",
            CONF_DISTRIBUTOR_RAW: self._detected.raw_distributor or self._detected.raw_uge or "Non renseigné",
            CONF_PROVIDER: self._detected.suggested_provider,
        }
        return await self.async_step_provider()

    async def async_step_provider(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Step 3: Confirm detected water utility provider (or override manually)."""
        if user_input is not None:
            provider = str(user_input[CONF_PROVIDER])
            self._draft[CONF_PROVIDER] = provider
            if provider == PROVIDER_LOCAL:
                return await self.async_step_local_setup()
            return await self.async_step_credentials()

        options = [
            selector.SelectOptionDict(value=k, label=v)
            for k, v in SUPPORTED_PROVIDERS.items()
        ]
        default_p = str(self._draft.get(CONF_PROVIDER) or PROVIDER_LOCAL)
        schema = vol.Schema(
            {
                vol.Required(CONF_PROVIDER, default=default_p): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=options,
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                )
            }
        )
        return self.async_show_form(
            step_id="provider",
            data_schema=schema,
            description_placeholders={
                "commune": str(self._draft.get(CONF_COMMUNE_NAME, "")),
                "distributor": str(self._draft.get(CONF_DISTRIBUTOR_RAW, "Non renseigné")),
                "network": str(self._draft.get(CONF_NETWORK_NAME) or "Réseau communal"),
            },
        )

    async def async_step_local_setup(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Step 4a: Universal ARS Quality + optional local HA water meter sensor."""
        if user_input is not None:
            local_ent = str(user_input.get(CONF_LOCAL_ENTITY) or "").strip()
            self._draft[CONF_LOCAL_ENTITY] = local_ent
            unique_id = f"{PROVIDER_LOCAL}_{self._draft[CONF_COMMUNE_CODE]}"
            await self.async_set_unique_id(unique_id)
            self._abort_if_unique_id_configured()
            return self.async_create_entry(
                title=f"Eau — {self._draft[CONF_COMMUNE_NAME]}",
                data=self._draft,
            )

        schema = vol.Schema(
            {
                vol.Optional(CONF_LOCAL_ENTITY): selector.EntitySelector(
                    selector.EntitySelectorConfig(domain="sensor")
                )
            }
        )
        return self.async_show_form(
            step_id="local_setup",
            data_schema=schema,
            description_placeholders={"commune": str(self._draft.get(CONF_COMMUNE_NAME, ""))},
        )

    async def async_step_credentials(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Step 4b: Authenticate against SEDIF / Veolia / Suez / Saur customer portal."""
        errors: dict[str, str] = {}
        provider = str(self._draft[CONF_PROVIDER])

        if user_input is not None:
            self._draft[CONF_USERNAME] = str(user_input.get(CONF_USERNAME) or "").strip()
            self._draft[CONF_PASSWORD] = str(user_input.get(CONF_PASSWORD) or "")
            if provider == PROVIDER_VEOLIA:
                self._draft[CONF_VEOLIA_PORTAL] = normalize_veolia_portal(
                    str(user_input.get(CONF_VEOLIA_PORTAL) or self._draft.get(CONF_VEOLIA_PORTAL) or VEOLIA_DEFAULT_PORTAL)
                )
            elif provider == PROVIDER_SAUR:
                self._draft[CONF_SAUR_PORTAL] = normalize_saur_portal(
                    str(user_input.get(CONF_SAUR_PORTAL) or self._draft.get(CONF_SAUR_PORTAL) or SAUR_DEFAULT_PORTAL)
                )
            elif provider == PROVIDER_OMEGA:
                self._draft[CONF_OMEGA_PORTAL] = normalize_omega_portal(
                    str(user_input.get(CONF_OMEGA_PORTAL) or self._draft.get(CONF_OMEGA_PORTAL) or OMEGA_DEFAULT_PORTAL)
                )
            session = async_create_clientsession(self.hass, auto_cleanup=False)
            driver = create_water_driver(session, self._draft, hass=self.hass)
            try:
                await driver.async_authenticate()
                self._contracts = await driver.async_list_contracts()
            except WaterAuthError:
                errors["base"] = "invalid_auth"
            except WaterDriverError:
                errors["base"] = "cannot_connect"
            finally:
                if hasattr(session, "detach") and not getattr(session, "closed", False):
                    session.detach()

            if not errors:
                if provider == PROVIDER_SUEZ and not self._contracts:
                    errors["base"] = "no_meter"
                elif len(self._contracts) > 1:
                    return await self.async_step_select_contract()
                elif len(self._contracts) == 1:
                    self._draft[CONF_CONTRACT_ID] = self._contracts[0]["id"]
                    self._draft[CONF_METER_ID] = self._contracts[0].get("meter_id", "")
                    return await self._create_cloud_entry()
                else:
                    return await self._create_cloud_entry()

        fields: dict[Any, Any] = {}
        if provider == PROVIDER_VEOLIA:
            if not self._draft.get(CONF_VEOLIA_PORTAL):
                session = async_get_clientsession(self.hass)
                self._draft[CONF_VEOLIA_PORTAL] = await async_resolve_veolia_portal(
                    session, str(self._draft.get(CONF_COMMUNE_NAME) or "")
                )
            portal_options = [
                selector.SelectOptionDict(value=host, label=cfg.label)
                for host, cfg in VEOLIA_PORTALS.items()
            ]
            default_portal = str(self._draft.get(CONF_VEOLIA_PORTAL) or VEOLIA_DEFAULT_PORTAL)
            if default_portal not in VEOLIA_PORTALS:
                default_portal = VEOLIA_DEFAULT_PORTAL
            fields[vol.Required(CONF_VEOLIA_PORTAL, default=default_portal)] = selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=portal_options,
                    mode=selector.SelectSelectorMode.DROPDOWN,
                )
            )
        elif provider == PROVIDER_SAUR:
            if not self._draft.get(CONF_SAUR_PORTAL):
                self._draft[CONF_SAUR_PORTAL] = resolve_saur_portal(
                    postal_code=str(self._draft.get(CONF_POSTAL_CODE) or ""),
                    distributor_raw=str(self._draft.get(CONF_DISTRIBUTOR_RAW) or ""),
                    network_name=str(self._draft.get(CONF_NETWORK_NAME) or ""),
                )
            saur_options = [
                selector.SelectOptionDict(value=host, label=label)
                for host, label in SAUR_PORTALS.items()
            ]
            default_saur = str(self._draft.get(CONF_SAUR_PORTAL) or SAUR_DEFAULT_PORTAL)
            fields[vol.Required(CONF_SAUR_PORTAL, default=default_saur)] = selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=saur_options,
                    mode=selector.SelectSelectorMode.DROPDOWN,
                    custom_value=True,
                )
            )
        elif provider == PROVIDER_OMEGA:
            if not self._draft.get(CONF_OMEGA_PORTAL):
                self._draft[CONF_OMEGA_PORTAL] = resolve_omega_portal(
                    postal_code=str(self._draft.get(CONF_POSTAL_CODE) or ""),
                    distributor_raw=str(self._draft.get(CONF_DISTRIBUTOR_RAW) or ""),
                    network_name=str(self._draft.get(CONF_NETWORK_NAME) or ""),
                )
            omega_options = [
                selector.SelectOptionDict(value=host, label=label)
                for host, label in OMEGA_PORTALS.items()
            ]
            default_omega = str(self._draft.get(CONF_OMEGA_PORTAL) or OMEGA_DEFAULT_PORTAL)
            fields[vol.Required(CONF_OMEGA_PORTAL, default=default_omega)] = selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=omega_options,
                    mode=selector.SelectSelectorMode.DROPDOWN,
                    custom_value=True,
                )
            )
        fields[vol.Required(CONF_USERNAME)] = str
        fields[vol.Required(CONF_PASSWORD)] = selector.TextSelector(
            selector.TextSelectorConfig(
                type=selector.TextSelectorType.PASSWORD,
                autocomplete="current-password",
            )
        )
        schema = vol.Schema(fields)
        return self.async_show_form(
            step_id="credentials",
            data_schema=schema,
            errors=errors,
            description_placeholders={
                "provider": SUPPORTED_PROVIDERS.get(provider, provider),
                "commune": str(self._draft.get(CONF_COMMUNE_NAME, "")),
            },
        )

    async def async_step_select_contract(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Step 5 (optional): Pick specific water contract when account has several."""
        if user_input is not None:
            cid = str(user_input[CONF_CONTRACT_ID])
            chosen = next((c for c in self._contracts if c["id"] == cid), self._contracts[0])
            self._draft[CONF_CONTRACT_ID] = chosen["id"]
            self._draft[CONF_METER_ID] = chosen.get("meter_id", "")
            return await self._create_cloud_entry()

        options = [
            selector.SelectOptionDict(value=c["id"], label=c["label"])
            for c in self._contracts
        ]
        schema = vol.Schema(
            {
                vol.Required(CONF_CONTRACT_ID, default=self._contracts[0]["id"]): selector.SelectSelector(
                    selector.SelectSelectorConfig(
                        options=options,
                        mode=selector.SelectSelectorMode.DROPDOWN,
                    )
                )
            }
        )
        return self.async_show_form(step_id="select_contract", data_schema=schema)

    async def _create_cloud_entry(self) -> ConfigFlowResult:
        cid = str(self._draft.get(CONF_CONTRACT_ID) or self._draft.get(CONF_USERNAME) or "default")
        unique_id = f"{self._draft[CONF_PROVIDER]}_{self._draft[CONF_COMMUNE_CODE]}_{cid}".lower()
        await self.async_set_unique_id(unique_id)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(
            title=f"Eau — {self._draft[CONF_COMMUNE_NAME]}",
            data=self._draft,
        )

    async def async_step_reauth(
        self, entry_data: dict[str, Any]
    ) -> ConfigFlowResult:
        """Start re-authentication flow when portal credentials expire or are rejected."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for updated water utility credentials and validate them."""
        reauth_entry = self._get_reauth_entry()
        entry_data = dict(reauth_entry.data)
        provider = str(entry_data.get(CONF_PROVIDER) or "")
        errors: dict[str, str] = {}

        if user_input is not None:
            updated = dict(entry_data)
            updated[CONF_USERNAME] = str(user_input.get(CONF_USERNAME) or "").strip()
            updated[CONF_PASSWORD] = str(user_input.get(CONF_PASSWORD) or "")
            session = async_create_clientsession(self.hass, auto_cleanup=False)
            driver = create_water_driver(session, updated, hass=self.hass)
            try:
                await driver.async_authenticate()
            except WaterAuthError:
                errors["base"] = "invalid_auth"
            except WaterDriverError:
                errors["base"] = "cannot_connect"
            else:
                return self.async_update_reload_and_abort(
                    reauth_entry,
                    data_updates={
                        CONF_USERNAME: updated[CONF_USERNAME],
                        CONF_PASSWORD: updated[CONF_PASSWORD],
                    },
                )
            finally:
                if hasattr(session, "detach") and not getattr(session, "closed", False):
                    session.detach()

        schema = vol.Schema(
            {
                vol.Required(
                    CONF_USERNAME, default=str(entry_data.get(CONF_USERNAME) or "")
                ): str,
                vol.Required(CONF_PASSWORD): selector.TextSelector(
                    selector.TextSelectorConfig(
                        type=selector.TextSelectorType.PASSWORD,
                        autocomplete="current-password",
                    )
                ),
            }
        )
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=schema,
            errors=errors,
            description_placeholders={
                "provider": SUPPORTED_PROVIDERS.get(provider, provider),
                "commune": str(entry_data.get(CONF_COMMUNE_NAME, "")),
            },
        )

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> config_entries.OptionsFlow:
        """Return OptionsFlow handler (without setting self.config_entry in __init__)."""
        return DomoLinkEauOptionsFlow()


class DomoLinkEauOptionsFlow(config_entries.OptionsFlow):
    """Manage water price, leak thresholds, and Energy stats import."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Render options form."""
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)

        opts = self.config_entry.options or {}
        schema = vol.Schema(
            {
                vol.Optional(
                    CONF_SHOW_SIDEBAR_PANEL,
                    default=bool(opts.get(CONF_SHOW_SIDEBAR_PANEL, True)),
                ): bool,
                vol.Required(
                    CONF_PRICE_PER_M3,
                    default=float(opts.get(CONF_PRICE_PER_M3, DEFAULT_PRICE_PER_M3)),
                ): vol.All(vol.Coerce(float), vol.Range(min=0.0, max=30.0)),
                vol.Required(
                    CONF_LEAK_THRESHOLD_L,
                    default=float(opts.get(CONF_LEAK_THRESHOLD_L, DEFAULT_LEAK_THRESHOLD_L)),
                ): vol.All(vol.Coerce(float), vol.Range(min=100.0, max=20000.0)),
                vol.Required(
                    CONF_LEAK_RATIO,
                    default=float(opts.get(CONF_LEAK_RATIO, DEFAULT_LEAK_RATIO)),
                ): vol.All(vol.Coerce(float), vol.Range(min=1.2, max=10.0)),
                vol.Required(
                    CONF_AUTO_IMPORT_STATS,
                    default=bool(opts.get(CONF_AUTO_IMPORT_STATS, DEFAULT_AUTO_IMPORT_STATS)),
                ): bool,
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)
