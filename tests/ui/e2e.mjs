// End-to-end: real Home Assistant, real adapter and sink, virtual wallbox (about a minute).
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { chromium } from "playwright-core";
import { login } from "../../docker/setup.mjs";

const BASE = "http://localhost:8123", D = "ha_smart_charging";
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
  while (!(await check())) { if (Date.now() - start > seconds * 1000) throw new Error(`timeout: ${what}`); await sleep(500); }
  console.log(`ok   ${what} (${Math.round((Date.now() - start) / 1000)} s)`);
}
const entry = (await api("/api/config/config_entries/entry")).find((e) => e.domain === D);
let flow = await api("/api/config/config_entries/options/flow", { handler: entry.entry_id });
flow = await api(`/api/config/config_entries/options/flow/${flow.flow_id}`, { next_step_id: "contactor" });
await api(`/api/config/config_entries/options/flow/${flow.flow_id}`, { contactor_switch: "input_boolean.mock_contactor", contactor_feedback: "binary_sensor.mock_schuetz_rueckmeldung", contactor_interlock: "input_boolean.mock_interlock" });
await sleep(1500);
await call("input_number", "set_value", { entity_id: "input_number.mock_pv", value: 7000 });
for (const scope of ["control", "phase"]) await call(D, "revoke_commissioning", { scope });
await call("input_boolean", "turn_on", { entity_id: "input_boolean.mock_contactor" });
await settings({ start_delay_s: 10, stop_delay_s: 10, smoothing_s: 0, phase_settle_s: 10, min_command_interval_s: 5, phase_min_interval_s: 300, phase_mode: "auto" });
await call(D, "set_mode", { mode: "smart" });

const tokens = { ...token, hassUrl: BASE, clientId: `${BASE}/`, expires: Date.now() + 1.5e6 };
const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL || "chrome" });
const context = await browser.newContext({ viewport: { width: 1100, height: 900 }, colorScheme: "dark", locale: "de-DE" });
await context.addInitScript((t) => { localStorage.hassTokens = JSON.stringify(t); }, tokens);
const page = await context.newPage();
await page.goto(`${BASE}/smart-charging/laden`);
const card = page.locator("ha-smart-charging-card");
await card.locator('.actions [data-open="settings"]').click();
const control = card.locator('input[data-act="set_control"]');
assert.equal(await control.isDisabled(), true);
assert.equal(await state("input_boolean.mock_enable"), "off");
for (const [form, texts] of [["confirm_control_commissioning", {}], ["confirm_phase_commissioning", { manufacturer_approval: "Mock", interlock_description: "Mock", contactor_type: "Mock" }]]) {
  await card.locator(`details:has(form[data-form="${form}"]) > summary`).click();
  const f = card.locator(`form[data-form="${form}"]`);
  for (const [k, v] of Object.entries({ person: "Automatischer Test", reference: "Virtuelle Wallbox", ...texts })) await f.locator(`[name="${k}"]`).fill(v);
  for (const box of await f.locator("input[type=checkbox]").all()) await box.check();
  await f.locator("button.primary").click();
  await f.waitFor({ state: "detached" });
}
await control.check();
console.log("ok   commissioning through the card");
await page.keyboard.press("Escape");
const target = async (n) => Number(await state("input_number.mock_current")) === n && (await state("input_boolean.mock_enable")) === "on";
await until("PV charging with 9 A on three phases", () => target(9)); // (7000-400-200)/690
await settings({ phase_mode: "1" });
await until("contactor switched to one phase", async () => (await state("binary_sensor.mock_schuetz_rueckmeldung")) === "off", 360); // a recent run still enforces the 5 min pause
await until("charging resumed with 16 A on one phase", () => target(16), 60);
await card.locator(".badge.good", { hasText: "Steuert" }).waitFor();
assert.equal(await state("binary_sensor.garage_virtuell_problem"), "off");
await browser.close();

execFileSync("docker", ["restart", "ha-smart-charging-test"]);
await until("Home Assistant restarted", async () => { try { return (await state("select.garage_virtuell_betriebsart")) === "smart"; } catch { return false; } }, 60);
await until("charging continues after the restart", () => target(16), 40);
await call("input_number", "set_value", { entity_id: "input_number.mock_pv", value: 0 });
await until("charging stops without sun", async () => (await state("input_boolean.mock_enable")) === "off");
await call("input_number", "set_value", { entity_id: "input_number.mock_pv", value: 7000 });
await settings({ start_delay_s: 120, stop_delay_s: 180, smoothing_s: 30, phase_settle_s: 30, min_command_interval_s: 30, phase_min_interval_s: 900, phase_mode: "auto" });
