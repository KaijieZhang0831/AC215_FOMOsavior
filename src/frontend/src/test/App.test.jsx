// Integration tests of the page: App with its components and the API client, the network replaced by a fake fetch.
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import App from "../App.jsx";

function reply(body, status = 200) {
  return Promise.resolve({ ok: status < 400, status, json: () => Promise.resolve(body) });
}

const ANSWER = {
  session_id: "s1", question: "q", behavior: "answer", answer: "Turso gained the most stars.",
  definition: "stars gained in 30 days", sql: "SELECT repo_name FROM repo_trends",
  table: { columns: ["repo_name"], rows: [["tursodatabase/turso"]], truncated: false },
  sources: [], data_window: { start: "2026-09-28", end: "2026-10-28" }, error: null,
  trace: { latency_ms: 900, model: "fake", steps_ms: {} },
};

async function ask(question) {
  await userEvent.type(screen.getByRole("textbox"), question);
  await userEvent.click(screen.getByRole("button", { name: "Ask" }));
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

describe("App", () => {
  it("starts with an empty state that says what will appear", () => {
    render(<App />);
    expect(screen.getByText(/The SQL, metric definition, data window and sources/)).toBeInTheDocument();
  });

  it("sends the question to POST /ask and shows the answer with its evidence", async () => {
    const fetch = vi.fn(() => reply(ANSWER));
    vi.stubGlobal("fetch", fetch);
    render(<App />);
    await ask("Which Rust databases are hot?");
    expect(await screen.findByText("Turso gained the most stars.")).toBeInTheDocument();
    expect(screen.getByText("stars gained in 30 days")).toBeInTheDocument();
    const [url, init] = fetch.mock.calls[0];
    expect(url).toMatch(/\/ask$/);
    expect(JSON.parse(init.body)).toEqual({ question: "Which Rust databases are hot?", session_id: null });
  });

  it("keeps the session for a reply to a clarifying question", async () => {
    const fetch = vi.fn()
      .mockReturnValueOnce(reply({ ...ANSWER, behavior: "clarify", answer: "Stars or downloads?", table: null }))
      .mockReturnValueOnce(reply(ANSWER));
    vi.stubGlobal("fetch", fetch);
    render(<App />);
    await ask("What is popular?");
    expect(await screen.findByText("Stars or downloads?")).toBeInTheDocument();
    await ask("stars");
    expect(await screen.findByText("Turso gained the most stars.")).toBeInTheDocument();
    expect(JSON.parse(fetch.mock.calls[1][1].body).session_id).toBe("s1");
  });

  it("shows an error when the API cannot be reached", async () => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.reject(new Error("Failed to fetch"))));
    render(<App />);
    await ask("anything");
    expect(await screen.findByText(/Cannot reach the agent API/)).toBeInTheDocument();
    expect(screen.getByText(/http:\/\/localhost:8000\/health/)).toBeInTheDocument();
  });

  it("points the error at the page's own address when VITE_API_URL is / (Kubernetes)", async () => {
    vi.stubEnv("VITE_API_URL", "/");
    vi.stubGlobal("fetch", vi.fn(() => Promise.reject(new Error("Failed to fetch"))));
    render(<App />);
    await ask("anything");
    expect(await screen.findByText(new RegExp(`\\(${window.location.origin}/health\\)`))).toBeInTheDocument();
  });

  it("shows an error when the API answers with an HTTP error", async () => {
    vi.stubGlobal("fetch", vi.fn(() => reply({ detail: "bad" }, 422)));
    render(<App />);
    await ask("anything");
    expect(await screen.findByText(/POST \/ask failed: 422/)).toBeInTheDocument();
  });

  it("shows the API's wait message when there are too many questions (429)", async () => {
    const detail = { error: "rate_limited", limit: "global", retry_after_s: 30,
      message: "The demo is getting a lot of questions right now. Please try again in 30 seconds." };
    vi.stubGlobal("fetch", vi.fn(() => reply({ detail }, 429)));
    render(<App />);
    await ask("anything");
    expect(await screen.findByText(/Please try again in 30 seconds/)).toBeInTheDocument();
    expect(screen.queryByText(/Cannot reach the agent API/)).not.toBeInTheDocument();
  });

  it("New chat forgets the session on the server and clears the page", async () => {
    const fetch = vi.fn((url) => (url.endsWith("/ask") ? reply(ANSWER) : Promise.resolve({ ok: true })));
    vi.stubGlobal("fetch", fetch);
    render(<App />);
    await ask("Which Rust databases are hot?");
    expect(await screen.findByText("Turso gained the most stars.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "New chat" }));
    expect(screen.queryByText("Turso gained the most stars.")).not.toBeInTheDocument();
    const [url, init] = fetch.mock.calls[1];
    expect(url).toMatch(/\/sessions\/s1$/);
    expect(init.method).toBe("DELETE");
  });

  it("does not send an empty question", async () => {
    const fetch = vi.fn(() => reply(ANSWER));
    vi.stubGlobal("fetch", fetch);
    render(<App />);
    await userEvent.click(screen.getByRole("button", { name: "Ask" }));
    expect(fetch).not.toHaveBeenCalled();
  });
});
