// Layout, theme and data in a real browser, for the visitors who arrive by QR code on a phone: nothing wider than
// the window at phone widths, the question box on the first screen, the areas folded, the theme switch, the logo,
// the waiting state, one request per question, and one data release on both pages. On a desktop window at 100%
// zoom: wide content, a large headline, a wide question box that keeps a long question whole, example cards two by
// two, and one width for the answer, the areas and the trends page.
// Runs against the same stack as app.spec.js (the demo's fake model: no real model is called).
import { expect, test } from "@playwright/test";

const QUESTION = "Which Rust database projects gained the most stars in the past 30 days?";
const LONG = "Which open-source workflow orchestration projects gained the most stars in the past 30 days, and which of "
  + "them can run without a separate server or database?";
const PHONES = [320, 375, 390, 430];
const HEIGHT = 740;

// the width of the page's content: its main column without the margins beside it
const contentWidth = (page, selector = ".page") => page.evaluate((sel) => {
  const el = document.querySelector(sel);
  const style = getComputedStyle(el);
  return el.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight);
}, selector);

// how far the document is wider than its window (0: no sideways scrolling). `target` is a page, or a locator
// inside a frame, whose document is then the frame's.
const overflow = (target) => target.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);

// console errors, script errors and requests that failed or were answered with an error
function watch(page) {
  const problems = [];
  page.on("pageerror", (e) => problems.push(`page error: ${e.message}`));
  page.on("console", (m) => { if (m.type() === "error") problems.push(`console: ${m.text()}`); });
  page.on("requestfailed", (r) => {
    if (!/ERR_ABORTED/.test(r.failure()?.errorText || "")) problems.push(`request failed: ${r.url()}`);   // not a page left behind
  });
  page.on("response", (r) => { if (r.status() >= 400) problems.push(`${r.status()} ${r.url()}`); });
  return problems;
}

for (const width of PHONES) {
  test(`a ${width}px phone: the question box is on the first screen and nothing is wider than the window`, async ({ page }) => {
    const problems = watch(page);
    await page.setViewportSize({ width, height: HEIGHT });
    await page.goto("/");
    expect(await overflow(page)).toBeLessThanOrEqual(0);

    const box = await page.getByRole("textbox").boundingBox();
    expect(box.y + box.height).toBeLessThan(HEIGHT);                     // no scrolling needed to ask
    await expect(page.getByRole("img", { name: "FOMOsavior" })).toBeInViewport();
    for (const control of [page.getByRole("link", { name: "Trends" }), page.getByRole("button", { name: "New chat" }),
                           page.getByRole("button", { name: /Switch to (light|dark) theme/ })]) {
      const edge = await control.boundingBox();
      expect(edge.x).toBeGreaterThanOrEqual(0);
      expect(edge.x + edge.width).toBeLessThanOrEqual(width);            // the header's controls are not cut off
    }

    const areas = page.getByRole("button", { name: /Browse areas/ });
    await expect(areas).toHaveAttribute("aria-expanded", "false");       // the 63 areas do not fill the phone
    await areas.click();
    await expect(page.getByRole("searchbox", { name: "Search areas" })).toBeVisible();
    expect(await overflow(page)).toBeLessThanOrEqual(0);

    await page.locator("#trends").scrollIntoViewIfNeeded();              // the frame at the foot loads when it is near
    const frame = page.frameLocator("#trends iframe");
    await expect(frame.locator("#cloud span").first()).toBeVisible();
    expect(await overflow(frame.locator("html"))).toBeLessThanOrEqual(0);
    expect(await overflow(page)).toBeLessThanOrEqual(0);

    await page.goto("/trends.html");
    await expect(page.locator("#cloud span").first()).toBeVisible();
    expect(await overflow(page)).toBeLessThanOrEqual(0);
    expect(problems).toEqual([]);
  });
}

for (const width of [320, 390]) {
  test(`a ${width}px phone: an answer with its table and SQL stays inside the window`, async ({ page }) => {
    const problems = watch(page);
    await page.setViewportSize({ width, height: HEIGHT });
    await page.goto("/");
    await page.getByRole("textbox").fill(QUESTION);
    await page.getByRole("button", { name: "Ask" }).click();
    await expect(page.getByRole("table")).toBeVisible();
    await page.getByText("Show SQL").click();
    await expect(page.locator("pre.sql")).toBeVisible();
    await expect(page.getByText("Was this answer helpful?")).toBeVisible();
    expect(await overflow(page)).toBeLessThanOrEqual(0);                 // the table and the SQL scroll inside their frames
    const card = await page.locator(".answer-card").boundingBox();
    expect(card.x).toBeGreaterThanOrEqual(0);
    expect(card.x + card.width).toBeLessThanOrEqual(width);              // the answer card is not cut off
    expect(problems).toEqual([]);
  });
}

test("the theme follows the system, changes with the switch on both pages, and is kept", async ({ page }) => {
  await page.emulateMedia({ colorScheme: "light" });
  await page.goto("/");
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
  const before = await page.evaluate(() => getComputedStyle(document.body).backgroundColor);

  await page.getByRole("button", { name: "Switch to dark theme" }).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  expect(await page.evaluate(() => getComputedStyle(document.body).backgroundColor)).not.toBe(before);
  await page.locator("#trends").scrollIntoViewIfNeeded();
  const frame = page.frameLocator("#trends iframe");
  await expect(frame.locator("html")).toHaveAttribute("data-theme", "dark");

  await page.getByRole("button", { name: "Switch to light theme" }).click();          // the frame follows a later change
  await expect(frame.locator("html")).toHaveAttribute("data-theme", "light");
  await page.getByRole("button", { name: "Switch to dark theme" }).click();

  await page.reload();                                                                // the choice, not the system's setting
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await page.goto("/trends.html");                                                    // the same choice on the page of its own
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  await page.getByRole("button", { name: "Switch to light theme" }).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
  await page.getByRole("link", { name: "Ask a question" }).click();                   // and back on the main page
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
});

test("the logo is the team's file, its eyes hold still when asked to, and the page's icons load", async ({ page, request }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto("/");
  await expect(page.getByRole("img", { name: "FOMOsavior" })).toBeVisible();
  const eyes = page.locator(".site-header .logo-eye");
  await expect(eyes).toHaveCount(2);
  expect(await eyes.first().evaluate((el) => getComputedStyle(el).animationName)).toBe("none");
  await page.emulateMedia({ reducedMotion: "no-preference" });
  expect(await eyes.first().evaluate((el) => getComputedStyle(el).animationName)).toBe("fomo-blink");

  // a missing file would be answered with the page itself, so the type is checked, not only the status
  for (const [file, type] of [["/logo/fomosavior_logo_pill_eyes.svg", /svg/], ["/favicon.svg", /svg/],
                              ["/favicon.ico", /icon/], ["/apple-touch-icon.png", /png/]]) {
    const res = await request.get(file);
    expect(res.ok(), file).toBeTruthy();
    expect(res.headers()["content-type"], file).toMatch(type);
  }
});

test("while an answer is on its way the page says so, the eyes move, and a second press sends nothing", async ({ page }) => {
  let asks = 0;
  await page.route("**/ask", async (route) => {       // the answer is held back for a moment, not replaced
    if (route.request().method() === "POST") asks += 1;
    await new Promise((resolve) => setTimeout(resolve, 1500));
    await route.continue();
  });
  await page.goto("/");
  const box = page.getByRole("textbox");
  await box.fill(QUESTION);
  await box.press("Enter");
  await box.press("Enter");
  await expect(page.getByRole("status")).toContainText("Working on it");
  await expect(page.getByRole("button", { name: "Thinking..." })).toBeDisabled();
  await expect(page.locator(".site-header .logo-svg")).toHaveClass(/is-busy/);
  await expect(page.getByText("Answer", { exact: true })).toBeVisible();
  await expect(page.getByRole("status")).toHaveCount(0);
  await expect(page.locator(".site-header .logo-svg")).not.toHaveClass(/is-busy/);
  expect(asks).toBe(1);
});

test("an example question fills the box and is sent only by the visitor", async ({ page }) => {
  let asks = 0;
  page.on("request", (r) => { if (r.method() === "POST" && r.url().endsWith("/ask")) asks += 1; });
  await page.goto("/");
  await page.getByRole("button", { name: "What is uv?" }).click();
  await expect(page.getByRole("textbox")).toHaveValue("What is uv?");
  await page.waitForTimeout(300);
  expect(asks).toBe(0);
});

test("the main page and the trends page state the same data release, and say the questions are simulated", async ({ page }) => {
  await page.goto("/");
  const foot = await page.locator(".site-footer").innerText();
  const release = /data release (\S+)\)/.exec(foot)?.[1];
  expect(release).toBeTruthy();
  await expect(page.locator(".site-footer")).toContainText("not refreshed with the metrics");   // documents are older
  await page.goto("/trends.html");
  await expect(page.locator("#prov")).toContainText(release);
  await expect(page.getByRole("note")).toContainText("not real visitor activity");
});

// desktop windows at 100% zoom (one CSS pixel per screen pixel), a scrollbar's width under 1440 included
for (const [width, height] of [[1366, 768], [1440, 900], [1920, 1080]]) {
  test(`a ${width}px desktop window: wide content, a large headline and question box, example cards two by two`, async ({ page }) => {
    const problems = watch(page);
    await page.setViewportSize({ width, height });
    await page.goto("/");
    expect(await overflow(page)).toBeLessThanOrEqual(0);
    const content = await contentWidth(page);
    expect(content).toBeGreaterThanOrEqual(1200);                      // not a narrow column in a wide window
    expect(content).toBeLessThanOrEqual(1280);
    const m = await page.evaluate(() => {
      const px = (sel, prop) => parseFloat(getComputedStyle(document.querySelector(sel))[prop]);
      const rect = (sel) => document.querySelector(sel).getBoundingClientRect();
      const cards = [...document.querySelectorAll(".examples-grid .example")].map((b) => b.getBoundingClientRect());
      const list = document.querySelector(".domain-list");
      return {
        h1: px(".hero h1", "fontSize"), logo: rect(".site-header .logo-svg").height, mascot: rect(".hero .mascot svg").height,
        box: rect(".ask").width, boxFont: px(".ask-input", "fontSize"), fact: px(".fact-value", "fontSize"),
        columns: new Set(cards.map((r) => Math.round(r.left))).size, rows: new Set(cards.map((r) => Math.round(r.top))).size,
        icons: document.querySelectorAll(".examples-grid .example-icon svg").length,
        listScrolls: list.scrollHeight > list.clientHeight + 1 || /auto|scroll/.test(getComputedStyle(list).overflowY),
      };
    });
    expect(m.h1).toBeGreaterThanOrEqual(48);
    expect(m.h1).toBeLessThanOrEqual(56);
    expect(m.logo).toBeGreaterThanOrEqual(36);
    expect(m.mascot).toBeGreaterThanOrEqual(48);
    expect(m.box).toBeGreaterThanOrEqual(900);
    expect(m.boxFont).toBeGreaterThanOrEqual(17);
    expect(m.fact).toBeGreaterThanOrEqual(26);
    expect([m.columns, m.rows, m.icons]).toEqual([2, 2, 4]);
    expect(m.listScrolls).toBe(false);                                 // open, the areas have no scrollbar of their own
    await expect(page.getByRole("searchbox", { name: "Search areas" })).toBeVisible();
    expect(problems).toEqual([]);
  });
}

for (const [width, height] of [[1440, 900], [390, HEIGHT]]) {
  test(`a ${width}px window: a long question wraps inside the box, nothing is cut off, Shift+Enter adds a line and sends nothing`, async ({ page }) => {
    let asks = 0;
    page.on("request", (r) => { if (r.method() === "POST" && r.url().endsWith("/ask")) asks += 1; });
    await page.setViewportSize({ width, height });
    await page.goto("/");
    const box = page.getByRole("textbox", { name: "Your question" });
    const empty = (await box.boundingBox()).height;
    await box.fill(LONG);
    const filled = await box.evaluate((el) => ({ height: el.getBoundingClientRect().height,
      hidden: el.scrollHeight - el.clientHeight, sideways: el.scrollWidth - el.clientWidth }));
    expect(filled.height).toBeGreaterThan(empty + 20);                 // it grew a line or more
    expect(filled.hidden).toBeLessThanOrEqual(1);                      // and shows all of it
    expect(filled.sideways).toBeLessThanOrEqual(0);
    expect(await overflow(page)).toBeLessThanOrEqual(0);
    await box.press("Shift+Enter");
    await expect(box).toHaveValue(`${LONG}\n`);
    await page.waitForTimeout(300);
    expect(asks).toBe(0);
  });
}

test("the answer, the areas and the trends page keep the main page's width and header", async ({ page }) => {
  const problems = watch(page);
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/");
  const content = Math.round(await contentWidth(page));
  const logo = (await page.locator(".site-header .logo-svg").boundingBox()).height;
  await page.getByRole("textbox").fill(QUESTION);
  await page.getByRole("button", { name: "Ask" }).click();
  await expect(page.getByRole("table")).toBeVisible();
  for (const part of [".hero .ask", ".results", ".domains"]) {
    expect(Math.round((await page.locator(part).boundingBox()).width), part).toBe(content);
  }
  await page.locator("#trends").scrollIntoViewIfNeeded();
  expect(Math.round((await page.locator("#trends iframe").boundingBox()).width)).toBe(content);

  await page.goto("/trends.html");
  expect(Math.round(await contentWidth(page, "main"))).toBe(content);
  expect((await page.locator(".top .logo").boundingBox()).height).toBe(logo);
  expect(await overflow(page)).toBeLessThanOrEqual(0);
  expect(problems).toEqual([]);
});
