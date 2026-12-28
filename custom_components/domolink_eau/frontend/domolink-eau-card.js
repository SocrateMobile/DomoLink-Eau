/**
 * DomoLink Eau — Custom Lovelace Card
 * Uses exclusively the non-sensitive `domolink_eau/get_card_data` WebSocket command.
 */
(function () {
  "use strict";

  const ACCENTS = {
    sedif_franciliane: "#0ea5e9",
    veolia: "#ef4444",
    suez: "#10b981",
    saur: "#3b82f6",
    omega: "#a855f7",
    local_only: "#06b6d4",
  };

  function _escapeHtml(val) {
    if (val === null || val === undefined) return "";
    return String(val)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  class DomoLinkEauCard extends HTMLElement {
    constructor() {
      super();
      this.attachShadow({ mode: "open" });
      this._config = {};
      this._hass = null;
      this._meter = null;
      this._lastFetch = 0;
    }

    setConfig(config) {
      this._config = config || {};
      this._render();
    }

    set hass(hass) {
      this._hass = hass;
      const now = Date.now();
      if (hass && hass.callWS && now - this._lastFetch > 60000) {
        this._lastFetch = now;
        const payload = { type: "domolink_eau/get_card_data" };
        if (this._config.entry_id) payload.entry_id = this._config.entry_id;
        hass
          .callWS(payload)
          .then((res) => {
            const list = (res && res.meters) || [];
            this._meter = list[0] || null;
            this._render();
          })
          .catch(() => {});
      }
    }

    getCardSize() {
      return 3;
    }

    static getStubConfig() {
      return { title: "DomoLink Eau" };
    }

    _render() {
      if (!this.shadowRoot) return;
      const m = this._meter;
      const accent = (m && ACCENTS[m.provider]) || "#0ea5e9";

      if (!m) {
        this.shadowRoot.innerHTML = `
          <ha-card style="padding:16px;background:#0d1117;color:#e6edf3;border-radius:16px;">
            <div style="font-weight:700;">${_escapeHtml(this._config.title || "DomoLink Eau")}</div>
            <div style="font-size:12px;color:#8b949e;margin-top:4px;">Chargement des données eau...</div>
          </ha-card>`;
        return;
      }

      const q = m.quality || {};
      const leak = m.leak || {};

      this.shadowRoot.innerHTML = `
        <style>
          ha-card {
            background: #0d1117; color: #e6edf3; border-radius: 16px;
            padding: 16px 18px; border: 1px solid rgba(255, 255, 255, 0.08);
          }
          .hdr { display: flex; justify-content: space-between; align-items: center; margin-bottom: 14px; }
          .title { font-size: 16px; font-weight: 700; color: #f0f6fc; }
          .sub { font-size: 11px; color: #8b949e; }
          .pill {
            padding: 3px 9px; border-radius: 999px; font-size: 11px; font-weight: 700;
            background: ${leak.alert_active ? "rgba(239, 68, 68, 0.18)" : "rgba(16, 185, 129, 0.18)"};
            color: ${leak.alert_active ? "#f87171" : "#34d399"};
          }
          .kpis { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }
          .tile {
            background: rgba(22, 27, 34, 0.85); border-left: 3px solid ${accent};
            border-radius: 10px; padding: 10px 12px;
          }
          .lbl { font-size: 11px; color: #8b949e; }
          .val { font-size: 18px; font-weight: 700; margin-top: 2px; }
          .ftr {
            display: flex; justify-content: space-between; margin-top: 12px;
            padding-top: 10px; border-top: 1px solid rgba(255, 255, 255, 0.06);
            font-size: 12px; color: #8b949e;
          }
        </style>
        <ha-card>
          <div class="hdr">
            <div>
              <div class="title">${_escapeHtml(this._config.title || `Eau — ${m.commune_name || ""}`)}</div>
              <div class="sub">${_escapeHtml(m.provider_label || "")}</div>
            </div>
            <span class="pill">${leak.alert_active ? "ALERTE FUITE" : "NORMAL"}</span>
          </div>
          <div class="kpis">
            <div class="tile">
              <div class="lbl">Dernier Jour</div>
              <div class="val">${m.daily_liters !== null && m.daily_liters !== undefined ? `${_escapeHtml(m.daily_liters)} L` : "—"}</div>
            </div>
            <div class="tile">
              <div class="lbl">Mois en Cours</div>
              <div class="val">${m.month_m3 !== null && m.month_m3 !== undefined ? `${_escapeHtml(m.month_m3)} m³` : "—"}</div>
            </div>
          </div>
          <div class="ftr">
            <span>Index : <strong style="color:#e6edf3">${m.index_m3 !== null && m.index_m3 !== undefined ? `${_escapeHtml(m.index_m3)} m³` : "—"}</strong></span>
            <span>Dureté : <strong style="color:#e6edf3">${q.hardness_f !== null && q.hardness_f !== undefined ? `${_escapeHtml(q.hardness_f)} °f` : "—"}</strong></span>
            ${m.estimated_month_cost_eur !== null && m.estimated_month_cost_eur !== undefined ? `<span>${_escapeHtml(m.estimated_month_cost_eur)} €</span>` : ""}
          </div>
        </ha-card>
      `;
    }
  }

  if (!customElements.get("domolink-eau-card")) {
    customElements.define("domolink-eau-card", DomoLinkEauCard);
  }

  window.customCards = window.customCards || [];
  if (!window.customCards.some((c) => c.type === "domolink-eau-card")) {
    window.customCards.push({
      type: "domolink-eau-card",
      name: "DomoLink Eau Card",
      description: "Suivi consommation d'eau & qualité ARS (SEDIF, Veolia, Suez, Saur)",
    });
  }
})();
