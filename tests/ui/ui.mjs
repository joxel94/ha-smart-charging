// Browser checks against the running Docker instance. Start with tests/ui/run.sh ui.mjs,
// which puts plans and settings of the instance back afterwards.
// Uses the installed Chrome; screenshots go to tests/ui/output.
import { mkdirSync } from "node:fs";
import assert from "node:assert/strict";
import { chromium } from "playwright-core";
import { login } from "../../docker/setup.mjs";

const BASE = "http://localhost:8123", OUT = new URL("./output/", import.meta.url);
mkdirSync(OUT, { recursive: true });
const shot = (page, name) => page.screenshot({ path: decodeURIComponent(new URL(`${name}.png`, OUT).pathname.slice(process.platform === "win32" ? 1 : 0)) });
const token = await login();
const tokens = { ...token, hassUrl: BASE, clientId: `${BASE}/`, expires: Date.now() + token.expires_in * 1000 };
const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL || "chrome" });

async function open(path, width, height, scheme, problems) {
  const context = await browser.newContext({ viewport: { width, height }, colorScheme: scheme, locale: "de-DE", hasTouch: width < 500 });
  await context.addInitScript((t) => { localStorage.hassTokens = JSON.stringify(t); }, tokens);
  const page = await context.newPage();
  page.setDefaultTimeout(12000);
  page.on("pageerror", (e) => { if (!/ServiceWorker/.test(e.message)) problems.push(e.message); });
  page.on("console", (m) => { if (m.type() === "error" && /hasc|smart-charging/.test(m.text() + m.location().url) && !/sw-modern/.test(m.text())) problems.push(m.text()); });
  await page.goto(BASE + path);
  const card = page.locator(path.endsWith("testlab") ? "ha-smart-charging-test-lab-card" : "ha-smart-charging-card");
  await card.locator("#main .stats").waitFor();
  return { page, card, context };
}
// Nothing may stick out of the card or dialog, and targets must be large enough.
async function layout(card, name) {
  const bad = await card.evaluate((host) => {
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
  assert.deepEqual(bad, [], `${name}: layout`);
}
const close = (card) => card.locator('dialog [data-act="close"]').click();

const parts = {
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
      await card.locator('.actions [data-open="plan"]').click();
      await card.locator("#plan-preview .mark").first().waitFor(); await close(card);
      for (const dialog of ["plan", "why", "commands", "settings"]) {
        await card.locator(`.actions [data-open="${dialog}"]`).click();
        await card.locator("dialog[open] h2").waitFor();
        await layout(card, `${name}-${dialog}`); await shot(page, `${name}-${dialog}`);
        if (dialog === "settings") for (const tab of ["smart", "planning", "vehicles", "forecast", "diagnostics"]) {
          await card.locator(`[data-tab="${tab}"]`).click();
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
    // typed text survives live updates
    await card.locator('.actions [data-open="settings"]').click();
    await card.locator('[data-tab="smart"]').click();
    await card.locator('[name="grid_reserve_w"]').fill("350");
    await page.waitForTimeout(11000);
    assert.equal(await card.locator('[name="grid_reserve_w"]').inputValue(), "350");
    await card.locator('[name="pv_share_pct"]').focus(); await page.keyboard.press("ArrowLeft");
    await card.locator('form[data-form="update_settings"] button.primary').click();
    await card.locator(".toast", { hasText: "Gespeichert" }).waitFor();
    await page.keyboard.press("Escape");
    await card.locator(".chip", { hasText: "95 %" }).waitFor();
    // automatic PV share explains itself
    await card.evaluate((host) => host.send("update_settings", { settings: { auto_pv_share: true } }));
    await card.locator('.actions [data-open="why"]').click();
    const why = card.locator("#auto-share"); await why.waitFor({ timeout: 90000 });
    assert.match(await why.innerText(), /Auto: \d+ %[^{}]*kWh[^{}]*$/);
    console.log(`     ${(await why.innerText()).replace(/\s+/g, " ")}`);
    await layout(card, "flow-auto-share"); await why.scrollIntoViewIfNeeded(); await shot(page, "flow-auto-share");
    await close(card);
    await card.evaluate((host) => host.send("update_settings", { settings: { auto_pv_share: false } }));
    // minimum charge: refused above the limit, then charging at once
    const minimum = async (value) => {
      await card.locator('.actions [data-open="settings"]').click();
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
    assert.doesNotMatch(await card.locator(".box").first().innerText(), /%/);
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
    // fast charging until a limit
    await card.locator('button[data-open="override"]').click();
    await card.locator('[name="limit_kwh"]').fill("3");
    await card.locator('form[data-form="start_override"] button.primary').click();
    await card.locator('[data-act="cancel_override"]').click();
    await card.locator('button[data-open="override"]').waitFor();
    // restore
    await card.locator('.actions [data-open="settings"]').click();
    await card.locator('[data-tab="smart"]').click();
    await card.locator('[name="pv_share_pct"]').evaluate((el) => { el.value = 100; });
    await card.locator('[name="grid_reserve_w"]').fill("200");
    await card.locator('form[data-form="update_settings"] button.primary').click();
    await card.locator(".toast").waitFor(); await close(card);
    await card.locator('.actions [data-open="plan"]').click();
    await row(1).locator('[data-act="plan_delete"]').click();
    await row(1).locator('[data-act="plan_delete_yes"]').click();
    await stored("plans.length === 1");
    await context.close();
  },
  async lab(problems) {
    for (const [name, w, h, scheme] of [["lab-desktop", 1400, 1000, "dark"], ["lab-phone", 390, 844, "light"], ["lab-narrow", 320, 700, "dark"]]) {
      const { page, card, context } = await open("/smart-charging/testlab", w, h, scheme, problems);
      await layout(card, name); await shot(page, name);
      if (name === "lab-desktop") {
        const text = () => card.locator("#main").innerText();
        await card.locator('[data-act="load_scenario"]').selectOption("contactor_stuck");
        await page.waitForTimeout(300);
        await card.locator('[data-act="skip"][data-s="3600"]').click();
        await card.locator(".note.bad").waitFor();
        await shot(page, "lab-lockout");
        await card.locator('[data-act="load_scenario"]').selectOption("sunny");
        await card.locator(".note.bad").waitFor({ state: "detached" });
        await card.locator('[data-act="skip"][data-s="21600"]').click();
        await card.locator(".journal .badge").first().waitFor();
        assert.match(await text(), /würde gesendet/);
        assert.doesNotMatch(await text(), /bestätigt/);
        await page.waitForTimeout(800); // bar animation
        await shot(page, "lab-sunny");
        await card.locator('[data-act="step_back"]').click();
        const soc = card.locator("#i-soc");
        await card.locator("summary", { hasText: /^Fahrzeug$/ }).click();
        await soc.fill("77"); await soc.press("Enter");
        await card.locator(".trio b", { hasText: "77 %" }).waitFor();
        await card.locator('[data-act="run"]').click();
        await card.locator('[data-act="pause"]').click();
        await card.locator('[data-act="run"]').waitFor();
        const download = page.waitForEvent("download");
        await card.locator('[data-act="export_log"]').click();
        assert.match((await download).suggestedFilename(), /protokoll\.json/);
        await card.locator('[data-act="reset"]').click();
      }
      await context.close();
    }
  },
};

const wanted = process.argv.slice(2);
const results = await Promise.allSettled(Object.entries(parts).filter(([n]) => !wanted.length || wanted.includes(n)).map(async ([name, run]) => {
  const problems = [];
  await run(problems);
  assert.deepEqual(problems, [], `${name}: console`);
  return name;
}));
await browser.close();
for (const r of results) console.log(r.status === "fulfilled" ? `ok   ${r.value}` : `FAIL ${String(r.reason.message).slice(0, 1800)}\n${(r.reason.stack.match(/ui\.mjs:\d+/g) || []).slice(0, 3)}`);
process.exit(results.some((r) => r.status === "rejected") ? 1 : 0);
