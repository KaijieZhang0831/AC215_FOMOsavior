// System tests: the user flows in a real browser, through the frontend, agent-api, the database and the (offline)
// model. Run against the demo stack (docker-compose.demo.yml), whose fake LLM prefixes its answers "[fake LLM]".
import { expect, test } from "@playwright/test";

const API_URL = process.env.E2E_API_URL || "http://localhost:8000";

async function ask(page, question) {
  await page.getByRole("textbox").fill(question);
  await page.getByRole("button", { name: "Ask" }).click();
}

test("the API is up and reports its setup", async ({ request }) => {
  const res = await request.get(`${API_URL}/health`);
  expect(res.ok()).toBeTruthy();
  expect(await res.json()).toMatchObject({ status: "ok", llm: "fake", db_exists: true });
});

test("asking a question shows the answer, the result table and how it was measured", async ({ page }) => {
  await page.goto("/");
  await ask(page, "Which Rust database projects gained the most stars in the past 30 days?");
  await expect(page.getByText("Answer", { exact: true })).toBeVisible();
  await expect(page.getByText(/\[fake LLM\] The query returned/)).toBeVisible();
  await expect(page.getByRole("table")).toBeVisible();
  await expect(page.getByText("What this answer is based on")).toBeVisible();
  await page.getByText("Show SQL").click();
  await expect(page.locator("pre.sql")).toContainText("SELECT");
});

test("a vague question gets a clarifying question, and the reply continues the conversation", async ({ page }) => {
  await page.goto("/");
  await ask(page, "What's the most popular Python package manager?");
  await expect(page.getByText("Needs clarification")).toBeVisible();
  await ask(page, "GitHub stars over the past 30 days");
  await expect(page.getByText("Answer", { exact: true })).toBeVisible();
});

test("a question the data cannot answer is refused", async ({ page }) => {
  await page.goto("/");
  await ask(page, "Which companies use uv in production?");
  await expect(page.getByText("Can't answer this one")).toBeVisible();
});

test("a question about a project is answered from its README, with the source linked", async ({ page }) => {
  await page.goto("/");
  await ask(page, "What is uv?");
  await expect(page.getByText(/\[fake LLM\] uv is a Python package and project manager/)).toBeVisible();
  await expect(page.getByRole("link", { name: "astral-sh/uv README" })).toBeVisible();
});

test("New chat clears the page", async ({ page }) => {
  await page.goto("/");
  await ask(page, "Which Rust database projects gained the most stars in the past 30 days?");
  await expect(page.getByText("Answer", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "New chat" }).click();
  await expect(page.getByText("Answer", { exact: true })).toHaveCount(0);
  await expect(page.getByRole("textbox")).toHaveValue("");
});

test("an answer asks for feedback, and POST /feedback is accepted through the page's API address", async ({ page }) => {
  await page.goto("/");
  await ask(page, "Which Rust database projects gained the most stars in the past 30 days?");
  await expect(page.getByText("Was this answer helpful?")).toBeVisible();
  await page.getByRole("button", { name: "No", exact: true }).click();
  await page.getByLabel(/What was missing or wrong/).fill("End-to-end test comment");
  const sent = page.waitForResponse((r) => r.url().endsWith("/feedback") && r.request().method() === "POST");
  await page.getByRole("button", { name: "Send" }).click();
  expect((await sent).status()).toBe(200);
  // recorded or not depends on FOMO_DEMAND_LOG (off by default); the page says which
  await expect(page.getByText(/Thanks/)).toBeVisible();
});

test("the feedback endpoint refuses what the contract does not allow", async ({ request }) => {
  const bad = await request.post(`${API_URL}/feedback`, { data: { session_id: "not an id!", helpful: true } });
  expect(bad.status()).toBe(422);
  const ok = await request.post(`${API_URL}/feedback`, { data: { session_id: "e2e_1", helpful: true } });
  expect(ok.status()).toBe(200);
  expect(await ok.json()).toMatchObject({ ok: true });
});

test("the trends page loads on its own and at the foot of the main page, marked as simulated", async ({ page }) => {
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.goto("/trends.html");
  await expect(page.getByRole("heading", { name: "Question trends" })).toBeVisible();
  await expect(page.getByRole("note")).toContainText(/simulated/i);
  await expect(page.getByRole("note")).toContainText("not real visitor activity");
  await expect(page.locator("#asked button").first()).toBeVisible();          // the ranked view is the default
  await page.getByRole("button", { name: "Word cloud" }).click();
  await expect(page.locator("#cloud span").first()).toBeVisible();
  await page.goto("/");
  await page.getByRole("link", { name: "Trends" }).click();
  const frame = page.frameLocator("#trends iframe");
  await expect(frame.getByRole("heading", { name: "Question trends" })).toBeVisible();
  await expect(frame.getByRole("note")).toContainText(/simulated/i);
  await expect(frame.locator("#asked button").first()).toBeVisible();
  expect(errors).toEqual([]);
});
