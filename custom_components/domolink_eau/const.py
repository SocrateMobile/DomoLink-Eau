"""Constants for the DomoLink Eau integration."""
from __future__ import annotations

DOMAIN = "domolink_eau"
NAME = "DomoLink Eau"
VERSION = "1.0.20"

PLATFORMS: list[str] = [
    "sensor",
    "binary_sensor",
    "button",
    "switch",
]

# Water Providers
PROVIDER_SEDIF = "sedif_franciliane"
PROVIDER_VEOLIA = "veolia"
PROVIDER_SUEZ = "suez"
PROVIDER_SAUR = "saur"
PROVIDER_OMEGA = "omega"
PROVIDER_STGS = "stgs"
PROVIDER_LOCAL = "local_only"

SUPPORTED_PROVIDERS: dict[str, str] = {
    PROVIDER_SEDIF: "SEDIF — L'Eau d'Île-de-France (Franciliane)",
    PROVIDER_VEOLIA: "Veolia Eau France & régies déléguées (Calleo, Toulouse, Atlantic'eau…)",
    PROVIDER_SUEZ: "Suez — Tout Sur Mon Eau",
    PROVIDER_SAUR: "Saur & régies déléguées (saurclient.fr, saur-atlantic-eau.fr…)",
    PROVIDER_OMEGA: "Eaureca / Portail Oméga (Carcassonne Agglo & régies JVS)",
    PROVIDER_STGS: "STGS — Nouvel espace abonné (stgs.fr)",
    PROVIDER_LOCAL: "Qualité ARS seule / Compteur local HA",
}

PROVIDER_ACCENTS: dict[str, str] = {
    PROVIDER_SEDIF: "#0ea5e9",
    PROVIDER_VEOLIA: "#ef4444",
    PROVIDER_SUEZ: "#10b981",
    PROVIDER_SAUR: "#3b82f6",
    PROVIDER_OMEGA: "#0284c7",
    PROVIDER_STGS: "#0284c7",
    PROVIDER_LOCAL: "#06b6d4",
}

# Frontend Panel & Lovelace Card
FRONTEND_URL_PATH = "/domolink_eau_panel"
PANEL_URL_PATH = "domolink-eau"
PANEL_NAME = "domolink-eau-panel"
PANEL_TITLE = "DomoLink Eau"
PANEL_ICON = "mdi:water-check"
PANEL_FILE_NAME = "domolink-eau-panel.js"
CARD_FILE_NAME = "domolink-eau-card.js"

# Config Entry Keys
CONF_POSTAL_CODE = "postal_code"
CONF_COMMUNE_CODE = "commune_code"
CONF_COMMUNE_NAME = "commune_name"
CONF_NETWORK_NAME = "network_name"
CONF_DISTRIBUTOR_RAW = "distributor_raw"
CONF_PROVIDER = "provider"
CONF_USERNAME = "username"
CONF_PASSWORD = "password"
CONF_CONTRACT_ID = "contract_id"
CONF_METER_ID = "meter_id"
CONF_LOCAL_ENTITY = "local_index_entity"
CONF_VEOLIA_PORTAL = "veolia_portal"
CONF_SAUR_PORTAL = "saur_portal"
CONF_OMEGA_PORTAL = "omega_portal"

# Options Keys
CONF_PRICE_PER_M3 = "price_per_m3"
CONF_LEAK_THRESHOLD_L = "leak_daily_threshold_liters"
CONF_LEAK_RATIO = "leak_ratio_vs_avg"
CONF_AUTO_IMPORT_STATS = "auto_import_stats"
CONF_SHOW_SIDEBAR_PANEL = "show_sidebar_panel"

DEFAULT_PRICE_PER_M3 = 4.20
DEFAULT_LEAK_THRESHOLD_L = 800.0
DEFAULT_LEAK_RATIO = 2.5
DEFAULT_AUTO_IMPORT_STATS = True
DEFAULT_SCAN_INTERVAL_HOURS = 6

# Services
SERVICE_REFRESH = "refresh"
SERVICE_IMPORT_HISTORY = "import_history"

# WebSocket Commands
WS_GET_SNAPSHOT = f"{DOMAIN}/get_snapshot"
WS_GET_CARD_DATA = f"{DOMAIN}/get_card_data"
WS_REFRESH_NOW = f"{DOMAIN}/refresh_now"
WS_IMPORT_HISTORY = f"{DOMAIN}/import_history"

# Diagnostics Redaction Keys
TO_REDACT: set[str] = {
    "email",
    "username",
    "password",
    "token",
    "access_token",
    "refresh_token",
    "csrf_token",
    "session_id",
    "contract_id",
    "meter_id",
    "section_id",
    "id_pds",
    "postal_code",
}
