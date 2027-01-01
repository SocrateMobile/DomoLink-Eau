/**
 * DomoLink Eau — Unified Water Utility & ARS Quality Admin Panel
 * Zero external CDN dependencies (native SVG charts). Strict _escapeHtml() sanitization.
 */
const PROVIDER_THEMES = {
  sedif_franciliane: { badge: "SEDIF / FRANCILIANE", accent: "#0ea5e9", glow: "rgba(14, 165, 233, 0.22)" },
  veolia: { badge: "VEOLIA EAU", accent: "#ef4444", glow: "rgba(239, 68, 68, 0.22)" },
  suez: { badge: "SUEZ • TSME", accent: "#10b981", glow: "rgba(16, 185, 129, 0.22)" },
  saur: { badge: "SAUR", accent: "#3b82f6", glow: "rgba(59, 130, 246, 0.22)" },
  omega: { badge: "EAURECA / OMÉGA", accent: "#a855f7", glow: "rgba(168, 85, 247, 0.22)" },
  stgs: { badge: "STGS", accent: "#0ea5e9", glow: "rgba(14, 165, 233, 0.22)" },
  local_only: { badge: "QUALITÉ ARS / LOCAL", accent: "#06b6d4", glow: "rgba(6, 182, 212, 0.22)" },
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

function _renderBarChartSvg(points, accent, isLight = false) {
  const axisColor = isLight ? "rgba(15, 23, 42, 0.14)" : "rgba(255,255,255,0.12)";
  const textColor = isLight ? "#64748b" : "#8b949e";
  const list = Array.isArray(points) ? points.slice(-30) : [];
  if (!list.length) {
    return `<div style="color:${textColor};font-size:13px;padding:18px 0;">Aucun historique journalier disponible pour ce compteur.</div>`;
  }
  const w = 720;
  const h = 190;
  const padL = 42;
  const padB = 26;
  const padT = 14;
  const innerW = w - padL - 12;
  const innerH = h - padT - padB;
  const maxL = Math.max(100, ...list.map((p) => Number(p.liters) || 0));
  const bw = Math.max(4, innerW / list.length - 3);

  const bars = list
    .map((p, idx) => {
      const val = Math.max(0, Number(p.liters) || 0);
      const bh = (val / maxL) * innerH;
      const x = padL + idx * (innerW / list.length);
      const y = padT + innerH - bh;
      const fill = p.estimated ? "rgba(148, 163, 184, 0.55)" : accent;
      return `<g>
        <title>${_escapeHtml(p.date)} : ${val.toFixed(0)} L${p.estimated ? " (estimé)" : ""}</title>
        <rect x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${bw.toFixed(1)}" height="${bh.toFixed(1)}" rx="3" fill="${fill}" />
      </g>`;
    })
    .join("");

  const firstLbl = _escapeHtml(list[0].date);
  const lastLbl = _escapeHtml(list[list.length - 1].date);

  return `<svg viewBox="0 0 ${w} ${h}" style="width:100%;height:auto;display:block;" role="img" aria-label="Historique consommation eau">
    <line x1="${padL}" y1="${padT}" x2="${padL}" y2="${padT + innerH}" stroke="${axisColor}" />
    <line x1="${padL}" y1="${padT + innerH}" x2="${w - 12}" y2="${padT + innerH}" stroke="${axisColor}" />
    <text x="${padL - 6}" y="${padT + 10}" fill="${textColor}" font-size="10" text-anchor="end">${maxL.toFixed(0)} L</text>
    <text x="${padL - 6}" y="${padT + innerH}" fill="${textColor}" font-size="10" text-anchor="end">0</text>
    <text x="${padL}" y="${h - 6}" fill="${textColor}" font-size="10">${firstLbl}</text>
    <text x="${w - 12}" y="${h - 6}" fill="${textColor}" font-size="10" text-anchor="end">${lastLbl}</text>
    ${bars}
  </svg>`;
}

class DomoLinkEauPanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._hass = null;
    this._meters = [];
    this._selectedEntryId = "";
    this._busy = false;
    this._toast = "";
    this._lastFetch = 0;
    try {
      this._themePref = localStorage.getItem("domolink_eau_theme") || "auto";
    } catch (_e) {
      this._themePref = "auto";
    }
  }

  _isLightTheme() {
    if (this._themePref === "light") return true;
    if (this._themePref === "dark") return false;
    if (this._hass && this._hass.themes && typeof this._hass.themes.darkMode === "boolean") {
      return !this._hass.themes.darkMode;
    }
    return false;
  }

  _cycleTheme() {
    const order = ["auto", "light", "dark"];
    const next = order[(order.indexOf(this._themePref) + 1) % order.length];
    this._themePref = next;
    try {
      localStorage.setItem("domolink_eau_theme", next);
    } catch (_e) {}
    this._render();
  }

  connectedCallback() {
    this._render();
    this._fetchSnapshot(true);
  }

  set hass(hass) {
    const first = !this._hass;
    const prevDark = this._hass && this._hass.themes ? this._hass.themes.darkMode : undefined;
    const nextDark = hass && hass.themes ? hass.themes.darkMode : undefined;
    this._hass = hass;
    if (first) {
      this._fetchSnapshot(true);
    } else if (this._themePref === "auto" && prevDark !== nextDark) {
      this._render();
    }
  }

  async _fetchSnapshot(force = false) {
    if (!this._hass || !this._hass.callWS) return;
    const now = Date.now();
    if (!force && now - this._lastFetch < 15000) return;
    this._lastFetch = now;
    try {
      const res = await this._hass.callWS({ type: "domolink_eau/get_snapshot" });
      this._meters = (res && Array.isArray(res.meters)) ? res.meters : [];
      if (this._meters.length && !this._meters.some((m) => m.entry_id === this._selectedEntryId)) {
        this._selectedEntryId = this._meters[0].entry_id;
      }
      this._render();
    } catch (_err) {
      // Retain existing snapshot
    }
  }

  _currentMeter() {
    return this._meters.find((m) => m.entry_id === this._selectedEntryId) || this._meters[0] || null;
  }

  _notify(msg) {
    this._toast = String(msg || "");
    this._render();
    setTimeout(() => {
      this._toast = "";
      this._render();
    }, 3500);
  }

  async _callAdminWs(payload, okMsg) {
    if (!this._hass || this._busy) return;
    this._busy = true;
    this._render();
    try {
      const res = await this._hass.callWS(payload);
      if (okMsg) {
        const extra = res && res.imported_points !== undefined ? ` (${res.imported_points} points)` : "";
        this._notify(`${okMsg}${extra}`);
      }
      await this._fetchSnapshot(true);
    } catch (err) {
      this._notify(`Erreur : ${(err && err.message) || "commande refusée"}`);
    } finally {
      this._busy = false;
      this._render();
    }
  }

  _render() {
    if (!this.shadowRoot) return;
    const m = this._currentMeter();
    const prov = (m && m.contract && m.contract.provider) || "sedif_franciliane";
    const theme = PROVIDER_THEMES[prov] || PROVIDER_THEMES.sedif_franciliane;
    const isLight = this._isLightTheme();
    const themeBtnLabel =
      this._themePref === "light" ? "☀️ Clair" : this._themePref === "dark" ? "🌙 Sombre" : "🌓 Auto";

    const styles = `
      <style>
        :host {
          display: block; min-height: 100vh;
          background: ${isLight ? `radial-gradient(circle at 12% 0%, ${theme.glow}, transparent 45%), #f1f5f9` : `radial-gradient(circle at 12% 0%, ${theme.glow}, transparent 45%), #0d1117`};
          color: ${isLight ? "#0f172a" : "#e6edf3"}; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
          --accent: ${theme.accent};
        }
        .wrap { max-width: 1200px; margin: 0 auto; padding: 24px 20px 56px; }
        .topbar {
          display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between;
          gap: 16px; padding: 18px 22px; border-radius: 16px;
          background: ${isLight ? "rgba(255, 255, 255, 0.92)" : "rgba(22, 27, 34, 0.78)"}; backdrop-filter: blur(14px);
          border: 1px solid ${isLight ? "rgba(15, 23, 42, 0.08)" : "rgba(255, 255, 255, 0.08)"};
          ${isLight ? "box-shadow: 0 4px 16px rgba(15, 23, 42, 0.05);" : ""}
        }
        .badge {
          padding: 5px 11px; border-radius: 999px; font-size: 11px; font-weight: 700;
          letter-spacing: 0.06em; background: var(--accent); color: #fff;
        }
        h1 { margin: 0; font-size: 20px; color: ${isLight ? "#0f172a" : "#f0f6fc"}; }
        .sub { font-size: 12px; color: ${isLight ? "#475569" : "#8b949e"}; margin-top: 3px; }
        .actions { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; }
        select, button {
          background: ${isLight ? "#ffffff" : "rgba(255, 255, 255, 0.06)"}; color: ${isLight ? "#0f172a" : "#f0f6fc"};
          border: 1px solid ${isLight ? "rgba(15, 23, 42, 0.14)" : "rgba(255, 255, 255, 0.14)"}; border-radius: 10px;
          padding: 8px 14px; font-size: 13px; font-weight: 600; cursor: pointer;
        }
        button.primary { background: var(--accent); border-color: var(--accent); color: #fff; }
        button:disabled { opacity: 0.5; cursor: wait; }
        .grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(230px, 1fr)); gap: 16px; margin-top: 18px; }
        .card {
          background: ${isLight ? "rgba(255, 255, 255, 0.94)" : "rgba(22, 27, 34, 0.75)"}; backdrop-filter: blur(12px);
          border: 1px solid ${isLight ? "rgba(15, 23, 42, 0.08)" : "rgba(255, 255, 255, 0.08)"}; border-radius: 16px; padding: 18px 20px;
          ${isLight ? "box-shadow: 0 2px 10px rgba(15, 23, 42, 0.04);" : ""}
        }
        .kpi-lbl { font-size: 11px; color: ${isLight ? "#64748b" : "#8b949e"}; text-transform: uppercase; letter-spacing: 0.05em; }
        .kpi-val { font-size: 26px; font-weight: 700; margin-top: 6px; color: ${isLight ? "#0f172a" : "#f0f6fc"}; }
        .alert-banner {
          margin-top: 16px; padding: 14px 18px; border-radius: 12px;
          background: ${isLight ? "rgba(239, 68, 68, 0.10)" : "rgba(239, 68, 68, 0.16)"}; border: 1px solid rgba(239, 68, 68, 0.45);
          color: ${isLight ? "#991b1b" : "#fecaca"}; font-size: 13px;
        }
        .info-banner {
          margin-top: 16px; padding: 12px 16px; border-radius: 12px;
          background: ${isLight ? "rgba(14, 165, 233, 0.09)" : "rgba(14, 165, 233, 0.10)"}; border: 1px solid rgba(14, 165, 233, 0.28);
          color: ${isLight ? "#0369a1" : "#bae6fd"}; font-size: 12px;
        }
        .q-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(160px, 1fr)); gap: 12px; margin-top: 12px; }
        .q-item { background: ${isLight ? "#f8fafc" : "rgba(13, 17, 23, 0.65)"}; border: 1px solid ${isLight ? "rgba(15, 23, 42, 0.06)" : "transparent"}; padding: 12px; border-radius: 12px; }
        .toast {
          position: fixed; bottom: 24px; right: 24px; background: ${isLight ? "#ffffff" : "#161b22"};
          color: ${isLight ? "#0f172a" : "#f0f6fc"};
          border: 1px solid var(--accent); padding: 12px 18px; border-radius: 12px;
          box-shadow: 0 8px 24px rgba(0, 0, 0, 0.18);
        }
      </style>
    `;

    if (!m) {
      this.shadowRoot.innerHTML = `${styles}<div class="wrap"><div class="card"><h1>DomoLink Eau</h1><p class="sub">Aucun compteur configuré.</p></div></div>`;
      return;
    }

    const c = m.contract || {};
    const q = m.quality || {};
    const leak = m.leak || {};
    const selectorHtml = this._meters.length > 1
      ? `<select id="sel-meter">${this._meters
          .map(
            (it) => `<option value="${_escapeHtml(it.entry_id)}" ${it.entry_id === m.entry_id ? "selected" : ""}>${_escapeHtml(it.contract && it.contract.commune_name)}</option>`
          )
          .join("")}</select>`
      : "";

    this.shadowRoot.innerHTML = `${styles}
      <div class="wrap">
        <div class="topbar">
          <div style="display:flex;align-items:center;gap:14px;">
            <span class="badge">${_escapeHtml(theme.badge)}</span>
            <div>
              <h1>${_escapeHtml(c.commune_name || "Ma Commune")} (${_escapeHtml(c.postal_code || "")})</h1>
              <div class="sub">${_escapeHtml(c.provider_label)} • ${_escapeHtml(c.network_name || "Réseau communal")}</div>
            </div>
          </div>
          <div class="actions">
            ${selectorHtml}
            <button id="btn-theme" title="Changer le thème du panneau (Auto / Clair / Sombre)">${themeBtnLabel}</button>
            <button id="btn-import" ?disabled="${this._busy}">📊 Importer Dashboard Énergie</button>
            <button class="primary" id="btn-refresh" ?disabled="${this._busy}">↻ Actualiser</button>
          </div>
        </div>

        ${
          leak.alert_active
            ? `<div class="alert-banner"><strong>⚠️ Alerte Surconsommation / Fuite potentielle :</strong> ${_escapeHtml(leak.reason)}</div>`
            : ""
        }

        <div class="info-banner">
          ℹ️ La télérelève des compteurs d'eau en France remonte généralement avec un délai technique de <strong>24 à 72 heures (J-1 à J-3)</strong>.
          ${m.last_reading_date ? ` Dernier relevé reçu : <strong>${_escapeHtml(m.last_reading_date)}</strong>.` : ""}
        </div>

        <div class="grid">
          <div class="card">
            <div class="kpi-lbl">Index Compteur</div>
            <div class="kpi-val">${m.index_m3 !== null && m.index_m3 !== undefined ? `${_escapeHtml(m.index_m3)} m³` : "—"}</div>
            <div class="sub">Contrat : ${_escapeHtml(c.contract_id || "Mode local")}</div>
          </div>
          <div class="card">
            <div class="kpi-lbl">Dernier Jour Relevé</div>
            <div class="kpi-val">${m.daily_liters !== null && m.daily_liters !== undefined ? `${_escapeHtml(m.daily_liters)} L` : "—"}</div>
            <div class="sub">${leak.rolling_avg_liters ? `Moyenne 14j : ${_escapeHtml(leak.rolling_avg_liters)} L/j` : "Seuil alerte : " + _escapeHtml(leak.daily_threshold_liters || 800) + " L/j"}</div>
          </div>
          <div class="card">
            <div class="kpi-lbl">Mois en Cours</div>
            <div class="kpi-val">${m.month_m3 !== null && m.month_m3 !== undefined ? `${_escapeHtml(m.month_m3)} m³` : "—"}</div>
            <div class="sub">Coût estimé : ${m.estimated_month_cost_eur !== null && m.estimated_month_cost_eur !== undefined ? `${_escapeHtml(m.estimated_month_cost_eur)} €` : "—"} (${_escapeHtml(c.price_per_m3 || 4.2)} €/m³)</div>
          </div>
          <div class="card">
            <div class="kpi-lbl">Année en Cours</div>
            <div class="kpi-val">${m.year_m3 !== null && m.year_m3 !== undefined ? `${_escapeHtml(m.year_m3)} m³` : "—"}</div>
            <div class="sub">Compteur : ${_escapeHtml(c.meter_id || "—")}</div>
          </div>
        </div>

        <div class="card" style="margin-top:18px;">
          <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:10px;">
            <strong>Consommation Journalière (30 derniers jours)</strong>
            <span class="sub">Barres bleues : télérelève réelle • Grises : estimé</span>
          </div>
          ${_renderBarChartSvg(m.daily_history, theme.accent, isLight)}
        </div>

        <div class="card" style="margin-top:18px;">
          <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;">
            <strong>💧 Qualité Sanitaire Officielle ARS (Hub'Eau)</strong>
            <span class="sub">Prélèvement du ${_escapeHtml(q.sample_date || "—")}</span>
          </div>
          <div class="sub" style="margin-top:6px;color:${isLight ? "#334155" : "#cbd5e1"};">${_escapeHtml(q.conclusion || "Données ARS en attente de synchronisation.")}</div>
          <div class="q-grid">
            <div class="q-item"><div class="kpi-lbl">Dureté (Calcaire)</div><div style="font-size:18px;font-weight:700;margin-top:4px;">${q.hardness_f !== null && q.hardness_f !== undefined ? `${_escapeHtml(q.hardness_f)} °f` : "—"}</div><div class="sub">${_escapeHtml(q.hardness_label || "")}</div></div>
            <div class="q-item"><div class="kpi-lbl">pH</div><div style="font-size:18px;font-weight:700;margin-top:4px;">${q.ph !== null && q.ph !== undefined ? _escapeHtml(q.ph) : "—"}</div></div>
            <div class="q-item"><div class="kpi-lbl">Chlore Total</div><div style="font-size:18px;font-weight:700;margin-top:4px;">${q.chlorine_mg_l !== null && q.chlorine_mg_l !== undefined ? `${_escapeHtml(q.chlorine_mg_l)} mg/L` : "—"}</div></div>
            <div class="q-item"><div class="kpi-lbl">Nitrates</div><div style="font-size:18px;font-weight:700;margin-top:4px;">${q.nitrates_mg_l !== null && q.nitrates_mg_l !== undefined ? `${_escapeHtml(q.nitrates_mg_l)} mg/L` : "—"}</div></div>
            <div class="q-item"><div class="kpi-lbl">Bactériologie</div><div style="font-size:15px;font-weight:700;margin-top:6px;color:${q.conform_bacterio === false ? "#f87171" : "#34d399"}">${q.conform_bacterio === false ? "Non conforme" : q.conform_bacterio === true ? "Conforme" : "—"}</div></div>
          </div>
        </div>
      </div>
      ${this._toast ? `<div class="toast">${_escapeHtml(this._toast)}</div>` : ""}
    `;

    const sr = this.shadowRoot;
    const sel = sr.getElementById("sel-meter");
    if (sel) {
      sel.onchange = (e) => {
        this._selectedEntryId = e.target.value;
        this._render();
      };
    }
    const btnTheme = sr.getElementById("btn-theme");
    if (btnTheme) {
      btnTheme.onclick = () => this._cycleTheme();
    }
    const btnRef = sr.getElementById("btn-refresh");
    if (btnRef) {
      btnRef.onclick = () =>
        this._callAdminWs({ type: "domolink_eau/refresh_now", entry_id: m.entry_id }, "Relevés actualisés");
    }
    const btnImp = sr.getElementById("btn-import");
    if (btnImp) {
      btnImp.onclick = () =>
        this._callAdminWs({ type: "domolink_eau/import_history", entry_id: m.entry_id }, "Historique importé dans le Dashboard Énergie");
    }
  }
}

if (!customElements.get("domolink-eau-panel")) {
  customElements.define("domolink-eau-panel", DomoLinkEauPanel);
}
