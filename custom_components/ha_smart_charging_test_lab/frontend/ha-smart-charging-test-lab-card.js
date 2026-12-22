// Test Lab card: same dialogs as the product, connected to the simulation only.
import { HascBase, esc } from "/ha_smart_charging_test_lab_shared/hasc-base.js";

const GROUPS = ["simulation", "grid", "wallbox", "vehicle", "contactor"];
const LAB_ACTIONS = new Set(["step", "step_back", "run", "pause", "reset", "restart"]);

class HaSmartChargingTestLabCard extends HascBase {
  domain = "ha_smart_charging_test_lab";
  missingText = "lab_not_found";

  page() {
    return `<div class="bench"><div class="banner" role="note">${this.t("lab_banner")}</div>
      <div>${this.card()}${this.outputs()}</div><div>${this.transport()}${this.inputs()}${this.faults()}${this.forecastEditor()}</div></div>`;
  }
  label(key) { return this.t(`i_${key}`) === `i_${key}` ? key.replace("voltage_l", `${this.t("voltage_v").split(" ")[0]} L`).replace("current_l", `${this.t("current")} L`) : this.t(`i_${key}`); }

  transport() {
    const { view: v, t } = this, zone = { timeZone: v.timezone };
    const now = new Date(v.now);
    const local = `${now.toLocaleDateString("en-CA", zone)}T${now.toLocaleTimeString("en-GB", { ...zone, hour: "2-digit", minute: "2-digit" })}`;
    const option = (values, value, label) => values.map((x) => `<option value="${x}" ${x === value ? "selected" : ""}>${label(x)}</option>`).join("");
    const speeds = [...new Set([10, 60, 300, 900, 3600, v.speed])].sort((a, b) => a - b), steps = [...new Set([5, 10, 30, 60, 300, v.step_s])].sort((a, b) => a - b);
    return `<section class="card"><header><h2 class="num">${now.toLocaleString(this.lang, { ...zone, weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", second: "2-digit" })}</h2><span class="badge ${v.running ? "good" : ""}">${t(v.running ? "run" : "paused")}</span></header>
      <div class="row wrap"><button class="primary" data-act="${v.running ? "pause" : "run"}">${v.running ? `❚❚ ${t("pause")}` : `▶ ${t("run")}`}</button><button data-act="step" ${v.running ? "disabled" : ""}>${t("step")} +${v.step_s} s</button><button data-act="step_back" ${v.can_step_back ? "" : "disabled"}>${t("step_back")}</button>
        <button data-act="skip" data-s="3600">${t("forward")} 1 h</button><button data-act="skip" data-s="21600">${t("forward")} 6 h</button><button data-act="reset">${t("reset")}</button><button data-act="restart">${t("restart")}</button></div>
      <div class="grid"><div class="field"><label for="x-scenario">${t("scenario")}</label><select id="x-scenario" data-act="load_scenario" data-value="${esc(v.scenario)}">${v.scenarios.some((s) => s.key === v.scenario) ? "" : `<option value="${esc(v.scenario)}">Import</option>`}${v.scenarios.map((s) => `<option value="${esc(s.key)}">${esc(s.name)}</option>`).join("")}</select></div>
        <div class="field"><label for="x-speed">${t("speed")}</label><select id="x-speed" data-act="speed" data-value="${v.speed}">${option(speeds, v.speed, (x) => `${x}×`)}</select></div>
        <div class="field"><label for="x-step">${t("step_size")}</label><select id="x-step" data-act="step_size" data-value="${v.step_s}">${option(steps, v.step_s, (x) => `${x} s`)}</select></div></div>
      <details><summary>${t("jump")}</summary>${this.form("set_time", `t${v.scenario}`, `<div class="grid">${this.field("time", t("time"), this.input("time", "datetime-local", local, "required"))}${this.field("timezone", t("timezone"), this.input("timezone", "text", v.timezone, "required"))}</div>`, "apply")}</details>
      <div class="row wrap"><button data-open="scenario">${t("save_scenario")}</button><button data-act="export_scenario">${t("export_scenario")}</button><button data-act="import_file">${t("import_scenario")}</button><button data-act="export_log">${t("export_log")}</button>
        ${v.scenarios.find((s) => s.key === v.scenario)?.custom ? `<button class="danger" data-act="delete_scenario" data-id="${esc(v.scenario)}">${t("del")}</button>` : ""}</div></section>`;
  }

  control(key) {
    const { view: v, t } = this, s = v.input_specs[key], value = v.inputs[key];
    const follows = v.inputs.follow_profile && (key === "pv_w" || key === "house_w");
    const locked = (s.computed && v.inputs.closed_loop && !(key === "charger_state")) || follows;
    const attrs = `id="i-${key}" data-act="input" data-key="${key}" data-value="${esc(value)}" ${locked ? "disabled" : ""}`;
    if (typeof s.default === "boolean") return `<label class="check"><input type="checkbox" ${attrs} ${value ? "checked" : ""}><span>${this.label(key)}</span></label>`;
    const help = locked ? `<span class="muted">${t("computed")}</span>` : "";
    if (s.choices) return `<div class="field"><label for="i-${key}">${this.label(key)}</label><select ${attrs}>${s.choices.map((c) => `<option value="${c}" ${c === value ? "selected" : ""}>${["1", "3"].includes(c) ? t(`c_${c}`) : t(`o_${c}`)}</option>`).join("")}</select>${help}</div>`;
    return `<div class="field"><label for="i-${key}">${this.label(key)}</label><div class="unit"><input type="number" inputmode="decimal" min="${s.min}" max="${s.max}" step="any" value="${value}" ${attrs}><span>${s.unit || ""}</span></div>
      <input type="range" min="${s.min}" max="${s.max}" step="${s.step}" value="${value}" ${attrs.replace(`id="i-${key}"`, `aria-label="${this.label(key)}"`)}>${help}</div>`;
  }
  inputs() {
    const { view: v, t } = this;
    return `<section class="card"><h3>${t("inputs")}</h3>${GROUPS.map((g, i) => `<details ${i < 2 ? "open" : ""}><summary>${t(`g_${g}`)}</summary><div class="grid">${Object.keys(v.input_specs).filter((k) => v.input_specs[k].group === g).map((k) => this.control(k)).join("")}</div></details>`).join("")}</section>`;
  }
  faults() {
    const { view: v, t } = this;
    return `<section class="card"><details ${Object.keys(v.faults).length ? "open" : ""}><summary>${t("faults")} (${Object.keys(v.faults).length})</summary><div class="grid">${v.readings.map((key) => {
      const f = v.faults[key];
      return `<div class="field"><label for="q-${key}">${this.label(key)}</label><select id="q-${key}" data-act="fault" data-key="${key}" data-value="${f?.kind || "none"}">${["none", ...v.fault_kinds].map((k) => `<option value="${k}">${t(`o_${k}`)}</option>`).join("")}</select>${f?.kind === "stale" ? `<div class="unit"><input type="number" min="0" max="999999" value="${f.age_s}" data-act="fault_age" data-key="${key}" data-value="${f.age_s}" aria-label="${t("fault_age")}"><span>s</span></div>` : ""}</div>`;
    }).join("")}</div></details></section>`;
  }
  forecastEditor() {
    const { view: v, t } = this, f = v.sim_forecast, profile = f.mode === "profile";
    const key = `${v.scenario}-${f.mode}-${this.ui.fc || 0}`;
    const cell = (name, i, value) => `<input type="number" min="0" max="100000" step="any" name="${name}${i}" value="${value ?? ""}" aria-label="${name === "pv" ? "PV" : t("house")} ${i}:00">`;
    return `<section class="card"><details><summary>${t("g_forecast")}</summary>${profile ? "" : `<p class="note">${t("series_active")}</p>`}
      <form class="dlg" style="padding:0" data-form="profile" data-static="fc-${esc(key)}"><p class="muted">${t("hour")} · ${t("c_pv")} (W) · ${t("c_load")} (W)</p><div class="hours">${Array.from({ length: 24 }, (_, i) => `<div><span class="num muted">${i}</span>${cell("pv", i, f.pv?.[i] ?? 0)}${cell("load", i, f.load?.[i] ?? 0)}</div>`).join("")}</div><span class="err" data-err=""></span><div><button class="primary">${t("apply")}</button></div></form>
      <form class="dlg" style="padding:16px 0 0" data-form="series" data-static="series"><div class="field"><label for="series">${t("import_series")}</label><textarea id="series" name="series" rows="5" required></textarea><span class="muted">${t("series_hint")}</span></div><span class="err" data-err=""></span><div><button>${t("apply")}</button></div></form></details></section>`;
  }
  outputs() {
    const { view: v, t } = this, d = v.decision, p = d.plan;
    const row = (a, b) => `<tr><th scope="row">${a}</th><td class="num">${b}</td></tr>`;
    return `<section class="card"><h3>${t("outputs")}</h3><table>${row(t("controller"), t(`p_${v.phase.state}`))}${row(t("surplus"), this.watts(d.surplus_w))}${row(t("pv_share"), `${this.n(d.pv_share_pct)} %`)}${row(t("current"), `${d.current_a == null ? t("paused") : `${this.n(d.current_a)} A`}, ${d.charge_phases}P`)}${p ? row(t("soft_end"), this.time(p.soft_end)) + row(t("predicted"), this.time(d.endtime?.predicted_end || p.finish)) + row(t("pv_energy"), `${this.n(p.pv_kwh, 1)} kWh`) : ""}</table>
      ${this.chart()}<h3>${t("journal")}</h3>${this.journal()}
      <details><summary>${t("timeline")}</summary><div class="scroll">${[...v.log].reverse().map((e) => `<details><summary><span class="num">${new Date(e.ts).toLocaleTimeString(this.lang, { timeZone: v.timezone })}</span><span class="grow">${esc(this.shortReason(e.decision.reason))}${e.commands.length ? ` · ${e.commands.map((c) => t(`k_${c.type}`)).join(", ")}` : ""}</span></summary><pre style="font-size:.78rem;white-space:pre-wrap;overflow-wrap:anywhere">${esc(JSON.stringify(e, null, 1))}</pre></details>`).join("")}</div></details></section>`;
  }
  dlg_scenario() {
    return [this.t("save_scenario"), this.form("save_scenario", "s", this.field("name", this.t("name"), this.input("name", "text", "", 'required maxlength="60"')))];
  }

  async submit(form) {
    const kind = form.dataset.form;
    if (kind === "profile") {
      const read = (name) => Array.from({ length: 24 }, (_, i) => +form.querySelector(`[name="${name}${i}"]`).value || 0);
      return this.run("set_forecast", { mode: "profile", pv: read("pv"), load: read("load") }, form);
    }
    if (kind === "series") {
      const text = form.querySelector("textarea").value.trim();
      let points;
      try {
        points = /^[[{]/.test(text) ? JSON.parse(text) : text.split(/\r?\n/).filter((l) => /^\d/.test(l)).map((l) => { const [start, pv_w, load_w] = l.split(/[;,\t]/).map((x) => x.trim()); return { start, pv_w, load_w }; });
      } catch { form.querySelector(".err").textContent = this.t("invalid_json"); return; }
      if (await this.run("set_forecast", { mode: "series", points: points.points || points }, form)) this.toast(this.t("saved"));
      return;
    }
    if (kind === "set_time") return this.run("set_time", this.collect(form), form);
    return super.submit(form);
  }
  async act(name, el) {
    const { key } = el.dataset;
    if (LAB_ACTIONS.has(name)) return this.run(name, {});
    switch (name) {
      case "skip": return this.run("step", { steps: el.dataset.s / 60, step_s: 60 });
      case "speed": return this.view.running ? this.run("run", { speed: +el.value }) : this.keep({ speed: +el.value });
      case "step_size": return this.view.running ? this.run("run", { step_s: +el.value }) : this.keep({ step_s: +el.value });
      case "load_scenario": this.ui.fc = (this.ui.fc || 0) + 1; return this.run(name, { key: el.value });
      case "delete_scenario": if (this.confirm(el) && (await this.run(name, { key: el.dataset.id }))) await this.run("load_scenario", { key: "sunny" }); return;
      case "input": {
        const value = el.type === "checkbox" ? el.checked : el.nodeName === "SELECT" ? el.value : +el.value;
        el.blur();
        if (!(await this.run("set_inputs", { [key]: value }))) this.render();
        return;
      }
      case "fault": el.blur(); return this.run("set_fault", { key, kind: el.value, age_s: 3600 });
      case "fault_age": return this.run("set_fault", { key, kind: "stale", age_s: +el.value });
      case "export_scenario": case "export_log": return this.download(name, await this.run(name, {}));
      case "import_file": return this.importFile();
      default: return super.act(name, el);
    }
  }
  // Speed and step size are stored by the backend, also while paused.
  async keep(data) { if (await this.run("run", data)) await this.run("pause", {}); }
  download(name, data) {
    if (!data) return;
    const link = document.createElement("a");
    link.href = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: "application/json" }));
    link.download = `smart-charging-${name === "export_log" ? "protokoll" : "szenario"}.json`;
    link.click();
    URL.revokeObjectURL(link.href);
  }
  importFile() {
    const input = Object.assign(document.createElement("input"), { type: "file", accept: "application/json,.json" });
    input.addEventListener("change", async () => {
      try {
        this.ui.fc = (this.ui.fc || 0) + 1;
        await this.run("import_scenario", { scenario: JSON.parse(await input.files[0].text()) });
      } catch { this.toast(this.t("invalid_json")); }
    });
    input.click();
  }
}
customElements.define("ha-smart-charging-test-lab-card", HaSmartChargingTestLabCard);
window.customCards = window.customCards || [];
window.customCards.push({ type: "ha-smart-charging-test-lab-card", name: "HA Smart Charging Test Lab", description: "Simulation ohne Hardwaresteuerung" });
