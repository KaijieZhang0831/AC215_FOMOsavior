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
  await expect(page.getByText("How this was measured")).toBeVisible();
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
