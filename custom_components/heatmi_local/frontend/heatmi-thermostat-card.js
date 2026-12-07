/* Heatmi Local thermostat card. No third-party scripts or global HA patches. */
const LABELS = {
  en: { target: "Target water temperature", current: "Current DHW temperature", on: "Enabled", off: "Disabled", heating: "Heating in progress", idle: "Not heating", unknown: "Heating activity unknown", unavailable: "Unavailable", curve: "Heating curve", locked: "Manual temperature adjustment locked", manual: "Manual temperature adjustment", error: "Command failed. Check the entity and try again.", pending: "Waiting for confirmation…", entity: "Heatmi thermostat entity", choose: "Choose a thermostat", invalid: "Choose a Heatmi Local climate or water heater entity", decrease: "Decrease temperature", increase: "Increase temperature", reported: "Reported curve" },
  pl: { target: "Temperatura zadana wody", current: "Aktualna temperatura CWU", on: "Włączone", off: "Wyłączone", heating: "Trwa grzanie", idle: "Nie grzeje", unknown: "Nieznana aktywność grzania", unavailable: "Niedostępne", curve: "Krzywa grzewcza", locked: "Ręczna regulacja temperatury zablokowana", manual: "Ręczna regulacja temperatury", error: "Polecenie nie powiodło się. Sprawdź encję i spróbuj ponownie.", pending: "Oczekiwanie na potwierdzenie…", entity: "Encja termostatu Heatmi", choose: "Wybierz termostat", invalid: "Wybierz encję Climate lub Water Heater integracji Heatmi Local", decrease: "Zmniejsz temperaturę", increase: "Zwiększ temperaturę", reported: "Odczytana krzywa" },
};
const labels = (hass) => LABELS[hass?.language?.toLowerCase().startsWith("pl") ? "pl" : "en"];
const isHeatmi = (state) => Boolean(state?.attributes?.heatmi_thermostat && /^(climate|water_heater)\./.test(state.entity_id));
const isNumber = (n) => typeof n === "number" && Number.isFinite(n);
const temperature = (n, hass) => isNumber(n) ? `${new Intl.NumberFormat(hass?.language || "en", { maximumFractionDigits: 1 }).format(n)} ${hass?.config?.unit_system?.temperature || "°C"}` : "—";
const displayNative = (n, hass) => hass?.config?.unit_system?.temperature === "°F" && isNumber(n) ? n * 9 / 5 + 32 : n;

class HeatmiThermostatCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    // All dynamic data is assigned with textContent/value, never HTML.
    this.shadowRoot.innerHTML = `<style>
      :host { display:block; } ha-card { padding:20px; box-sizing:border-box; }
      h2 { font-size:1.2rem; margin:0 0 16px; font-weight:500; }
      .dial { position:relative; margin:0 auto 8px; max-width:280px; min-height:170px; display:flex; flex-direction:column; align-items:center; justify-content:center; text-align:center; border:10px solid var(--divider-color,#aaa); border-bottom-color:transparent; border-radius:140px 140px 32px 32px; box-sizing:border-box; padding:24px 12px 12px; }
      .dial[data-active="true"] { border-color:var(--heatmi-heating-color,#e68b56); border-bottom-color:transparent; }
      .label,.hint { font-size:.85rem; color:var(--secondary-text-color); }
      .value { font-size:2.5rem; font-weight:500; line-height:1.3; }
      .activity { font-weight:500; margin:5px 0; } .dial[data-active="true"] .activity { color:var(--heatmi-heating-color,#e68b56); }
      .controls { display:flex; align-items:center; justify-content:center; gap:12px; margin:8px 0 14px; }
      button, select { font:inherit; color:var(--primary-text-color); background:var(--card-background-color); border:1px solid var(--divider-color); border-radius:8px; min-height:40px; padding:7px 12px; }
      button { min-width:44px; cursor:pointer; } button:disabled, select:disabled { opacity:.45; cursor:default; }
      button[aria-pressed="true"] { border-color:var(--primary-color); color:var(--primary-color); font-weight:600; }
      .mode { display:flex; gap:8px; } .mode button { flex:1; } .row { margin-top:14px; } select { width:100%; box-sizing:border-box; margin-top:4px; }
      .status { min-height:1.1em; margin-top:8px; color:var(--secondary-text-color); } .status.error { color:var(--error-color,#b00020); }
      [hidden] { display:none !important; }
    </style><ha-card><h2 id="title"></h2><div class="dial" id="dial"><span class="label" id="targetLabel"></span><span class="value" id="target"></span><span id="current" class="hint"></span><span class="activity" id="activity"></span></div><div class="controls"><button id="minus" type="button">−</button><span class="hint" id="lock"></span><button id="plus" type="button">+</button></div><div class="mode"><button id="off" type="button"></button><button id="on" type="button"></button></div><div class="row" id="curveRow"><label for="curve" id="curveLabel"></label><select id="curve"></select><div id="reported" class="hint"></div></div><div id="status" class="status" role="status" aria-live="polite"></div></ha-card>`;
    this._get("minus").addEventListener("click", () => this._changeTemperature(-1));
    this._get("plus").addEventListener("click", () => this._changeTemperature(1));
    this._get("off").addEventListener("click", () => this._setEnabled(false));
    this._get("on").addEventListener("click", () => this._setEnabled(true));
    this._get("curve").addEventListener("change", (event) => this._setCurve(event.target.value));
  }
  _get(id) { return this.shadowRoot.getElementById(id); }
  setConfig(config) {
    if (!/^(climate|water_heater)\./.test(config?.entity || "")) throw new Error("A climate or water_heater entity is required");
    this._config = { ...config };
    this._error = false;
    this._render();
  }
  set hass(hass) { this._hass = hass; this._render(); }
  getCardSize() { return 5; }
  static getConfigElement() { return document.createElement("heatmi-thermostat-card-editor"); }
  static getStubConfig(hass) {
    return { entity: Object.values(hass?.states || {}).find(isHeatmi)?.entity_id || "" };
  }
  _state() { return this._hass?.states?.[this._config?.entity]; }
  _render() {
    if (!this._config || !this._hass) return;
    const t = labels(this._hass), state = this._state(), a = state?.attributes || {};
    if (isHeatmi(state)) this._knownEntity = state.entity_id;
    const valid = isHeatmi(state) || Boolean(state && state.entity_id === this._knownEntity && ["unavailable", "unknown"].includes(state.state));
    const available = valid && !["unavailable", "unknown"].includes(state.state);
    const climate = this._config.entity.startsWith("climate.");
    const enabled = available && (climate ? state.state === "heat" : state.state === "on");
    const active = available && a.heating_active === true;
    const manual = available && a.manual_temperature_available === true;
    const target = available ? displayNative(a.target_water_temperature, this._hass) : null;
    const step = this._hass.config?.unit_system?.temperature === "°F" ? 1.8 : 1;
    this._get("title").textContent = this._config.name || a.friendly_name || this._config.entity;
    this._get("targetLabel").textContent = t.target;
    this._get("target").textContent = temperature(target, this._hass);
    this._get("current").hidden = climate;
    this._get("current").textContent = `${t.current}: ${temperature(available ? a.current_temperature : null, this._hass)}`;
    this._get("dial").dataset.active = String(active);
    this._get("activity").textContent = !available ? (valid ? t.unavailable : t.invalid) : active ? t.heating : a.heating_active === false ? t.idle : t.unknown;
    this._get("lock").textContent = manual ? t.manual : t.locked;
    for (const [id, delta, label] of [["minus", -step, t.decrease], ["plus", step, t.increase]]) {
      const button = this._get(id), next = isNumber(target) ? target + delta : NaN;
      button.setAttribute("aria-label", label);
      button.disabled = !manual || Boolean(this._pending) || !isNumber(next) || !isNumber(a.min_temp) || !isNumber(a.max_temp) || next < a.min_temp - 0.051 || next > a.max_temp + 0.051;
    }
    for (const [id, value] of [["off", false], ["on", true]]) {
      const button = this._get(id);
      button.textContent = value ? t.on : t.off;
      button.disabled = !available || Boolean(this._pending) || enabled === value;
      button.setAttribute("aria-pressed", String(available && enabled === value));
    }
    const select = this._get("curve"), modes = available && Array.isArray(a.preset_modes) ? a.preset_modes : [];
    this._get("curveRow").hidden = !climate;
    this._get("curveLabel").textContent = t.curve;
    const options = ["", ...modes];
    const key = JSON.stringify([options, t.choose]);
    if (this._optionsKey !== key) {
      this._optionsKey = key;
      select.replaceChildren(...options.map((name, i) => { const option = document.createElement("option"); option.value = name; option.textContent = i === 0 ? t.choose : name; option.disabled = i === 0; return option; }));
    }
    select.value = modes.includes(a.preset_mode) ? a.preset_mode : "";
    select.disabled = !available || Boolean(this._pending) || !modes.length;
    this._get("reported").textContent = a.heating_curve && a.heating_curve !== a.preset_mode ? `${t.reported}: ${a.heating_curve}` : "";
    const status = this._get("status");
    status.classList.toggle("error", Boolean(this._error));
    status.textContent = this._pending ? t.pending : this._error ? t.error : "";
  }
  async _call(service, data) {
    const state = this._state();
    if (this._pending || !isHeatmi(state) || ["unavailable", "unknown"].includes(state.state)) return;
    this._pending = true; this._error = false; this._render();
    try {
      await this._hass.callService(state.entity_id.split(".")[0], service, { entity_id: state.entity_id, ...data });
    } catch { this._error = true; }
    finally { this._pending = false; this._render(); }
  }
  _changeTemperature(delta) {
    const a = this._state()?.attributes || {};
    if (!a.manual_temperature_available || !isNumber(a.target_water_temperature)) return;
    const next = displayNative(a.target_water_temperature + delta, this._hass);
    if (!isNumber(a.min_temp) || !isNumber(a.max_temp) || next < a.min_temp - 0.051 || next > a.max_temp + 0.051) return;
    return this._call("set_temperature", { temperature: Number(next.toFixed(1)) });
  }
  _setEnabled(enabled) {
    const climate = this._config.entity.startsWith("climate.");
    return this._call(climate ? "set_hvac_mode" : "set_operation_mode", climate ? { hvac_mode: enabled ? "heat" : "off" } : { operation_mode: enabled ? "on" : "off" });
  }
  _setCurve(value) {
    const a = this._state()?.attributes || {};
    if (!this._config.entity.startsWith("climate.") || !value || !a.preset_modes?.includes(value)) return;
    return this._call("set_preset_mode", { preset_mode: value });
  }
}

// The standalone panel gives access without editing a dashboard.
class HeatmiThermostatPanel extends HTMLElement {
  constructor() {
    super(); this.attachShadow({ mode: "open" });
    this.shadowRoot.innerHTML = `<style>:host{display:block;color:var(--primary-text-color)}header{display:flex;align-items:center;gap:12px;padding:12px 20px;background:var(--app-header-background-color,var(--primary-color));color:var(--app-header-text-color,#fff)}h1{font-size:20px;font-weight:500;margin:0}.grid{padding:16px;display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,300px),1fr));gap:16px;max-width:1150px;margin:auto}.empty{padding:24px;text-align:center;color:var(--secondary-text-color)}[hidden]{display:none!important}</style><header><ha-menu-button></ha-menu-button><h1>Heatmi Local</h1></header><div class="grid"></div><div class="empty"></div>`;
    this._cards = new Map();
  }
  set hass(hass) { this._hass = hass; this._render(); }
  set narrow(value) { this._narrow = value; this._updateMenu(); }
  _updateMenu() {
    const menu = this.shadowRoot.querySelector("ha-menu-button");
    menu.hass = this._hass; menu.narrow = this._narrow;
  }
  _render() {
    if (!this._hass) return;
    this._updateMenu();
    const grid = this.shadowRoot.querySelector(".grid"), empty = this.shadowRoot.querySelector(".empty");
    const states = Object.values(this._hass.states || {}).filter(s => isHeatmi(s) || (this._cards.has(s.entity_id) && ["unavailable", "unknown"].includes(s.state))).sort((a,b) => a.entity_id.localeCompare(b.entity_id));
    const ids = new Set(states.map(s => s.entity_id));
    for (const [id, card] of this._cards) {
      if (!ids.has(id)) { card.remove(); this._cards.delete(id); }
    }
    for (const state of states) {
      let card = this._cards.get(state.entity_id);
      if (!card) {
        card = document.createElement("heatmi-thermostat-card");
        card.setConfig({entity:state.entity_id});
        this._cards.set(state.entity_id,card);
        grid.append(card);
      }
      card.hass = this._hass;
    }
    empty.hidden = states.length > 0;
    empty.textContent = this._hass.language?.toLowerCase().startsWith("pl") ? "Brak dostępnych termostatów Heatmi Local." : "No Heatmi Local thermostats available.";
  }
}

class HeatmiThermostatCardEditor extends HTMLElement {
  constructor() {
    super(); this.attachShadow({ mode: "open" });
    this.shadowRoot.innerHTML = `<style>:host{display:block}label{display:block;margin:8px 0}select{font:inherit;width:100%;padding:10px;background:var(--card-background-color);color:var(--primary-text-color);border:1px solid var(--divider-color);border-radius:8px}</style><label for="entity"></label><select id="entity"></select>`;
    this.shadowRoot.querySelector("select").addEventListener("change", (event) => {
      if (!event.target.value) return;
      this._config = { ...this._config, entity: event.target.value };
      this.dispatchEvent(new CustomEvent("config-changed", { detail: { config: this._config }, bubbles: true, composed: true }));
    });
  }
  setConfig(config) { this._config = { ...config }; this._render(); }
  set hass(hass) { this._hass = hass; this._render(); }
  _render() {
    if (!this._hass) return;
    const t = labels(this._hass), select = this.shadowRoot.querySelector("select");
    this.shadowRoot.querySelector("label").textContent = t.entity;
    const states = Object.values(this._hass.states || {}).filter(isHeatmi).sort((a,b) => a.entity_id.localeCompare(b.entity_id));
    const options = [["", t.choose], ...states.map(s => [s.entity_id, s.attributes.friendly_name || s.entity_id])];
    if (this._config?.entity && !states.some(s => s.entity_id === this._config.entity)) options.push([this._config.entity, this._config.entity]);
    const key = JSON.stringify(options);
    if (this._optionsKey !== key) {
      this._optionsKey = key;
      select.replaceChildren(...options.map(([id, name]) => { const option = document.createElement("option"); option.value = id; option.textContent = name; return option; }));
    }
    select.value = this._config?.entity || "";
  }
}
if (!customElements.get("heatmi-thermostat-card")) {
  customElements.define("heatmi-thermostat-card", HeatmiThermostatCard);
  customElements.define("heatmi-thermostat-card-editor", HeatmiThermostatCardEditor);
  customElements.define("heatmi-thermostat-panel", HeatmiThermostatPanel);
  window.customCards = window.customCards || [];
  window.customCards.push({ type: "heatmi-thermostat-card", name: "Heatmi Local Thermostat", description: "Heating curve, target water temperature and actual heating activity", preview: true });
}
