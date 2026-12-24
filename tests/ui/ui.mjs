// Browser checks against the running Docker instance. Start with tests/ui/run.sh ui.mjs,
// which puts plans and settings of the instance back afterwards.
// Uses the installed Chrome; screenshots go to tests/ui/output.
import { mkdirSync } from "node:fs";
import assert from "node:assert/strict";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright-core";
import { login } from "../../docker/setup.mjs";

const BASE = process.env.HA_URL || "http://localhost:8123", OUT = new URL("./output/", import.meta.url);
mkdirSync(OUT, { recursive: true });
const shot = (page, name) => page.screenshot({ path: decodeURIComponent(new URL(`${name}.png`, OUT).pathname.slice(process.platform === "win32" ? 1 : 0)) });
const token = await login();
const tokens = { ...token, hassUrl: BASE, clientId: `${BASE}/`, expires: Date.now() + token.expires_in * 1000 };
const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL || "chrome" });

async function open(path, width, height, scheme, problems, prepare) {
  const context = await browser.newContext({ viewport: { width, height }, colorScheme: scheme, locale: "de-DE", hasTouch: width < 500 });
  await context.addInitScript((t) => { localStorage.hassTokens = JSON.stringify(t); }, tokens);
  const page = await context.newPage();
  page.setDefaultTimeout(12000);
  page.on("pageerror", (e) => { if (!/ServiceWorker/.test(e.message)) problems.push(e.message); });
  page.on("console", (m) => { if (m.type() === "error" && /hasc|smart-charging/.test(m.text() + m.location().url) && !/sw-modern/.test(m.text())) problems.push(m.text()); });
  await prepare?.(page);
  await page.goto(BASE + path);
  const card = page.locator("ha-smart-charging-card");
  await card.locator("#main .stats").waitFor();
  return { page, card, context };
}
// Nothing may stick out of the card or dialog, and targets must be large enough.
async function layout(card, name) {
  let bad;
  for (let i = 0; i < 12; i++) { // the page may still be rearranging after a resize
    if (!(bad = await measure(card)).length) return;
    await new Promise((r) => setTimeout(r, 250));
  }
  assert.deepEqual(bad, [], `${name}: layout`);
}
async function measure(card) {
  return card.evaluate((host) => {
    const root = host.shadowRoot, dialog = root.querySelector("dialog"), area = dialog.open ? dialog : root.getElementById("main");
    const limit = area.getBoundingClientRect(), out = [];
    if (area.scrollWidth > area.clientWidth + 1) out.push(`scrollWidth ${area.scrollWidth} > ${area.clientWidth}`);
    for (const el of area.querySelectorAll("*")) {
      const r = el.getBoundingClientRect();
      if (!r.width || el.closest("svg") || el.closest("option")) continue;
      if (r.right > limit.right + 1 || r.left < limit.left - 1) out.push(`outside: ${el.nodeName} ${el.className} ${el.textContent.slice(0, 30)}`);
      if (el.matches("button,select") && r.height < 43) out.push(`small: ${el.textContent.slice(0, 30)} ${r.height}`);
      if (el.matches("button") && el.scrollWidth > el.clientWidth + 1) out.push(`cut: ${el.textContent}`);
      if (el.matches("input:not([type=hidden]),select,button") && !(el.labels?.length || el.ariaLabel || el.textContent.trim())) out.push(`no label: ${el.name}`);
    }
    if (/undefined|NaN(?!<)|\[object/.test(area.innerText.replace(/NaN$/gm, ""))) out.push(`text: ${area.innerText.match(/.*(undefined|\[object|NaN).*/)?.[0]}`);
    return out;
  });
}
const close = (card) => card.locator('dialog [data-act="close"]').click();

const parts = {
  // The first visit must work without a refresh, whatever the browser still has in its cache.
  async loading(problems) {
    const path = "/smart-charging/laden", old = "/ha_smart_charging_static/0123456789ab/";
    // The start page of an earlier version: Home Assistant loads its extra modules with this hook.
    const cachedStart = (page) => page.addInitScript((url) => {
      Object.defineProperty(window, "__haLoadExtraModules", {
        get: () => () => { import(url).catch(() => {}); }, set: () => {},
      });
    }, `${old}ha-smart-charging-card.js`);
    const cases = {
      "old file is gone": async (page) => {
        await cachedStart(page);
        await page.route(`**${old}*`, (route) => route.fulfill({ status: 404, body: "" }));
      },
      "old version from the cache": async (page) => {
        await cachedStart(page);
        await page.route(`**${old}*`, (route) => route.fulfill({
          contentType: "text/javascript", path: fileURLToPath(new URL(`../../custom_components/ha_smart_charging/frontend/${route.request().url().split("/").pop()}`, import.meta.url)) }));
      },
      "slow connection": (page) => page.route("**/ha_smart_charging_static/**", async (route) => {
        await new Promise((r) => setTimeout(r, 2500));
        await route.continue();
      }),
    };
    await Promise.all(Object.entries(cases).map(async ([name, prepare]) => {
      const found = [];
      let asked = false;
      const { page, context } = await open(path, 1000, 900, "dark", found, async (p) => {
        p.on("request", (r) => { asked ||= r.url().includes(old); });
        await prepare(p);
      });
      assert.equal(asked, name.startsWith("old"), `${name}: old file requested`);
      assert.equal(await page.locator("hui-error-card").count(), 0, name);
      problems.push(...found.filter((p) => !/404/.test(p)).map((p) => `${name}: ${p}`));
      await context.close();
    }));
  },
  async looks(problems) {
    await Promise.all([["desktop-dark", 1280, 1000, "dark"], ["desktop-light", 1280, 1000, "light"], ["phone-dark", 390, 844, "dark"], ["narrow-light", 320, 700, "light"]].map(async ([name, w, h, scheme]) => {
      const { page, card, context } = await open("/smart-charging/laden", w, h, scheme, problems);
      // after a restart the forecast arrives within a minute; without it the check would skip the chart
      await card.evaluate(async (host) => {
        for (let i = 0; !host.view?.forecast || host.view.forecast.pv_problem || host.view.forecast.load_problem; i++) {
          if (i > 180) throw new Error("no forecast in the test instance");
          await new Promise((r) => setTimeout(r, 500));
        }
      });
      await page.waitForTimeout(800);
      await layout(card, name); await shot(page, `${name}-card`);
      // countdowns and the time of the charge limit, with the longest texts at once
      await card.evaluate((host) => {
        const at = (s) => new Date(+new Date(host.view.now) + s * 1000).toISOString();
        host.ui.limitOpen = true;
        host.received = performance.now();
        host.view.timers = [["ack", 25, true, { command: "set_current" }], ["phase_verify", 55, true], ["phase_change", 290, false, { phases: 1 }], ["phase_pause", 850], ["grid_start", 40000]].map(([code, s, latest = false, extra = {}]) => ({ code, at: at(s), since: at(-60), latest, ...extra }));
        host.view.limit_forecast = { limit_soc: 80, need_kwh: 12.4, basis: "continuous", at: at(31000), until: at(259200), soc_end: null, pv_kwh: 2.1, grid_kwh: 10.3, floor_w: 1380, problem: "no_forecast" };
        host.render();
      });
      assert.deepEqual(await measure(card), [], `${name}: timers`);
      // two timers on the card, the others under "why"
      assert.equal(await card.locator("#timers li").count(), 2);
      await card.locator("#timers .more", { hasText: "3 weitere Timer" }).waitFor();
      const first = card.locator("#timers b").first(), before = await first.innerText();
      assert.match(before, /^2\d s$/);
      await page.waitForFunction(([host, text]) => host.shadowRoot.querySelector("#timers b").textContent !== text, [await card.elementHandle(), before], { timeout: 3000 });
      await card.locator("#limit-forecast").scrollIntoViewIfNeeded(); await shot(page, `${name}-timers`);
      await card.evaluate((host) => { host.ui.limitOpen = false; });
      // charged energy by origin: collapsed at first, then four rows that add up
      const energy = card.locator("#energy"), toggle = energy.locator("button");
      assert.equal(await energy.locator("table").count(), 0);
      await toggle.click();
      await energy.locator("tbody tr", { hasText: "Insgesamt" }).waitFor();
      const totals = await card.evaluate((host) => host.view.energy);
      for (const [label, part] of [["Heute", totals.day], ["Dieser Monat", totals.month], ["Insgesamt", totals.total]])
        assert.equal((await energy.locator("tr", { hasText: label }).locator("td").first().innerText()).trim(), part.pv.toFixed(1).replace(".", ","), label);
      await layout(card, `${name}: energy`); await energy.scrollIntoViewIfNeeded(); await shot(page, `${name}-energy`);
      await toggle.click();
      await energy.locator("table").waitFor({ state: "detached" });
      await card.locator('.actions [data-open="plan"]').click();
      await card.locator("#plan-preview .mark").first().waitFor(); await close(card);
      // the reason is visible without scrolling
      await card.evaluate((host) => window.scrollTo(0, 0) ?? host.scrollIntoView({ block: "start" }));
      const reason = await card.locator("#status p").first().boundingBox();
      assert(reason.y + reason.height < h, `${name}: reason at ${reason.y}`);
      for (const dialog of ["plan", "why", "commands", "settings"]) {
        if (dialog === "commands") await card.locator('.actions [data-open="why"]').click();
        await card.locator(dialog === "settings" ? 'header [data-open="settings"]' : dialog === "commands" ? 'dialog [data-open="commands"]' : `.actions [data-open="${dialog}"]`).click();
        await card.locator("dialog[open] h2").waitFor();
        await layout(card, `${name}-${dialog}`); await shot(page, `${name}-${dialog}`);
        if (dialog === "settings") for (const tab of ["smart", "planning", "vehicles", "forecast", "setup", "diagnostics", "chargepoint"]) {
          await card.locator(`[data-tab="${tab}"]`).click();
          for (const more of await card.locator("form details > summary").all()) await more.click();
          await layout(card, `${name}-${tab}`); await shot(page, `${name}-settings-${tab}`);
        }
        await close(card);
      }
      await context.close();
    }));
  },
  async flows(problems) {
    const { page, card, context } = await open("/smart-charging/laden", 1100, 900, "dark", problems);
    await card.evaluate(async (host) => {
      for (const plan of host.view.plans) await host.send("delete_plan", { id: plan.id });
      await host.send("update_settings", { settings: { pv_share_pct: 100, auto_pv_share: false } });
      await host.send("set_continuous", { value: "off" });
      await host.send("set_limit", { limit_soc: 100 });
    });
    const pressed = (mode) => card.locator(`[data-mode="${mode}"][aria-pressed="true"]`).waitFor();
    await card.locator('[data-mode="off"]').click(); await pressed("off");
    await card.locator('[data-mode="smart"]').click(); await pressed("smart");
    // plan: validation, create, edit, delete
    await card.locator('.actions [data-open="plan"]').click();
    const host = await card.elementHandle(), row = (n) => card.locator(".pl").nth(n);
    const stored = (check) => page.waitForFunction(([el, src]) => new Function("plans", `return ${src}`)(el.view.plans), [host, check]);
    // the single plan is always there; its preview works before it is switched on
    await card.locator("#plan-preview").waitFor();
    assert.equal(await card.locator(".pl").count(), 1);
    await row(0).locator('[data-act="plan_goal"]').selectOption("90");
    await stored("plans.length === 1 && plans[0].target_soc === 90 && !plans[0].enabled");
    await card.locator("#plan-preview h3", { hasText: "90 % bis" }).waitFor();
    // today with a time that has passed: explained, plan stays off
    const past = await card.evaluate((host) => host.localDate(0));
    await row(0).locator('[data-act="plan_date"]').selectOption(past);
    await row(0).locator('[data-act="plan_time"]').fill("00:00");
    await row(0).locator('[data-act="plan_on"]').check();
    await row(0).locator(".err", { hasText: "Vergangenheit" }).waitFor();
    await stored("plans.length === 1 && !plans[0].enabled");
    // repeating plan: add, weekdays, time, switch on
    await card.locator('[data-act="add_plan"]').click();
    await stored("plans.length === 2 && plans[1].weekdays.length === 5 && !plans[1].enabled");
    await row(1).locator('[data-act="plan_days"]').click();
    for (const i of [5, 6]) await row(1).locator(`label:has([data-day="${i}"])`).click();
    await row(1).locator(".pick", { hasText: "Täglich" }).waitFor();
    await layout(card, "flow-plan-days"); await shot(page, "flow-plan-days");
    await row(1).locator('[data-act="plan_days"]').click();
    await row(1).locator('[data-act="plan_time"]').fill("06:30");
    await row(1).locator('[data-act="plan_goal"]').selectOption("85");
    await row(1).locator('[data-act="plan_on"]').check();
    await stored("plans[1].enabled && plans[1].time === '06:30' && plans[1].target_soc === 85 && plans[1].weekdays.length === 7");
    // chart: now and departure
    const marks = card.locator("#plan-preview .mark");
    await marks.filter({ hasText: /^Jetzt \d\d:\d\d$/ }).waitFor();
    await marks.filter({ hasText: /^Abfahrt .*06:30$/ }).waitFor();
    await card.locator("#plan-preview").scrollIntoViewIfNeeded();
    await layout(card, "flow-plan"); await shot(page, "flow-plan");
    // the switch for the automatic share is next to the share it explains
    const share = card.locator("#plan-preview p", { hasText: "PV-Anteil" });
    await share.filter({ hasText: "100 % fest eingestellt" }).waitFor();
    await card.locator('[data-act="auto_share"]').check();
    await share.filter({ hasText: /^PV-Anteil: \d+ % automatisch/ }).waitFor();
    await card.locator('[data-act="auto_share"]').uncheck();
    await share.filter({ hasText: "100 % fest eingestellt" }).waitFor();
    await close(card);
    await card.locator("#main .stats").waitFor();
    assert.match(await card.locator("#main").innerText(), /85 %/);
    // settings are saved field by field, typed text survives live updates
    const setting = (key, value) => page.waitForFunction(([el, key, value]) => el.view.settings[key] === value, [host, key, value]);
    await card.locator('header [data-open="settings"]').click();
    await card.locator('[data-tab="smart"]').click();
    const reserve = card.locator('[name="grid_reserve_w"]');
    await reserve.fill("350");
    await page.waitForTimeout(11000);
    assert.equal(await reserve.inputValue(), "350");
    await card.locator('[data-tab="planning"]').click(); // leaving the tab keeps it
    await setting("grid_reserve_w", 350);
    await card.locator(".toast", { hasText: "Gespeichert" }).waitFor();
    await card.locator('[data-tab="smart"]').click();
    assert.equal(await reserve.inputValue(), "350");
    await reserve.fill("999999"); await reserve.blur();
    await card.locator('[data-err="grid_reserve_w"]', { hasText: "außerhalb" }).waitFor();
    await setting("grid_reserve_w", 350);
    await card.locator('[name="pv_share_pct"]').focus(); await page.keyboard.press("ArrowLeft");
    await setting("pv_share_pct", 95);
    await reserve.fill("300"); await page.keyboard.press("Escape"); // so does closing
    await setting("grid_reserve_w", 300);
    await card.locator("dialog[open]").waitFor({ state: "detached" });
    await card.locator(".chip", { hasText: "95 %" }).waitFor();
    // automatic PV share explains itself
    await card.evaluate((host) => host.send("update_settings", { settings: { auto_pv_share: true } }));
    await card.locator('.actions [data-open="why"]').click();
    const why = card.locator("#auto-share"); await why.waitFor({ timeout: 90000 });
    assert.match(await why.innerText(), /Auto: \d+ %[^{}]*kWh[^{}]*$/);
    console.log(`     ${(await why.innerText()).replace(/\s+/g, " ")}`);
    await layout(card, "flow-auto-share"); await why.scrollIntoViewIfNeeded(); await shot(page, "flow-auto-share");
    await close(card);
    // without an active plan the share set by hand counts, also with the automatic on
    const switchPlans = (ids, enabled) => card.evaluate(async (host, [ids, enabled]) => {
      const active = host.view.plans.filter((p) => ids ? ids.includes(p.id) : p.enabled);
      for (const p of active) await host.send("save_plan", { ...p, enabled });
      return active.map((p) => p.id);
    }, [ids, enabled]);
    const paused = await switchPlans(null, false);
    assert(paused.length, "no active plan");
    await card.locator(".chip", { hasText: /95 % fest/ }).waitFor();
    await switchPlans(paused, true);
    await card.locator(".chip", { hasText: /% Auto/ }).waitFor();
    await card.evaluate((host) => host.send("update_settings", { settings: { auto_pv_share: false } }));
    // minimum charge: refused above the limit, then charging at once
    const minimum = async (value) => {
      await card.locator('header [data-open="settings"]').click();
      await card.locator('[data-tab="vehicles"]').click();
      await card.locator('[data-act="edit_vehicle"]').first().click();
      const edit = card.locator('form[data-form="save_vehicle"]');
      await edit.locator('[name="min_soc"]').fill(value); await edit.locator("button.primary").click();
      return edit;
    };
    await card.evaluate((host) => host.send("set_limit", { limit_soc: 90 }));
    const refused = await minimum("95");
    await refused.locator(".err", { hasText: "über dem Ladelimit" }).waitFor(); await layout(card, "flow-vehicle"); await shot(page, "flow-vehicle"); await close(card);
    await (await minimum("70")).waitFor({ state: "hidden" });
    await card.locator("#main p", { hasText: "unter der Mindestladung" }).waitFor({ timeout: 120000 }); // three phases first
    await card.locator("#main .low", { hasText: "Min. 70 %" }).waitFor();
    assert.match(await card.locator(".chips").innerText(), /95 % fest/); assert.match(await card.locator("#main .stats").innerText(), /Geladen/);
    await layout(card, "flow-minimum"); await shot(page, "flow-minimum");
    await card.locator('.actions [data-open="plan"]').click();
    await card.locator("#boost", { hasText: "bis zur Mindestladung" }).waitFor();
    assert.ok((await card.locator("#plan-preview path.boost").getAttribute("d")).length > 10);
    await card.locator("#plan-preview").scrollIntoViewIfNeeded();
    await layout(card, "flow-boost"); await shot(page, "flow-boost"); await close(card);
    await (await minimum("0")).waitFor({ state: "hidden" });
    await card.locator("#main p", { hasText: "unter der Mindestladung" }).waitFor({ state: "detached" });
    await card.evaluate((host) => host.send("set_limit", { limit_soc: 100 }));
    // guest
    await card.locator("select.vehicle").selectOption("guest");
    await card.locator('form[data-form="start_guest"] [name="target_kwh"]').fill("5");
    await shot(page, "flow-guest-form");
    await card.locator('form[data-form="start_guest"] button.primary').click();
    await card.locator('[data-act="end_guest"]').waitFor();
    assert.doesNotMatch(await card.locator(".box:has(select.vehicle)").innerText(), /%/);
    await shot(page, "flow-guest");
    await card.locator('[data-act="end_guest"]').click();
    await card.locator('[role="progressbar"]').waitFor();
    // charge limit slider: keyboard and mouse, stored in the backend
    const slider = card.locator('input[data-act="limit"]'), limit = card.locator("[data-limit]");
    await slider.focus(); await page.keyboard.press("ArrowLeft");
    await limit.filter({ hasText: "95 %" }).waitFor();
    const box = await slider.boundingBox(), at = (pct) => box.x + 8 + ((box.width - 16) * pct) / 100;
    await page.mouse.move(at(95), box.y + 22); await page.mouse.down();
    await page.mouse.move(at(70), box.y + 22, { steps: 5 });
    assert.equal(await limit.innerText(), "70 %"); // follows while dragging
    await page.mouse.up();
    await page.waitForFunction((el) => el.getRootNode().host.view.soc_limit === 70, await slider.elementHandle());
    await shot(page, "flow-limit");
    await slider.focus(); await page.keyboard.press("End");
    await limit.filter({ hasText: "100 %" }).waitFor();
    // Smart menu: continuous charging once, always, off
    await card.locator('[data-act="smart_menu"]').click();
    for (const c of ["once", "always"]) {
      await card.locator(`[data-choice="${c}"]`).click();
      await card.locator(`[data-choice="${c}"][aria-pressed="true"]`).waitFor();
      await card.locator(".caret", { hasText: c === "once" ? "1×" : "∞" }).waitFor();
    }
    await page.setViewportSize({ width: 320, height: 1000 });
    await layout(card, "continuous"); await shot(page, "flow-continuous");
    await page.setViewportSize({ width: 1100, height: 900 });
    await card.locator('[data-choice="off"]').click();
    await card.locator('[data-choice="off"][aria-pressed="true"]').waitFor();
    await card.locator('[data-act="smart_menu"]').click();
    await card.locator('[data-choice="off"]').waitFor({ state: "detached" });
    // restore
    await card.locator('header [data-open="settings"]').click();
    await card.locator('[data-tab="smart"]').click();
    await card.locator('[name="pv_share_pct"]').focus(); await page.keyboard.press("End");
    await reserve.fill("200"); await close(card);
    await setting("grid_reserve_w", 200); await setting("pv_share_pct", 100);
    await card.locator('.actions [data-open="plan"]').click();
    await row(1).locator('[data-act="plan_delete"]').click();
    await row(1).locator('[data-act="plan_delete_yes"]').click();
    await stored("plans.length === 1");
    await context.close();
  },
  async manual(problems) {
    await Promise.all([["desktop", 1100, 900, "dark"], ["narrow", 320, 700, "light"]].map(async ([name, w, h, scheme], first) => {
      const { page, card, context } = await open("/smart-charging/laden", w, h, scheme, problems);
      await card.locator('header [data-open="settings"]').click();
      await card.locator('[data-tab="setup"]').click();
      const box = card.locator("#manual");
      if (!first) await box.locator('[data-act="start_manual"]').click();
      await box.locator("#manual-current").waitFor();
      await box.locator("tr", { hasText: "Ladestrom" }).waitFor();
      const shown = await card.evaluate((host) => [host.shadowRoot.querySelector("#manual-current").value, String(host.view.manual.current_a)]);
      assert.equal(shown[0], shown[1], "current of the manual operation");
      await layout(card, `manual-${name}`);
      await box.scrollIntoViewIfNeeded(); await shot(page, `manual-${name}`);
      await close(card);
      await layout(card, `manual-card-${name}`); await shot(page, `manual-card-${name}`);
      if (!first) { // ending waits for a phase change left over from "flows"
        await page.waitForTimeout(3000);
        await card.locator('#manual-note [data-act="end_manual"]').click();
        await card.locator("#manual-note").waitFor({ state: "detached", timeout: 90000 });
      }
      await context.close();
    }));
  },
};

const wanted = process.argv.slice(2);
const results = [];
for (const [name, run] of Object.entries(parts).filter(([n]) => !wanted.length || wanted.includes(n))) {
  const problems = []; // one after the other: "flows" changes the plans that "looks" shows
  try {
    await run(problems);
    assert.deepEqual(problems, [], `${name}: console`);
    results.push({ status: "fulfilled", value: name });
  } catch (reason) {
    results.push({ status: "rejected", reason });
    for (const page of browser.contexts().flatMap((c) => c.pages())) {
      await shot(page, `failed-${name}`);
      const state = await page.evaluate(() => { const find = (r) => { for (const e of r.querySelectorAll("*")) { if (e.localName === "ha-smart-charging-card") return e; const x = e.shadowRoot && find(e.shadowRoot); if (x) return x; } }; const v = find(document)?.view; return v && JSON.stringify({ release: v.release, phase: v.phase, d: { ...v.decision, plan: undefined }, journal: v.journal.slice(-4).map((r) => [r.ts, r.type, r.value, r.status, r.error]) }); });
      console.log(String(state).slice(0, 2500));
      await page.context().close();
    }
  }
}
await browser.close();
for (const r of results) console.log(r.status === "fulfilled" ? `ok   ${r.value}` : `FAIL ${String(r.reason.message).slice(0, 1800)}\n${(r.reason.stack.match(/ui\.mjs:\d+/g) || []).slice(0, 3)}`);
process.exit(results.some((r) => r.status === "rejected") ? 1 : 0);
