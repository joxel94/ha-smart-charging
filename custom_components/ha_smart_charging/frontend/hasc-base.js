// The card: view, dialogs and actions. No external dependencies.
import { translator, has } from "./hasc-i18n.js";
import { STYLE } from "./hasc-style.js";

export const esc = (value) =>
  String(value ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);

// Update the DOM in place: keeps focus, typed text, open sections and scroll position.
export function morph(target, html) {
  const template = document.createElement("template");
  template.innerHTML = html;
  sync(target, template.content);
}
function sync(from, to) {
  const next = [...to.childNodes];
  next.forEach((node, index) => {
    const old = from.childNodes[index];
    if (!old) return from.append(node);
    if (old.nodeType !== node.nodeType || old.nodeName !== node.nodeName) return old.replaceWith(node);
    if (node.nodeType !== 1) {
      if (old.nodeValue !== node.nodeValue) old.nodeValue = node.nodeValue;
      return;
    }
    const key = node.getAttribute("data-static");
    if (key !== old.getAttribute("data-static")) return old.replaceWith(node);
    if (key !== null) return; // forms are only replaced when their key changes
    for (const { name } of [...old.attributes])
      if (!node.hasAttribute(name) && !(name === "open" && old.nodeName === "DETAILS")) old.removeAttribute(name);
    for (const { name, value } of [...node.attributes])
      if (old.getAttribute(name) !== value) old.setAttribute(name, value);
    sync(old, node);
    if (node.hasAttribute("data-value") && old.getRootNode().activeElement !== old) {
      if (old.type === "checkbox") old.checked = node.dataset.value === "true";
      else if (old.value !== node.dataset.value) old.value = node.dataset.value;
    }
  });
  while (from.childNodes.length > next.length) from.lastChild.remove();
}

const ICONS = {
  sun: "M12 7a5 5 0 1 1 0 10 5 5 0 0 1 0-10M11 1h2v4h-2zM11 19h2v4h-2zM1 11h4v2H1zM19 11h4v2h-4zM4.2 5.6l1.4-1.4 2.8 2.8L7 8.4zM15.6 17l1.4-1.4 2.8 2.8-1.4 1.4zM4.2 18.4 7 15.6 8.4 17l-2.8 2.8zM15.6 7l2.8-2.8 1.4 1.4L17 8.4z",
  grid: "M9 2h6l1 5h5v2h-4.6l.6 3h4v2h-3.6L19 22h-2.1l-.6-3H7.7l-.6 3H5l1.6-8H3v-2h4l.6-3H3V7h5zm1.6 2-.6 3h4l-.6-3zM9.6 9 9 12h6l-.6-3zm-1 5-.6 3h8l-.6-3z",
  house: "M12 3 2 12h3v8h6v-6h2v6h6v-8h3z",
  trash: "M9 3h6l1 2h4v2H4V5h4zM6 8h12l-1 13H7zm3 2 .5 9H11l-.4-9zm4.400 0-.4 9h1.500l.5-9z",
  car: "M5 11 6.5 6.5h11L19 11m-1.5 5a1.5 1.5 0 1 1 0-3 1.5 1.5 0 0 1 0 3m-11 0a1.5 1.5 0 1 1 0-3 1.5 1.5 0 0 1 0 3M18.9 6c-.2-.6-.8-1-1.4-1h-11c-.7 0-1.2.4-1.4 1L3 12v8a1 1 0 0 0 1 1h1a1 1 0 0 0 1-1v-1h12v1a1 1 0 0 0 1 1h1a1 1 0 0 0 1-1v-8z",
};
const icon = (name) => `<svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true" fill="currentColor"><path fill-rule="evenodd" d="${ICONS[name]}"/></svg>`;
const VEHICLE_FIELDS = [
  ["capacity_kwh", "number", "kWh", 1, 300, 0.1, 60], ["min_soc", "number", "%", 0, 100, 1, 0], ["limit_soc", "number", "%", 10, 100, 1, 100],
  ["default_target_soc", "number", "%", 10, 100, 1, 80], ["max_current_a", "number", "A", 6, 32, 1, 16],
  ["max_power_w", "number", "W", 1380, 22000, 10, 11000], ["efficiency", "number", "", 0.5, 1, 0.01, 0.9],
];
const TABS = ["chargepoint", "smart", "planning", "vehicles", "forecast", "setup", "diagnostics"];
// shown directly, everything else of the section is under "advanced"
const MAIN_KEYS = ["min_current_a", "max_current_a", "grid_limit_w", "phase_mode", "pv_share_pct", "auto_pv_share", "grid_reserve_w", "deadline_buffer_min", "base_load_w", "uncertainty_pct"];

export class HascBase extends HTMLElement {
  domain = "ha_smart_charging";

  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this.shadowRoot.innerHTML = `<style>${STYLE}</style><div id="main"></div><dialog aria-labelledby="dlg-title"><div class="dlg"></div></dialog>`;
    this.main = this.shadowRoot.getElementById("main");
    this.dialog = this.shadowRoot.querySelector("dialog");
    this.t = translator("de");
    this.drafts = {};
    this.saving = {};
    this.ui = { tab: "chargepoint", type: "", status: "", seq: 0 };
    this.dialog.addEventListener("close", () => { this.open = null; this.render(); });
    // typed settings are saved when the field is left, also with Escape
    this.dialog.addEventListener("cancel", () => this.shadowRoot.activeElement?.blur());
    this.dialog.addEventListener("click", (e) => { if (e.target === this.dialog) this.dialog.close(); });
    for (const type of ["click", "change", "input", "submit"])
      this.shadowRoot.addEventListener(type, (e) => this.handle(type, e));
    this.shadowRoot.addEventListener("focusout", (e) => { const { act, id } = e.target.dataset || {}; if (act === "plan_time" && this.drafts[id]) this.savePlan(id); });
    this.shadowRoot.addEventListener("pointermove", (e) => this.hover(e));
    this.shadowRoot.addEventListener("pointerout", (e) => { if (e.target.closest?.(".chart")) this.hover(null); });
  }

  setConfig(config) { this.config = config || {}; }
  getCardSize() { return 9; }

  set hass(hass) {
    const first = !this._hass;
    this._hass = hass;
    this.t = translator(hass.locale?.language || hass.language);
    this.lang = hass.locale?.language || hass.language || "de";
    this.toggleAttribute("dark", Boolean(hass.themes?.darkMode));
    if (first) this.connect();
  }
  connectedCallback() { if (this._hass) this.connect(); }
  disconnectedCallback() {
    this.unsubscribe?.then((stop) => stop()).catch(() => {});
    this.unsubscribe = null;
    clearTimeout(this.retry);
    clearInterval(this.ticker);
    this.ticker = null;
  }

  connect() {
    if (this.isConnected) this.ticker ||= setInterval(() => this.tick(), 1000);
    if (this.unsubscribe || !this.isConnected) return;
    const message = { type: `${this.domain}/subscribe` };
    if (this.config?.entry_id) message.entry_id = this.config.entry_id;
    this.unsubscribe = this._hass.connection.subscribeMessage((view) => { this.view = view; this.received = performance.now(); this.missing = false; this.render(); }, message);
    this.unsubscribe.catch(() => {
      this.unsubscribe = null;
      this.missing = true;
      this.render();
      this.retry = setTimeout(() => this.connect(), 5000);
    });
    this.render();
  }

  async send(action, data = {}) {
    const message = { type: `${this.domain}/command`, action, data };
    if (this.config?.entry_id) message.entry_id = this.config.entry_id;
    return this._hass.callWS(message);
  }

  // Runs an action; errors appear at the field (in a form) or as a message.
  async run(action, data, form) {
    form?.querySelectorAll(".err").forEach((e) => (e.textContent = ""));
    this.busy = action;
    this.render();
    try {
      const result = await this.send(action, data);
      return result ?? true;
    } catch (error) {
      const [path, code] = String(error.message || error.code || error).split("|");
      const field = path.split(".").pop();
      const text = has(`e_${error.code}`) && error.code !== "invalid" ? this.t(`e_${error.code}`) : code ? `${this.t("e_invalid")} ${has(field) ? this.t(field) : ""}` : String(error.message);
      const slot = form?.querySelector(`[data-err="${CSS.escape(field)}"]`) || form?.querySelector('[data-err=""]');
      if (slot) { slot.textContent = text; slot.scrollIntoView({ block: "nearest" }); } else this.toast(text);
      return false;
    } finally {
      this.busy = null;
      this.render();
    }
  }
  toast(text) {
    this.message = text;
    this.render();
    clearTimeout(this.toastTimer);
    this.toastTimer = setTimeout(() => { this.message = null; this.render(); }, 5000);
  }

  // -- formatting ---------------------------------------------------------
  n(value, digits = 0) {
    return value == null || !Number.isFinite(+value) ? "–" : new Intl.NumberFormat(this.lang, { maximumFractionDigits: digits, minimumFractionDigits: digits }).format(value);
  }
  watts(value) { return value == null ? "–" : Math.abs(value) >= 1000 ? `${this.n(value / 1000, 1)} kW` : `${this.n(value)} W`; }
  time(value, withDay = true) {
    if (!value) return "–";
    const zone = { timeZone: this.view.timezone };
    const date = new Date(value);
    const day = (d) => d.toLocaleDateString("en-CA", zone);
    const clock = date.toLocaleTimeString(this.lang, { ...zone, hour: "2-digit", minute: "2-digit" });
    return !withDay || day(date) === day(new Date(this.view.now)) ? clock : `${date.toLocaleDateString(this.lang, { ...zone, weekday: "short" })} ${clock}`;
  }
  localDate(offsetDays = 0) {
    return new Date(new Date(this.view.now).getTime() + offsetDays * 864e5).toLocaleDateString("en-CA", { timeZone: this.view.timezone });
  }
  span(seconds) {
    const minutes = Math.floor((seconds || 0) / 60);
    return `${Math.floor(minutes / 60)}:${String(minutes % 60).padStart(2, "0")}`;
  }
  // Countdowns run on the clock of Home Assistant, not on that of the device.
  serverNow() { return +new Date(this.view.now) + performance.now() - this.received; }
  left(at) {
    const s = Math.ceil((+new Date(at) - this.serverNow()) / 1000);
    if (s <= 0) return this.t("any_moment");
    if (s < 60) return `${s} s`;
    if (s < 3600) return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")} min`;
    return `${Math.floor(s / 3600)} h ${Math.floor((s % 3600) / 60)} min`;
  }
  passed(since, at) { return Math.min(100, Math.max(0, (100 * (this.serverNow() - new Date(since))) / (new Date(at) - new Date(since)))).toFixed(1); }
  tick() {
    if (!this.view) return;
    for (const el of this.shadowRoot.querySelectorAll("[data-until]")) {
      if (el.dataset.since) el.style.width = `${this.passed(el.dataset.since, el.dataset.until)}%`;
      else el.textContent = this.left(el.dataset.until);
    }
  }
  reading(name) { const r = this.view.measured[name]; return r && !r.error ? r.value : null; }
  reasonText(d) {
    if (d.reason === "pv_insufficient" && d.surplus_w <= 0) {
      const grid = this.view.flow.import_w;
      return grid >= 50 && !(this.view.flow.car_w >= 50) ? this.t("r_pv_none", { grid: this.watts(grid) }) : this.t("rs_pv_insufficient");
    }
    const vars = { surplus: this.watts(d.surplus_w), needed: this.watts(d.params?.needed_w), grid: this.watts(d.allowed_grid_w) };
    return this.t(`r_${d.reason}`, vars);
  }
  shortReason(reason) { return this.t(has(`rs_${reason}`) ? `rs_${reason}` : `r_${reason}`).replace(/\. .*/s, "."); }
  error(code) { return !code ? "" : has(`e_${code}`) ? this.t(`e_${code}`) : code; }

  // -- main card ------------------------------------------------------------
  render() {
    if (!this._hass) return;
    morph(this.main, this.view ? this.card() : `<div class="card"><p>${this.t(this.missing ? "not_found" : "loading")}</p></div>`);
    if (this.open && this.view) morph(this.dialog.firstElementChild, this.dialogHtml());
    const width = (this.open ? this.dialog : this.main).querySelector(".chart")?.clientWidth;
    if (width && Math.abs(width - (this.chartWidth || 640)) > 8) { this.chartWidth = width; this.render(); }
  }

  card() {
    const { view: v, t } = this, d = v.decision;
    const online = d.enable !== null && v.available;
    const [state, kind] = this.state(online), badge = `<span class="badge ${kind}" id="state">${t(state)}</span>`;
    const s = v.session;
    return `<section class="card" aria-label="${esc(v.name)}">
      <header><span class="dot ${online ? "good" : ""}" role="img" aria-label="${t(online ? "online" : "offline")}" title="${t(online ? "online" : "offline")}"></span>
        <h2>${esc(v.name)}</h2>${badge}
        <button class="icon plain" data-open="settings" aria-label="${t("settings")}" title="${t("settings")}">${GEAR}</button></header>
      ${v.manual ? `<div class="note row wrap" id="manual-note"><p class="grow"><b>${t("manual")}</b> ${this.manualState()}</p>${v.manual.ending ? "" : `<button data-act="end_manual">${t("manual_stop")}</button>`}</div>` : ""}
      ${v.release.control || v.manual || !v.admin ? "" : `<div class="note row wrap" id="inactive"><p class="grow">${t("inactive_hint")}</p><button data-act="setup">${t("activate")} …</button></div>`}
      ${v.phase.state === "fault_lockout" ? `<div class="note bad" role="alert"><p><b>${t("p_fault_lockout")}:</b> ${t(`f_${v.phase.fault}`)}</p><button data-open="ack">${t("acknowledge")}</button></div>` : ""}
      ${this.flowBox()}${this.modeBox()}${this.statusBox()}
      <div class="stats num">
        <div class="stat"><span class="muted">${t("power")}</span><b>${this.big(this.reading("power_w"))}</b></div>
        <div class="stat"><span class="muted">${t("energy")}</span><b>${this.n(s?.kwh, 1)} <small>kWh</small></b>${s?.kwh > 0.05 ? `<span class="muted">${this.n((100 * s.pv_kwh) / s.kwh)} % ${t("solar")}${s.estimated ? `, ${t("estimated")}` : ""}</span>` : ""}</div>
        <div class="stat"><span class="muted">${t("duration")}</span><b>${this.span(s?.charging_s)} <small>h</small></b></div></div>
      ${this.chips()}
      ${this.vehicleBox()}${this.limitBox()}${this.planRow()}${this.energyBox()}
      <div class="actions"><button data-open="plan">${t("plan")}</button><button data-open="why">${t("why")}</button></div>
      ${this.message && !this.open ? `<div class="toast" role="status">${esc(this.message)}</div>` : ""}
    </section>`;
  }
  // What is happening right now, in one or two words.
  state(online) {
    const { view: v } = this, d = v.decision, charger = this.reading("charger_state");
    if (v.phase.state === "fault_lockout") return ["st_locked", "bad"];
    if (!online) return ["st_offline", "bad"];
    if (charger === "fault") return ["st_fault", "bad"];
    if (v.manual) return ["manual", "warn"];
    if (!v.release.control) return ["observing", "warn"];
    if (v.phase.state !== "idle") return ["st_phases", ""];
    if (charger === "charging") return ["st_charging", "good"];
    if (v.mode === "off") return ["st_off", ""];
    if (d.reason === "no_vehicle") return ["st_no_vehicle", ""];
    if (["limit_reached", "guest_target_reached", "guest_limit_reached", "guest_time_over"].includes(d.reason) || charger === "completed") return d.plan && d.plan.status !== "reached" ? ["st_wait_plan", ""] : ["st_done", "good"];
    if (["pv_insufficient", "pv_short"].includes(d.reason)) return ["st_wait_sun", ""];
    return [d.enable || d.reason === "pv_wait_start" ? "st_starting" : "st_waiting", ""];
  }
  // Where the charged energy came from. Counted since the version that introduced it.
  energyBox() {
    const { view: v, t } = this, e = v.energy, s = v.session, open = !!this.ui.energy;
    const row = (label, pv, grid) => { const sum = pv + grid; return `<tr><th scope="row">${label}</th><td class="num">${this.n(pv, 1)}</td><td class="num">${this.n(grid, 1)}</td><td class="num">${sum > 0.05 ? `${this.n((100 * pv) / sum)} %` : "–"}</td></tr>`; };
    const since = e.since ? new Date(e.since).toLocaleDateString(this.lang, { timeZone: v.timezone, day: "2-digit", month: "2-digit", year: "numeric" }) : "–";
    return `<div class="box" id="energy"><button class="plain fold" data-act="energy_menu" aria-expanded="${open}"><span>${t("energy_origin")}</span><span class="muted num">${t("this_day")}: ${this.n(e.day.pv, 1)} ${t("pv")} · ${this.n(e.day.grid, 1)} ${t("grid")} kWh</span></button>
      ${open ? `<table><thead><tr><th>kWh</th><th>${t("pv")}</th><th>${t("grid")}</th><th>${t("sun_part")}</th></tr></thead><tbody>${s ? row(t("this_session"), s.pv_kwh, Math.max(0, s.kwh - s.pv_kwh)) : ""}${row(t("this_day"), e.day.pv, e.day.grid)}${row(t("this_month"), e.month.pv, e.month.grid)}${row(t("in_total"), e.total.pv, e.total.grid)}</tbody></table><p class="muted">${t("energy_since", { date: since })}</p>` : ""}</div>`;
  }
  // When the charge limit is reached if everything stays as it is.
  limitBox() {
    const { view: v, t } = this, f = v.limit_forecast, open = !!this.ui.limitOpen;
    if (!f) return "";
    const days = Math.round((new Date(f.until) - new Date(v.now)) / 864e5), limit = `${this.n(f.limit_soc)} %`;
    const when = f.at ? `<b>${t("approx")} ${this.time(f.at)}</b>` : f.until ? t(f.basis === "smart" ? "limit_not_by_sun" : "limit_not_reached", { days, soc: `${this.n(f.soc_end)} %` }) : t("limit_no_forecast");
    const row = (label, value) => `<tr><th scope="row">${label}</th><td class="num">${value}</td></tr>`, sum = f.pv_kwh + f.grid_kwh;
    return `<div class="box" id="limit-forecast"><button class="plain fold" data-act="limit_menu" aria-expanded="${open}"><span>${t("limit_at", { limit })}</span><span class="muted num">${when}</span></button>
      ${open ? `<table>${f.at ? row(t("time_left"), `<span data-until="${f.at}">${this.left(f.at)}</span>`) : ""}${row(t("limit_need"), `${this.n(f.need_kwh, 1)} kWh`)}${sum > 0.05 ? row(`${t("limit_from")} ${t("pv")}`, `${this.n(f.pv_kwh, 1)} kWh`) + row(`${t("limit_from")} ${t("grid")}`, `${this.n(f.grid_kwh, 1)} kWh`) : ""}</table><p class="muted">${t(`basis_${f.basis}`, { power: this.watts(f.floor_w) })} ${f.problem ? t("limit_without_pv") : ""} ${t("limit_estimate")}</p>` : ""}</div>`;
  }
  timerText(x) {
    const { t } = this, key = `tm_${x.code}`;
    return t(has(key) ? key : `n_${x.code}`, { phases: `${x.phases}P`, command: x.command ? t(`k_${x.command}`) : "" });
  }
  // What the control is waiting for, the next event first.
  timers(most = Infinity) {
    const { view: v, t } = this, d = v.decision, next = d.next_action, open = !next.at && next.code !== "none" && v.phase.state === "idle";
    const more = v.timers.length - most, rows = v.timers.slice(0, most).map((x) => `<li><span class="grow">${this.timerText(x)}</span><span class="num"><span class="muted">${x.latest ? t("latest") : t("in")}</span> <b data-until="${x.at}">${this.left(x.at)}</b> <span class="muted">(${this.time(x.at)})</span></span>${x.since ? `<span class="run" aria-hidden="true"><i data-since="${x.since}" data-until="${x.at}" style="width:${this.passed(x.since, x.at)}%"></i></span>` : ""}</li>`).join("");
    if (!rows && !open) return `<p class="muted">${t("no_timer")}</p>`;
    return `<ul class="timers" aria-label="${t("next")}">${rows}${open ? `<li><span class="grow muted">${t(`n_${next.code}`)}</span><span class="muted">${t("no_time")}</span></li>` : ""}</ul>${more > 0 ? `<button class="plain more" data-open="why">${t(more === 1 ? "one_more_timer" : "more_timers", { count: more })}</button>` : ""}`;
  }
  modeBox() {
    const { view: v, t } = this, open = this.ui.smartMenu ?? (v.mode === "smart" && v.continuous !== "off");
    const button = (m) => `<button data-act="set_mode" data-mode="${m}" aria-pressed="${v.mode === m}" ${this.busy === "set_mode" ? "disabled" : ""}>${t(m)}</button>`;
    const choice = (c) => `<button data-act="set_continuous" data-choice="${c}" aria-pressed="${v.continuous === c}" ${this.busy === "set_continuous" || (c === "always" && (v.guest || !v.vehicle_id)) ? "disabled" : ""}>${t(`cont_${c}`)}</button>`;
    return `<div class="seg" role="group" aria-label="${t("mode")}">${button("off")}<div class="split ${v.mode === "smart" ? "on" : ""}">${button("smart")}<button class="caret" data-act="smart_menu" aria-expanded="${open}" aria-label="${t("continuous")}: ${t(`cont_${v.continuous}`)}" title="${t("continuous")}: ${t(`cont_${v.continuous}`)}">${v.continuous === "always" ? "∞" : v.continuous === "once" ? "1×" : open ? "▴" : "▾"}</button></div>${button("fast")}</div>
      ${open ? `<div class="box"><p><b>${t("continuous")}</b><br><span class="muted">${t("cont_hint", { amps: `${this.n(v.settings.min_current_a)} A` })}</span></p><div class="seg" role="group" aria-label="${t("continuous")}">${["off", "once", "always"].map(choice).join("")}</div></div>` : ""}`;
  }
  // Balanced power split right now, above the bar where it comes from, below where it goes.
  flowBox() {
    const { view: v, t } = this, f = v.flow;
    if (f.import_w == null) return `<p class="muted">${t("flow_missing")}</p>`;
    const list = [["sun", "pv", f.pv_w, "p"], ["grid", "import_l", f.import_w, "g"], ["house", "house", f.house_w], ["car", "car", f.car_w], ["grid", "export_l", f.export_w]];
    const legend = `<div class="legend num">${list.filter(([, key, w]) => w != null && (w >= 10 || !["import_l", "export_l"].includes(key))).map(([i, key, w]) => `<span>${icon(i)}${t(key)} <b>${this.watts(w)}</b></span>`).join("")}</div>`;
    const total = (f.pv_w ?? 0) + f.import_w;
    if (f.pv_w == null) return `${legend}<p class="muted">${t("flow_no_pv")}</p>`;
    if (total < 10) return legend;
    const part = (w) => `style="flex-grow:${Math.round(w)}"`, shown = (items) => items.filter(([, , w]) => w >= total * 0.005);
    const bracket = (items) => shown(items).map(([i, , w]) => `<span class="br" ${part(w)}>${w > total * 0.09 ? icon(i) : ""}</span>`).join("");
    return `<div class="grid" style="gap:8px;grid-template-columns:minmax(0,1fr)"><div class="flow num" aria-hidden="true"><div class="top">${bracket(list.slice(0, 2))}</div>
      <div class="fb">${shown(list.slice(0, 2)).map(([, , w, c]) => `<span class="${c}" ${part(w)}>${w > total * 0.25 ? this.watts(w) : ""}</span>`).join("")}</div>
      <div class="low">${bracket(list.slice(2))}</div></div>${legend}</div>`;
  }
  big(watts) {
    if (watts == null) return "–";
    return Math.abs(watts) >= 1000 ? `${this.n(watts / 1000, 1)} <small>kW</small>` : `${this.n(watts)} <small>W</small>`;
  }
  vehicleBox() {
    const { view: v, t } = this;
    const value = v.guest ? "guest" : v.vehicle_id || "";
    const options = [...v.vehicles.map((x) => [x.id, x.name]), ["guest", v.guest ? `${t("guest")}: ${v.guest.name}` : t("guest_charge")]];
    if (!v.vehicles.length) options.unshift(["", t("no_vehicle_saved")]);
    const live = this.reading("charger_state") === "charging";
    let body;
    if (v.guest) {
      const g = v.guest, goal = g.target_kwh ?? g.limit_kwh;
      body = `<div class="row wrap"><p class="grow num">${this.n(g.charged_kwh, 1)} kWh${goal ? ` / ${this.n(goal, 1)} kWh` : ""}</p><button data-act="end_guest">${t("end_guest")}</button></div>
        ${goal ? `<div class="bar ${live ? "live" : ""}" role="progressbar" aria-label="${t("target_kwh")}" aria-valuemin="0" aria-valuemax="${goal}" aria-valuenow="${g.charged_kwh}"><i style="width:${Math.min(100, (100 * g.charged_kwh) / goal)}%"></i></div>` : ""}`;
    } else if (v.soc != null) {
      const shown = v.soc_estimate ?? v.soc, estimate = Math.abs(shown - v.soc) >= 1, range = this.reading("range_km"), plan = v.decision.plan, goal = plan?.target_soc;
      const own = v.vehicles.find((x) => x.id === v.vehicle_id)?.limit_soc ?? 100, limit = this.ui.limit ?? own, low = v.vehicles.find((x) => x.id === v.vehicle_id)?.min_soc || 0;
      body = `<div class="limit"><div class="bar ${live ? "live" : ""}" role="progressbar" aria-label="${t("soc")}" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${Math.round(v.soc)}"><i style="width:${shown}%"></i>${v.soc_limit < 100 ? `<s style="left:${v.soc_limit}%"></s>` : ""}${goal ? `<u style="left:calc(${Math.min(goal, 99)}% - 1px)" title="${t("target")} ${goal} %"></u>` : ""}${low ? `<u class="min" style="left:${low}%" title="${t("min_soc")} ${this.n(low)} %"></u>` : ""}</div><input type="range" min="0" max="100" step="5" value="${own}" data-value="${own}" data-act="limit" aria-label="${t("limit_soc")}" aria-valuetext="${this.n(limit)} %"></div>
        <div class="trio num"><div><span class="muted">${t("soc")}</span><b>${this.n(v.soc)} %</b>${estimate ? `<span class="muted">≈ ${this.n(shown)} % ${t("soc_estimate")}</span>` : ""}${range != null ? `<span class="muted">${this.n(range)} km</span>` : ""}${low ? `<span class="${v.below_min ? "low" : "muted"}">${t("min_short")} ${this.n(low)} %</span>` : ""}</div>
          <button data-open="plan"><span class="muted">${t("plan_short")}</span><b>${plan ? this.time(plan.deadline) : t("cont_off")}</b>${goal ? `<span class="muted">${this.n(goal)} %</span>` : ""}</button>
          <div><span class="muted">${t("limit_soc")}</span><b data-limit>${this.n(limit)} %</b>${v.car_limit != null && v.car_limit < own ? `<span class="muted">${t("car")}: ${this.n(v.car_limit)} %</span>` : ""}</div></div>`;
    } else if (v.vehicle_id) body = `<p class="muted">${t("soc_missing")}</p>`;
    else body = `<button data-open="vehicle">${t("new_vehicle")}</button>`;
    return `<div class="box"><select class="vehicle" data-act="vehicle" data-value="${esc(value)}" aria-label="${t("vehicle")}">${options.map(([id, name]) => `<option value="${esc(id)}" ${id === value ? "selected" : ""}>${esc(name)}</option>`).join("")}</select>${body}</div>`;
  }
  planBadge(status) {
    const kind = { on_track: "good", reached: "good", at_risk: "warn", unreachable: "bad", no_soc: "warn", no_energy_meter: "warn" }[status];
    const mark = { good: "✓", warn: "!", bad: "✕" }[kind];
    return `<span class="badge ${kind}">${mark} ${this.t(status)}</span>`;
  }
  planRow() {
    const { t } = this, p = this.view.decision.plan;
    if (!p && this.view.soc != null && !this.view.guest) return ""; // shown below the bar
    if (!p) return `<div class="box"><p class="muted">${t("no_plan")}</p></div>`;
    const goal = p.target_soc != null ? `${this.n(p.target_soc)} %` : `${this.n(p.target_kwh, 1)} kWh`;
    const reach = p.achievable_soc != null ? `${this.n(p.achievable_soc)} % ${t("reachable")}` : p.achievable_kwh != null ? `+${this.n(p.achievable_kwh, 1)} kWh ${t("reachable")}` : "";
    return `<div class="box"><div class="row wrap"><p class="grow num"><b>${goal}</b> ${t("until")} <b>${this.time(p.deadline)}</b></p>${this.planBadge(p.status)}</div>
      <p class="muted num">${[p.finish && p.status !== "reached" ? `${t("done_at")} ${this.time(p.finish)}` : "", p.grid_start && p.status !== "reached" ? `${t("grid_start")} ${this.time(p.grid_start)}` : "", reach].filter(Boolean).join(" · ")}</p></div>`;
  }
  chips() {
    const { view: v, t } = this, d = v.decision, live = this.reading("charger_state") === "charging";
    const amps = ["current_l1", "current_l2", "current_l3"].map((k) => this.reading(k)).filter((x) => x != null);
    const actual = amps.length ? Math.max(...amps) : live && this.reading("power_w") != null ? this.reading("power_w") / (v.settings.voltage_v * d.charge_phases) : live ? null : 0;
    const chip = (label, value) => `<span class="chip num"><span>${label}</span> ${value}</span>`;
    return `<div class="chips">${chip("", `<b>${d.charge_phases}P</b>`)}${chip(t("target_current"), d.current_a == null ? t("paused") : `${this.n(d.current_a, d.current_a % 1 ? 1 : 0)} A`)}${chip(t("actual_current"), actual == null ? "–" : `${this.n(actual, 1)} A`)}${chip(t("pv_share"), `${this.n(d.pv_share_pct)} % ${t(d.pv_share_source === "auto" ? "auto" : "fixed")}`)}</div>`;
  }
  // First thing after the mode: why it does what it does, and what comes next.
  statusBox() {
    const { view: v, t } = this, d = v.decision;
    return `<div class="box" id="status"><p><b>${esc(this.reasonText(d))}</b></p>
      <div id="timers"><p class="muted">${t("next")}</p>${this.timers(2)}</div>
      ${!v.release.control && d.enable !== null ? `<p class="muted">${this.error(v.release.control_reason)}</p>` : ""}
      ${d.warnings.map((w) => `<p class="note">${t(`w_${w}`)}</p>`).join("")}</div>`;
  }

  // -- dialogs ----------------------------------------------------------------
  show(name, extra = {}) {
    Object.assign(this.ui, { edit: null, planSel: null, days: null, planDelete: null, planError: null }, extra);
    this.ui.seq++;
    this.message = null;
    this.open = name;
    this.dialog.firstElementChild.replaceChildren();
    this.render();
    if (!this.dialog.open) { this.dialog.showModal(); this.render(); }
    this.dialog.scrollTop = 0;
  }
  dialogHtml() {
    const [title, body] = this[`dlg_${this.open}`]();
    return `<header><h2 id="dlg-title">${esc(title)}</h2><button class="icon plain" data-act="close" aria-label="${this.t("close")}">✕</button></header>${body}${this.message ? `<div class="toast" role="status">${esc(this.message)}</div>` : ""}`;
  }
  field(name, label, input, help = "", unit = "") {
    return `<div class="field"><label class="field"><span class="lab">${label}</span><span class="unit">${input}${unit ? `<span>${unit}</span>` : ""}</span></label>${help ? `<span class="muted">${help}</span>` : ""}<span class="err" data-err="${name}" role="alert"></span></div>`;
  }
  input(name, type, value, attrs = "") {
    return `<input name="${name}" type="${type}" value="${esc(value ?? "")}" ${attrs}>`;
  }
  numberField(name, label, value, unit, min, max, step, required = false, help = "") {
    return this.field(name, label, this.input(name, "number", value, `min="${min}" max="${max}" step="${step}" ${required ? "required" : ""} inputmode="decimal"`), help, unit);
  }
  check(name, label, checked, required = false) {
    return `<div><label class="check"><input type="checkbox" name="${name}" ${checked ? "checked" : ""} ${required ? "required" : ""}><span>${label}</span></label><span class="err" data-err="${name}"></span></div>`;
  }
  form(action, key, body, submit = "save") {
    return `<form class="dlg" style="padding:0" data-form="${action}" data-static="${action}-${key}-${this.ui.seq}">${body}<span class="err" data-err="" role="alert"></span><div class="row wrap"><button class="primary">${this.t(submit)}</button></div></form>`;
  }

  dlg_ack() {
    const { t } = this;
    return [t("acknowledge"), `<p class="note bad">${t(`f_${this.view.phase.fault}`)}</p>` + this.form("acknowledge_fault", "a", this.check("inspected", t("ack_check"), false, true), "acknowledge")];
  }
  dlg_guest() {
    const { view: v, t } = this;
    const profiles = v.guest_profiles;
    const list = profiles.length ? `<div class="box"><h3>${t("guest_profile")}</h3>${profiles.map((p) => `<div class="item"><span class="grow">${esc(p.name)} <span class="muted">${p.phases}P, ${this.n(p.max_current_a)} A</span></span><button data-act="guest_profile" data-id="${esc(p.id)}">${t("start")}</button><button class="danger" data-act="delete_guest_profile" data-id="${esc(p.id)}">${this.ask(`delete_guest_profile${p.id}`, "del")}</button></div>`).join("")}</div>` : "";
    return [t("guest"), `<p>${t("guest_hint")}</p>${list}` + this.form("start_guest", "g", `<div class="grid">
      ${this.field("name", t("name"), this.input("name", "text", t("guest"), 'minlength="2" maxlength="60"'))}${this.phaseField(3)}
      ${this.numberField("max_current_a", t("v_max_current_a"), 16, "A", 6, 32, 1)}${this.numberField("target_kwh", t("target_kwh"), "", "kWh", 0.1, 200, 0.1)}
      ${this.field("end_time", t("end"), this.input("end_time", "datetime-local", ""), t("guest_need_both"))}${this.numberField("limit_kwh", t("limit_kwh"), "", "kWh", 0.1, 200, 0.1)}${this.numberField("limit_minutes", t("limit_minutes"), "", "min", 1, 10080, 1)}</div>
      ${this.check("save_profile", t("save_profile"), false)}`, "start")];
  }
  phaseField(value) {
    return this.field("phases", this.t("phases"), `<select name="phases" data-type="number">${[1, 2, 3].map((p) => `<option ${p === value ? "selected" : ""}>${p}</option>`).join("")}</select>`);
  }
  dlg_vehicle() {
    const { view: v, t } = this, x = v.vehicles.find((c) => c.id === this.ui.edit) || {};
    const sensors = Object.keys(this._hass.states).filter((id) => /^(sensor|input_number|number)\./.test(id));
    const entity = (name) => this.field(name, t(name), this.input(name, "text", x[name], 'list="sensors" pattern="[a-z_]+\\.[a-z0-9_]+" autocomplete="off"'));
    return [x.id ? x.name : t("new_vehicle"), this.form("save_vehicle", x.id || "new", `${x.id ? `<input type="hidden" name="id" value="${esc(x.id)}">` : ""}<div class="grid">
      ${this.field("name", t("name"), this.input("name", "text", x.name, 'required minlength="2" maxlength="60"'))}${this.phaseField(x.phases || 3)}
      ${VEHICLE_FIELDS.map(([k, , unit, min, max, step, std]) => this.numberField(k, t(k === "max_current_a" ? "v_max_current_a" : k), x[k] ?? std, unit, min, max, step, true, k === "min_soc" ? t("min_soc_help") : "")).join("")}
      ${this.check("continuous", t("cont_vehicle"), x.continuous)}
      ${entity("soc_entity")}${entity("limit_entity")}${entity("range_entity")}</div>
      <datalist id="sensors">${sensors.map((s) => `<option value="${esc(s)}">`).join("")}</datalist>`)];
  }

  dlg_plan() {
    const { view: v, t } = this;
    if (v.guest) return [t("plan"), this.planSummary() + (v.decision.plan ? `<div class="box">${this.chart()}</div>` : "") + `<p>${t("guest_need_both")}</p><button data-open="guest">${t("guest_charge")}</button>`];
    const car = v.vehicles.find((x) => x.id === v.vehicle_id);
    if (!car) return [t("plan"), `<p>${t("plan_needs_vehicle")}</p><button data-open="vehicle">${t("new_vehicle")}</button>`];
    const { once, repeat } = this.planList(car), all = [...once, ...repeat];
    const active = v.decision.plan?.plan_id;
    const shown = all.find((p) => p.id === this.ui.planSel) || all.find((p) => p.id === active) || all[0];
    const rule = (text) => `<div class="rule"><h3>${text}</h3></div>`;
    const row = (p, i, first) => this.planLine(car, p, all.indexOf(p) + 1, first, p === shown, once.length > 1 || p.weekdays.length > 0);
    return [`${t("plan_title")}: ${car.name}`, `<div class="plans">${once.map((p, i) => row(p, i, !i)).join("")}</div>
      ${rule(t("repeating"))}<div class="plans">${repeat.map((p, i) => row(p, i, !i)).join("")}<button class="plain add" data-act="add_plan">＋ ${t("add_repeating")}</button></div>
      <p class="muted">${t("autosave")}</p>
      ${rule(`${t("preview")}: #${all.indexOf(shown) + 1}`)}${this.planPreview(shown)}`];
  }
  // Stored plans with edits that are still being saved. There is always one single plan.
  planList(car) {
    const drafts = this.drafts, today = this.localDate(), clock = new Date(this.view.now).toLocaleTimeString("en-GB", { timeZone: this.view.timezone, hour: "2-digit", minute: "2-digit" });
    const plans = this.view.plans.map((p) => {
      if (drafts[p.id]) return drafts[p.id];
      const over = !p.weekdays.length && (p.date < today || (p.enabled && p.date === today && p.time <= clock));
      return over ? { ...p, date: this.localDate(1), enabled: false } : p;
    });
    for (const p of Object.values(drafts)) if (!plans.some((x) => x.id === p.id)) plans.push(p);
    const mine = plans.filter((p) => p.vehicle_id === car.id);
    const once = mine.filter((p) => !p.weekdays.length).sort((a, b) => `${a.date}${a.time}`.localeCompare(`${b.date}${b.time}`));
    if (!once.length) once.push(this.newPlan(car, `once-${car.id}`, { date: this.localDate(1) }));
    return { once, repeat: mine.filter((p) => p.weekdays.length) };
  }
  newPlan(car, id, extra) { return { id, vehicle_id: car.id, time: "07:00", target_soc: car.default_target_soc, weekdays: [], date: null, enabled: false, ...extra }; }
  daysText(weekdays) {
    const names = this.t("days"), sorted = [...weekdays].sort(), parts = [];
    if (sorted.length === 7) return this.t("daily");
    for (let i = 0; i < sorted.length; i++) {
      let end = i;
      while (sorted[end + 1] === sorted[end] + 1) end++;
      if (end - i > 1) { parts.push(`${names[sorted[i]]}–${names[sorted[end]]}`); i = end; } else parts.push(names[sorted[i]]);
    }
    return parts.join(", ");
  }
  planLine(car, p, number, first, shown, removable) {
    const { t } = this, id = `data-id="${esc(p.id)}"`, today = this.localDate();
    const label = (key) => `<span class="lab${first ? "" : " sr"}">${t(key)}</span>`;
    const dates = Array.from({ length: 8 }, (_, i) => this.localDate(i));
    if (p.date && !dates.includes(p.date)) dates.push(p.date);
    const day = (d) => { const text = new Date(`${d}T12:00`).toLocaleDateString(this.lang, { day: "numeric", month: "short", ...(d === today || d === dates[1] ? {} : { weekday: "short" }) }); return d === today ? `${t("today")}, ${text}` : d === dates[1] ? `${t("tomorrow")}, ${text}` : text; };
    const range = this.reading("range_km"), soc = this.view.soc, km = range > 0 && soc >= 5 ? range / soc : 0;
    const goals = [...new Set([...Array.from({ length: 17 }, (_, i) => 20 + 5 * i), p.target_soc])].sort((a, b) => a - b);
    const open = this.ui.days === p.id, error = this.ui.planError?.id === p.id ? this.ui.planError.text : "";
    const when = p.weekdays.length
      ? `<div class="pl-day">${label("days_label")}<button class="pick" data-act="plan_days" ${id} aria-expanded="${open}" aria-label="${t("days_label")}: ${this.daysText(p.weekdays)}"><span>${this.daysText(p.weekdays)}</span><span aria-hidden="true">${open ? "▴" : "▾"}</span></button></div>`
      : `<label class="pl-day">${label("day_label")}<select data-act="plan_date" ${id} data-value="${p.date}">${dates.map((d) => `<option value="${d}" ${d === p.date ? "selected" : ""}>${day(d)}</option>`).join("")}</select></label>`;
    return `<div class="pl ${shown ? "on" : ""}" data-plan="${esc(p.id)}" role="group" aria-label="${t("plan")} ${number}">
      <button class="plain pl-no" data-act="plan_show" ${id} aria-pressed="${shown}" aria-label="${t("preview")} #${number}">#${number}</button>${when}
      <label class="pl-time">${label("time")}<input type="time" required data-act="plan_time" ${id} value="${esc(p.time)}" data-value="${esc(p.time)}"></label>
      <label class="pl-goal">${label("goal_label")}<select data-act="plan_goal" ${id} data-value="${p.target_soc}">${goals.map((g) => `<option value="${g}" ${g === p.target_soc ? "selected" : ""}>${this.n(g)} %${km ? ` (${this.n(g * km)} km)` : ""}</option>`).join("")}</select></label>
      <label class="pl-on">${label("active")}<input type="checkbox" class="sw" role="switch" data-act="plan_on" ${id} ${p.enabled ? "checked" : ""} data-value="${p.enabled}"></label>
      <span class="pl-del">${removable ? `<button class="icon plain" data-act="plan_delete" ${id} aria-label="${t("del")}: #${number}">${icon("trash")}</button>` : ""}</span>
      ${open && p.weekdays.length ? `<div class="pl-more row wrap"><div class="days" role="group" aria-label="${t("days_label")}">${t("days").map((name, i) => `<label><input type="checkbox" data-act="plan_weekday" ${id} data-day="${i}" ${p.weekdays.includes(i) ? "checked" : ""} data-value="${p.weekdays.includes(i)}">${name}</label>`).join("")}</div></div>` : ""}
      ${this.ui.planDelete === p.id ? `<div class="pl-more row wrap"><span class="grow">${t("delete_question")}</span><button class="danger" data-act="plan_delete_yes" ${id}>${t("del")}</button><button data-act="plan_delete_no" ${id}>${t("cancel")}</button></div>` : ""}
      ${error ? `<p class="err pl-more" role="alert">${esc(error)}</p>` : ""}</div>`;
  }
  planPreview(plan) {
    const { t, view: v } = this;
    this.loadPreview(plan);
    const got = this.preview?.id === plan.id ? this.preview : null, p = got?.result;
    if (!got) return `<div class="box"><p class="muted">${t("calculating")}</p></div>`;
    if (!p) return `<div class="box"><p class="note">${esc(got.error)}</p></div>`;
    if (["no_soc", "no_energy_meter"].includes(p.status)) return `<p class="note">${t(p.status)}</p>`;
    const off = plan.enabled ? "" : `<span class="badge">${t("inactive")}</span>`, done = p.status === "reached";
    const stat = (label, value, more = "") => `<div class="stat"><span class="muted">${label}</span><b class="num">${value}</b>${more ? `<span class="muted num">${more}</span>` : ""}</div>`;
    return `<div class="box" id="plan-preview"><div class="row wrap"><h3 class="grow">${this.n(p.target_soc)} % ${t("until")} ${this.time(p.deadline)}</h3>${off}${plan.enabled || !["on_track"].includes(p.status) ? this.planBadge(p.status) : ""}</div>
      ${done ? "" : `<div class="stats">${stat(t("plan_energy"), `${this.n(p.need_kwh, 1)} <small>kWh</small>`, `${this.n(p.pv_kwh, 1)} ${t("pv")} · ${this.n(p.grid_kwh, 1)} ${t("grid")}`)}${stat(t("grid_start"), p.grid_start ? this.time(p.grid_start) : t("not_needed"))}${stat(t("predicted"), this.time(p.finish))}</div>`}
      ${p.boost_end ? `<p class="num" id="boost">${t("boost_text", { kwh: this.n(p.boost_kwh, 1), end: this.time(p.boost_end) })}</p>` : ""}
      ${p.achievable_soc != null ? `<p class="note">${t("reachable_until", { soc: this.n(p.achievable_soc) })}</p>` : ""}
      <div class="row wrap"><p class="grow num">${t("pv_share")}: <b>${this.n(p.pv_share_pct)} %</b> <span class="muted">${t(v.settings.auto_pv_share && p.need_kwh > 0 ? "share_is_auto" : "share_is_fixed")}</span></p>${v.admin ? `<label class="check"><span>${t("automatic")}</span><input type="checkbox" class="sw" role="switch" data-act="auto_share" ${v.settings.auto_pv_share ? "checked" : ""} data-value="${v.settings.auto_pv_share}"></label>` : ""}</div>
      ${this.chart(p)}<details><summary>${t("details")}</summary>${this.planTable(p)}</details></div>`;
  }
  loadPreview(plan) {
    const key = JSON.stringify([plan, this.view.now]);
    if (this.previewKey === key) return;
    this.previewKey = key;
    const seq = (this.previewSeq = (this.previewSeq || 0) + 1);
    const done = (value) => { if (seq < (this.preview?.seq || 0)) return; this.preview = { id: plan.id, seq, ...value }; if (this.open === "plan") this.render(); };
    this.send("preview_plan", plan).then((result) => done({ result }), (error) => done({ error: this.errorText(error) }));
  }
  errorText(error) { return has(`e_${error.code}`) ? this.t(`e_${error.code}`) : String(error.message || error.code || error); }
  // Every change is saved at once; time waits until typing is finished.
  editPlan(id, change, wait = 0) {
    const car = this.view.vehicles.find((x) => x.id === this.view.vehicle_id), { once, repeat } = this.planList(car);
    const plan = [...once, ...repeat].find((p) => p.id === id);
    if (!plan) return;
    this.drafts[id] = { ...plan, ...change };
    this.ui.planSel = id;
    this.ui.planError = null;
    clearTimeout(this.saving[id]);
    this.saving[id] = setTimeout(() => this.savePlan(id), wait);
    this.render();
  }
  async savePlan(id) {
    clearTimeout(this.saving[id]);
    const draft = this.drafts[id];
    if (!draft) return;
    try {
      await this.send("save_plan", draft);
    } catch (error) {
      if (this.drafts[id] !== draft) return;
      let text = this.errorText(error);
      if (error.code === "deadline_in_past") {
        // keep what was entered, but never leave the old plan running unnoticed
        text += ` ${this.t("plan_off")}`;
        await this.send("save_plan", { ...draft, enabled: false }).catch(() => {});
      }
      if (this.drafts[id] === draft) this.ui.planError = { id, text };
    }
    if (this.drafts[id] === draft) delete this.drafts[id];
    this.render();
  }
  planSummary() {
    const { t } = this, p = this.view.decision.plan;
    if (!p) return "";
    if (["no_soc", "no_energy_meter"].includes(p.status)) return `<p class="note">${t(p.status)}</p>`;
    return `<div class="box"><div class="row"><h3 class="grow">${t("until")} ${this.time(p.deadline)}</h3>${this.planBadge(p.status)}</div>${this.planTable(p)}</div>`;
  }
  planTable(p) {
    const { t } = this, row = (label, value) => `<tr><th scope="row">${label}</th><td class="num">${value}</td></tr>`;
    return `<table>
      ${row(t("remaining"), `${this.n(p.need_kwh, 1)} kWh`)}${row(t("pv_energy"), `${this.n(p.pv_kwh, 1)} kWh`)}${row(t("grid_energy"), `${this.n(p.grid_kwh, 1)} kWh`)}
      ${p.boost_end ? row(t("min_soc"), `${this.n(p.boost_kwh, 1)} kWh, ${t("until")} ${this.time(p.boost_end)}`) : ""}${row(t("grid_start"), p.grid_start ? this.time(p.grid_start) : "–")}${row(t("soft_end"), this.time(p.soft_end))}${row(t("predicted"), this.time(p.finish))}
      ${row(t("reserve"), `${this.n(p.plan_current_a)} A ${t("of_max")} ${this.n(p.max_current_a)} A, ${p.phases}P`)}${row(t("uncertainty"), p.forecast_used ? `${this.n(p.uncertainty_pct)} %` : t("w_forecast_missing"))}
      ${p.achievable_soc != null ? row(t("reachable"), `${this.n(p.achievable_soc)} %`) : ""}</table><p class="muted">${t("no_guarantee")}</p>`;
  }

  dlg_why() {
    const { view: v, t } = this, d = v.decision, e = d.endtime;
    const m = (label, name, unit) => { const r = v.measured[name]; return r.error === "not_configured" ? "" : `<tr><th scope="row">${label}</th><td class="num">${r.error ? esc(r.error) : unit === "W" ? this.watts(r.value) : `${this.n(r.value, 1)} ${unit}`}</td></tr>`; };
    return [t("why_title"), `<div class="box"><h3>${t("now")}: ${t(v.mode)}</h3><p>${esc(this.reasonText(d))}</p><p class="muted">${t("limited_by")}: ${t(`l_${d.limit}`)}</p>${d.warnings.map((w) => `<p class="note">${t(`w_${w}`)}</p>`).join("")}</div>
      <div class="box"><h3>${t("next")}</h3>${this.timers()}${this.phaseCompare(d)}</div>
      ${this.shareReason(d)}
      <div class="box"><h3>${t("measured")}</h3><table>${m(t("grid"), "grid_w", "W")}${m(t("pv"), "pv_w", "W")}${m(t("house"), "house_w", "W")}${m(t("power"), "power_w", "W")}<tr><th scope="row">${t("surplus")}</th><td class="num">${this.watts(d.surplus_w)}</td></tr></table></div>
      ${this.planSummary()}
      ${e ? `<div class="box"><h3>${t("regulator")}</h3><p class="num">${this.n(e.low_a)} / ${this.n(e.high_a)} A, ${t("now")} ${this.n(e.level === "high" ? e.high_a : e.low_a)} A. ${t("predicted")} ${this.time(e.predicted_end)}, ${t("soft_end")} ${this.time(e.soft_end)}, ${t("band")} ±${e.band_min} min</p></div>` : ""}
      <div class="box"><h3>${t("forecast")}</h3>${this.chart()}</div>
      <div class="box"><h3>${t("commands")}</h3><p class="muted">${t("commands_hint")}</p><div class="row"><button data-open="commands">${t("show_commands")}</button></div></div>`];
  }

  // -- forecast chart ------------------------------------------------------
  chartData(plan) {
    const { slots, past = [] } = this.view.forecast, planned = plan?.slots || [], end = planned.at(-1)?.start;
    return [...past, ...planned, ...(end ? slots.filter((s) => s.start > end) : slots)];
  }
  chart(plan = this.view.decision.plan) {
    const { t } = this, data = this.chartData(plan), blind = Boolean(this.view.forecast.pv_problem);
    if ((blind && !plan?.slots?.length) || data.length < 2) return `<p class="note">${t("no_chart")}</p>`;
    // drawn in real pixels, so that labels stay readable on a phone
    const W = Math.max(260, Math.min(900, this.chartWidth || 640)), H = 250, L = 34, R = 8, TOP = 42, B = 24;
    const now = +new Date(this.view.now), goal = plan?.deadline ? +new Date(plan.deadline) : null;
    const start = +new Date(data[0].start), stop = Math.max(+new Date(data.at(-1).start) + 9e5, (goal || 0) + 18e5);
    const planned = data.some((s) => s.planned_w > 0);
    const top = Math.max(1000, ...data.flatMap((s) => [s.pv_w || 0, s.load_w, s.planned_w || 0])) / 1000;
    const unit = [0.5, 1, 2, 3, 5, 10, 20].find((u) => top / u <= 4.5) || 50, max = Math.ceil(top / unit) * unit;
    const x = (time) => L + ((+new Date(time) - start) / (stop - start)) * (W - L - R), y = (w) => TOP + (1 - w / 1000 / max) * (H - TOP - B);
    const line = (key) => { let pen = false; return data.map((s) => { if (s[key] == null) { pen = false; return ""; } const c = `${pen ? "L" : "M"}${x(s.start).toFixed(1)} ${y(s[key]).toFixed(1)}`; pen = true; return c; }).join(""); };
    const steps = (key, boost) => data.map((s, i) => { if ((s.kind === "boost") !== boost) return ""; const x0 = x(s.start), x1 = i + 1 < data.length ? x(data[i + 1].start) : x(+new Date(s.start) + 9e5); return s[key] > 0 ? `M${x0.toFixed(1)} ${y(0)}V${y(s[key]).toFixed(1)}H${x1.toFixed(1)}V${y(0)}Z` : ""; }).join("");
    const area = `M${x(data[0].start)} ${y(0)}` + data.map((s) => `L${x(s.start).toFixed(1)} ${y(s.surplus_w).toFixed(1)}`).join("") + `V${y(0)}Z`;
    const grid = data.map((s, i) => [s, i]).filter(([s]) => s.kind === "grid");
    const window_ = grid.length ? [x(grid[0][0].start), grid.at(-1)[1] + 1 < data.length ? x(data[grid.at(-1)[1] + 1].start) : W - R] : null;
    const hour = (s) => +new Date(s.start).toLocaleTimeString("en-GB", { timeZone: this.view.timezone, hour: "2-digit" }), step = (stop - start) / 36e5 > 60 ? 24 : W < 420 && (stop - start) / 36e5 > 30 ? 12 : 6, full = data.filter((s) => +new Date(s.start) % 36e5 === 0 && hour(s) % step === 0 && x(s.start) < W - 16);
    const mark = (time, text, y1, style) => { const at = x(time), left = at > W / 2; return `<path d="M${at.toFixed(1)} ${y1 + 4}V${H - B}" style="stroke:var(--text);stroke-width:2;${style}"/><text class="mark" x="${(at + (left ? 4 : -4)).toFixed(1)}" y="${y1}" text-anchor="${left ? "end" : "start"}">${text}</text>`; };
    const at = this.ui.hover != null ? data[Math.min(this.ui.hover, data.length - 1)] : null;
    const rows = [...(blind ? [] : [["pv", "c_pv", "pv_w"]]), ["load", "c_load", "load_w"], ...(blind ? [] : [["pv", "c_surplus", "surplus_w", 1]]), ...(planned ? [["plan", "c_plan", "planned_w", 1]] : [])];
    return `<div class="chart" data-times="${data.map((s) => +new Date(s.start) / 1000).join()}" data-start="${start}" data-stop="${stop}" data-left="${L / W}" data-right="${R / W}"><svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${t("forecast")}">
      ${window_ ? `<rect x="${window_[0]}" y="${TOP}" width="${window_[1] - window_[0]}" height="${H - TOP - B}" style="fill:var(--card2)"/><text x="${window_[0] > L + 100 ? window_[0] - 5 : Math.max(window_[1], goal ? x(goal) : 0) + 6}" y="${TOP + 11}" text-anchor="${window_[0] > L + 100 ? "end" : "start"}">${t("c_grid")}</text>` : ""}
      ${Array.from({ length: Math.round(max / unit) + 1 }, (_, i) => i * unit).map((k) => `<path d="M${L} ${y(k * 1000)}H${W - R}" style="stroke:var(--line)"/><text x="${L - 6}" y="${y(k * 1000) + 4}" text-anchor="end">${this.n(k, unit < 1 ? 1 : 0)}</text>`).join("")}
      <text x="${L - 6}" y="${TOP - 12}" text-anchor="end">kW</text>
      ${full.map((s) => `<text x="${x(s.start)}" y="${H - 7}" text-anchor="middle">${hour(s) ? this.time(s.start, false) : new Date(s.start).toLocaleDateString(this.lang, { timeZone: this.view.timezone, weekday: "short" })}</text>`).join("")}
      ${blind ? "" : `<path d="${area}" style="fill:var(--pv);opacity:.22"/>`}<path d="${steps("planned_w", false)}" style="fill:var(--plan);opacity:.75"/><path class="boost" d="${steps("planned_w", true)}" style="fill:var(--boost);opacity:.85"/>
      <path d="${line("load_w")}" style="fill:none;stroke:var(--load);stroke-width:2"/>${blind ? "" : `<path d="${line("pv_w")}" style="fill:none;stroke:var(--pv);stroke-width:2"/>`}
      ${mark(now, `${t("now")} ${this.time(this.view.now, false)}`, 12, "")}${goal ? mark(goal, `${t(this.view.guest ? "end" : "departure")} ${this.time(plan.deadline)}`, 28, "stroke-dasharray:5 3") : ""}
      ${at ? `<path d="M${x(at.start)} ${TOP}V${H - B}" style="stroke:var(--text)"/>` : ""}</svg>
      ${at ? `<div class="tip num" style="${x(at.start) > W / 2 ? "left:42px" : "right:8px"}"><b>${this.time(at.start)}</b>${rows.map(([, label, key]) => `<br>${t(label)}: ${this.watts(at[key])}`).join("")}</div>` : ""}</div>
      ${blind ? `<p class="muted">${t("w_forecast_missing")}</p>` : ""}<div class="legend">${data.some((s) => s.kind === "boost") ? `<span><i class="fill" style="background:var(--boost)"></i>${t("min_soc")}</span>` : ""}${rows.map(([color, label, , fill]) => `<span><i class="${fill ? "fill" : ""}" style="background:var(--${color});${label === "c_surplus" ? "opacity:.4" : ""}"></i>${t(label)}</span>`).join("")}</div>
      <details><summary>${t("as_table")}</summary><div class="scroll"><table><thead><tr><th>${t("time")}</th>${rows.map(([, l]) => `<th>${t(l)}</th>`).join("")}</tr></thead><tbody>${data.filter((s) => +new Date(s.start) % 36e5 === 0).map((s) => `<tr class="num"><td>${this.time(s.start)}</td>${rows.map(([, , k]) => `<td>${this.watts(s[k])}</td>`).join("")}</tr>`).join("")}</tbody></table></div></details>`;
  }
  hover(event) {
    const chart = event?.target.closest?.(".chart");
    if (!chart) { if (this.ui.hover != null) { this.ui.hover = null; this.render(); } return; }
    const box = chart.getBoundingClientRect(), left = +chart.dataset.left, right = +chart.dataset.right;
    const part = ((event.clientX - box.left) / box.width - left) / (1 - left - right);
    const at = (+chart.dataset.start + part * (chart.dataset.stop - chart.dataset.start)) / 1000;
    const index = Math.max(0, chart.dataset.times.split(",").findLastIndex((x) => +x <= at));
    if (index !== this.ui.hover) { this.ui.hover = index; this.render(); }
  }

  // -- commands -------------------------------------------------------------
  liveTable() {
    const { view: v, t } = this, d = v.decision;
    const last = (types) => v.journal.filter((r) => types.includes(r.type)).at(-1);
    const row = (label, target, actual, types) => { const r = last(types); return `<tr><th scope="row">${label}</th><td class="num">${target}</td><td class="num">${actual}</td><td>${r ? `${t(`s_${r.status}`)}${r.error ? `<br><span class="muted">${esc(this.error(r.error))}</span>` : ""}` : "–"}</td></tr>`; };
    const onOff = (x) => (x == null ? "–" : t(x ? "on" : "offv"));
    const amps = (x) => (x == null ? "–" : `${this.n(x, x % 1 ? 1 : 0)} A`);
    return `<table class="live"><thead><tr><th></th><th>${t("target_col")}</th><th>${t("actual_col")}</th><th>${t("filter_status")}</th></tr></thead><tbody>
      ${row(t("enable"), onOff(d.enable), onOff(this.reading("enabled")), ["enable", "disable"])}${row(t("current"), amps(d.current_a), amps(this.reading("set_current_a")), ["set_current"])}${row(t("phase"), `${d.phases_target}P`, `${d.phases_active}P`, ["phase_request"])}</tbody></table>`;
  }
  dlg_commands() {
    const { view: v, t } = this, d = v.decision;
    return [t("commands"), `<div class="box"><h3>${t("live")}</h3>${this.liveTable()}
      <p class="muted">${v.release.control ? t("released") : `${t("block_reason")}: ${this.error(v.release.control_reason)}`}</p><p class="muted">${t("phase_release")}: ${(v.release.phase ? t("released") : this.error(v.release.phase_reason))}</p>
      <p class="muted">${t("next")}: ${t(`n_${d.next_action.code}`)}${d.next_action.at ? ` (${this.time(d.next_action.at)})` : ""}</p></div>
      <div class="box"><h3>${t("journal")}</h3>${this.journal()}</div>`];
  }
  journal() {
    const { view: v, t, ui } = this;
    const select = (key, label, prefix, values) => `<div class="field grow"><label for="j-${key}">${label}</label><select id="j-${key}" data-act="filter" data-key="${key}" data-value="${ui[key]}"><option value="">${t("all")}</option>${values.map((x) => `<option value="${x}">${t(prefix + x)}</option>`).join("")}</select></div>`;
    const rows = v.journal.filter((r) => (!ui.type || r.type === ui.type) && (!ui.status || r.status === ui.status)).reverse();
    const kind = { acknowledged: "good", failed: "bad", suppressed: "warn" };
    const car = (id) => (id === "guest" ? t("guest") : v.vehicles.find((x) => x.id === id)?.name || "");
    return `<div class="row">${select("type", t("filter_type"), "k_", ["enable", "disable", "set_current", "phase_request"])}${select("status", t("filter_status"), "s_", ["sent", "acknowledged", "suppressed", "failed"])}</div>
      <div class="journal scroll" tabindex="0" aria-label="${t("journal")}">${rows.length ? rows.map((r) => `<div><div class="row wrap"><span class="num muted">${new Date(r.ts).toLocaleTimeString(this.lang, { timeZone: v.timezone })}</span><b class="grow">${t(`k_${r.type}`)}${r.value != null ? ` ${this.n(r.value, r.value % 1 ? 1 : 0)}${r.unit === "A" ? " A" : "P"}` : ""}</b><span class="badge ${kind[r.status] || ""}">${t(`s_${r.status}`)}</span></div>
        <span class="muted">${[esc(v.name), esc(car(r.vehicle_id)), t(r.mode), `${r.phases}P`, r.attempt > 1 ? `${t("attempt")} ${r.attempt}` : ""].filter(Boolean).join(" · ")}</span>
        <span class="muted">${esc(this.shortReason(r.reason))}</span>
        ${r.error ? `<span class="err">${esc(this.error(r.error))}</span>` : ""}
        ${r.measured ? `<span class="muted num">${t("measured_after")}: ${this.watts(r.measured.power_w)}, ${amps(this, r.measured.set_current_a)}</span>` : ""}</div>`).join("") : `<p class="muted">${t("empty_journal")}</p>`}</div>`;
  }

  // -- settings -----------------------------------------------------------------
  dlg_settings() {
    const { t, ui } = this;
    const tabs = `<div class="tabs" role="tablist">${TABS.map((x) => `<button role="tab" data-act="tab" data-tab="${x}" aria-selected="${ui.tab === x}">${t(`t_${x}`)}</button>`).join("")}</div>`;
    return [t("settings"), `${tabs}<div class="dlg" style="padding:0" role="tabpanel" data-panel="${ui.tab}">${this[`tab_${ui.tab}`]()}</div>`];
  }
  specs() { return this.view.specs; }
  // Every field is saved on its own as soon as it is changed.
  settingsForm(section) {
    const { t, view: v } = this, specs = this.specs(), list = Object.keys(specs).filter((k) => specs[k].section === section);
    const field = (key) => {
      const s = specs[key], value = v.settings[key];
      if (key === "pv_share_pct") return this.field(key, t(key), `<input name="${key}" type="range" min="${s.min}" max="${s.max}" step="${s.step}" value="${value}"><output class="num" style="min-width:3.5em">${value} %</output>`, t("pv_share_help"));
      if (typeof s.default === "boolean") return this.check(key, t(key), value) + (has(`${key}_help`) ? `<p class="muted">${t(`${key}_help`)}</p>` : "");
      if (s.choices) return this.field(key, t(key), `<select name="${key}">${s.choices.map((c) => `<option value="${c}" ${c === value ? "selected" : ""}>${t(`c_${c}`)}</option>`).join("")}</select>`);
      return this.numberField(key, t(key), value, s.unit || "", s.min, s.max, s.step, true);
    };
    const group = (keys) => `<fieldset ${v.admin ? "" : "disabled"} class="grid" style="border:0;padding:0;margin:0;min-width:0">${keys.map(field).join("")}</fieldset>`;
    const main = list.filter((k) => MAIN_KEYS.includes(k)), rest = list.filter((k) => !MAIN_KEYS.includes(k));
    return `<form class="dlg" style="padding:0" data-form="update_settings" data-static="update_settings-${section}-${this.ui.seq}" novalidate>${group(main)}${rest.length ? `<details><summary>${t("advanced")}</summary>${group(rest)}</details>` : ""}<span class="err" data-err="" role="alert"></span><p class="muted">${t("autosave")}</p></form>`;
  }
  async saveSetting(el) {
    const form = el.form ?? el.closest("form"), slot = form.querySelector(`[data-err="${CSS.escape(el.name)}"]`);
    if (el.type !== "checkbox" && (el.value === "" || !el.validity.valid)) { slot.textContent = this.t(el.value === "" ? "e_invalid" : "e_out_of_range"); return; }
    const value = el.type === "checkbox" ? el.checked : ["number", "range"].includes(el.type) ? +el.value : el.value;
    if (await this.run("update_settings", { settings: { [el.name]: value } }, form)) this.toast(this.t("saved"));
  }
  tab_chargepoint() {
    return this.settingsForm("chargepoint");
  }
  tab_setup() { return this.releaseBox() + this.manualBox() + this.phaseRelease() + this.mappingBox(); }
  // One button starts the control. The first time it asks for the checks at the charger.
  releaseBox() {
    const { view: v, t } = this, done = v.commissioning.control, first = !done || v.release.control_reason === "device_changed";
    const checks = (names) => names.map((n) => this.check(n, t(n), false, true)).join("");
    const off = v.admin ? "" : "disabled";
    const button = first
      ? `${v.admin ? this.form("activate_control", "c", `<p>${t("activate_hint")}</p>${checks(["limits_checked", "stop_checked", "readback_checked"])}`, "activate") : `<p class="muted">${t("admin_only")}</p>`}`
      : `<div class="row"><button class="${v.control_active ? "danger" : "primary"}" id="control" data-act="set_control" data-active="${!v.control_active}" ${off}>${v.control_active ? this.ask("set_control", "deactivate", "confirm_off") : t("activate")}</button></div>`;
    return `<div class="box"><h3>${t("control")}</h3>
      <p class="${v.release.control ? "muted" : "note"}">${v.manual ? t("manual_pause") : this.error(v.release.control_reason)}</p>
      ${v.adapter.problems.length ? `<p class="err">${t("problems")}: ${esc(v.adapter.problems.join(", "))}</p>` : ""}${button}</div>`;
  }
  manualState() { const m = this.view.manual; return m.ending ? this.t("manual_ending") : this.t("manual_until", { time: this.time(m.until) }); }
  // Single commands by hand, e.g. to check the charger before the control is activated.
  manualBox() {
    const { view: v, t } = this, m = v.manual, d = v.decision, off = !v.admin || this.busy ? "disabled" : "";
    const head = `<div class="box" id="manual"><h3>${t("manual")}</h3>`;
    if (!m) return `${head}<p>${t("manual_hint")}</p><p class="note">${t("manual_warning")}</p><div class="row"><button data-act="start_manual" ${off || (v.adapter.problems.length ? "disabled" : "")}>${t("manual_start")}</button></div></div>`;
    const raster = d.params.manual, list = [], locked = off || (m.ending || !raster ? "disabled" : "");
    if (raster) for (let a = raster.min_a; a <= raster.max_a + 1e-6; a += raster.step_a) list.push(+a.toFixed(3));
    const wanted = list.filter((a) => a <= m.current_a + 1e-6).at(-1) ?? list[0] ?? "";
    const option = (a) => `<option value="${a}" ${a === wanted ? "selected" : ""}>${this.n(a, a % 1 ? 1 : 0)} A</option>`;
    const phase = (n) => `<button data-act="manual_phases" data-phases="${n}" aria-pressed="${(m.phases ?? d.phases_active) === n}" ${locked || (v.release.phase ? "" : "disabled")}>${t(`c_${n}`)}</button>`;
    const lines = ["l1", "l2", "l3"].filter((l) => this.reading(`voltage_${l}`) != null || this.reading(`current_${l}`) != null)
      .map((l) => `<span class="chip num"><span>${l.toUpperCase()}</span> ${[["voltage", "V", 0], ["current", "A", 1]].map(([k, u, n]) => [this.reading(`${k}_${l}`), u, n]).filter(([x]) => x != null).map(([x, u, n]) => `${this.n(x, n)} ${u}`).join(", ")}</span>`).join("");
    return `${head}<p class="note">${this.manualState()}</p>
      <div class="grid"><div class="field"><span class="lab">${t("enable")}</span><button data-act="manual_enable" data-on="${!m.enable}" class="${m.enable ? "danger" : "primary"}" ${locked}>${t(m.enable ? "k_disable" : "k_enable")}</button></div>
        <div class="field"><label for="manual-current">${t("current")}</label><select id="manual-current" data-act="manual_current" data-value="${wanted}" ${locked}>${list.map(option).join("")}</select></div></div>
      <div class="field"><span class="lab">${t("phase")}</span><div class="seg" role="group" aria-label="${t("phase")}">${phase(1)}${phase(3)}</div></div>
      ${v.release.phase ? "" : `<p class="muted">${t("manual_no_phase")} ${this.error(v.release.phase_reason)}</p>`}
      ${d.warnings.includes("phase_feedback_stale") ? `<p class="note">${t("w_phase_feedback_stale")}</p>` : ""}
      ${v.phase.state === "idle" ? "" : `<p>${t("phase_release")}: ${t(`p_${v.phase.state}`)}</p>`}
      ${this.timers()}
      ${["manual", "phase_switching"].includes(d.reason) ? "" : `<p class="note">${esc(this.reasonText(d))}</p>`}
      ${this.liveTable()}<div class="chips"><span class="chip num"><span>${t("power")}</span> ${this.watts(this.reading("power_w"))}</span>${lines}</div>
      <div class="row"><button data-act="end_manual" ${off || (m.ending ? "disabled" : "")}>${t("manual_stop")}</button></div></div>`;
  }
  // Only with a mapped contactor: test both positions by hand, then activate.
  phaseRelease() {
    const { view: v, t } = this, tested = v.adapter.phase_tested, off = !v.admin || this.busy;
    if (!v.adapter.entities.contactor_switch) return "";
    const active = !v.adapter.phase_problems.length && v.commissioning.phase?.fingerprint === v.adapter.phase_fingerprint;
    const head = `<div class="box" id="phase-release"><h3>${t("phase_release")}</h3>`;
    if (active) return `${head}<p class="muted">${t("phase_active")} ${v.phase.state === "idle" ? "" : t(`p_${v.phase.state}`)}</p><div class="row"><button class="danger" data-act="revoke_commissioning" data-scope="phase" ${off ? "disabled" : ""}>${this.ask("revoke_commissioningphase", "phase_deactivate", "confirm_off")}</button></div></div>`;
    if (v.adapter.phase_problems.length) return `${head}<p class="note">${this.error("phase_hardware_missing")}</p></div>`;
    const notes = [v.adapter.entities.contactor_interlock ? "phase_note_interlock" : "phase_note_no_interlock", ...(v.adapter.phase_feedback === "voltage" ? ["phase_note_voltage"] : [])];
    const step = (n) => `<li>${tested.includes(n) ? "✓" : "○"} ${t(tested.includes(n) ? "phase_tested" : "phase_untested", { phases: t(`c_${n}`) })}</li>`;
    return `${head}${v.commissioning.phase ? `<p class="note">${this.error("phase_hardware_changed")}</p>` : ""}<p>${t("phase_test_hint")}</p><ul class="steps">${step(3)}${step(1)}</ul>
      <p class="note">${notes.map((n) => t(n)).join(" ")}</p>
      <div class="row"><button class="primary" data-act="activate_phase_switching" ${off || tested.length < 2 ? "disabled" : ""}>${t("phase_activate")}</button></div></div>`;
  }
  mappingBox() {
    const { view: v, t } = this;
    const rows = Object.entries(v.adapter.entities).filter(([, id]) => id && id !== true).flatMap(([key, ids]) => [ids].flat().map((id) => { const s = this._hass.states[id]; return `<tr><td>${esc(this._hass.localize?.(`component.${this.domain}.options.step.${key}`) || key)}<br><span class="muted">${esc(id)}</span></td><td class="num">${esc(s ? `${s.state} ${s.attributes.unit_of_measurement || ""}` : "?")}</td></tr>`; }));
    return `<details><summary>${t("mapping")}</summary><table class="stack">${rows.join("")}</table><div class="row" style="margin-top:12px"><button data-act="mapping">${t("change_mapping")}</button></div></details>`;
  }
  tab_smart() { return this.settingsForm("smart"); }
  tab_planning() { return this.settingsForm("planning"); }
  tab_vehicles() {
    const { view: v, t } = this;
    return `<div class="box">${v.vehicles.map((x) => `<div class="item"><span class="grow"><b>${esc(x.name)}</b><br><span class="muted num">${this.n(x.capacity_kwh)} kWh, ${x.phases}P, ${this.n(x.max_current_a)} A${x.soc_entity ? `, ${esc(x.soc_entity)}` : ""}</span></span><button data-act="edit_vehicle" data-id="${esc(x.id)}">${t("edit")}</button><button class="danger" data-act="delete_vehicle" data-id="${esc(x.id)}">${this.ask(`delete_vehicle${x.id}`, "del")}</button></div>`).join("") || `<p class="muted">${t("no_vehicle_saved")}</p>`}</div>
      <div class="row wrap"><button class="primary" data-open="vehicle">${t("new_vehicle")}</button><button data-open="guest">${t("guest_charge")}</button></div>`;
  }
  shareReason(d) {
    const { t } = this, a = d.params.auto_share;
    if (!a) return "";
    const vars = { need: this.n(a.need_kwh, 1), sun: this.n(a.full_pv_kwh, 1), pv: this.n(a.pv_kwh, 1), when: `${t("until")} ${this.time(a.deadline)}` };
    const text = a.enough ? "share_enough" : a.window ? "share_zero" : "share_lower";
    vars.share = this.n(d.pv_share_pct);
    return `<div class="box" id="auto-share"><h3>${t("pv_share")} ${t("auto")}: ${this.n(d.pv_share_pct)} %</h3><p>${t(text, vars)}</p>${a.assumed ? `<p class="muted">${t("share_assumed")}</p>` : ""}</div>`;
  }
  phaseCompare(d) {
    const { t } = this, c = d.params.phase_compare;
    const line = (p) => `${p}P: ${this.n(c[`pv${p}_kwh`], 1)} kWh ${t("pv")}, ${this.n(c[`grid${p}_kwh`], 1)} kWh ${t("grid")}`;
    return c ? `<p class="muted num">${t("phase_compare")}<br>${line(1)}<br>${line(3)}</p>` : "";
  }
  tab_forecast() {
    const { view: v, t } = this, f = v.forecast;
    const quality = (label, source, issued, problem, fallback) => `<tr><th scope="row">${label}</th><td>${esc(source || t("none"))}<br><span class="muted">${problem ? (fallback ? t("not_used") : t(`w_${problem}`)) : `${t("usable")}, ${t("issued")} ${this.time(issued)}`}</span></td></tr>`;
    return `<div class="box"><h3>${t("quality")}</h3><table class="stack">${quality(t("pv_forecast"), f.pv_source, f.pv_issued, f.pv_problem)}${quality(t("load_forecast"), f.load_source, f.load_issued, f.load_problem, true)}<tr><th scope="row">${t("uncertainty")}</th><td class="num">${this.n(f.uncertainty_pct)} % <span class="muted">(${t("learned")}: ${f.learned_hours})</span></td></tr></table></div>${this.settingsForm("forecast")}${v.kind === "product" ? `<div><button data-act="mapping">${t("change_mapping")}</button></div>` : ""}<div class="box">${this.chart()}</div>`;
  }
  tab_diagnostics() {
    const { view: v, t } = this;
    const rows = Object.entries(v.measured).filter(([, r]) => r && typeof r === "object" && r.error !== "not_configured");
    return `<div class="box"><h3>${t("measured")}</h3><table>${rows.map(([key, r]) => `<tr><th scope="row">${has(`i_${key}`) ? t(`i_${key}`) : esc(key)}</th><td class="num">${r.error ? `<span class="err">${esc(r.error)}</span>` : esc(typeof r.value === "number" ? this.n(r.value, 1) : has(`o_${r.value}`) ? t(`o_${r.value}`) : typeof r.value === "boolean" ? t(r.value ? "on" : "offv") : r.value)}</td><td class="num muted">${r.updated ? new Date(r.updated).toLocaleTimeString(this.lang, { timeZone: v.timezone }) : ""}</td></tr>`).join("")}</table></div>
      <details><summary>${t("decision")}</summary><pre class="scroll" style="font-size:.8rem;white-space:pre-wrap;overflow-wrap:anywhere">${esc(JSON.stringify({ ...v.decision, plan: v.decision.plan && { ...v.decision.plan, slots: undefined } }, null, 1))}</pre></details>
      <div class="box"><h3>${t("journal")}</h3>${this.journal()}</div>`;
  }

  // -- events ----------------------------------------------------------------
  collect(form) {
    const data = {};
    // form.elements is not iterable in Home Assistant (custom element polyfill)
    for (const el of form.querySelectorAll("input,select,textarea")) {
      if (!el.name || el.closest("[hidden]")) continue;
      if (el.name === "weekdays") { data.weekdays ??= []; if (el.checked) data.weekdays.push(+el.value); }
      else if (el.type === "checkbox") data[el.name] = el.checked;
      else if (el.value === "") continue;
      else data[el.name] = ["number", "range"].includes(el.type) || el.dataset.type === "number" ? +el.value : el.value;
    }
    return data;
  }
  async submit(form) {
    if (form.dataset.form === "update_settings") return; // saved field by field
    const action = form.dataset.form, data = this.collect(form);
    if (action === "save_vehicle") for (const key of ["soc_entity", "limit_entity", "range_entity"]) data[key] ??= null;
    if (!(await this.run(action, data, form))) return;
    if (action === "activate_control") this.toast(this.t("saved"));
    else this.dialog.close();
  }
  handle(type, event) {
    if (type === "submit") { event.preventDefault(); return this.submit(event.target); }
    if (type === "input" && event.target.dataset.act === "limit") {
      this.ui.limit = Math.max(10, +event.target.value);
      return this.render();
    }
    if (type === "input") {
      if (event.target.type === "range") { const out = event.target.parentElement.querySelector("output"); if (out) out.textContent = `${event.target.value} %`; }
      return;
    }
    if (type === "change" && event.target.name && event.target.closest?.('form[data-form="update_settings"]')) return this.saveSetting(event.target);
    const target = event.target.closest?.("[data-act],[data-open]");
    if (!target || target.disabled) return;
    const isField = ["SELECT", "INPUT"].includes(target.nodeName);
    if (isField !== (type === "change")) return;
    if (target.dataset.open) return this.show(target.dataset.open);
    this.act(target.dataset.act, target);
  }
  async act(name, el) {
    const { id, mode, scope } = el.dataset;
    switch (name) {
      case "close": return this.dialog.close();
      case "tab": this.ui.tab = el.dataset.tab; this.ui.seq++; return this.render();
      case "filter": this.ui[el.dataset.key] = el.value; return this.render();
      case "set_mode": return this.run("set_mode", { mode });
      case "limit_menu": this.ui.limitOpen = !this.ui.limitOpen; return this.render();
      case "energy_menu": this.ui.energy = !this.ui.energy; return this.render();
      case "smart_menu": this.ui.smartMenu = el.getAttribute("aria-expanded") !== "true"; return this.render();
      case "set_continuous":
        if (await this.run(name, { value: el.dataset.choice }) && this.view.mode !== "smart" && el.dataset.choice !== "off") await this.run("set_mode", { mode: "smart" });
        return;
      case "limit": {
        const limit = Math.max(10, +el.value);
        el.value = limit;
        if (!(await this.run("set_limit", { limit_soc: limit }))) el.value = el.dataset.value;
        this.ui.limit = null;
        return this.render();
      }
      case "vehicle":
        if (el.value === "guest") { el.value = el.dataset.value; el.blur(); return this.show("guest"); }
        if (el.value) await this.run("select_vehicle", { vehicle_id: el.value });
        return;
      case "guest_profile": if (await this.run("start_guest", { profile_id: id })) this.dialog.close(); return;
      case "delete_guest_profile": return this.confirm(name + id) && this.run(name, { profile_id: id });
      case "edit_vehicle": return this.show("vehicle", { edit: id });
      case "delete_vehicle": return this.confirm(name + id) && this.run(name, { vehicle_id: id });
      case "auto_share": if (!(await this.run("update_settings", { settings: { auto_pv_share: el.checked } }))) el.checked = this.view.settings.auto_pv_share; this.previewKey = null; return this.render();
      case "plan_show": this.ui.planSel = id; return this.render();
      case "plan_days": this.ui.days = this.ui.days === id ? null : id; this.ui.planSel = id; return this.render();
      case "plan_date": return this.editPlan(id, { date: el.value });
      case "plan_goal": return this.editPlan(id, { target_soc: +el.value });
      case "plan_on": return this.editPlan(id, { enabled: el.checked });
      case "plan_time": return el.value && this.editPlan(id, { time: el.value }, 1500);
      case "plan_weekday": {
        const days = [...el.closest(".days").querySelectorAll("input")].filter((x) => x.checked).map((x) => +x.dataset.day);
        if (days.length) return this.editPlan(id, { weekdays: days });
        el.checked = true;
        this.ui.planError = { id, text: this.t("one_day") };
        return this.render();
      }
      case "add_plan": {
        const car = this.view.vehicles.find((x) => x.id === this.view.vehicle_id), key = `p${Date.now().toString(36)}${Math.random().toString(36).slice(2, 8)}`;
        this.drafts[key] = this.newPlan(car, key, { weekdays: [0, 1, 2, 3, 4] });
        return this.editPlan(key, {});
      }
      case "plan_delete": this.ui.planDelete = id; return this.render();
      case "plan_delete_no": this.ui.planDelete = null; return this.render();
      case "plan_delete_yes":
        clearTimeout(this.saving[id]);
        delete this.drafts[id];
        this.ui.planDelete = null;
        return this.run("delete_plan", { id });
      case "setup": this.ui.tab = "setup"; return this.show("settings");
      case "manual_enable": return this.run("set_manual", { enable: el.dataset.on === "true" });
      case "manual_phases": return this.run("set_manual", { phases: +el.dataset.phases });
      case "manual_current": if (!(await this.run("set_manual", { current_a: +el.value }))) el.value = el.dataset.value; return;
      case "set_control":
        if (el.dataset.active !== "true" && !this.confirm(name)) return;
        return this.run(name, { active: el.dataset.active === "true" });
      case "revoke_commissioning": return this.confirm(name + scope) && this.run(name, { scope });
      case "mapping":
        this.dialog.close();
        history.pushState(null, "", `/config/integrations/integration/${this.domain}`);
        return window.dispatchEvent(new CustomEvent("location-changed", { detail: { replace: false } }));
      default: return this.run(name, {});
    }
  }
  // Second click within four seconds confirms. Kept in the state, live updates redraw the button.
  confirm(key) {
    clearTimeout(this.sureTimer);
    const sure = this.ui.sure === key;
    this.ui.sure = sure ? null : key;
    if (!sure) this.sureTimer = setTimeout(() => { this.ui.sure = null; this.render(); }, 4000);
    this.render();
    return sure;
  }
  ask(key, label, question = "confirm_delete") { return this.t(this.ui.sure === key ? question : label); }
}
const amps = (card, value) => (value == null ? "–" : `${card.n(value)} A`);
const GEAR = '<svg viewBox="0 0 24 24" width="24" height="24" aria-hidden="true" fill="currentColor"><path d="M12 15.5a3.5 3.5 0 1 1 0-7 3.5 3.5 0 0 1 0 7m7.4-2.5a7.7 7.7 0 0 0 0-2l2.1-1.6c.2-.2.3-.5.1-.7l-2-3.5c-.1-.2-.4-.3-.6-.2l-2.5 1a7.300 7.300 0 0 0-1.700-1L14.500 2.400a.5.5 0 0 0-.5-.4h-4a.5.5 0 0 0-.5.4L9.100 5a7.700 7.700 0 0 0-1.700 1L4.900 5c-.2-.1-.5 0-.6.2l-2 3.500c-.1.2-.1.5.1.7L4.600 11a7.900 7.900 0 0 0 0 2l-2.100 1.600c-.2.2-.3.5-.1.7l2 3.500c.1.2.4.3.6.2l2.500-1c.5.4 1.100.7 1.700 1l.4 2.600c0 .2.2.4.5.4h4c.2 0 .5-.2.5-.4l.4-2.600c.6-.3 1.200-.6 1.700-1l2.500 1c.2.1.5 0 .6-.2l2-3.500c.1-.2.1-.5-.1-.7z"/></svg>';
