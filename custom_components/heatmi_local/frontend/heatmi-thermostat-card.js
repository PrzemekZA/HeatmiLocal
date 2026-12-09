/* Heatmi Local thermostat card. No third-party scripts or global HA patches. */
const LABELS = {
  en: { target: "Target water temperature", current: "Current DHW temperature", on: "Enabled", off: "Disabled", enable: "Turn on", disable: "Turn off", heating: "Heating in progress", idle: "Not heating", unknown: "Heating activity unknown", unavailable: "Unavailable", curve: "Heating curve", locked: "Manual temperature adjustment locked", manual: "Manual temperature adjustment", error: "Command failed. Check the entity and try again.", pending: "Waiting for confirmation…", entity: "Heatmi thermostat entity", choose: "Choose a thermostat", invalid: "Choose a Heatmi Local climate or water heater entity", decrease: "Decrease temperature", increase: "Increase temperature", reported: "Reported curve" },
  pl: { target: "Temperatura zadana", current: "Aktualna", on: "Włączone", off: "Wyłączone", enable: "Włącz", disable: "Wyłącz", heating: "Grzanie", idle: "Nie grzeje", unknown: "Nieznane", unavailable: "Niedostępne", curve: "Krzywa", locked: "Tryb Automatyczny", manual: "Tryb Manualny", error: "Polecenie nie powiodło się. Sprawdź encję i spróbuj ponownie.", pending: "Zapisywanie", entity: "Encja termostatu Heatmi", choose: "Wybierz termostat", invalid: "Wybierz encję Climate lub Water Heater integracji Heatmi Local", decrease: "Zmniejsz temperaturę", increase: "Zwiększ temperaturę", reported: "Odczytana krzywa" },
};
Object.assign(LABELS.en, { shortcuts: "Quick settings", edit: "Edit", add: "Add", save: "Save", cancel: "Cancel", remove: "Remove", up: "Move up", down: "Move down", empty: "No shortcuts configured", storageError: "Unable to read or save shortcuts. Reopen the editor to refresh.", rangeUnknown: "No adjustable range reported", shortcutInput: "New shortcut (°C)", preview: "Preview", currentMarker: "Current", targetMarker: "Target", loading: "Loading shortcuts…" });
Object.assign(LABELS.pl, { shortcuts: "Szybkie ustawienia", edit: "Edytuj", add: "Dodaj", save: "Zapisz", cancel: "Anuluj", remove: "Usuń", up: "Przesuń wyżej", down: "Przesuń niżej", empty: "", storageError: "Nie można odczytać lub zapisać skrótów. Otwórz ponownie edytor, aby odświeżyć dane.", rangeUnknown: "Brak zakresu ręcznej regulacji", shortcutInput: "Nowy skrót (°C)", preview: "Podgląd", currentMarker: "Aktualna", targetMarker: "Zadana", loading: "Wczytywanie skrótów…" });
Object.assign(LABELS.en, { floorHeating: "Underfloor heating", radiator: "Radiator", convector: "Convector", dhw: "Domestic hot water", unknownEmitter: "Unknown emitter", defrost: "Defrost active" });
Object.assign(LABELS.pl, { floorHeating: "Ogrzewanie podłogowe", radiator: "Kaloryfer", convector: "Konwektor", dhw: "Ciepła Woda Użytkowa", unknownEmitter: "Nieznany typ odbiornika", defrost: "Rozmrażanie aktywne" });
const CONNECTION_LABELS = {
  en: { title: "Connection status", disconnected: "Disconnected", connecting: "Connecting", synchronizing: "Synchronizing data", connected: "Connected", reconnecting: "Reconnecting", authentication_failed: "Authentication failed – check Device ID and Local Key", unsupported_device: "Unsupported device", unknown: "Unavailable", stale: "Stale data", zone1: "Zone 1", zone2: "Zone 2", dhw: "DHW" },
  pl: { title: "Stan połączenia", disconnected: "Rozłączono", connecting: "Nawiązywanie połączenia", synchronizing: "Synchronizacja danych", connected: "Połączono", reconnecting: "Odzyskiwanie połączenia", authentication_failed: "Błąd uwierzytelniania – sprawdź Device ID i Local Key", unsupported_device: "Nieobsługiwane urządzenie", unknown: "Niedostępny", stale: "Brak aktualnych danych", zone1: "Strefa 1", zone2: "Strefa 2", dhw: "CWU" },
};
const labels = (hass) => LABELS[hass?.language?.toLowerCase().startsWith("pl") ? "pl" : "en"];
const isHeatmi = (state) => Boolean(state?.attributes?.heatmi_thermostat && /^(climate|water_heater)\./.test(state.entity_id));
const isNumber = (n) => typeof n === "number" && Number.isFinite(n);
const temperature = (n, hass) => isNumber(n) ? `${new Intl.NumberFormat(hass?.language || "en", { maximumFractionDigits: 1 }).format(n)} ${hass?.config?.unit_system?.temperature || "°C"}` : "—";
const displayNative = (n, hass) => hass?.config?.unit_system?.temperature === "°F" && isNumber(n) ? n * 9 / 5 + 32 : n;

const nativeTemperature = (n, hass) => hass?.config?.unit_system?.temperature === "°F" && isNumber(n) ? (n - 32) * 5 / 9 : n;
const clamp = (n, lo, hi) => Math.min(hi, Math.max(lo, n));
const point = (fraction, radius = 137) => {
  const angle = (135 + clamp(fraction, 0, 1) * 270) * Math.PI / 180;
  return [180 + radius * Math.cos(angle), 172 + radius * Math.sin(angle)];
};
const arc = (fraction = 1, radius = 137, startFraction = 0) => {
  const start = clamp(startFraction, 0, 1), end = clamp(fraction, 0, 1);
  return `M ${point(start, radius).join(" ")} A ${radius} ${radius} 0 ${end - start > 2/3 ? 1 : 0} 1 ${point(end, radius).join(" ")}`;
};
const SVG_NS = "http://www.w3.org/2000/svg";
const shortcutEvent = "heatmi-temperature-shortcuts-changed";
// A successful service reply may arrive before the corresponding HA state event.
const CONFIRMATION_TIMEOUT_MS = 15000;
Object.assign(LABELS.en, { confirmationTimeout: "No matching temperature confirmation received. Showing the reported value." });
Object.assign(LABELS.pl, { confirmationTimeout: "Brak potwierdzenia zadanej temperatury. Wyświetlam wartość odczytaną." });

class HeatmiThermostatCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    // All dynamic data is assigned with textContent/value, never HTML.
    this.shadowRoot.innerHTML = `<style>
      :host { display:block; min-width:0; } ha-card { display:block; padding:20px; box-sizing:border-box; overflow-wrap:anywhere; container-type:inline-size; }
      h2 { font-size:1.2rem; margin:0 0 16px; font-weight:500; }
      .dial { position:relative; margin:0 auto 2px; width:100%; max-width:360px; aspect-ratio:360/320; text-align:center; }
      .dial svg { display:block; width:100%; height:100%; overflow:visible; }
      .track { fill:none; stroke:var(--divider-color,#aaa); stroke-width:19; stroke-linecap:round; }
      .fill { fill:none; stroke:var(--heatmi-heating-color,#e68b56); stroke-width:19; stroke-linecap:round; }
      .difference { fill:none; stroke:var(--heatmi-dhw-difference-color,#c66b32); stroke-width:19; stroke-linecap:round; pointer-events:none; }
      .ticks line { stroke:var(--secondary-text-color,#777); stroke-width:1.5; opacity:.55; }
      .ticks text { fill:var(--secondary-text-color,#777); font-size:11px; text-anchor:middle; dominant-baseline:middle; }
      .target-marker { fill:var(--heatmi-heating-color,#e68b56); stroke:var(--card-background-color,#fff); stroke-width:3; }
      .dial[data-enabled="false"] .target-marker { fill:var(--disabled-text-color,#a1a1aa); }
      .current-marker { fill:var(--heatmi-current-color,#c62828); stroke:var(--card-background-color,#fff); stroke-width:3; pointer-events:none; }
      .hit { fill:none; stroke:transparent; stroke-width:48; stroke-linecap:round; pointer-events:none; }
      .dial[data-writable="true"] #scale { touch-action:none; }
      .dial[data-writable="true"] .hit { pointer-events:stroke; cursor:grab; touch-action:none; }
      .dial[data-writable="true"] .target-marker { cursor:grab; touch-action:none; }
      .dial[data-dragging="true"] .hit,.dial[data-dragging="true"] .target-marker { cursor:grabbing; }
      #scale:focus-visible { outline:2px solid var(--primary-color,#4297d3); outline-offset:3px; border-radius:12px; }
      .dial-center { position:absolute; inset:29% 15% auto; display:flex; flex-direction:column; align-items:center; pointer-events:none; }
      .shortcuts { border-top:1px solid var(--divider-color); padding-top:12px; margin-top:14px; } .shortcut-head { display:flex; flex-wrap:wrap; justify-content:space-between; align-items:center; gap:8px; }
      .shortcut-buttons { display:flex; flex-wrap:wrap; gap:8px; margin-top:8px; } .shortcut-buttons button { flex:0 1 auto; }
      .shortcut-edit { padding:10px 0; } .shortcut-item { display:flex; align-items:center; gap:5px; margin:6px 0; } .shortcut-item span { flex:1; } .shortcut-item button { min-width:36px; padding:4px; }
      .shortcut-add { display:flex; align-items:end; gap:8px; margin:10px 0; } .shortcut-add label { flex:1; min-width:0; } .shortcut-add input { display:block; box-sizing:border-box; width:100%; min-height:40px; font:inherit; border:1px solid var(--divider-color); border-radius:8px; background:var(--card-background-color); color:var(--primary-text-color); padding:7px; }
      .shortcut-status { color:var(--error-color,#b00020); font-size:.85rem; } .shortcut-actions { display:flex; flex-wrap:wrap; justify-content:flex-end; gap:8px; }
      .label,.hint { font-size:.85rem; color:var(--secondary-text-color); }
      .value { font-size:2.5rem; font-size:clamp(1.35rem,12cqi,2.5rem); font-weight:500; line-height:1.3; }
      .emitter-icons { position:absolute; top:64%; left:0; width:100%; display:flex; align-items:center; justify-content:center; gap:2%; pointer-events:none; }
      .emitter-icon,.defrost-icon { aspect-ratio:1; pointer-events:auto; }
      .emitter-icon { mask-repeat:no-repeat; mask-size:contain; mask-position:center; -webkit-mask-repeat:no-repeat; -webkit-mask-size:contain; -webkit-mask-position:center; }
      .emitter-icon { flex:0 0 18%; background-color:var(--heatmi-emitter-off-color,#929292); }
      .defrost-icon { flex:0 0 9%; background-image:url('/heatmi_local/icons/defrost.png'); background-repeat:no-repeat; background-size:contain; background-position:center; }
      .emitter-icon[data-status="idle"] { background-color:var(--heatmi-emitter-idle-color,#16a34a); }
      .emitter-icon[data-status="heating"] { background-color:var(--heatmi-emitter-heating-color,#e32636); }
      .emitter-icon[data-kind="floor_heating"] { mask-image:url('/heatmi_local/icons/floor_heating.svg'); -webkit-mask-image:url('/heatmi_local/icons/floor_heating.svg'); }
      .emitter-icon[data-kind="radiator"] { mask-image:url('/heatmi_local/icons/radiator.svg'); -webkit-mask-image:url('/heatmi_local/icons/radiator.svg'); }
      .emitter-icon[data-kind="dhw"] { mask-image:url('/heatmi_local/icons/dhw.svg'); -webkit-mask-image:url('/heatmi_local/icons/dhw.svg'); }
      .emitter-icon[data-kind="unknown"] { mask-image:url('/heatmi_local/icons/unknown.svg'); -webkit-mask-image:url('/heatmi_local/icons/unknown.svg'); }
      .controls { display:flex; align-items:center; justify-content:center; gap:12px; margin:8px 0 14px; } .controls .hint { min-width:0; text-align:center; }
      button, select { font:inherit; color:var(--primary-text-color); background:var(--card-background-color); border:1px solid var(--divider-color); border-radius:8px; min-height:40px; padding:7px 12px; }
      button { min-width:44px; cursor:pointer; } button:disabled, select:disabled { opacity:.45; cursor:default; }
      button[aria-pressed="true"] { border-color:var(--primary-color); color:var(--primary-color); font-weight:600; }
      .mode { display:flex; gap:8px; } .mode button { flex:1; }
      #toggleEnabled { display:flex; align-items:center; justify-content:center; gap:8px; }
      #toggleEnabled .power-icon { width:20px; height:20px; flex:none; }
      #toggleEnabled[data-state="on"] { background:#16a34a; color:#fff; border-color:#16a34a; }
      #toggleEnabled[data-state="off"] { background:#fff; color:#000; border-color:#fff; }
      #toggleEnabled[data-state="off"] .power-icon { color:#e32636; }
      .row { margin-top:14px; } select { width:100%; box-sizing:border-box; margin-top:4px; }
      .status { min-height:1.1em; margin-top:8px; color:var(--secondary-text-color); } .status.error { color:var(--error-color,#b00020); }
      [hidden] { display:none !important; }
    </style><ha-card><h2 id="title"></h2><div class="dial" id="dial"><svg id="scale" viewBox="0 0 360 320" preserveAspectRatio="xMidYMid meet" role="slider" tabindex="-1"><path id="track" class="track"/><path id="fill" class="fill"/><path id="difference" class="difference" hidden/><g id="ticks" class="ticks"/><path id="hit" class="hit"/><circle id="currentMarker" class="current-marker" r="13" hidden/><circle id="targetMarker" class="target-marker" r="13" hidden/></svg><div class="dial-center"><span class="label" id="targetLabel"></span><span class="value" id="target"></span><span id="current" class="hint"></span></div><div class="emitter-icons"><span class="defrost-icon" id="defrostIcon" role="img" hidden></span><span class="emitter-icon" id="emitterIcon" role="img"></span></div></div><div class="controls"><button id="minus" type="button">−</button><span class="hint" id="lock"></span><button id="plus" type="button">+</button></div><div class="mode"><button id="toggleEnabled" type="button"><svg class="power-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" aria-hidden="true" focusable="false"><path d="M12 3v9 M6.34 6.34a8 8 0 1 0 11.32 0"/></svg><span id="toggleEnabledLabel"></span></button></div><div class="row" id="curveRow"><label for="curve" id="curveLabel"></label><select id="curve"></select><div id="reported" class="hint"></div></div><section class="shortcuts"><div class="shortcut-head"><strong id="shortcutLabel"></strong><button id="editShortcuts" type="button"></button></div><div id="shortcutButtons" class="shortcut-buttons"></div><div id="shortcutEmpty" class="hint"></div><div id="shortcutEditor" class="shortcut-edit" hidden><div id="shortcutItems"></div><div class="shortcut-add"><label><span id="shortcutInputLabel"></span><input id="shortcutInput" type="number" step="1" inputmode="numeric"/></label><button id="addShortcut" type="button"></button></div><div class="shortcut-actions"><button id="cancelShortcuts" type="button"></button><button id="saveShortcuts" type="button"></button></div></div><div id="shortcutStatus" class="shortcut-status" role="status" aria-live="polite"></div></section><div id="status" class="status" role="status" aria-live="polite"></div></ha-card>`;
    this._get("minus").addEventListener("click", () => this._changeTemperature(-1));
    this._get("plus").addEventListener("click", () => this._changeTemperature(1));
    this._get("toggleEnabled").addEventListener("click", () => this._toggleEnabled());
    this._get("curve").addEventListener("change", (event) => this._setCurve(event.target.value));
    const scale = this._get("scale");
    this._get("track").setAttribute("d", arc());
    this._get("hit").setAttribute("d", arc());
    scale.addEventListener("pointerdown", e => this._startDrag(e));
    scale.addEventListener("pointermove", e => this._moveDrag(e));
    scale.addEventListener("pointerup", e => this._endDrag(e));
    scale.addEventListener("pointercancel", e => this._cancelDrag(e));
    scale.addEventListener("lostpointercapture", e => this._cancelDrag(e));
    scale.addEventListener("keydown", e => this._keyTemperature(e));
    this._shortcuts = [];
    this._get("editShortcuts").addEventListener("click", () => this._openShortcuts());
    this._get("cancelShortcuts").addEventListener("click", () => { this._draft = null; this._render(); });
    this._get("saveShortcuts").addEventListener("click", () => this._saveShortcuts());
    this._get("addShortcut").addEventListener("click", () => this._addShortcut());
    this._get("shortcutInput").addEventListener("input", () => this._renderShortcuts());
    this._shortcutListener = e => { if (e.detail === this._config?.entity && !this._draft) this._loadShortcuts(true); };
    this._visibilityListener = () => { if (!document.hidden && !this._draft) this._loadShortcuts(true); };
  }
  connectedCallback() { window.addEventListener(shortcutEvent, this._shortcutListener); document.addEventListener("visibilitychange", this._visibilityListener); this._loadShortcuts(); }
  disconnectedCallback() { window.removeEventListener(shortcutEvent, this._shortcutListener); document.removeEventListener("visibilitychange", this._visibilityListener); this._cancelDrag(); }
  _get(id) { return this.shadowRoot.getElementById(id); }
  setConfig(config) {
    if (!/^(climate|water_heater)\./.test(config?.entity || "")) throw new Error("A climate or water_heater entity is required");
    if (this._config?.entity !== config.entity) {
      this._clearPending(); this._cancelDrag(null, false); this._shortcuts = []; this._loadedEntity = null; this._draft = null; this._shortcutError = false; this._loadToken = null;
    }
    this._config = { ...config };
    this._error = false;
    this._render();
  }
  set hass(hass) { this._hass = hass; this._reconcilePending(); this._render(); this._loadShortcuts(); }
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
    const curveActive = climate && available && a.heating_curve_active === true;
    const manual = available && a.manual_temperature_available === true && !curveActive;
    const target = available ? (this._pending?.target != null && !this._pending.invalid ? this._pending.target : a.target_water_temperature) : null;
    const bounds = this._bounds();
    const writable = manual && bounds !== null && isNumber(a.target_water_temperature) && !this._pending;
    const signature = JSON.stringify([this._config.entity, bounds, a.target_water_temperature, a.heating_curve, writable]);
    if (this._drag && this._drag.signature !== signature) this._cancelDrag(null, false);
    this._dragSignature = signature;
    this._writable = writable;
    const current = !climate && available ? nativeTemperature(a.current_temperature, this._hass) : null;
    this._renderScale(bounds, target, current, writable, curveActive, enabled);
    this._get("title").textContent = this._config.name || a.friendly_name || this._config.entity;
    if (climate) {
      this._get("targetLabel").textContent = t.target;
      this._get("target").textContent = temperature(displayNative(this._drag ? this._drag.value : target, this._hass), this._hass);
      this._get("current").hidden = true;
      this._get("current").textContent = "";
    } else {
      this._get("targetLabel").textContent = t.current;
      this._get("target").textContent = temperature(available ? a.current_temperature : null, this._hass);
      this._get("current").hidden = false;
      this._get("current").textContent = `${t.target}: ${temperature(displayNative(this._drag ? this._drag.value : target, this._hass), this._hass)}`;
    }
    this._renderEmitter(climate, available, valid, enabled, active, a, t);
    this._get("lock").textContent = !available ? t.unavailable : this._drag ? t.preview : this._pending?.target != null && !this._pending.invalid ? t.pending : !bounds && manual ? t.rangeUnknown : writable ? t.manual : manual ? t.manual : t.locked;
    for (const [id, delta, label] of [["minus", -1, t.decrease], ["plus", 1, t.increase]]) {
      const button = this._get(id), next = a.target_water_temperature + delta;
      button.setAttribute("aria-label", label);
      button.disabled = !writable || Boolean(this._drag) || !this._allowed(next);
    }
    const toggle = this._get("toggleEnabled");
    toggle.dataset.state = !available ? "unavailable" : enabled ? "on" : "off";
    this._get("toggleEnabledLabel").textContent = !available ? t.unavailable : enabled ? t.disable : t.enable;
    toggle.disabled = !available || Boolean(this._pending);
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
    this._get("reported").textContent = available && a.heating_curve && a.heating_curve !== a.preset_mode ? `${t.reported}: ${a.heating_curve}` : "";
    const status = this._get("status");
    status.classList.toggle("error", Boolean(this._error));
    status.textContent = this._pending ? t.pending : this._error === "confirmation" ? t.confirmationTimeout : this._error ? t.error : "";
    this._renderShortcuts();
  }
  _renderEmitter(climate, available, valid, enabled, active, a, t) {
    // Canonical decoder values, independent of user-defined dictionary labels.
    const emitter = available ? a.heating_emitter_type : null;
    const kind = !climate ? "dhw" : emitter === "floor_heating" || emitter === "radiator" ? emitter : "unknown";
    const name = !climate ? t.dhw : emitter === "floor_heating" ? t.floorHeating : emitter === "radiator" ? t.radiator : emitter === "convector" ? t.convector : t.unknownEmitter;
    // Off takes precedence over an inconsistent or late heating activity report.
    const status = !available ? "unavailable" : !enabled ? "off" : active ? "heating" : a.heating_active === false ? "idle" : "unknown";
    const description = !available ? (valid ? t.unavailable : t.invalid) : !enabled ? t.off : active ? t.heating : status === "idle" ? `${t.on}, ${t.idle}` : t.unknown;
    const icon = this._get("emitterIcon");
    icon.dataset.kind = kind;
    icon.dataset.status = status;
    icon.title = `${name} — ${description}`;
    icon.setAttribute("aria-label", icon.title);
    // Use the actual matching binary sensor, not the thermostat's name or a raw flag.
    const defrost = this._get("defrostIcon");
    const defrostEntity = typeof a.defrost_entity_id === "string" && a.defrost_entity_id.startsWith("binary_sensor.") ? this._hass.states[a.defrost_entity_id] : null;
    defrost.hidden = !available || !enabled || !active || defrostEntity?.state !== "on";
    defrost.title = t.defrost;
    defrost.setAttribute("aria-label", defrost.title);
  }
  _clearPending() {
    if (this._pending?.timer != null) clearTimeout(this._pending.timer);
    this._pending = null;
  }
  _finishPending(operation, error = false) {
    if (this._pending !== operation) return;
    this._clearPending();
    this._error = error;
  }
  _reconcilePending() {
    const operation = this._pending;
    if (!operation || operation.target == null) return;
    const state = this._state(), a = state?.attributes;
    // Never present a requested value as the current one after loss of control.
    if (!isHeatmi(state) || ["unavailable", "unknown"].includes(state.state) ||
        a.manual_temperature_available !== true || a.heating_curve_active === true || !this._allowed(operation.target)) {
      operation.invalid = true;
    }
    if (!operation.serviceDone) return;
    if (operation.invalid) this._finishPending(operation, "confirmation");
    else if (a.target_water_temperature === operation.target) this._finishPending(operation);
  }
  async _call(service, data, target = null) {
    const state = this._state();
    if (this._pending || !isHeatmi(state) || ["unavailable", "unknown"].includes(state.state)) return;
    const operation = { target, serviceDone: false, invalid: false, timer: null };
    this._pending = operation; this._error = false; this._render();
    try {
      await this._hass.callService(state.entity_id.split(".")[0], service, { entity_id: state.entity_id, ...data });
      if (this._pending !== operation) return;
      operation.serviceDone = true;
      if (target == null) this._finishPending(operation);
      else {
        this._reconcilePending();
        if (this._pending === operation) {
          // Start this deadline only after the backend has completed its own write/recovery.
          operation.timer = setTimeout(() => {
            this._finishPending(operation, "confirmation");
            this._render();
          }, CONFIRMATION_TIMEOUT_MS);
        }
      }
    } catch { this._finishPending(operation, true); }
    finally { this._render(); }
  }
  _bounds() {
    const state = this._state();
    if (!isHeatmi(state) || ["unavailable", "unknown"].includes(state.state)) return null;
    const a = state.attributes;
    const minimum = a.heatmi_min_temperature ?? nativeTemperature(a.min_temp, this._hass);
    const maximum = a.heatmi_max_temperature ?? nativeTemperature(a.max_temp, this._hass);
    if (!isNumber(minimum) || !isNumber(maximum)) return null;
    const lo = Math.ceil(minimum - 1e-6), hi = Math.floor(maximum + 1e-6);
    return hi > lo ? [lo, hi] : null;
  }
  _allowed(value) { const b = this._bounds(); return Number.isInteger(value) && b !== null && value >= b[0] && value <= b[1]; }
  _setTemperature(value) {
    if (!this._writable || !this._allowed(value) || this._state()?.attributes?.manual_temperature_available !== true || this._state()?.attributes?.heating_curve_active === true || value === this._state().attributes.target_water_temperature) return;
    return this._call("set_temperature", {temperature: Number(displayNative(value, this._hass).toFixed(1))}, value);
  }
  _changeTemperature(delta) { return this._setTemperature(this._state()?.attributes?.target_water_temperature + delta); }
  _renderScale(bounds, target, current, writable, curveActive, enabled) {
    const scale = this._get("scale"), t = labels(this._hass);
    const value = this._drag ? this._drag.value : target;
    this._get("dial").dataset.enabled = String(enabled);
    this._get("dial").dataset.writable = String(writable);
    this._get("dial").dataset.dragging = String(Boolean(this._drag));
    scale.setAttribute("aria-label", t.target);
    scale.setAttribute("aria-disabled", String(!writable));
    scale.tabIndex = writable ? 0 : -1;
    for (const [attr, v] of [["aria-valuemin", bounds?.[0]], ["aria-valuemax", bounds?.[1]], ["aria-valuenow", value]]) {
      if (bounds && isNumber(v)) scale.setAttribute(attr, String(displayNative(v, this._hass))); else scale.removeAttribute(attr);
    }
    scale.setAttribute("aria-valuetext", temperature(displayNative(value, this._hass), this._hass));
    const tickKey = JSON.stringify([bounds, this._hass.config?.unit_system?.temperature, this._hass.language]);
    if (tickKey !== this._tickKey) {
      this._tickKey = tickKey; const ticks = this._get("ticks"); ticks.replaceChildren();
      if (bounds) {
        const [lo, hi] = bounds, span = hi-lo;
        const step = [1,2,5,10,20,25,50,100].find(n => span/n <= 10) || Math.ceil(span/10);
        const values = [lo]; for (let v = Math.ceil((lo+1)/step)*step; v < hi; v += step) if (v-lo >= step*.6 && hi-v >= step*.6) values.push(v); values.push(hi);
        values.forEach((v,i) => {
          const fraction = (v-lo)/span, inner = point(fraction, 111), outer = point(fraction, 120);
          const line = document.createElementNS(SVG_NS, "line"); for (const [k,n] of [["x1",inner[0]],["y1",inner[1]],["x2",outer[0]],["y2",outer[1]]]) line.setAttribute(k,n); ticks.append(line);
          if (values.length<=6 || i===0 || i===values.length-1 || i%2===0) {
            const label = document.createElementNS(SVG_NS,"text"), xy = point(fraction, 99); label.setAttribute("x",xy[0]); label.setAttribute("y",xy[1]); label.textContent = `${Math.round(displayNative(v,this._hass))}°`; ticks.append(label);
          }
        });
      }
    }
    const ratio = v => bounds && isNumber(v) ? clamp((v-bounds[0])/(bounds[1]-bounds[0]),0,1) : null;
    const targetRatio = ratio(value), currentRatio = ratio(current);
    const markerDefinitions = [["targetMarker", targetRatio, 137], ["currentMarker", currentRatio, 137]];
    for (const [id, fraction, radius] of markerDefinitions) {
      const marker = this._get(id); marker.toggleAttribute("hidden", fraction === null);
      if (fraction !== null) { const xy=point(fraction,radius); marker.setAttribute("cx",xy[0]); marker.setAttribute("cy",xy[1]); }
    }
    // Disabled or unavailable equipment always has a neutral track.
    // An enabled, verified active curve fills the entire arc.
    // The primary arc and orange marker track the setpoint for both heating and DHW.
    const fillRatio = !enabled ? null : curveActive ? 1 : targetRatio;
    const fill = this._get("fill"); fill.setAttribute("d", arc(fillRatio ?? 0));
    fill.toggleAttribute("hidden", fillRatio === null || fillRatio === 0);
    // DHW alone has a current temperature marker. Overlay the interval between
    // both markers, also when the current temperature is below the setpoint.
    const difference = this._get("difference");
    const showDifference = enabled && targetRatio !== null && currentRatio !== null && targetRatio !== currentRatio;
    difference.toggleAttribute("hidden", !showDifference);
    if (showDifference) difference.setAttribute("d", arc(Math.max(targetRatio, currentRatio), 137, Math.min(targetRatio, currentRatio)));
    else difference.removeAttribute("d");
  }
  _pointerValue(event) {
    const bounds = this._bounds(), scale = this._get("scale"), matrix = scale.getScreenCTM();
    if (!bounds || !matrix) return null;
    const p = new DOMPoint(event.clientX,event.clientY).matrixTransform(matrix.inverse());
    const dx = p.x-180, dy=p.y-172;
    if (Math.hypot(dx,dy)<45) return null;
    let angle = (Math.atan2(dy,dx)*180/Math.PI-135+360)%360;
    if (angle>270) angle = angle<315 ? 270 : 0;
    return Math.round(bounds[0]+angle/270*(bounds[1]-bounds[0]));
  }
  _startDrag(event) {
    if (!this._writable || this._drag || event.button!==0 || !event.isPrimary || ![this._get("hit"),this._get("targetMarker")].includes(event.target)) return;
    const value=this._pointerValue(event); if (value===null) return;
    event.preventDefault(); const scale=this._get("scale"); scale.focus({preventScroll:true});
    scale.setPointerCapture(event.pointerId);
    this._drag={id:event.pointerId,value,signature:this._dragSignature}; this._render();
  }
  _moveDrag(event) {
    if (this._drag?.id!==event.pointerId) return;
    event.preventDefault(); const value=this._pointerValue(event); if (value!==null) {this._drag.value=value;this._render();}
  }
  _endDrag(event) {
    if (this._drag?.id!==event.pointerId) return;
    const value=this._pointerValue(event) ?? this._drag.value;
    // Do not render the old confirmed value between drag and pending write.
    this._cancelDrag(null, false); this._setTemperature(value); this._render();
  }
  _cancelDrag(event=null, render=true) {
    if (!this._drag || (event && event.pointerId!==this._drag.id)) return;
    const id=this._drag.id; this._drag=null; const scale=this._get("scale");
    if (scale.hasPointerCapture(id)) scale.releasePointerCapture(id);
    if (render) this._render();
  }
  _keyTemperature(event) {
    if (!this._writable || this._drag || event.repeat) return;
    const b=this._bounds(), target=this._state().attributes.target_water_temperature;
    const values={ArrowUp:target+1,ArrowRight:target+1,ArrowDown:target-1,ArrowLeft:target-1,Home:b[0],End:b[1]};
    if (Object.hasOwn(values,event.key)) {event.preventDefault();this._setTemperature(clamp(values[event.key],...b));}
  }
  async _loadShortcuts(force=false) {
    const entity=this._config?.entity;
    if (!entity || !isHeatmi(this._state()) || !this._hass?.callWS || this._loadToken || (!force && this._loadedEntity===entity)) return;
    const token={};this._loadToken=token;this._loadedEntity=entity;this._shortcutError=false;this._render();
    try {
      const values=await this._hass.callWS({type:"heatmi_local/shortcuts/get",entity_id:entity});
      if (this._loadToken===token) this._shortcuts=Array.isArray(values)?values.filter(Number.isInteger):[];
    } catch {if(this._loadToken===token)this._shortcutError=true;}
    finally {if(this._loadToken===token){this._loadToken=null;this._render();}}
  }
  async _openShortcuts() {
    if (this._draft || this._savingShortcuts || this._loadToken) return;
    const entity=this._config.entity; await this._loadShortcuts(true);
    if (this._config.entity!==entity || this._shortcutError) return;
    this._originalShortcuts=[...this._shortcuts];this._draft=[...this._shortcuts];this._get("shortcutInput").value="";this._render();
  }
  _addShortcut() {
    const input=this._get("shortcutInput"), value=input.valueAsNumber;
    if (!this._draft || this._savingShortcuts || this._draft.length>=12 || this._draft.includes(value) || !this._allowed(value)) return;
    this._draft.push(value);input.value="";this._render();
  }
  async _saveShortcuts() {
    if (!this._draft || this._savingShortcuts) return;
    const entity=this._config.entity;this._savingShortcuts=true;this._shortcutError=false;this._render();
    try {
      const saved=await this._hass.callWS({type:"heatmi_local/shortcuts/save",entity_id:entity,values:[...this._draft],expected:[...this._originalShortcuts]});
      if(this._config.entity===entity){this._shortcuts=saved;this._draft=null;}
      window.dispatchEvent(new CustomEvent(shortcutEvent,{detail:entity}));
    } catch {if(this._config.entity===entity)this._shortcutError=true;}
    finally {this._savingShortcuts=false;this._render();}
  }
  _renderShortcuts() {
    const t=labels(this._hass), draft=this._draft, enabled=this._writable&&!this._drag;
    for(const [id,label] of [["shortcutLabel",t.shortcuts],["editShortcuts",t.edit],["shortcutInputLabel",t.shortcutInput],["addShortcut",t.add],["saveShortcuts",t.save],["cancelShortcuts",t.cancel]])this._get(id).textContent=label;
    this._get("editShortcuts").disabled=Boolean(draft||this._loadToken||this._savingShortcuts)||!isHeatmi(this._state())||!this._hass?.callWS;
    this._get("shortcutEmpty").textContent=this._loadToken?t.loading:this._shortcuts.length?"":t.empty;
    this._get("shortcutStatus").textContent=this._shortcutError?t.storageError:"";
    const buttons=this._get("shortcutButtons");buttons.replaceChildren(...this._shortcuts.map(value=>{
      const b=document.createElement("button");b.type="button";b.textContent=temperature(displayNative(value,this._hass),this._hass);b.disabled=!enabled||!this._allowed(value);b.setAttribute("aria-pressed",String((this._pending?.target != null && !this._pending.invalid ? this._pending.target : this._state()?.attributes?.target_water_temperature)===value));b.addEventListener("click",()=>this._setTemperature(value));return b;
    }));
    this._get("shortcutEditor").hidden=!draft;
    if(!draft)return;
    const items=this._get("shortcutItems");items.replaceChildren(...draft.map((value,i)=>{
      const row=document.createElement("div");row.className="shortcut-item";const name=document.createElement("span");name.textContent=temperature(displayNative(value,this._hass),this._hass);row.append(name);
      for(const [glyph,label,disabled,action] of [["↑",t.up,i===0,()=>{[draft[i-1],draft[i]]=[draft[i],draft[i-1]];}],["↓",t.down,i===draft.length-1,()=>{[draft[i+1],draft[i]]=[draft[i],draft[i+1]];}],["×",t.remove,false,()=>draft.splice(i,1)]]){
        const b=document.createElement("button");b.type="button";b.textContent=glyph;b.setAttribute("aria-label",`${label}: ${name.textContent}`);b.disabled=disabled||Boolean(this._savingShortcuts);b.addEventListener("click",()=>{action();this._render();});row.append(b);
      }return row;
    }));
    const input=this._get("shortcutInput"), bounds=this._bounds();input.disabled=!bounds||Boolean(this._savingShortcuts);if(bounds){input.min=bounds[0];input.max=bounds[1];}
    this._get("addShortcut").disabled=Boolean(this._savingShortcuts)||draft.length>=12||draft.includes(input.valueAsNumber)||!this._allowed(input.valueAsNumber);
    this._get("cancelShortcuts").disabled=Boolean(this._savingShortcuts);
    this._get("saveShortcuts").disabled=Boolean(this._savingShortcuts)||JSON.stringify(draft)===JSON.stringify(this._originalShortcuts);
  }
  _toggleEnabled() {
    const state = this._state();
    if (this._pending || !isHeatmi(state) || ["unavailable", "unknown"].includes(state.state)) return;
    const climate = this._config.entity.startsWith("climate.");
    return this._setEnabled(state.state !== (climate ? "heat" : "on"));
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
    this.shadowRoot.innerHTML = `<style>:host{display:block;color:var(--primary-text-color)}header{display:flex;flex-wrap:wrap;align-items:center;gap:12px;padding:12px 20px;background:var(--app-header-background-color,var(--primary-color));color:var(--app-header-text-color,#fff)}h1{font-size:20px;font-weight:500;margin:0}.grid{padding:16px;display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,300px),1fr));gap:16px;max-width:1150px;margin:auto}.empty{padding:24px;text-align:center;color:var(--secondary-text-color)}.connection-status{max-width:1150px;margin:16px auto 0;padding:0 16px;box-sizing:content-box}.connection-row{display:flex;align-items:center;gap:8px;flex-wrap:wrap;padding:10px 14px;background:var(--ha-card-background,var(--card-background-color));border:1px solid var(--divider-color);border-radius:var(--ha-card-border-radius,12px);margin-bottom:6px;overflow-wrap:anywhere}.connection-row span{min-width:0;max-width:100%}.connection-dot{width:10px;height:10px;flex:0 0 10px;border-radius:50%;background:var(--secondary-text-color)}.connection-row[data-state="connected"] .connection-dot{background:var(--success-color,#22a06b)}.connection-row[data-state="connecting"] .connection-dot,.connection-row[data-state="synchronizing"] .connection-dot,.connection-row[data-state="reconnecting"] .connection-dot{background:var(--warning-color,#e99c28)}.connection-row[data-state="disconnected"] .connection-dot,.connection-row[data-state="authentication_failed"] .connection-dot,.connection-row[data-state="unsupported_device"] .connection-dot{background:var(--error-color,#d32f2f)}.connection-stale{color:var(--warning-color,#e99c28);font-size:.9em;flex-basis:100%}.connection-value{font-weight:500}[hidden]{display:none!important}</style><header><ha-menu-button></ha-menu-button><h1>Heatmi Local</h1><button id="settings" hidden style="margin-left:auto;font:inherit;color:inherit;background:transparent;border:1px solid currentColor;border-radius:6px;padding:8px;cursor:pointer"></button></header><div id="connectionStatus" class="connection-status" role="status" aria-live="polite"></div><div class="grid"></div><div class="empty"></div><div id="settingsHost" hidden></div>`;
    this._cards = new Map();
    this._connectionSnapshot = null;
    this._settingsOpen = false;
    this.shadowRoot.getElementById("settings").addEventListener("click",()=>{
      const host=this.shadowRoot.getElementById("settingsHost"), panel=host.firstElementChild;
      if(this._settingsOpen && panel?.dirty && !confirm(this._hass.language?.startsWith("pl")?"Odrzucić niezapisane zmiany?":"Discard unsaved changes?"))return;
      this._settingsOpen=!this._settingsOpen;
      if(this._settingsOpen){const editor=document.createElement("heatmi-settings-panel");host.replaceChildren(editor);editor.hass=this._hass;}else host.replaceChildren();
      this._render();
    });
  }
  set hass(hass) { this._hass = hass; this._render(); }
  set narrow(value) { this._narrow = value; this._updateMenu(); }
  _updateMenu() {
    const menu = this.shadowRoot.querySelector("ha-menu-button");
    menu.hass = this._hass; menu.narrow = this._narrow;
  }
  _renderConnectionStatus() {
    const host = this.shadowRoot.getElementById("connectionStatus");
    const lang = this._hass.language?.toLowerCase().startsWith("pl") ? "pl" : "en";
    const t = CONNECTION_LABELS[lang];
    const statusEntities = Object.values(this._hass.states || {}).filter(s => s.entity_id.startsWith("sensor.") && s.attributes?.heatmi_connection_status === true).sort((a,b) => a.entity_id.localeCompare(b.entity_id));
    const rows = statusEntities.length ? statusEntities : [{state:"unknown",attributes:{}}];
    const model = rows.map(s => ({state:Object.hasOwn(t,s.state) && ["disconnected","connecting","synchronizing","connected","reconnecting","authentication_failed","unsupported_device"].includes(s.state) ? s.state : "unknown",name:statusEntities.length > 1 ? (s.attributes.friendly_name || s.entity_id) : t.title,stale:Array.isArray(s.attributes.stale_sections) ? s.attributes.stale_sections.filter(section => ["zone1","zone2","dhw"].includes(section)) : []}));
    const snapshot = JSON.stringify([lang,model]);
    if (snapshot === this._connectionSnapshot) return;
    this._connectionSnapshot = snapshot;
    const nodes = model.map(s => {
      const row = document.createElement("div"); row.className = "connection-row"; row.dataset.state = s.state;
      const dot = document.createElement("span"); dot.className = "connection-dot"; dot.setAttribute("aria-hidden","true");
      const name = document.createElement("span"); name.textContent = s.name + ":";
      const value = document.createElement("span"); value.className = "connection-value"; value.textContent = t[s.state];
      row.append(dot,name,value);
      if (s.state === "connected" && s.stale.length) { const warning = document.createElement("span"); warning.className = "connection-stale"; warning.textContent = t.stale + ": " + s.stale.map(section => t[section]).join(", "); row.append(warning); }
      return row;
    });
    host.replaceChildren(...nodes);
  }
  _render() {
    if (!this._hass) return;
    this._updateMenu();
    this._renderConnectionStatus();
    const grid = this.shadowRoot.querySelector(".grid"), empty = this.shadowRoot.querySelector(".empty");
    const states = Object.values(this._hass.states || {}).filter(s => isHeatmi(s) || (this._cards.has(s.entity_id) && ["unavailable", "unknown"].includes(s.state))).sort((a,b) => a.entity_id.localeCompare(b.entity_id));
    const ids = new Set(states.map(s => s.entity_id));
    for (const [id, card] of this._cards) {
      if (!ids.has(id)) { card.remove(); this._cards.delete(id); }
    }
    for (const [index, state] of states.entries()) {
      let card = this._cards.get(state.entity_id);
      if (!card) {
        card = document.createElement("heatmi-thermostat-card");
        card.setConfig({entity:state.entity_id});
        this._cards.set(state.entity_id,card);
        grid.insertBefore(card, grid.children[index] || null);
      }
      card.hass = this._hass;
    }
    const settings=this.shadowRoot.getElementById("settings"), host=this.shadowRoot.getElementById("settingsHost");
    const admin=this._hass.user?.is_admin===true, pl=this._hass.language?.toLowerCase().startsWith("pl");
    if(!admin){this._settingsOpen=false;host.replaceChildren();}
    settings.hidden=!admin;settings.textContent=this._settingsOpen?(pl?"Termostaty":"Thermostats"):(pl?"Ustawienia":"Settings");
    host.hidden=!this._settingsOpen;grid.hidden=this._settingsOpen;
    this.shadowRoot.getElementById("connectionStatus").hidden=this._settingsOpen;
    if(host.firstElementChild)host.firstElementChild.hass=this._hass;
    empty.hidden = this._settingsOpen || states.length > 0;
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

// Administrative settings are separate from the dashboard card and never send pump commands.
class HeatmiSettingsPanel extends HTMLElement {
  constructor() {
    super(); this.attachShadow({mode:"open"});
    this.shadowRoot.innerHTML = `<style>:host{display:block;max-width:1150px;margin:auto;padding:16px;color:var(--primary-text-color)}[hidden]{display:none!important}button,input,select{font:inherit;color:var(--primary-text-color);background:var(--card-background-color);border:1px solid var(--divider-color,#888);border-radius:6px;padding:8px;box-sizing:border-box}button{cursor:pointer}button:disabled{opacity:.5;cursor:default}section{border:1px solid var(--divider-color,#888);border-radius:9px;padding:12px;margin:12px 0}.bar{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin:8px 0}label{display:flex;gap:8px;align-items:center;flex-wrap:wrap}details{border:1px solid var(--divider-color,#888);border-radius:6px;margin:5px 0}summary{cursor:pointer;padding:10px;font-weight:600}.scroll{overflow:auto}table{border-collapse:collapse;width:100%;min-width:500px}th,td{text-align:left;padding:6px;border-bottom:1px solid var(--divider-color,#888)}td input{width:100%;min-width:140px}.sub{font-weight:bold;background:var(--secondary-background-color)}.muted{color:var(--secondary-text-color);font-size:.9em}.warn{color:var(--error-color,#c62828)}#search{flex:1;min-width:140px}#preview{max-height:300px;overflow:auto;white-space:pre-wrap;overflow-wrap:anywhere}</style><div class="bar"><label><span id="deviceLabel"></span><select id="device"></select></label><button id="refresh"></button></div><div id="status" role="status" aria-live="polite"></div><section id="intervalSection" hidden><h3 id="intervalTitle"></h3><div id="intervalInputs"></div><p class="muted" id="intervalHint"></p><button id="saveIntervals"></button></section><section id="dictionarySection" hidden><h3 id="dictionaryTitle"></h3><div id="recovery" hidden><p class="warn" id="recoveryText"></p><div class="bar"><button id="raw"></button><button id="reset"></button></div></div><div class="bar"><input id="search" type="search"><label><input id="only" type="checkbox"><span id="onlyLabel"></span></label><button id="expand"></button><button id="collapse"></button><select id="sort" aria-label="Sort"></select></div><div id="groups"></div><div class="bar"><button id="save"></button><button id="cancel"></button><span id="count" class="muted"></span></div><div class="bar"><button id="export"></button><input id="file" type="file" accept=".json,application/json" hidden><button id="import"></button><select id="mode"></select><button id="apply" hidden></button></div><div id="preview" class="muted"></div></section>`;
    this._edits = new Map(); this._open = new Set(); this._pages=new Map(); this._busy = false; this._draft = null; this._data = null; 
    const click=(id,fn)=>this._el(id).addEventListener("click",()=>this._run(fn));
    this._el("device").addEventListener("change",()=>{const next=this._el("device").value; if(this.dirty&&!confirm(this._t.discard)){this._el("device").value=this._entry;return;} this._run(()=>this._load(next));});
    click("refresh",()=>{if(!this.dirty||confirm(this._t.discard))return this._initialize();});
    click("saveIntervals",()=>this._saveIntervals()); click("save",()=>this._save());
    click("cancel",()=>{this._edits.clear();this._draft=null;this._clearPreview();this._renderGroups();});
    click("expand",()=>{this._data.groups.forEach(g=>this._open.add(g.key));this._renderGroups();});
    click("collapse",()=>{this._open.clear();this._renderGroups();});
    for(const [id,event] of [["search","input"],["only","change"],["sort","change"]])this._el(id).addEventListener(event,()=>{this._pages.clear();this._renderGroups();});
    click("export",()=>this._download("overrides.json",JSON.stringify(this._data.overrides,null,2),"application/json"));
    click("import",()=>{if(this._edits.size&&!confirm(this._t.discard))return;this._edits.clear();this._renderGroups();this._el("file").value="";this._el("file").click();});
    this._el("file").addEventListener("change",()=>this._run(async()=>{this._draft=null;this._clearPreview();const file=this._el("file").files[0];if(!file)return;if(file.size>2000000)throw Error(this._t.large);this._draft=JSON.parse(await file.text());await this._preview();}));
    this._el("mode").addEventListener("change",()=>this._run(()=>this._preview()));
    click("apply",()=>this._applyImport()); click("reset",()=>this._recover());
    click("raw",async()=>{const files=await this._ws("raw");for(const [name,encoded] of Object.entries(files)){const bytes=Uint8Array.from(atob(encoded),c=>c.charCodeAt(0));this._download(name,bytes,"application/octet-stream");}});
  }
  _el(id){return this.shadowRoot.getElementById(id);}
  set hass(value){this._hass=value;if(!this._t&&value){this._localize();this._run(()=>this._initialize());}}
  get dirty(){return this._edits.size>0||!!this._draft;}
  _localize(){
    const pl=this._hass.language?.toLowerCase().startsWith("pl");
    this._t=pl?{sortProtocol:"Kolejność odczytu",sortName:"Nazwa fabryczna A–Z",prev:"Poprzednia",next:"Następna",deviceLabel:"Urządzenie",refresh:"Odśwież",intervalTitle:"Interwały odczytu",intervalHint:"Sekundy: 0 wyłącza okresowy odczyt, pozostałe wartości 5–86400. Zapis przeładuje integrację.",saveIntervals:"Zapisz interwały",dictionaryTitle:"Słowniki",recoveryText:"Nie można odczytać słownika użytkownika. Używane są nazwy oryginalne. Pobierz zachowane pliki lub przywróć słownik.",raw:"Pobierz zachowane pliki",reset:"Utwórz pusty słownik",onlyLabel:"Tylko nadpisane",expand:"Rozwiń wszystkie",collapse:"Zwiń wszystkie",save:"Zapisz nazwy",cancel:"Anuluj zmiany",export:"Eksport JSON",import:"Import JSON",apply:"Zastosuj import",search:"Szukaj ID lub nazwy",module:"Stan modułu",system:"Stan systemu",enums:"Słowniki wartości",energy_statistics_names:"Statystyki energii",error_descriptions:"Opisy błędów",original:"Fabryczna",custom:"Użytkownika",groupName:"Nazwa grupy",enum:"Słownik",empty:"Brak danych",changed:"Zmiany",fill:"Uzupełnij",merge:"Scal",replace:"Zastąp",discard:"Odrzucić niezapisane zmiany?",confirm:"Zachować kopie obecnych plików i zastąpić słownik?",done:"Zapisano. Nazwy encji mogą wymagać przeładowania integracji.",intervalDone:"Zapisano interwały. Integracja zostanie przeładowana.",error:"Nie udało się wykonać operacji",large:"Plik jest za duży",noDevice:"Brak uruchomionych urządzeń",noChanges:"Brak zmian",system_status_interval:"Stan systemu",module_status_interval:"Stan modułu",main_parameters_interval:"Parametry główne"}: {sortProtocol:"Protocol order",sortName:"Original name A–Z",prev:"Previous",next:"Next",deviceLabel:"Device",refresh:"Refresh",intervalTitle:"Polling intervals",intervalHint:"Seconds: 0 disables periodic polling, otherwise 5–86400. Saving reloads the integration.",saveIntervals:"Save intervals",dictionaryTitle:"Dictionaries",recoveryText:"User dictionary unreadable. Original names are in use. Download the preserved files or recover the dictionary.",raw:"Download preserved files",reset:"Create empty dictionary",onlyLabel:"Overrides only",expand:"Expand all",collapse:"Collapse all",save:"Save names",cancel:"Discard changes",export:"Export JSON",import:"Import JSON",apply:"Apply import",search:"Search ID or name",module:"Module status",system:"System status",enums:"Value dictionaries",energy_statistics_names:"Energy statistics",error_descriptions:"Error descriptions",original:"Original",custom:"Custom",groupName:"Group name",enum:"Dictionary",empty:"No data",changed:"Changes",fill:"Fill missing",merge:"Merge",replace:"Replace",discard:"Discard unsaved changes?",confirm:"Preserve copies of existing files and replace dictionary?",done:"Saved. Entity names may require an integration reload.",intervalDone:"Intervals saved. Integration will reload.",error:"Operation failed",large:"File too large",noDevice:"No running devices",noChanges:"No changes",system_status_interval:"System status",module_status_interval:"Module status",main_parameters_interval:"Main parameters"};
    for(const [key,value] of Object.entries(this._t)){const el=this._el(key);if(el&&key!=="search")el.textContent=value;}
    this._el("search").placeholder=this._t.search;
    for(const mode of ["sortProtocol","sortName"]){const opt=document.createElement("option");opt.value=mode;opt.textContent=this._t[mode];this._el("sort").append(opt);}
    for(const mode of ["fill","merge","replace"]){const opt=document.createElement("option");opt.value=mode;opt.textContent=this._t[mode];this._el("mode").append(opt);}
  }
  async _run(fn){if(this._busy)return;this._busy=true;this._el("status").textContent="";this._updateButtons();try{await fn();}catch(e){this._el("status").textContent=`${this._t?.error||"Error"}: ${e.message||e.code||""}`;}finally{this._busy=false;this._updateButtons();}}
  _updateButtons(){const recovery=this._data?.recovery;for(const id of ["refresh","device","saveIntervals","save","cancel","export","import","apply","reset","raw","mode"]){this._el(id).disabled=this._busy||((id==="save"||id==="cancel")&&((id==="cancel"?!this.dirty:!this._edits.size)||recovery))||(id==="export"&&recovery)||(id==="mode"&&recovery);}for(const input of this._el("groups").querySelectorAll("input"))input.disabled=this._busy||recovery;for(const input of this._el("intervalInputs").querySelectorAll("input"))input.disabled=this._busy;}
  async _initialize(){const entries=await this._hass.callWS({type:"heatmi_local/settings/list"});const select=this._el("device"), previous=this._entry;select.replaceChildren();for(const e of entries){const opt=document.createElement("option");opt.value=e.id;opt.textContent=e.title;select.append(opt);}if(!entries.length){this._el("status").textContent=this._t.noDevice;this._el("intervalSection").hidden=this._el("dictionarySection").hidden=true;return;}select.value=entries.some(e=>e.id===previous)?previous:entries[0].id;await this._load(select.value);}
  _ws(action,extra={}){return this._hass.callWS({type:"heatmi_local/settings/action",entry_id:this._entry,action,...extra});}
  async _load(entry){this._entry=entry;this._data=null;this._el("intervalSection").hidden=this._el("dictionarySection").hidden=true;this._edits.clear();this._draft=null;this._clearPreview();this._open.clear();this._pages.clear();this._accept(await this._ws("get"));}
  _accept(data){this._data=data;this._edits.clear();this._draft=null;this._clearPreview();this._el("intervalSection").hidden=this._el("dictionarySection").hidden=false;this._el("recovery").hidden=!data.recovery;this._el("mode").value=data.recovery?"replace":"fill";const root=this._el("intervalInputs");root.replaceChildren();for(const [key,value] of Object.entries(data.intervals)){const label=document.createElement("label"),input=document.createElement("input");input.type="number";input.min="0";input.max="86400";input.step="1";input.value=value;input.dataset.key=key;label.append(this._t[key],input);root.append(label);}this._renderGroups();}
  _renderGroups(){if(!this._data)return;const root=this._el("groups"),query=this._el("search").value.toLowerCase(),only=this._el("only").checked;root.replaceChildren();for(const g of this._data.groups){const title=g.number?`${g.number}${g.title?" – "+g.title:""}`:this._t[g.title]||g.title;let rows=g.rows.filter(r=>{const key=`${r.section}:${r.key}`,custom=this._edits.has(key)?this._edits.get(key):r.custom;return (!only||custom)&&(!query||`${title} ${r.id} ${r.key} ${r.original} ${custom||""}`.toLowerCase().includes(query));});if((query||only)&&!rows.length)continue;if(this._el("sort").value==="sortName")rows.sort((a,b)=>{if(a.section==="group_names")return -1;if(b.section==="group_names")return 1;return String(a.subgroup??"").localeCompare(String(b.subgroup??""),undefined,{numeric:true})||a.original.localeCompare(b.original,this._hass.language);});const total=rows.length,page=Math.min(this._pages.get(g.key)||0,Math.max(0,Math.ceil(total/50)-1));this._pages.set(g.key,page);rows=rows.slice(page*50,page*50+50);const detail=document.createElement("details"),summary=document.createElement("summary");summary.textContent=`${title} (${total})`;detail.append(summary);detail.open=this._open.has(g.key)||!!query;detail.addEventListener("toggle",()=>{if(!this._el("search").value){if(detail.open)this._open.add(g.key);else this._open.delete(g.key);}});const scroll=document.createElement("div");scroll.className="scroll";detail.append(scroll);if(!rows.length){scroll.textContent=this._t.empty;}else{const table=document.createElement("table"),head=table.insertRow();for(const text of ["ID",this._t.original,this._t.custom]){const th=document.createElement("th");th.textContent=text;head.append(th);}let last=null;for(const r of rows){if(r.subgroup!=null&&r.subgroup!==last){last=r.subgroup;const tr=table.insertRow(),td=tr.insertCell();td.colSpan=3;td.className="sub";td.textContent=last==="system"?this._t.system:`${this._t.enum} ${last}`;}const tr=table.insertRow();tr.insertCell().textContent=r.id+(r.section==="group_names"?` · ${this._t.groupName}`:"");tr.insertCell().textContent=r.original;const td=tr.insertCell();if(r.section){const input=document.createElement("input"),key=`${r.section}:${r.key}`;input.value=this._edits.has(key)?this._edits.get(key):(r.custom||"");input.placeholder=r.original;input.disabled=this._data.recovery;input.setAttribute("aria-label",`${r.id} ${r.original}`);input.addEventListener("input",()=>{if(input.value===(r.custom||""))this._edits.delete(key);else this._edits.set(key,input.value);this._count();});td.append(input);}else td.textContent="—";}scroll.append(table);if(total>50){const nav=document.createElement("div");nav.className="bar";for(const [delta,text] of [[-1,this._t.prev],[1,this._t.next]]){const button=document.createElement("button");button.textContent=text;button.disabled=page+delta<0||(page+delta)*50>=total;button.addEventListener("click",()=>{this._pages.set(g.key,page+delta);this._open.add(g.key);this._renderGroups();});nav.append(button);}const count=document.createElement("span");count.textContent=`${page+1} / ${Math.ceil(total/50)}`;nav.append(count);scroll.append(nav);}}root.append(detail);}this._count();}
  _count(){this._el("count").textContent=`${this._t.changed}: ${this._edits.size}`;this._updateButtons();}
  _expected(){return this._data.overrides.updated_at;}
  async _save(){const edits=[];for(const g of this._data.groups)for(const r of g.rows){const key=`${r.section}:${r.key}`;if(this._edits.has(key))edits.push({section:r.section,key:r.key,name:this._edits.get(key)});}const data=await this._ws("edit",{expected:this._expected(),edits});this._accept(data);this._el("status").textContent=this._t.done;}
  async _saveIntervals(){const intervals={};for(const input of this._el("intervalInputs").querySelectorAll("input")){if(input.value==="")throw Error(this._t.intervalHint);intervals[input.dataset.key]=Number(input.value);}await this._ws("intervals",{intervals});this._el("status").textContent=this._t.intervalDone;}
  _clearPreview(){this._el("preview").textContent="";this._el("apply").hidden=true;}
  async _preview(){this._clearPreview();if(!this._draft)return;const mode=this._data.recovery?"replace":this._el("mode").value;const diff=await this._ws("preview",{expected:this._expected(),document:this._draft,mode});this._el("preview").textContent=diff.length?`${this._t.changed}: ${diff.length}\n`+diff.map(d=>`${d.section} / ${d.key}: ${d.before||"—"} → ${d.after||"—"}`).join("\n"):this._t.noChanges;this._el("apply").hidden=false;}
  async _applyImport(){if(!this._draft)return;if(this._data.recovery){await this._recover(this._draft);return;}if(this._edits.size&&!confirm(this._t.discard))return;const mode=this._el("mode").value;if(mode==="replace"&&!confirm(this._t.confirm))return;this._accept(await this._ws("import",{expected:this._expected(),document:this._draft,mode}));this._el("status").textContent=this._t.done;}
  async _recover(document){if(!confirm(this._t.confirm))return;const extra={expected:this._expected(),confirm:true};if(document)extra.document=document;this._accept(await this._ws("recover",extra));this._el("status").textContent=this._t.done;}
  _download(name,content,type){const url=URL.createObjectURL(new Blob([content],{type})),a=document.createElement("a");a.href=url;a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);}
}
if(!customElements.get("heatmi-settings-panel"))customElements.define("heatmi-settings-panel",HeatmiSettingsPanel);
