// Layout, theme and data in a real browser, for the visitors who arrive by QR code on a phone: nothing wider than
// the window at phone widths, the question box on the first screen, the areas folded, the theme switch, the logo,
// the waiting state, one request per question, and one data release on both pages. On a desktop window at 100%
// zoom: wide content, a large headline, a wide question field (with the logo's face) that keeps a long question
// whole, one row of example chips, the data strip, and one width for the answer, the areas and the trends page.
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
    const menu = page.getByRole("button", { name: "Menu" });                // Areas and Trends live behind it on a phone
    for (const control of [menu, page.getByRole("button", { name: "New chat" }),
                           page.getByRole("button", { name: /Switch to (light|dark) theme/ })]) {
      const edge = await control.boundingBox();
      expect(edge.x).toBeGreaterThanOrEqual(0);
      expect(edge.x + edge.width).toBeLessThanOrEqual(width);            // the header's controls are not cut off
    }
    await menu.click();
    for (const name of ["Areas", "Trends"]) {
      const edge = await page.getByRole("link", { name }).boundingBox();
      expect(edge.x).toBeGreaterThanOrEqual(0);
      expect(edge.x + edge.width).toBeLessThanOrEqual(width);
      expect(edge.height).toBeGreaterThanOrEqual(44);                    // finger-sized
    }
    await page.keyboard.press("Escape");
    await expect(page.getByRole("link", { name: "Trends" })).toHaveCount(0);

    const rows = page.locator("#areas .area-row");
    await expect(rows).toHaveCount(4);                                   // the 63 areas do not fill the phone
    const lefts = await rows.evaluateAll((els) => els.map((el) => Math.round(el.getBoundingClientRect().left)));
    expect(new Set(lefts).size).toBe(1);                                 // one column
    await expect(page.getByRole("searchbox", { name: "Search areas" })).toBeVisible();
    await page.getByRole("button", { name: /^View all \d+ areas$/ }).click();
    expect(await overflow(page)).toBeLessThanOrEqual(0);

    await page.locator("#trends").scrollIntoViewIfNeeded();              // the frame at the foot loads when it is near
    const frame = page.frameLocator("#trends iframe");
    await expect(frame.locator("#asked button").first()).toBeVisible();
    expect(await overflow(frame.locator("html"))).toBeLessThanOrEqual(0);
    expect(await overflow(page)).toBeLessThanOrEqual(0);

    await page.goto("/trends.html");
    await expect(page.locator("#asked button").first()).toBeVisible();
    expect(await overflow(page)).toBeLessThanOrEqual(0);
    await page.getByRole("button", { name: "Word cloud" }).click();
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

test("with reduced motion nothing moves while an answer is on its way: the dots, the logo's and the mascot's eyes", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.route("**/ask", async (route) => {       // the answer is held back for a moment, not replaced
    await new Promise((resolve) => setTimeout(resolve, 1500));
    await route.continue();
  });
  await page.goto("/");
  await page.getByRole("textbox").fill(QUESTION);
  await page.getByRole("textbox").press("Enter");
  await expect(page.getByRole("status")).toContainText("Working on it...");
  const moving = await page.$$eval(".site-header .logo-eye, .card.progress .logo-eye, .progress-text .dots span",
    (els) => els.map((el) => getComputedStyle(el).animationName).filter((name) => name !== "none"));
  expect(moving).toEqual([]);
  // held still, all three dots show
  expect(await page.$$eval(".progress-text .dots span", (els) => els.map((el) => getComputedStyle(el).opacity))).toEqual(["1", "1", "1"]);
  await page.emulateMedia({ reducedMotion: "no-preference" });                      // and they move again when allowed
  expect(await page.locator(".progress-text .dots span").nth(1).evaluate((el) => getComputedStyle(el).animationName)).toBe("fomo-dot2");
  expect(await page.locator(".site-header .logo-eye").first().evaluate((el) => getComputedStyle(el).animationName)).toBe("fomo-look");
  await expect(page.getByText("Answer", { exact: true })).toBeVisible();
});

test("an example question fills the box and is sent only by the visitor", async ({ page }) => {
  let asks = 0;
  page.on("request", (r) => { if (r.method() === "POST" && r.url().endsWith("/ask")) asks += 1; });
  await page.goto("/");
  // the browser's accessible name of a chip: the words on it, then the question it fills in
  const chip = page.getByRole("button", { name: "vLLM vs Ollama: Compare vLLM and Ollama.", exact: true });
  await expect(chip).toHaveText("vLLM vs Ollama");
  await chip.click();
  await expect(page.getByRole("textbox")).toHaveValue("Compare vLLM and Ollama.");
  await expect(page.getByRole("textbox")).toBeFocused();
  await page.getByRole("button", { name: "What is uv?", exact: true }).click();
  await expect(page.getByRole("textbox")).toHaveValue("What is uv?");
  await page.waitForTimeout(300);
  expect(asks).toBe(0);
});

test("the main page and the trends page state the same data release, and say the questions are simulated", async ({ page }) => {
  await page.goto("/");
  const release = (await page.locator('.site-footer [data-fact="release"]').innerText()).trim();
  expect(release).toMatch(/^v\d/);
  await expect(page.locator(".site-footer")).toContainText("not refreshed with the metrics");   // documents are older
  await page.goto("/trends.html");
  await expect(page.locator("#prov")).toContainText(release);
  await expect(page.getByRole("note")).toContainText("not real visitor activity");
});

test("trends: ranked by default, the view switch, the filters and keyword picks work; colours are neutral but the accent", async ({ page }) => {
  const problems = watch(page);
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/trends.html");
  await expect(page.getByRole("note")).toContainText("Demo data");                    // said in words, not by colour alone
  await expect(page.locator("#asked button")).toHaveCount(10);
  await expect(page.locator("#cloud-box")).toBeHidden();
  const first = (await page.locator("#asked .kw-name").first().innerText()).trim();
  await expect(page.locator("#kw")).toHaveText(first);                                // the most asked word is followed
  const third = page.locator("#asked button").nth(2);
  const word = (await third.locator(".kw-name").innerText()).trim();
  await third.click();
  await expect(page.locator("#kw")).toHaveText(word);
  await expect(page.locator("#asked button").nth(2)).toHaveAttribute("aria-pressed", "true");
  await expect(page.locator("#tl-title")).toContainText(`mentioning ${word}: a rolling 7-day total, every 6 hours`);

  expect(await page.locator("#leaders li").count()).toBeLessThanOrEqual(5);        // the top five first
  const more = page.getByRole("button", { name: /^Show all \d+$/ });
  if (await more.count()) {
    await more.click();
    expect(await page.locator("#leaders li").count()).toBeGreaterThan(5);
  }
  const latest = await page.locator("#kw-count").innerText();
  await page.locator("#chart").scrollIntoViewIfNeeded();
  const box = await page.locator("#chart").boundingBox();                             // hover travels in time
  await page.mouse.move(box.x + box.width * 0.3, box.y + box.height / 2);
  await expect(page.locator("#kw-count")).not.toHaveText(latest);
  await page.mouse.move(box.x - 40, box.y + box.height / 2);                         // leaving (sideways, on screen) comes back
  await expect(page.locator("#kw-count")).toHaveText(latest);

  await page.getByRole("button", { name: "24 hours" }).click();
  await expect(page.locator("#when")).toContainText("past 24 hours");
  await expect(page.locator("#tl-title")).toContainText("rolling 24-hour total");
  await page.getByRole("button", { name: "Areas", exact: true }).click();
  await expect(page.locator("#asked .kw-name").first()).toBeVisible();
  await page.getByRole("button", { name: "Word cloud" }).click();
  await expect(page.locator("#cloud span").first()).toBeVisible();
  await expect(page.locator("#asked-box")).toBeHidden();
  await expect(page.locator("details.posts")).not.toHaveAttribute("open");
  await expect(page.locator("details.posts summary")).toHaveText("Sample cited posts (simulated)");

  // colour: the cloud in neutral steps or the accent, stars neutral, growth in the accent
  const colours = await page.evaluate(() => {
    const css = getComputedStyle(document.documentElement);
    const v = (name) => { const el = document.createElement("i"); el.style.color = `var(${name})`; document.body.appendChild(el);
                          const c = getComputedStyle(el).color; el.remove(); return c; };
    const allowed = ["--muted", "--fg-2", "--fg", "--accent"].map(v);
    const cloud = [...document.querySelectorAll("#cloud span")].map((el) => getComputedStyle(el).color);
    const star = document.querySelector(".stars");
    return { cloudOk: cloud.every((c) => allowed.includes(c)), star: star ? getComputedStyle(star).color : v("--fg-2"),
             fg2: v("--fg-2"), scheme: css.colorScheme };
  });
  expect(colours.cloudOk).toBe(true);
  expect(colours.star).toBe(colours.fg2);
  expect(await overflow(page)).toBeLessThanOrEqual(0);
  expect(problems).toEqual([]);
});

// desktop windows at 100% zoom (one CSS pixel per screen pixel), a scrollbar's width under 1440 included
for (const [width, height] of [[1366, 768], [1440, 900], [1920, 1080]]) {
  test(`a ${width}px desktop window: wide content, a large headline, the field with its face, one row of chips, the data strip`, async ({ page }) => {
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
      const chips = [...document.querySelectorAll(".suggestions .chip")].map((b) => b.getBoundingClientRect());
      return {
        h1: px(".hero h1", "fontSize"), logo: rect(".site-header .logo-svg").height,
        face: rect(".ask-field .mascot svg"), field: rect(".ask-field"), box: rect(".ask-input"),
        boxFont: px(".ask-input", "fontSize"), stat: px(".stat dd", "fontSize"), stats: document.querySelectorAll(".stats .stat").length,
        hairline: getComputedStyle(document.querySelectorAll(".stats .stat")[1]).borderLeftWidth,
        chips: chips.length, chipRows: new Set(chips.map((r) => Math.round(r.top))).size,
        chipsBottom: rect(".suggestions").bottom, h1Top: rect(".hero h1").top,
        tile: document.querySelector(".hero-inner > .mascot"), tagline: document.querySelector(".tagline"),
        areas: rect("#areas").height, areaRows: document.querySelectorAll("#areas .area-row").length,
        areaColumns: new Set([...document.querySelectorAll("#areas .area-row")].map((r) => Math.round(r.getBoundingClientRect().left))).size,
        listScrolls: [...document.querySelectorAll("#areas, #areas *")].some((el) => /auto|scroll/.test(getComputedStyle(el).overflowY)
                                                                                    || el.scrollHeight > el.clientHeight + 1 && getComputedStyle(el).overflowY !== "visible"),
      };
    });
    expect(m.h1).toBeGreaterThanOrEqual(60);                           // clamp(40px, 5.4vw, 68px) on a desktop
    expect(m.h1).toBeLessThanOrEqual(68);
    expect(m.logo).toBeGreaterThanOrEqual(36);
    expect(m.face.height).toBeGreaterThanOrEqual(16);                  // the face in the field, about 24 px tall
    expect(m.face.height).toBeLessThanOrEqual(26);
    expect(m.face.width).toBeLessThanOrEqual(64);
    expect(m.face.left).toBeLessThan(m.box.left);                      // left of the text
    expect(m.field.width).toBeGreaterThanOrEqual(900);
    expect(m.boxFont).toBeGreaterThanOrEqual(17);
    expect([m.stats, m.hairline]).toEqual([3, "1px"]);                 // one strip, hairlines between
    expect(m.stat).toBeGreaterThanOrEqual(24);
    expect([m.chips, m.chipRows]).toEqual([4, 1]);                     // one row of chips
    expect([m.tile, m.tagline]).toEqual([null, null]);                 // no tile above the headline, no tagline
    if (height >= 900) expect(m.chipsBottom).toBeLessThanOrEqual(height);   // headline, field and chips on the first screen
    expect(m.areas).toBeLessThanOrEqual(560);                          // the default areas: short
    expect([m.areaRows, m.areaColumns]).toEqual([9, 3]);
    expect(m.listScrolls).toBe(false);                                 // nothing in the areas scrolls on its own
    await expect(page.getByRole("searchbox", { name: "Search areas" })).toBeVisible();
    expect(problems).toEqual([]);
  });
}

test("every answer shows its work: four items in a row on a desktop, one column on a phone, before the areas", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/");
  const section = page.getByRole("region", { name: "Every answer shows its work." });
  await expect(section.locator(".how-item")).toHaveCount(4);
  const tops = await section.locator(".how-item").evaluateAll((els) => els.map((el) => Math.round(el.getBoundingClientRect().top)));
  expect(new Set(tops).size).toBe(1);                                   // one row
  const y = async (sel) => (await page.locator(sel).boundingBox()).y;
  expect(await y(".stats")).toBeLessThan(await y(".how"));
  expect(await y(".how")).toBeLessThan(await y("#areas"));
  await page.setViewportSize({ width: 390, height: 844 });
  const lefts = await section.locator(".how-item").evaluateAll((els) => els.map((el) => Math.round(el.getBoundingClientRect().left)));
  expect(new Set(lefts).size).toBe(1);                                  // stacked
  expect(await overflow(page)).toBeLessThanOrEqual(0);
});

test("the first screen: headline, question field and chips at 1440x900; the field at 390x844", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/");
  for (const part of [page.getByRole("heading", { level: 1 }), page.getByRole("textbox"),
                      page.getByRole("group", { name: "Example questions" })]) {
    await expect(part).toBeInViewport({ ratio: 1 });
  }
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/");
  await expect(page.getByRole("textbox")).toBeInViewport({ ratio: 1 });
  expect(await overflow(page)).toBeLessThanOrEqual(0);
});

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
  for (const part of [".hero .ask-field", ".results", ".areas"]) {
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

test("every area is reachable by keyboard, a search finds areas in any category, and picking one sends nothing", async ({ page }) => {
  let asks = 0;
  page.on("request", (r) => { if (r.method() === "POST" && r.url().endsWith("/ask")) asks += 1; });
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/");
  const tabs = page.getByRole("tab");
  await tabs.first().focus();
  await page.keyboard.press("End");                                     // the last category, by keyboard
  await expect(tabs.last()).toHaveAttribute("aria-selected", "true");
  const total = Number((await tabs.last().innerText()).match(/(\d+)\s*$/)[1]);
  const focused = () => page.evaluate(() => document.activeElement?.textContent?.trim() || "");
  for (let i = 0; i < 20 && !/^Show all/.test(await focused()); i += 1) await page.keyboard.press("Tab");
  await page.keyboard.press("Enter");                                   // "Show all N"
  await expect(page.locator("#areas .area-row")).toHaveCount(total);
  await page.keyboard.press("Shift+Tab");                               // back to the last area of the category
  const last = await page.evaluate(() => document.activeElement.getAttribute("aria-label"));
  await page.keyboard.press("Enter");
  await expect(page.getByRole("textbox")).toHaveValue(new RegExp(`^Which projects in ${last.replace(/, \d+ repos$/, "")}`));
  await expect(page.getByRole("textbox")).toBeFocused();

  await tabs.first().click();
  await page.getByRole("searchbox", { name: "Search areas" }).fill("quantum");      // not in the selected category
  await expect(page.getByRole("status").filter({ hasText: "match" })).toContainText("1 area match “quantum”");
  await page.getByRole("button", { name: /^Quantum computing software, \d+ repos$/ }).click();
  await expect(page.getByRole("textbox")).toHaveValue(/Quantum computing software/);
  await page.getByRole("searchbox", { name: "Search areas" }).fill("");
  await page.getByRole("button", { name: /^View all \d+ areas$/ }).click();
  await expect(page.locator("#areas .area-row")).toHaveCount(63);
  await page.waitForTimeout(300);
  expect(asks).toBe(0);
});
