// Browser checks against the running Docker instance (docker/setup.mjs first).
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
  await card.locator(".stats").waitFor();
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
    const pressed = (mode) => card.locator(`[data-mode="${mode}"][aria-pressed="true"]`).waitFor();
    await card.locator('[data-mode="off"]').click(); await pressed("off");
    await card.locator('[data-mode="smart"]').click(); await pressed("smart");
    // plan: validation, create, edit, delete
    await card.locator('.actions [data-open="plan"]').click();
    const plans = await card.locator('[data-act="edit_plan"]').count();
    const form = card.locator('form[data-form="save_plan"]');
    await form.locator('[name="target_soc"]').fill("85");
    await form.locator('label:has([name="repeat"])').click();
    await form.locator('[name="date"]').evaluate((el) => { el.removeAttribute("min"); el.value = "2020-01-01"; });
    await form.locator("button.primary").click();
    await form.locator('[data-err=""]', { hasText: "Vergangenheit" }).waitFor();
    await form.locator('label:has([name="repeat"])').click();
    for (let i = 5; i < 7; i++) await form.locator(`label:has([name="weekdays"][value="${i}"])`).click();
    await form.locator("button.primary").click();
    await card.locator('[data-act="edit_plan"]').nth(plans).waitFor();
    await shot(page, "flow-plan");
    await card.locator('[data-act="edit_plan"]').nth(plans).click();
    assert.equal(await card.locator('form [name="target_soc"]').inputValue(), "85");
    await close(card);
    await card.locator(".stats").waitFor();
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
    // continuous charging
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
    const remove = card.locator('[data-act="delete_plan"]').nth(plans);
    await remove.click(); await remove.click();
    await card.locator('[data-act="edit_plan"]').nth(plans).waitFor({ state: "detached" });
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
        await card.locator(".row b", { hasText: "77 %" }).waitFor();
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
