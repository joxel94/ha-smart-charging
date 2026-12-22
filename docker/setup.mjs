// Sets up the local Docker test instance. Safe to run repeatedly.
// Usage: node docker/setup.mjs            (http://localhost:8123 only)
import { randomBytes } from "node:crypto";
import { existsSync, readFileSync, writeFileSync } from "node:fs";

const URL_ = "http://localhost:8123";
const userFile = new URL("./test-user.json", import.meta.url); // local only, not in git
if (!existsSync(userFile)) writeFileSync(userFile, JSON.stringify({ name: "Test", username: "test", password: randomBytes(12).toString("hex") }));
const user = JSON.parse(readFileSync(userFile));
const clientId = `${URL_}/`;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function api(path, body, token, method = body ? "POST" : "GET") {
  const form = body instanceof URLSearchParams;
  const response = await fetch(URL_ + path, {
    method, body: body && !form ? JSON.stringify(body) : body,
    headers: { ...(form ? {} : { "Content-Type": "application/json" }), ...(token ? { Authorization: `Bearer ${token}` } : {}) },
  });
  const text = await response.text();
  if (!response.ok) throw new Error(`${path}: ${response.status} ${text}`);
  return text ? JSON.parse(text) : null;
}

export async function login() {
  const flow = await api("/auth/login_flow", { client_id: clientId, handler: ["homeassistant", null], redirect_uri: clientId });
  const done = await api(`/auth/login_flow/${flow.flow_id}`, { client_id: clientId, username: user.username, password: user.password });
  return exchange(done.result);
}
const exchange = async (code) =>
  api("/auth/token", new URLSearchParams({ client_id: clientId, grant_type: "authorization_code", code }));

async function flow(token, handler, ...steps) {
  const entries = await api("/api/config/config_entries/entry", null, token);
  if (entries.some((e) => e.domain === handler)) return console.log(`${handler}: already set up`);
  let result = await api("/api/config/config_entries/flow", { handler, show_advanced_options: false }, token);
  for (const data of steps) result = await api(`/api/config/config_entries/flow/${result.flow_id}`, data, token);
  if (result.type !== "create_entry") throw new Error(JSON.stringify(result));
  console.log(`${handler}: created`);
}

async function main() {
  for (let i = 0; ; i++) {
    try { await fetch(`${URL_}/manifest.json`); break; } catch (e) { if (i > 45) throw e; await sleep(1000); }
  }
  const steps = await api("/api/onboarding").catch(() => []);
  const open = (name) => steps.some((s) => s.step === name && !s.done);
  let token;
  if (open("user")) {
    const { auth_code } = await api("/api/onboarding/users", { ...user, client_id: clientId, language: "de" });
    token = (await exchange(auth_code)).access_token;
  } else token = (await login()).access_token;
  // analytics is only marked as seen, nothing gets enabled
  for (const step of ["core_config", "analytics"]) if (open(step)) await api(`/api/onboarding/${step}`, {}, token);
  if (open("integration")) await api("/api/onboarding/integration", { client_id: clientId, redirect_uri: clientId }, token);

  const call = (domain, service, data) => api(`/api/services/${domain}/${service}`, data, token);
  const helper = (id, value) => call("input_number", "set_value", { entity_id: `input_number.${id}`, value });
  const sensor = (name) => `sensor.mock_${name}`;
  const fresh = !(await api("/api/config/config_entries/entry", null, token)).some((e) => e.domain === "ha_smart_charging");
  await flow(token, "ha_smart_charging",
    { name: "Garage (virtuell)", adapter: "generic" },
    { charger_enable: "input_boolean.mock_enable", charger_current: "input_number.mock_current", charger_state: sensor("wallbox_status"),
      charger_power: sensor("wallbox_leistung"), session_energy: "input_number.mock_session",
      voltage_l1: sensor("spannung_l1"), voltage_l2: sensor("spannung_l2"), voltage_l3: sensor("spannung_l3"),
      current_l1: sensor("strom_l1"), current_l2: sensor("strom_l2"), current_l3: sensor("strom_l3") },
    { grid_power: sensor("netzleistung"), pv_power: ["input_number.mock_pv"], house_power: "input_number.mock_house" },
    { pv_entity: sensor("pv_prognose"), pv_unit: "W", load_entity: sensor("verbrauchsprognose"), load_unit: "W" });
  await flow(token, "ha_smart_charging_test_lab", {});
  if (fresh) {
    await helper("mock_pv", 7000); await helper("mock_house", 400); await helper("mock_soc", 42); await helper("mock_current", 6);
    await call("input_boolean", "turn_on", { entity_id: ["input_boolean.mock_plugged", "input_boolean.mock_contactor", "input_boolean.mock_interlock"] });
    await call("ha_smart_charging", "save_vehicle", { name: "Elektroauto", capacity_kwh: 60, soc_entity: "input_number.mock_soc" });
    await call("ha_smart_charging", "save_vehicle", { name: "Stadtauto", capacity_kwh: 36, phases: 1, max_power_w: 3700 });
    await call("ha_smart_charging", "set_mode", { mode: "smart" });
  }
  console.log(`Ready: ${URL_} (user and password: docker/test-user.json)`);
}
if (process.argv[1]?.endsWith("setup.mjs")) await main();
