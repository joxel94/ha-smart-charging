// Shared base of the product card and the Test Lab card. No external dependencies.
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

const VEHICLE_FIELDS = [
  ["capacity_kwh", "number", "kWh", 1, 300, 0.1, 60], ["limit_soc", "number", "%", 10, 100, 1, 100],
  ["default_target_soc", "number", "%", 10, 100, 1, 80], ["max_current_a", "number", "A", 6, 32, 1, 16],
  ["max_power_w", "number", "W", 1380, 22000, 10, 11000], ["efficiency", "number", "", 0.5, 1, 0.01, 0.9],
];
const TABS = ["chargepoint", "smart", "planning", "vehicles", "forecast", "diagnostics"];
const PHASE_KEYS = ["phase_mode", "phase_up_delay_s", "phase_down_delay_s", "phase_min_interval_s", "phase_settle_s", "phase_timeout_s"];

export class HascBase extends HTMLElement {
  domain = "ha_smart_charging";

  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this.shadowRoot.innerHTML = `<style>${STYLE}</style><div id="main"></div><dialog aria-labelledby="dlg-title"><div class="dlg"></div></dialog>`;
    this.main = this.shadowRoot.getElementById("main");
    this.dialog = this.shadowRoot.querySelector("dialog");
    this.t = translator("de");
    this.ui = { tab: "chargepoint", type: "", status: "", seq: 0 };
    this.dialog.addEventListener("close", () => { this.open = null; this.render(); });
    this.dialog.addEventListener("click", (e) => { if (e.target === this.dialog) this.dialog.close(); });
    for (const type of ["click", "change", "input", "submit"])
      this.shadowRoot.addEventListener(type, (e) => this.handle(type, e));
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
  }

  connect() {
    if (this.unsubscribe || !this.isConnected) return;
    const message = { type: `${this.domain}/subscribe` };
    if (this.config?.entry_id) message.entry_id = this.config.entry_id;
    this.unsubscribe = this._hass.connection.subscribeMessage((view) => { this.view = view; this.missing = false; this.render(); }, message);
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
  reading(name) { const r = this.view.measured[name]; return r && !r.error ? r.value : null; }
  reasonText(d) {
    const vars = { surplus: this.watts(d.surplus_w), needed: this.watts(d.params?.needed_w), grid: this.watts(d.allowed_grid_w) };
    return this.t(`r_${d.reason}`, vars);
  }
  shortReason(reason) { return this.t(has(`rs_${reason}`) ? `rs_${reason}` : `r_${reason}`).replace(/\. .*/s, "."); }
  error(code) { return !code ? "" : has(`e_${code}`) ? this.t(`e_${code}`) : code; }

  // -- main card ------------------------------------------------------------
  render() {
    if (!this._hass) return;
    morph(this.main, this.view ? this.page() : `<div class="card"><p>${this.t(this.missing ? this.missingText : "loading")}</p></div>`);
    if (this.open && this.view) morph(this.dialog.firstElementChild, this.dialogHtml());
  }
  missingText = "not_found";
  page() { return this.card(); }

  card() {
    const { view: v, t } = this, d = v.decision;
    const online = d.enable !== null && v.available;
    const lab = v.kind === "testlab";
    const badge = lab ? `<span class="badge warn">TEST LAB</span>` : v.release.control ? `<span class="badge good">${t("controlling")}</span>` : `<span class="badge warn">${t("observing")}</span>`;
    const s = v.session;
    return `<section class="card" aria-label="${esc(v.name)}">
      <header><span class="dot ${online ? "good" : ""}" role="img" aria-label="${t(online ? "online" : "offline")}" title="${t(online ? "online" : "offline")}"></span>
        <h2>${esc(v.name)}</h2>${badge}
        <button class="icon plain" data-open="settings" aria-label="${t("settings")}" title="${t("settings")}">${GEAR}</button></header>
      ${v.phase.state === "fault_lockout" ? `<div class="note bad" role="alert"><p><b>${t("p_fault_lockout")}:</b> ${t(`f_${v.phase.fault}`)}</p><button data-open="ack">${t("acknowledge")}</button></div>` : ""}
      <div class="seg" role="group" aria-label="${t("mode")}">${["off", "smart", "fast"].map((m) => `<button data-act="set_mode" data-mode="${m}" aria-pressed="${v.mode === m}" ${this.busy === "set_mode" ? "disabled" : ""}>${t(m)}</button>`).join("")}</div>
      ${v.override ? `<div class="note row wrap"><p class="grow"><b>${t("continuous_active")}</b> ${v.override.until ? `${t("until")} ${this.time(v.override.until)}` : ""} ${v.override.limit_kwh ? `${t("until")} ${this.n(v.override.limit_kwh, 1)} kWh` : ""}</p><button data-act="cancel_override">${t("stop")}</button></div>` : ""}
      <div class="stats num">
        <div class="stat"><span class="muted">${t("power")}</span><b>${this.big(this.reading("power_w"))}</b></div>
        <div class="stat"><span class="muted">${t("energy")}</span><b>${this.n(s?.kwh, 1)} <small>kWh</small></b>${s?.kwh > 0.05 ? `<span class="muted">${this.n((100 * s.pv_kwh) / s.kwh)} % ${t("solar")}${s.estimated ? `, ${t("estimated")}` : ""}</span>` : ""}</div>
        <div class="stat"><span class="muted">${t("duration")}</span><b>${this.span(s?.charging_s)} <small>h</small></b></div></div>
      ${this.vehicleBox()}${this.planRow()}${this.statusBox()}
      <div class="actions"><button data-open="plan">${t("plan")}</button><button data-open="settings">${t("settings")}</button><button data-open="why">${t("why")}</button><button data-open="commands">${t("commands")}</button></div>
      ${v.override ? "" : `<button data-open="override" ${v.mode === "off" ? "disabled" : ""}>${t("continuous")} …</button>`}
      ${this.message && !this.open ? `<div class="toast" role="status">${esc(this.message)}</div>` : ""}
    </section>`;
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
      const shown = v.soc_estimate ?? v.soc, estimate = Math.abs(shown - v.soc) >= 1, range = this.reading("range_km"), goal = v.decision.plan?.target_soc;
      body = `<div class="bar ${live ? "live" : ""}" role="progressbar" aria-label="${t("soc")}" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${Math.round(v.soc)}"><i style="width:${shown}%"></i>${v.soc_limit < 100 ? `<s style="left:${v.soc_limit}%"></s>` : ""}${goal ? `<u style="left:calc(${Math.min(goal, 99)}% - 1px)" title="${t("target")} ${goal} %"></u>` : ""}</div>
        <div class="row wrap num"><p class="grow"><b>${this.n(v.soc)} %</b>${estimate ? ` <span class="muted">≈ ${this.n(shown)} % ${t("soc_estimate")}</span>` : ""}</p>${range != null ? `<span class="muted">${t("range")} ${this.n(range)} km</span>` : ""}<span class="muted">${t("limit")} ${this.n(v.soc_limit)} %</span></div>`;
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
    if (!p) return `<div class="box"><p class="muted">${t("no_plan")}</p></div>`;
    const goal = p.target_soc != null ? `${this.n(p.target_soc)} %` : `${this.n(p.target_kwh, 1)} kWh`;
    const reach = p.achievable_soc != null ? `${this.n(p.achievable_soc)} % ${t("reachable")}` : p.achievable_kwh != null ? `+${this.n(p.achievable_kwh, 1)} kWh ${t("reachable")}` : "";
    return `<div class="box"><div class="row wrap"><p class="grow num"><b>${goal}</b> ${t("until")} <b>${this.time(p.deadline)}</b></p>${this.planBadge(p.status)}</div>
      <p class="muted num">${[p.finish && p.status !== "reached" ? `${t("done_at")} ${this.time(p.finish)}` : "", p.grid_start && p.status !== "reached" ? `${t("grid_start")} ${this.time(p.grid_start)}` : "", reach].filter(Boolean).join(" · ")}</p></div>`;
  }
  statusBox() {
    const { view: v, t } = this, d = v.decision, grid = this.reading("grid_w"), live = this.reading("charger_state") === "charging";
    const amps = ["current_l1", "current_l2", "current_l3"].map((k) => this.reading(k)).filter((x) => x != null);
    const actual = amps.length ? Math.max(...amps) : live && this.reading("power_w") != null ? this.reading("power_w") / (v.settings.voltage_v * d.charge_phases) : live ? null : 0;
    const chip = (label, value) => `<span class="chip num"><span>${label}</span> ${value}</span>`;
    const next = d.next_action;
    return `<div class="box"><div class="chips">
        ${chip("", `<b>${d.charge_phases}P</b>`)}${chip(t("target_current"), d.current_a == null ? t("paused") : `${this.n(d.current_a, d.current_a % 1 ? 1 : 0)} A`)}${chip(t("actual_current"), actual == null ? "–" : `${this.n(actual, 1)} A`)}
        ${chip(t("pv_share"), `${this.n(d.pv_share_pct)} %${d.pv_share_source === "auto" ? ` ${t("auto")}` : ""}`)}${chip(t("grid"), grid == null ? "–" : `${this.watts(Math.abs(grid))} ${t(grid >= 0 ? "import" : "export")}`)}</div>
      <p>${esc(this.reasonText(d))}</p>
      ${next.code !== "none" ? `<p class="muted">${t("next")}: ${t(`n_${next.code}`)}${next.at ? ` (${this.time(next.at)})` : ""}</p>` : ""}
      ${!v.release.control && d.enable !== null ? `<p class="muted">${this.error(v.release.control_reason)}</p>` : ""}
      ${d.warnings.map((w) => `<p class="note">${t(`w_${w}`)}</p>`).join("")}</div>`;
  }

  // -- dialogs ----------------------------------------------------------------
  show(name, extra = {}) {
    Object.assign(this.ui, { edit: null, planEdit: null }, extra);
    this.ui.seq++;
    this.message = null;
    this.open = name;
    this.dialog.firstElementChild.replaceChildren();
    this.render();
    if (!this.dialog.open) this.dialog.showModal();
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
  numberField(name, label, value, unit, min, max, step, required = false) {
    return this.field(name, label, this.input(name, "number", value, `min="${min}" max="${max}" step="${step}" ${required ? "required" : ""} inputmode="decimal"`), "", unit);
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
  dlg_override() {
    const { t } = this;
    return [t("continuous"), `<p>${t("continuous_hint")}</p>` + this.form("start_override", "o", `<div class="grid">${this.field("until", t("end"), this.input("until", "datetime-local", ""))}${this.numberField("limit_kwh", t("limit_kwh"), "", "kWh", 0.1, 200, 0.1)}</div>`, "start")];
  }
  dlg_guest() {
    const { view: v, t } = this;
    const profiles = v.guest_profiles;
    const list = profiles.length ? `<div class="box"><h3>${t("guest_profile")}</h3>${profiles.map((p) => `<div class="item"><span class="grow">${esc(p.name)} <span class="muted">${p.phases}P, ${this.n(p.max_current_a)} A</span></span><button data-act="guest_profile" data-id="${esc(p.id)}">${t("start")}</button><button class="danger" data-act="delete_guest_profile" data-id="${esc(p.id)}">${t("del")}</button></div>`).join("")}</div>` : "";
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
      ${VEHICLE_FIELDS.map(([k, , unit, min, max, step, std]) => this.numberField(k, t(k === "max_current_a" ? "v_max_current_a" : k), x[k] ?? std, unit, min, max, step, true)).join("")}
      ${v.kind === "product" ? entity("soc_entity") + entity("limit_entity") + entity("range_entity") : ""}</div>
      <datalist id="sensors">${v.kind === "product" ? sensors.map((s) => `<option value="${esc(s)}">`).join("") : ""}</datalist>`)];
  }

  dlg_plan() {
    const { view: v, t } = this;
    if (v.guest) return [t("plan"), this.planSummary() + `<p>${t("guest_need_both")}</p><button data-open="guest">${t("guest_charge")}</button>`];
    const car = v.vehicles.find((x) => x.id === v.vehicle_id);
    if (!car) return [t("plan"), `<p>${t("plan_needs_vehicle")}</p><button data-open="vehicle">${t("new_vehicle")}</button>`];
    const days = t("days"), plans = v.plans.filter((p) => p.vehicle_id === car.id);
    const describe = (p) => (p.weekdays.length ? (p.weekdays.length === 7 ? `${days[0]}–${days[6]}` : [...p.weekdays].sort().map((d) => days[d]).join(", ")) : new Date(`${p.date}T12:00`).toLocaleDateString(this.lang, { day: "numeric", month: "short", year: "numeric" }));
    const edit = plans.find((p) => p.id === this.ui.planEdit) || {};
    const repeat = edit.id ? edit.weekdays.length > 0 : true;
    return [`${t("plans_for")} ${car.name}`, `${this.planSummary()}
      <div class="box">${plans.length ? plans.map((p) => `<div class="item"><label class="check grow"><input type="checkbox" data-act="toggle_plan" data-id="${esc(p.id)}" data-value="${p.enabled}" ${p.enabled ? "checked" : ""} aria-label="${t("active")}"><span class="num"><b>${this.n(p.target_soc)} %</b> ${t("until")} <b>${esc(p.time)}</b><br><span class="muted">${describe(p)}</span></span></label><button data-act="edit_plan" data-id="${esc(p.id)}">${t("edit")}</button><button class="danger" data-act="delete_plan" data-id="${esc(p.id)}">${t("del")}</button></div>`).join("") : `<p class="muted">${t("no_plans")}</p>`}</div>
      <h3>${t(edit.id ? "edit_plan" : "new_plan")}</h3>` + this.form("save_plan", edit.id || "new", `${edit.id ? `<input type="hidden" name="id" value="${esc(edit.id)}">` : ""}<input type="hidden" name="vehicle_id" value="${esc(car.id)}">
      <div class="grid">${this.numberField("target_soc", `${t("target")} ${t("soc")}`, edit.target_soc ?? car.default_target_soc, "%", 1, 100, 1, true)}${this.field("time", t("departure"), this.input("time", "time", edit.time || "07:00", "required"))}</div>
      ${this.check("repeat", t("recurring"), repeat)}
      <div class="field" data-if="repeat" ${repeat ? "" : "hidden"}><div class="days" role="group" aria-label="${t("recurring")}">${days.map((name, i) => `<label><input type="checkbox" name="weekdays" value="${i}" ${(edit.id ? edit.weekdays.includes(i) : i < 5) ? "checked" : ""}>${name}</label>`).join("")}</div><span class="err" data-err="weekdays"></span></div>
      <div data-if="!repeat" ${repeat ? "hidden" : ""}>${this.field("date", t("date"), this.input("date", "date", edit.date || this.localDate(1), `min="${this.localDate()}"`))}</div>
      ${this.check("enabled", t("active"), edit.enabled ?? true)}`)];
  }
  planSummary() {
    const { t } = this, p = this.view.decision.plan;
    if (!p) return "";
    if (["no_soc", "no_energy_meter"].includes(p.status)) return `<p class="note">${t(p.status)}</p>`;
    const row = (label, value) => `<tr><th scope="row">${label}</th><td class="num">${value}</td></tr>`;
    return `<div class="box"><div class="row"><h3 class="grow">${t("until")} ${this.time(p.deadline)}</h3>${this.planBadge(p.status)}</div><table>
      ${row(t("remaining"), `${this.n(p.need_kwh, 1)} kWh`)}${row(t("pv_energy"), `${this.n(p.pv_kwh, 1)} kWh`)}${row(t("grid_energy"), `${this.n(p.grid_kwh, 1)} kWh`)}
      ${row(t("grid_start"), p.grid_start ? this.time(p.grid_start) : "–")}${row(t("soft_end"), this.time(p.soft_end))}${row(t("predicted"), this.time(p.finish))}
      ${row(t("reserve"), `${this.n(p.plan_current_a)} A ${t("of_max")} ${this.n(p.max_current_a)} A, ${p.phases}P`)}${row(t("uncertainty"), p.forecast_used ? `${this.n(p.uncertainty_pct)} %` : t("w_forecast_missing"))}
      ${p.achievable_soc != null ? row(t("reachable"), `${this.n(p.achievable_soc)} %`) : ""}</table><p class="muted">${t("no_guarantee")}</p></div>`;
  }

  dlg_why() {
    const { view: v, t } = this, d = v.decision, e = d.endtime;
    const m = (label, name, unit) => { const r = v.measured[name]; return r.error === "not_configured" ? "" : `<tr><th scope="row">${label}</th><td class="num">${r.error ? esc(r.error) : unit === "W" ? this.watts(r.value) : `${this.n(r.value, 1)} ${unit}`}</td></tr>`; };
    return [t("why_title"), `<div class="box"><h3>${t("now")}: ${v.override ? t("continuous") : t(v.mode)}</h3><p>${esc(this.reasonText(d))}</p><p class="muted">${t("limited_by")}: ${t(`l_${d.limit}`)}</p>${d.warnings.map((w) => `<p class="note">${t(`w_${w}`)}</p>`).join("")}</div>
      <div class="box"><h3>${t("next")}</h3><p>${t(`n_${d.next_action.code}`)}${d.next_action.at ? ` (${this.time(d.next_action.at)})` : ""}</p>${d.params.phase_change_at ? `<p>${t("k_phase_request")}: ${d.params.phase_change_to}P (${this.time(d.params.phase_change_at)})</p>` : ""}</div>
      <div class="box"><h3>${t("measured")}</h3><table>${m(t("grid"), "grid_w", "W")}${m(t("pv"), "pv_w", "W")}${m(t("house"), "house_w", "W")}${m(t("power"), "power_w", "W")}<tr><th scope="row">${t("surplus")}</th><td class="num">${this.watts(d.surplus_w)}</td></tr></table></div>
      ${this.planSummary()}
      ${e ? `<div class="box"><h3>${t("regulator")}</h3><p class="num">${this.n(e.low_a)} / ${this.n(e.high_a)} A, ${t("now")} ${this.n(e.level === "high" ? e.high_a : e.low_a)} A. ${t("predicted")} ${this.time(e.predicted_end)}, ${t("soft_end")} ${this.time(e.soft_end)}, ${t("band")} ±${e.band_min} min</p></div>` : ""}
      <div class="box"><h3>${t("forecast")}</h3>${this.chart()}</div>`];
  }

  // -- forecast chart ------------------------------------------------------
  chartData() {
    const plan = new Map((this.view.decision.plan?.slots || []).map((s) => [s.start, s]));
    return this.view.forecast.slots.map((s) => ({ ...s, planned_w: plan.get(s.start)?.planned_w ?? null, kind: plan.get(s.start)?.kind }));
  }
  chart() {
    const { t } = this, data = this.chartData();
    if (this.view.forecast.pv_problem || data.length < 2) return `<p class="note">${t("no_chart")}</p>`;
    const W = 640, H = 230, L = 34, R = 8, TOP = 24, B = 24;
    const start = +new Date(data[0].start), stop = +new Date(data.at(-1).start) + 9e5;
    const planned = data.some((s) => s.planned_w > 0);
    const top = Math.max(1000, ...data.flatMap((s) => [s.pv_w || 0, s.load_w, s.planned_w || 0])) / 1000;
    const unit = [0.5, 1, 2, 3, 5, 10, 20].find((u) => top / u <= 4.5) || 50, max = Math.ceil(top / unit) * unit;
    const x = (time) => L + ((+new Date(time) - start) / (stop - start)) * (W - L - R), y = (w) => TOP + (1 - w / 1000 / max) * (H - TOP - B);
    const line = (key) => { let pen = false; return data.map((s) => { if (s[key] == null) { pen = false; return ""; } const c = `${pen ? "L" : "M"}${x(s.start).toFixed(1)} ${y(s[key]).toFixed(1)}`; pen = true; return c; }).join(""); };
    const steps = (key) => data.map((s, i) => { const x0 = x(s.start), x1 = i + 1 < data.length ? x(data[i + 1].start) : W - R; return s[key] > 0 ? `M${x0.toFixed(1)} ${y(0)}V${y(s[key]).toFixed(1)}H${x1.toFixed(1)}V${y(0)}Z` : ""; }).join("");
    const area = `M${x(data[0].start)} ${y(0)}` + data.map((s) => `L${x(s.start).toFixed(1)} ${y(s.surplus_w).toFixed(1)}`).join("") + `V${y(0)}Z`;
    const grid = data.map((s, i) => [s, i]).filter(([s]) => s.kind === "grid");
    const window_ = grid.length ? [x(grid[0][0].start), grid.at(-1)[1] + 1 < data.length ? x(data[grid.at(-1)[1] + 1].start) : W - R] : null;
    const hour = (s) => +new Date(s.start).toLocaleTimeString("en-GB", { timeZone: this.view.timezone, hour: "2-digit" }), full = data.filter((s) => +new Date(s.start) % 36e5 === 0 && hour(s) % 6 === 0);
    const at = this.ui.hover != null ? data[Math.min(this.ui.hover, data.length - 1)] : null;
    const rows = [["pv", "c_pv", "pv_w"], ["load", "c_load", "load_w"], ["pv", "c_surplus", "surplus_w", 1], ...(planned ? [["plan", "c_plan", "planned_w", 1]] : [])];
    return `<div class="chart" data-n="${data.length}" data-left="${L / W}" data-right="${R / W}"><svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${t("forecast")}">
      ${window_ ? `<rect x="${window_[0]}" y="${TOP}" width="${window_[1] - window_[0]}" height="${H - TOP - B}" style="fill:var(--card2)"/><text x="${Math.min(window_[0] + 4, W - 110)}" y="${TOP + 11}">${t("c_grid")}</text>` : ""}
      ${Array.from({ length: Math.round(max / unit) + 1 }, (_, i) => i * unit).map((k) => `<path d="M${L} ${y(k * 1000)}H${W - R}" style="stroke:var(--line)"/><text x="${L - 6}" y="${y(k * 1000) + 4}" text-anchor="end">${this.n(k, unit < 1 ? 1 : 0)}</text>`).join("")}
      <text x="${L - 6}" y="10" text-anchor="end">kW</text>
      ${full.map((s) => `<text x="${x(s.start)}" y="${H - 7}" text-anchor="middle">${this.time(s.start, false)}</text>`).join("")}
      <path d="${area}" style="fill:var(--pv);opacity:.22"/><path d="${steps("planned_w")}" style="fill:var(--plan);opacity:.75"/>
      <path d="${line("load_w")}" style="fill:none;stroke:var(--load);stroke-width:2"/><path d="${line("pv_w")}" style="fill:none;stroke:var(--pv);stroke-width:2"/>
      ${at ? `<path d="M${x(at.start)} ${TOP}V${H - B}" style="stroke:var(--text)"/>` : ""}</svg>
      ${at ? `<div class="tip num" style="${x(at.start) > W / 2 ? "left:42px" : "right:8px"}"><b>${this.time(at.start)}</b>${rows.map(([, label, key]) => `<br>${t(label)}: ${this.watts(at[key])}`).join("")}</div>` : ""}</div>
      <div class="legend">${rows.map(([color, label, , fill]) => `<span><i class="${fill ? "fill" : ""}" style="background:var(--${color});${label === "c_surplus" ? "opacity:.4" : ""}"></i>${t(label)}</span>`).join("")}</div>
      <details><summary>${t("as_table")}</summary><div class="scroll"><table><thead><tr><th>${t("time")}</th>${rows.map(([, l]) => `<th>${t(l)}</th>`).join("")}</tr></thead><tbody>${data.filter((_, i) => i % 4 === 0).map((s) => `<tr class="num"><td>${this.time(s.start)}</td>${rows.map(([, , k]) => `<td>${this.watts(s[k])}</td>`).join("")}</tr>`).join("")}</tbody></table></div></details>`;
  }
  hover(event) {
    const chart = event?.target.closest?.(".chart");
    if (!chart) { if (this.ui.hover != null) { this.ui.hover = null; this.render(); } return; }
    const box = chart.getBoundingClientRect(), left = +chart.dataset.left, right = +chart.dataset.right;
    const part = ((event.clientX - box.left) / box.width - left) / (1 - left - right);
    const index = Math.max(0, Math.min(chart.dataset.n - 1, Math.floor(part * chart.dataset.n)));
    if (index !== this.ui.hover) { this.ui.hover = index; this.render(); }
  }

  // -- commands -------------------------------------------------------------
  dlg_commands() {
    const { view: v, t } = this, d = v.decision;
    const last = (types) => v.journal.filter((r) => types.includes(r.type)).at(-1);
    const row = (label, target, actual, types) => { const r = last(types); return `<tr><th scope="row">${label}</th><td class="num">${target}</td><td class="num">${actual}</td><td>${r ? `${t(`s_${r.status}`)}${r.error ? `<br><span class="muted">${esc(this.error(r.error))}</span>` : ""}` : "–"}</td></tr>`; };
    const onOff = (x) => (x == null ? "–" : t(x ? "on" : "offv"));
    const amps = (x) => (x == null ? "–" : `${this.n(x, x % 1 ? 1 : 0)} A`);
    return [t("commands"), `<div class="box"><h3>${t("live")}</h3><table><thead><tr><th></th><th>${t("target_col")}</th><th>${t("actual_col")}</th><th>${t("filter_status")}</th></tr></thead><tbody>
      ${row(t("enable"), onOff(d.enable), onOff(this.reading("enabled")), ["enable", "disable"])}${row(t("current"), amps(d.current_a), amps(this.reading("set_current_a")), ["set_current"])}${row(t("phase"), `${d.phases_target}P`, `${d.phases_active}P`, ["phase_request"])}</tbody></table>
      <p class="muted">${v.release.control ? t("released") : `${t("block_reason")}: ${this.error(v.release.control_reason)}`}</p><p class="muted">${t("phase_release")}: ${this.error(v.release.phase_reason)}</p>
      <p class="muted">${t("next")}: ${t(`n_${d.next_action.code}`)}${d.next_action.at ? ` (${this.time(d.next_action.at)})` : ""}</p></div>
      <div class="box"><h3>${t("journal")}</h3>${this.journal()}</div>`];
  }
  journal() {
    const { view: v, t, ui } = this;
    const select = (key, label, prefix, values) => `<div class="field grow"><label for="j-${key}">${label}</label><select id="j-${key}" data-act="filter" data-key="${key}" data-value="${ui[key]}"><option value="">${t("all")}</option>${values.map((x) => `<option value="${x}">${t(prefix + x)}</option>`).join("")}</select></div>`;
    const rows = v.journal.filter((r) => (!ui.type || r.type === ui.type) && (!ui.status || r.status === ui.status)).reverse();
    const kind = { acknowledged: "good", failed: "bad", suppressed: "warn", would_send: "warn" };
    const car = (id) => (id === "guest" ? t("guest") : v.vehicles.find((x) => x.id === id)?.name || "");
    return `<div class="row">${select("type", t("filter_type"), "k_", ["enable", "disable", "set_current", "phase_request"])}${select("status", t("filter_status"), "s_", v.kind === "testlab" ? ["would_send", "suppressed"] : ["sent", "acknowledged", "suppressed", "failed"])}</div>
      <div class="journal scroll" tabindex="0" aria-label="${t("journal")}">${rows.length ? rows.map((r) => `<div><div class="row wrap"><span class="num muted">${new Date(r.ts).toLocaleTimeString(this.lang, { timeZone: v.timezone })}</span><b class="grow">${t(`k_${r.type}`)}${r.value != null ? ` ${this.n(r.value, r.value % 1 ? 1 : 0)}${r.unit === "A" ? " A" : "P"}` : ""}</b><span class="badge ${kind[r.status] || ""}">${t(`s_${r.status}`)}</span></div>
        <span class="muted">${[esc(v.name), esc(car(r.vehicle_id)), t(r.mode), `${r.phases}P`, r.attempt > 1 ? `${t("attempt")} ${r.attempt}` : ""].filter(Boolean).join(" · ")}</span>
        <span class="muted">${esc(this.shortReason(r.reason))}</span>
        ${r.error ? `<span class="err">${esc(this.error(r.error))}</span>` : r.simulated_result ? `<span class="muted">${t(`sim_${r.simulated_result}`)}</span>` : ""}
        ${r.measured ? `<span class="muted num">${t("measured_after")}: ${this.watts(r.measured.power_w)}, ${amps(this, r.measured.set_current_a)}</span>` : ""}</div>`).join("") : `<p class="muted">${t("empty_journal")}</p>`}</div>`;
  }

  // -- settings -----------------------------------------------------------------
  dlg_settings() {
    const { t, ui } = this;
    const tabs = `<div class="tabs" role="tablist">${TABS.map((x) => `<button role="tab" data-act="tab" data-tab="${x}" aria-selected="${ui.tab === x}">${t(`t_${x}`)}</button>`).join("")}</div>`;
    return [t("settings"), `${tabs}<div class="dlg" style="padding:0" role="tabpanel" data-panel="${ui.tab}">${this[`tab_${ui.tab}`]()}</div>`];
  }
  specs() { return this.view.specs || this.view.setting_specs; }
  settingsForm(section, keys, extra = "") {
    const { t, view: v } = this, specs = this.specs();
    const list = keys || Object.keys(specs).filter((k) => specs[k].section === section);
    const fields = list.map((key) => {
      const s = specs[key], value = v.settings[key];
      if (key === "pv_share_pct") return this.field(key, t(key), `<input name="${key}" type="range" min="${s.min}" max="${s.max}" step="${s.step}" value="${value}"><output class="num" style="min-width:3.5em">${value} %</output>`, t("pv_share_help"));
      if (typeof s.default === "boolean") return this.check(key, t(key), value);
      if (s.choices) return this.field(key, t(key), `<select name="${key}">${s.choices.map((c) => `<option value="${c}" ${c === value ? "selected" : ""}>${t(`c_${c}`)}</option>`).join("")}</select>`);
      return this.numberField(key, t(key), value, s.unit || "", s.min, s.max, s.step, true);
    });
    return this.form("update_settings", section, `<fieldset ${v.admin ? "" : "disabled"} class="grid" style="border:0;padding:0;margin:0;min-width:0">${fields.join("")}</fieldset>${extra}`);
  }
  tab_chargepoint() {
    const { t } = this, all = Object.keys(this.specs()).filter((k) => this.specs()[k].section === "chargepoint");
    return this.releaseBox() + this.settingsForm("chargepoint", all.filter((k) => !PHASE_KEYS.includes(k))) + `<h3>${t("k_phase_request")}</h3>` + this.settingsForm("phases", PHASE_KEYS) + this.mappingBox();
  }
  releaseBox() {
    const { view: v, t } = this;
    if (v.kind !== "product") return "";
    const evidence = (key) => { const e = v.commissioning[key]; return e ? `<p class="muted">${t("commission_done")}: ${esc(e.person)}, ${esc(e.date)}, ${esc(e.reference)}</p><div><button class="danger" data-act="revoke_commissioning" data-scope="${key}">${t("revoke")}</button></div>` : ""; };
    const base = `<div class="grid">${this.field("person", t("person"), this.input("person", "text", "", 'required minlength="2"'))}${this.field("reference", t("reference"), this.input("reference", "text", "", 'required minlength="2"'))}${this.field("date", t("date"), this.input("date", "date", this.localDate(), "required"))}`;
    const checks = (names) => names.map((n) => this.check(n, t(n), false, true)).join("");
    const text = (n) => this.field(n, t(n), this.input(n, "text", "", 'required minlength="2"'));
    return `<div class="box"><h3>${t("safety")}</h3>
      <label class="check"><input type="checkbox" data-act="set_control" data-value="${v.control_active}" ${v.control_active ? "checked" : ""} ${v.admin && v.commissioning.control ? "" : "disabled"}><b>${t("control_switch")}</b></label>
      <p class="${v.release.control ? "muted" : "note"}">${this.error(v.release.control_reason)}</p>
      ${v.adapter.problems.length ? `<p class="err">${t("problems")}: ${esc(v.adapter.problems.join(", "))}</p>` : ""}${evidence("control")}
      ${v.commissioning.control && v.release.control_reason !== "device_changed" ? "" : `<details><summary>${t("commission")}</summary>${this.form("confirm_control_commissioning", "c", `${base}</div>${checks(["limits_checked", "stop_checked", "readback_checked"])}`)}</details>`}
      <h3>${t("phase_release")}</h3><p class="muted">${this.error(v.release.phase_reason)}</p><p class="muted">${t("p_" + v.phase.state)}</p>${evidence("phase")}
      ${v.commissioning.phase ? "" : `<details><summary>${t("commission_phase")}</summary><p class="note">${t("phase_warning")}</p>${this.form("confirm_phase_commissioning", "p", `${base}${text("manufacturer_approval")}${text("interlock_description")}${text("contactor_type")}</div>${checks(["interlock_checked", "feedback_checked", "neutral_not_switched"])}`)}</details>`}</div>`;
  }
  mappingBox() {
    const { view: v, t } = this;
    if (v.kind !== "product") return "";
    const rows = Object.entries(v.adapter.entities).filter(([, id]) => id && id !== true).flatMap(([key, ids]) => [ids].flat().map((id) => { const s = this._hass.states[id]; return `<tr><td>${esc(this._hass.localize?.(`component.${this.domain}.options.step.${key}`) || key)}<br><span class="muted">${esc(id)}</span></td><td class="num">${esc(s ? `${s.state} ${s.attributes.unit_of_measurement || ""}` : "?")}</td></tr>`; }));
    return `<details><summary>${t("mapping")}</summary><table class="stack">${rows.join("")}</table><div class="row" style="margin-top:12px"><button data-act="mapping">${t("change_mapping")}</button></div></details>`;
  }
  tab_smart() { return this.settingsForm("smart"); }
  tab_planning() { return this.settingsForm("planning"); }
  tab_vehicles() {
    const { view: v, t } = this;
    return `<div class="box">${v.vehicles.map((x) => `<div class="item"><span class="grow"><b>${esc(x.name)}</b><br><span class="muted num">${this.n(x.capacity_kwh)} kWh, ${x.phases}P, ${this.n(x.max_current_a)} A${x.soc_entity ? `, ${esc(x.soc_entity)}` : ""}</span></span><button data-act="edit_vehicle" data-id="${esc(x.id)}">${t("edit")}</button><button class="danger" data-act="delete_vehicle" data-id="${esc(x.id)}">${t("del")}</button></div>`).join("") || `<p class="muted">${t("no_vehicle_saved")}</p>`}</div>
      <div class="row wrap"><button class="primary" data-open="vehicle">${t("new_vehicle")}</button><button data-open="guest">${t("guest_charge")}</button></div>`;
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
    const action = form.dataset.form, data = this.collect(form);
    if (action === "update_settings") { if (await this.run(action, { settings: data }, form)) this.toast(this.t("saved")); return; }
    if (action === "save_plan") { if (data.repeat) data.date = null; else data.weekdays = []; delete data.repeat; }
    if (action === "save_vehicle" && this.view.kind === "product") for (const key of ["soc_entity", "limit_entity", "range_entity"]) data[key] ??= null;
    if (!(await this.run(action, data, form))) return;
    if (action === "save_plan") { this.show("plan"); this.toast(this.t("saved")); }
    else if (action.startsWith("confirm_")) this.toast(this.t("saved"));
    else this.dialog.close();
  }
  handle(type, event) {
    if (type === "submit") { event.preventDefault(); return this.submit(event.target); }
    if (type === "input") {
      if (event.target.type === "range") { const out = event.target.parentElement.querySelector("output"); if (out) out.textContent = `${event.target.value} %`; }
      return;
    }
    if (type === "change" && event.target.name === "repeat") {
      const form = event.target.closest("form");
      form.querySelector('[data-if="repeat"]').hidden = !event.target.checked;
      form.querySelector('[data-if="!repeat"]').hidden = event.target.checked;
      return;
    }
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
      case "vehicle":
        if (el.value === "guest") { el.value = el.dataset.value; el.blur(); return this.show("guest"); }
        if (el.value) await this.run("select_vehicle", { vehicle_id: el.value });
        return;
      case "guest_profile": if (await this.run("start_guest", { profile_id: id })) this.dialog.close(); return;
      case "delete_guest_profile": return this.confirm(el) && this.run(name, { profile_id: id });
      case "edit_vehicle": return this.show("vehicle", { edit: id });
      case "delete_vehicle": return this.confirm(el) && this.run(name, { vehicle_id: id });
      case "edit_plan": return this.show("plan", { planEdit: id });
      case "delete_plan": return this.confirm(el) && this.run(name, { id });
      case "toggle_plan": { const plan = this.view.plans.find((p) => p.id === id); if (!(await this.run("save_plan", { ...plan, enabled: el.checked }))) el.checked = plan.enabled; return; }
      case "set_control": if (!(await this.run(name, { active: el.checked }))) el.checked = this.view.control_active; return;
      case "revoke_commissioning": return this.confirm(el) && this.run(name, { scope });
      case "mapping":
        this.dialog.close();
        history.pushState(null, "", `/config/integrations/integration/${this.domain}`);
        return window.dispatchEvent(new CustomEvent("location-changed", { detail: { replace: false } }));
      default: return this.run(name, {});
    }
  }
  // Second click within four seconds confirms.
  confirm(el) {
    if (el.dataset.sure) { delete el.dataset.sure; return true; }
    const text = el.textContent;
    el.dataset.sure = "1";
    el.textContent = this.t("confirm_delete");
    setTimeout(() => { delete el.dataset.sure; el.textContent = text; }, 4000);
    return false;
  }
}
const amps = (card, value) => (value == null ? "–" : `${card.n(value)} A`);
const GEAR = '<svg viewBox="0 0 24 24" width="24" height="24" aria-hidden="true" fill="currentColor"><path d="M12 15.5a3.5 3.5 0 1 1 0-7 3.5 3.5 0 0 1 0 7m7.4-2.5a7.7 7.7 0 0 0 0-2l2.1-1.6c.2-.2.3-.5.1-.7l-2-3.5c-.1-.2-.4-.3-.6-.2l-2.5 1a7.300 7.300 0 0 0-1.700-1L14.500 2.400a.5.5 0 0 0-.5-.4h-4a.5.5 0 0 0-.5.4L9.100 5a7.700 7.700 0 0 0-1.700 1L4.900 5c-.2-.1-.5 0-.6.2l-2 3.500c-.1.2-.1.5.1.7L4.600 11a7.900 7.900 0 0 0 0 2l-2.100 1.600c-.2.2-.3.5-.1.7l2 3.500c.1.2.4.3.6.2l2.500-1c.5.4 1.100.7 1.700 1l.4 2.600c0 .2.2.4.5.4h4c.2 0 .5-.2.5-.4l.4-2.600c.6-.3 1.200-.6 1.700-1l2.500 1c.2.1.5 0 .6-.2l2-3.500c.1-.2.1-.5-.1-.7z"/></svg>';
