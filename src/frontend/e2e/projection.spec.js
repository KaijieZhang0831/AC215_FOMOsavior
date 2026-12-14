// The projection on the trends page (public/trends.html, written with `training.demand report --projection`): off
// by default; when switched on, a boundary at the last question, a dashed projection, a band only where the backtest
// supports one, the latest and the projected value, a label, the method and an "illustrative" notice. The past can
// still be travelled and the projection stays at the last question. Every number comes from the page's own data
// (computed offline by training/forecast.py): the page asks no server for it and no model is called.
/* global D -- the page's embedded data, read inside page.evaluate() */
import { expect, test } from "@playwright/test";

const NOTICE = "Illustrative forecast based on simulated question activity. Not a prediction of actual user demand.";

const overflow = (page) => page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);

function watch(page) {
  const problems = [];
  page.on("pageerror", (e) => problems.push(`page error: ${e.message}`));
  page.on("console", (m) => { if (m.type() === "error") problems.push(`console: ${m.text()}`); });
  page.on("response", (r) => { if (r.status() >= 400) problems.push(`${r.status()} ${r.url()}`); });
  return problems;
}

// the number of points of the projected path (its "L" commands): one per projected day
const projectedDays = (page) => page.locator("#chart .proj").getAttribute("d").then((d) => (d.match(/L/g) || []).length);

test("the projection is off by default and the chart is the historical one", async ({ page }) => {
  const problems = watch(page);
  await page.goto("/trends.html");
  const toggle = page.getByRole("switch", { name: "Projection" });
  await expect(toggle).toBeVisible();
  await expect(toggle).toHaveAttribute("aria-checked", "false");
  for (const id of ["#hor", "#legend", "#proj-sum", "#proj-note"]) await expect(page.locator(id)).toBeHidden();
  await expect(page.locator("#chart .proj, #chart .band, #chart .origin")).toHaveCount(0);
  await expect(page.locator("#chart .line")).toHaveCount(1);
  await expect(page.locator("#tl-note")).toHaveText("Past 30 days · hover or drag to travel in time");
  await expect(page.locator("#kw-count")).not.toContainText("Observed:");
  await expect(page.getByRole("note")).toContainText("Demo data");                    // the page's own notice, unchanged
  expect(problems).toEqual([]);
});

test("switched on: boundary, dashed projection, band, the two numbers, a label and the notice; off again restores", async ({ page }) => {
  const problems = watch(page);
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/trends.html");
  const before = await page.locator("#chart").innerHTML();
  const toggle = page.getByRole("switch", { name: "Projection" });
  await toggle.click();
  await expect(toggle).toHaveAttribute("aria-checked", "true");
  await expect(page.locator("#hor")).toBeVisible();
  await expect(page.getByRole("button", { name: "Project 7 days ahead", exact: true })).toHaveAttribute("aria-pressed", "true");

  await expect(page.locator("#chart .origin")).toHaveCount(1);
  await expect(page.locator("#chart .proj")).toHaveCount(1);
  const dash = await page.locator("#chart .proj").evaluate((el) => getComputedStyle(el).strokeDasharray);
  const solid = await page.locator("#chart .line").evaluate((el) => getComputedStyle(el).strokeDasharray);
  expect(dash).not.toBe("none");                                                       // projected: dashed
  expect(solid).toBe("none");                                                          // observed: solid
  expect(await projectedDays(page)).toBe(7);

  const kind = await page.evaluate(() => D.projection.intervals.keywords);            // the backtest decides the band
  await expect(page.locator("#chart .band")).toHaveCount(kind ? 1 : 0);
  await expect(page.locator("#legend")).toContainText("Historical");
  await expect(page.locator("#legend")).toContainText("Projected");
  if (kind) await expect(page.locator("#lg-band")).toHaveText("Nominal 80% interval");

  const sum = page.locator("#proj-sum");
  await expect(sum).toContainText("Latest observed");
  await expect(sum).toContainText("Projected");
  if (kind) {
    await expect(sum).toContainText("nominal 80% interval");
    await expect(sum.locator(".trend")).toHaveText(/^(Rising|Falling|Stable)$/);
    // a label is a projected change from the latest observed total, never a trend the method claims to have found
    const why = await sum.locator(".why").innerText();
    expect(why).toMatch(/latest observed total/);
    if (!why.includes("inside")) expect(why).toContain("not a trend the method found");
  }
  // the latest observed total is the chart's last point, which the line above it states too
  const latest = (await sum.locator("b").first().innerText()).trim();
  await expect(page.locator("#kw-count")).toHaveText(new RegExp(`^Observed: ${latest} questions? in the past 7 days`));
  await expect(page.locator("#proj-disc")).toHaveText(NOTICE);
  await expect(page.locator("#tl-note")).toHaveText("Past 30 days, projected 7 days ahead · hover or drag");
  await page.locator("details.method summary").click();
  await expect(page.locator("#proj-method")).toContainText("rolling-origin backtest");
  await expect(page.locator("#proj-method")).toContainText("simulated questions");
  await expect(page.locator("#proj-method")).toContainText("UTC");
  // the choice is explained as it was made: the long-run mean had the lower error, the rule came after the backtest
  await expect(page.locator("#proj-method")).toContainText("The mean of all observed days had the lower error at every horizon");
  await expect(page.locator("#proj-method")).toContainText("not an empirical result");
  await expect(page.locator("#proj-method")).toContainText("there is no separate test set");

  await page.getByRole("button", { name: "Project 1 day ahead", exact: true }).click();
  await expect(page.getByRole("button", { name: "Project 1 day ahead", exact: true })).toHaveAttribute("aria-pressed", "true");
  expect(await projectedDays(page)).toBe(1);
  await page.getByRole("button", { name: "Project 3 days ahead", exact: true }).click();
  expect(await projectedDays(page)).toBe(3);
  await expect(page.locator("#tl-note")).toHaveText("Past 30 days, projected 3 days ahead · hover or drag");

  await toggle.click();
  await expect(toggle).toHaveAttribute("aria-checked", "false");
  for (const id of ["#hor", "#legend", "#proj-sum", "#proj-note"]) await expect(page.locator(id)).toBeHidden();
  await expect(page.locator("#chart .proj, #chart .band, #chart .origin")).toHaveCount(0);
  expect(await page.locator("#chart").innerHTML()).toBe(before);                      // the historical chart as it was
  expect(problems).toEqual([]);
});

test("travelling in the past keeps the projection at the last question; the pointer says observed or projected", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/trends.html");
  await page.getByRole("switch", { name: "Projection" }).click();
  const word = await page.locator("#kw").innerText();
  const latest = await page.locator("#kw-count").innerText();
  const when = await page.locator("#when").innerText();
  const summary = await page.locator("#proj-sum").innerText();
  const path = await page.locator("#chart .proj").getAttribute("d");
  await page.locator("#chart").scrollIntoViewIfNeeded();
  const box = await page.locator("#chart").boundingBox();

  await page.mouse.move(box.x + box.width * 0.3, box.y + box.height / 2);             // the past: travel in time
  await expect(page.locator("#kw-count")).not.toHaveText(latest);
  await expect(page.locator("#kw-count")).toHaveText(/^Observed: /);
  await expect(page.locator("#when")).not.toHaveText(when);
  await expect(page.locator("#kw")).toHaveText(word);                                 // the same word is followed
  expect(await page.locator("#proj-sum").innerText()).toBe(summary);                  // the projection did not move
  expect(await page.locator("#chart .proj").getAttribute("d")).toBe(path);

  await page.mouse.move(box.x + box.width - 4, box.y + box.height / 2);              // the last projected day
  await expect(page.locator("#kw-count")).toHaveText(/^Projected, not observed: about [\d.,]+ questions in the 7-day window ending /);
  await expect(page.locator("#chart circle.dot")).toHaveClass("dot pr");
  await expect(page.locator("#when")).toHaveText(when);                               // the rest stays at the last question

  await page.mouse.move(box.x - 40, box.y + box.height / 2);
  await expect(page.locator("#kw-count")).toHaveText(latest);
  await expect(page.locator("#chart circle.dot")).toHaveClass("dot");
});

test("areas are projected too; no band or label where the backtest gives none; a rare word gets no projection", async ({ page }) => {
  await page.goto("/trends.html");
  await page.getByRole("switch", { name: "Projection" }).click();
  await page.getByRole("button", { name: "Areas", exact: true }).click();
  const area = (await page.locator("#kw").innerText()).trim();
  const known = await page.evaluate((a) => ({ has: !!D.projection.areas[a], band: D.projection.intervals.areas }), area);
  expect(known.has).toBe(true);
  await expect(page.locator("#chart .proj")).toHaveCount(1);
  await expect(page.locator("#chart .band")).toHaveCount(known.band ? 1 : 0);
  if (!known.band) {
    await expect(page.locator("#proj-sum")).toContainText("No trend label");
    await expect(page.locator("#proj-sum")).toContainText("the backtest did not support an interval for areas");
    await expect(page.locator("#lg-band")).toBeHidden();
    // the method names the window whose coverage fell short (the band is one rule per kind)
    const short = await page.evaluate(() => Object.entries(D.projection.backtest.held.areas).filter(([, ok]) => !ok)
      .map(([h]) => ({ 24: "24-hour", 72: "3-day", 168: "7-day" })[h]));
    await page.locator("details.method summary").click();
    for (const w of short) await expect(page.locator("#proj-method")).toContainText(w);
    await expect(page.locator("#proj-method")).toContainText("it needs in the");
  }

  await page.getByRole("button", { name: "Keywords", exact: true }).click();
  await page.getByRole("button", { name: "24 hours", exact: true }).click();
  const rare = await page.evaluate(() => [...document.querySelectorAll("#asked .kw-name, #rising .kw-name")]
    .map((el) => el.textContent).find((w) => !D.projection.keywords[w]));
  expect(rare, "a listed keyword without a projection").toBeTruthy();
  await page.locator(`#asked button[data-t="${rare}"], #rising button[data-t="${rare}"]`).first().click();
  await expect(page.locator("#kw")).toHaveText(rare);
  await expect(page.locator("#proj-sum")).toContainText(`No projection for ${rare}`);
  await expect(page.locator("#proj-sum")).toContainText("Too few to project");
  await expect(page.locator("#chart .proj")).toHaveCount(0);
});

test("the switch and the horizon work from the keyboard, with a visible focus", async ({ page }) => {
  await page.goto("/trends.html");
  const toggle = page.getByRole("switch", { name: "Projection" });
  await toggle.focus();
  await page.keyboard.press("Space");
  await expect(toggle).toHaveAttribute("aria-checked", "true");
  await page.keyboard.press("Tab");
  const first = page.getByRole("button", { name: "Project 1 day ahead", exact: true });
  await expect(first).toBeFocused();
  const outline = await first.evaluate((el) => { const s = getComputedStyle(el); return [s.outlineStyle, s.outlineWidth]; });
  expect(outline[0]).not.toBe("none");
  expect(parseFloat(outline[1])).toBeGreaterThanOrEqual(2);
  await page.keyboard.press("Enter");
  await expect(first).toHaveAttribute("aria-pressed", "true");
  expect(await projectedDays(page)).toBe(1);
  await toggle.focus();
  await page.keyboard.press("Enter");
  await expect(toggle).toHaveAttribute("aria-checked", "false");
});

for (const theme of ["dark", "light"]) {
  for (const [width, height] of [[320, 740], [390, 844], [768, 1024], [1440, 900]]) {
    test(`${theme} theme at ${width}px: the projection fits and uses the theme's accent`, async ({ page }) => {
      const problems = watch(page);
      await page.addInitScript((t) => localStorage.setItem("fomo-theme", t), theme);
      await page.setViewportSize({ width, height });
      await page.goto("/trends.html");
      await expect(page.locator("html")).toHaveAttribute("data-theme", theme);
      await page.getByRole("switch", { name: "Projection" }).click();
      await expect(page.locator("#chart .proj")).toHaveCount(1);
      expect(await overflow(page)).toBeLessThanOrEqual(0);
      for (const sel of ["#proj", "#hor", "#proj-sum", "#chart"]) {
        const b = await page.locator(sel).boundingBox();
        expect(b.x).toBeGreaterThanOrEqual(0);
        expect(b.x + b.width).toBeLessThanOrEqual(width);
      }
      for (const name of ["Project 1 day ahead", "Project 3 days ahead", "Project 7 days ahead"]) {
        const b = await page.getByRole("button", { name, exact: true }).boundingBox();
        expect(b.height).toBeGreaterThanOrEqual(36);
      }
      const colours = await page.evaluate(() => {
        const probe = document.createElement("i");
        probe.style.color = "var(--accent)";
        document.body.appendChild(probe);
        const accent = getComputedStyle(probe).color;
        probe.remove();
        return { accent, line: getComputedStyle(document.querySelector("#chart .proj")).stroke,
                 knob: getComputedStyle(document.querySelector("#proj .knob")).backgroundColor };
      });
      expect(colours.line).toBe(colours.accent);
      expect(colours.knob).toBe(colours.accent);
      expect(problems).toEqual([]);
    });
  }
}

test("in the frame at the foot of the main page the projection works and the frame grows with it", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/");
  await page.locator("#trends").scrollIntoViewIfNeeded();
  const frame = page.frameLocator("#trends iframe");
  await expect(frame.getByRole("switch", { name: "Projection" })).toBeVisible();
  const before = (await page.locator("#trends iframe").boundingBox()).height;
  await frame.getByRole("switch", { name: "Projection" }).click();
  await expect(frame.locator("#proj-sum")).toBeVisible();
  await expect.poll(async () => (await page.locator("#trends iframe").boundingBox()).height).toBeGreaterThan(before);
});
