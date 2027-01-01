// Start with tests/ui/run.sh e2e.mjs, which puts the instance back afterwards.
// End-to-end: real Home Assistant, real adapter and sink, virtual wallbox (about a minute).
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { chromium } from "playwright-core";
import { login } from "../../docker/setup.mjs";

const BASE = process.env.HA_URL || "http://localhost:8123", D = "ha_smart_charging";
let token = await login();
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const api = async (path, body) => {
  const r = await fetch(BASE + path, { method: body ? "POST" : "GET", headers: { Authorization: `Bearer ${token.access_token}`, "Content-Type": "application/json" }, body: body && JSON.stringify(body) });
  if (!r.ok) throw new Error(`${path} ${r.status} ${await r.text()}`);
  return r.json();
};
const call = (domain, service, data = {}) => api(`/api/services/${domain}/${service}`, data);
const state = async (id) => (await api(`/api/states/${id}`)).state;
const settings = (s) => call(D, "update_settings", { settings: s });
async function until(what, check, seconds = 45) {
  const start = Date.now();
  while (!(await check())) { if (Date.now() - start > seconds * 1000) {
    console.log(await card.evaluate(({ view: v }) => JSON.stringify({ now: v.now, decision: { ...v.decision, plan: v.decision.plan?.status }, phase: v.phase, release: v.release, slots: v.forecast.slots.slice(0, 5), pv: v.measured.pv_w, grid: v.measured.grid_w }, null, 1)));
    throw new Error(`timeout: ${what}`);
  } await sleep(500); }
  console.log(`ok   ${what} (${Math.round((Date.now() - start) / 1000)} s)`);
}
const entry = (await api("/api/config/config_entries/entry")).find((e) => e.domain === D);
async function mapContactor(extra = {}) {
  const flow = await api("/api/config/config_entries/options/flow", { handler: entry.entry_id });
  await api(`/api/config/config_entries/options/flow/${flow.flow_id}`, { next_step_id: "contactor" });
  await api(`/api/config/config_entries/options/flow/${flow.flow_id}`, { contactor_switch: "input_boolean.mock_contactor", ...extra });
}
await mapContactor(); // contact and interlock are optional: the whole run uses the voltages
await sleep(1500);
await call("input_number", "set_value", { entity_id: "input_number.mock_house", value: 400 });
await call("input_number", "set_value", { entity_id: "input_number.mock_soc", value: 45 });
await call("input_number", "set_value", { entity_id: "input_number.mock_pv", value: 7000 });
await call(D, "acknowledge_fault", { inspected: true }).catch(() => {}); // only present after an interrupted run
for (const scope of ["control", "phase"]) await call(D, "revoke_commissioning", { scope });
await call("input_boolean", "turn_on", { entity_id: "input_boolean.mock_contactor" });
await settings({ start_delay_s: 10, stop_delay_s: 10, smoothing_s: 0, phase_settle_s: 10, min_command_interval_s: 5, phase_min_interval_s: 300, phase_idle_delay_s: 30, pv_share_pct: 100, auto_pv_share: false, phase_mode: "auto" });
await call(D, "set_continuous", { value: "off" });
await call(D, "set_limit", { limit_soc: 100 });
await call(D, "set_mode", { mode: "smart" });

const tokens = { ...token, hassUrl: BASE, clientId: `${BASE}/`, expires: Date.now() + 1.5e6 };
const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL || "chrome" });
const context = await browser.newContext({ viewport: { width: 1100, height: 900 }, colorScheme: "dark", locale: "de-DE" });
await context.addInitScript((t) => { localStorage.hassTokens = JSON.stringify(t); }, tokens);
const page = await context.newPage();
await page.goto(`${BASE}/smart-charging/laden`);
const card = page.locator("ha-smart-charging-card");
await card.locator(".stats").waitFor();
await card.evaluate(async (host) => { for (const { id } of host.view.plans) await host.send("delete_plan", { id }); });
const shot = (name) => page.screenshot({ path: `tests/ui/output/${name}.png` });
await shot("activate-card");
await card.locator('#inactive [data-act="setup"]').click();
assert.equal(await card.locator("#control").count(), 0);
await card.locator('form[data-form="activate_control"]').waitFor(); await shot("activate-dialog");
assert.equal(await state("input_boolean.mock_enable"), "off");
// manual operation: real commands before the control is activated
await call(D, "set_mode", { mode: "off" });
const manual = card.locator("#manual"), press = (act) => manual.locator(`[data-act="${act}"]`).click();
await press("start_manual");
await manual.locator("#manual-current").selectOption("10");
await until("manual current without charging", async () => Number(await state("input_number.mock_current")) === 10 && (await state("input_boolean.mock_enable")) === "off");
// both positions are tested by hand; without that the button stays disabled
const activatePhases = card.locator('[data-act="activate_phase_switching"]');
assert(await activatePhases.isDisabled());
const position = async (on) => (await state("binary_sensor.mock_schuetz_rueckmeldung")) === (on ? "on" : "off");
for (const [phases, label] of [[1, "1-phasig"], [3, "3-phasig"]]) {
  await manual.locator(`[data-act="manual_phases"][data-phases="${phases}"]`).click();
  await until(`${label} tested by hand`, async () => (await position(phases === 3)) && (await card.locator("#phase-release li", { hasText: `✓ ${label} getestet` }).count()) === 1, 130);
}
await card.locator("#phase-release").scrollIntoViewIfNeeded(); await shot("phase-tested");
await press("manual_enable");
await until("manual charging", async () => (await state("input_boolean.mock_enable")) === "on");
await manual.locator("tr", { hasText: "Ladefreigabe" }).getByText("bestätigt").waitFor();
await manual.scrollIntoViewIfNeeded(); await shot("manual-active");
await press("end_manual");
await until("manual operation stops charging and ends", async () => (await state("input_boolean.mock_enable")) === "off" && (await manual.locator('[data-act="start_manual"]').count()) === 1);
await call(D, "set_mode", { mode: "smart" });
const release = card.locator("#phase-release");
await mapContactor({ contactor_feedback: "binary_sensor.mock_schuetz_rueckmeldung", contactor_interlock: "input_boolean.mock_interlock" });
await until("another mapping needs a new test", async () => (await release.locator("li", { hasText: "noch nicht getestet" }).count()) === 2 && (await release.getByText("Verriegelung muss jeden Wechsel freigeben").count()) === 1 && (await activatePhases.isDisabled()));
await mapContactor();
await until("without a contact the voltages count", async () => (await release.getByText("aus den Spannungen L2 und L3").count()) > 0 && (await release.getByText("keine elektrische Verriegelung zugeordnet").count()) > 0);
await until("the test counts again for the tested mapping", () => activatePhases.isEnabled());
await activatePhases.click();
await release.locator('[data-scope="phase"]').waitFor();
const checks = card.locator('form[data-form="activate_control"]');
for (const box of await checks.locator("input[type=checkbox]").all()) await box.check();
await checks.locator("button.primary").click();
await checks.waitFor({ state: "detached" });
await card.locator("#control", { hasText: "Regelung ausschalten" }).click();
await card.locator("#control", { hasText: "Wirklich ausschalten?" }).click(); // one click is not enough
await card.locator("#control", { hasText: "Regelung aktivieren" }).click();
await card.locator("#control", { hasText: "Regelung ausschalten" }).waitFor();
await shot("activate-done");
assert.equal(await card.locator("#inactive").count(), 0);
console.log("ok   commissioning through the card");
await page.keyboard.press("Escape");
const target = async (n) => Number(await state("input_number.mock_current")) === n && (await state("input_boolean.mock_enable")) === "on";
await until("PV charging with 9 A on three phases", () => target(9)); // (7000-400-200)/690
const contactor = async (on) => (await state("binary_sensor.mock_schuetz_rueckmeldung")) === (on ? "on" : "off");
await call(D, "set_mode", { mode: "off" });
await until("back to one phase after charging", () => contactor(false), 100); // 30 s, at least 60 s after a change
assert.equal(await state("input_boolean.mock_enable"), "off");
await settings({ phase_mode: "1" });
await call(D, "set_mode", { mode: "smart" });
await until("charging with 16 A on one phase", () => target(16), 60);
await card.locator("#state.good", { hasText: "Lädt" }).waitFor();
assert.equal(await state("binary_sensor.garage_virtuell_problem"), "off");
const charged = async () => ({ pv: Number(await state("sensor.garage_virtuell_geladen_aus_pv")), grid: Number(await state("sensor.garage_virtuell_geladen_aus_dem_netz")) });
await until("energy from PV is counted", async () => (await charged()).pv > 0.02);
const sunny = await charged();

execFileSync("docker", ["restart", process.env.HA_CONTAINER || "ha-smart-charging-test"]);
await until("Home Assistant restarted", async () => { try { return (await state("select.garage_virtuell_betriebsart")) === "smart"; } catch { return false; } }, 60);
await until("charging continues after the restart", () => target(16), 40);
const reload = () => api(`/api/config/config_entries/entry/${entry.entry_id}/reload`, {});
const enabledSince = async () => (await api("/api/states/input_boolean.mock_enable")).last_changed;
const since = await enabledSince();
await reload();
await sleep(15000);
assert(await target(16)); assert.equal(await enabledSince(), since, "charging was interrupted by the reload");
console.log("ok   charging goes on without a break during a reload");
await call("input_number", "set_value", { entity_id: "input_number.mock_pv", value: 0 });
await until("charging stops without sun", async () => (await state("input_boolean.mock_enable")) === "off");
await call("input_number", "set_value", { entity_id: "input_number.mock_pv", value: 500 });
await call("select", "select_option", { entity_id: "select.garage_virtuell_dauerhaft_laden_smart", option: "once" });
await until("continuous charging at 6 A with little sun", () => target(6));
await until("the open card follows after the restart", () => card.evaluate((host) => host.view.continuous === "once" && host.view.flow.import_w > 1000 && host.view.flow.pv_w === 500 && !host.view.forecast.pv_problem), 90);
await page.waitForTimeout(1000);
await page.screenshot({ path: "tests/ui/output/e2e-continuous.png" });
await call("input_boolean", "turn_off", { entity_id: "input_boolean.mock_plugged" });
await until("continuous charging ends when unplugged", async () => (await state("select.garage_virtuell_dauerhaft_laden_smart")) === "off" && (await state("input_boolean.mock_enable")) === "off");
await call(D, "set_mode", { mode: "off" });
await call("input_boolean", "turn_on", { entity_id: "input_boolean.mock_plugged" });
// phases: 3P before the start, back to 1P shortly after the end
await settings({ phase_mode: "auto" });
const early = [];
const watch = setInterval(async () => { if ((await state("input_boolean.mock_enable")) === "on" && (await contactor(false))) early.push(Date.now()); }, 700);
await call(D, "set_mode", { mode: "fast" });
await until("a countdown runs during the change", () => card.evaluate((host) => host.view.timers.some((x) => x.code.startsWith("phase_")) && host.shadowRoot.querySelectorAll("#timers [data-until]").length > 0), 60);
await until("the contactor is being switched", () => card.evaluate((host) => ["switch_contactor", "verify_contactor", "settle"].includes(host.view?.phase.state)), 60);
await reload();
assert.equal(await state("binary_sensor.garage_virtuell_problem"), "off", "locked by the reload");
console.log("ok   reload finishes the phase change first");
await until("fast charging starts on three phases", async () => (await contactor(true)) && (await target(16)), 90);
clearInterval(watch);
assert.deepEqual(early, [], "charged on one phase before switching");
// phase change by hand while charging, one minute after the last one
await card.locator('header [data-open="settings"]').click(); await card.locator('[data-tab="setup"]').click();
await press("start_manual");
await manual.locator('[data-act="manual_phases"][data-phases="1"]').click();
await until("manual change to one phase, charging goes on", async () => (await contactor(false)) && (await target(16)), 130);
await manual.scrollIntoViewIfNeeded(); await shot("manual-phases");
await press("end_manual");
await page.keyboard.press("Escape");
await until("the control takes over again", async () => (await contactor(true)) && (await target(16)), 150);
const mixed = await charged(); // charged with too little sun in between
assert(mixed.pv >= sunny.pv && mixed.grid > sunny.grid + 0.02, `charged energy: ${JSON.stringify([sunny, mixed])}`);
console.log("ok   energy from the grid is counted, both kept after the restart");
// only shortly on fast: a mode chosen by the user does not wait for the long pauses (5 min here)
await call("select", "select_option", { entity_id: "select.garage_virtuell_dauerhaft_laden_smart", option: "once" });
await call(D, "set_mode", { mode: "smart" });
await until("back to one phase soon after leaving fast", async () => (await contactor(false)) && (await target(6)), 150);
await card.locator('#limit-forecast [data-act="limit_menu"]').click();
const eta = await card.evaluate((host) => host.view.limit_forecast);
assert(eta.basis === "continuous" && eta.at && eta.floor_w > 1000 && eta.floor_w < 1500, JSON.stringify(eta));
await card.locator("#limit-forecast td [data-until]", { hasText: /^\d+ h \d+ min$/ }).waitFor();
await card.locator("#limit-forecast").scrollIntoViewIfNeeded(); await shot("limit-forecast");
console.log(`ok   time of the charge limit: ${eta.at}, ${eta.need_kwh} kWh`);
await browser.close();
await call("input_number", "set_value", { entity_id: "input_number.mock_pv", value: 7000 });
await settings({ start_delay_s: 120, stop_delay_s: 180, smoothing_s: 30, phase_settle_s: 30, min_command_interval_s: 30, phase_min_interval_s: 900, phase_idle_delay_s: 120, phase_mode: "auto" });
