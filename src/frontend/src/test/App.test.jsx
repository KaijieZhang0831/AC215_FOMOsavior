// Integration tests of the page: App with its components and the API client, the network replaced by a fake fetch.
import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import App, { longDate } from "../App.jsx";
import { CHIP_LABELS, EXAMPLES } from "../components/QuestionBox.jsx";
import DOMAINS from "../domains.json";
import { THEME_KEY } from "../theme.js";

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
  it("starts by saying what every answer shows, without a made-up example answer", async () => {
    vi.stubGlobal("fetch", vi.fn(() => reply(ANSWER)));
    const { container } = render(<App />);
    const section = screen.getByRole("region", { name: "Every answer shows its work." });
    const items = [...section.querySelectorAll(".how-item")].map((li) => [li.querySelector("h3").textContent, li.querySelector("p").textContent]);
    expect(items).toEqual([
      ["SQL query", "The exact query behind the numbers."],
      ["Metric definition", "What was measured, and how."],
      ["Data window", "The dates the answer covers."],
      ["Sources", "The READMEs, release notes and posts it drew on."],
    ]);
    expect(section.querySelectorAll(".how-icon")).toHaveLength(4);
    expect(section.querySelector("table, pre, a")).toBeNull();              // no example numbers, SQL or sources
    const order = [...container.querySelectorAll(".stats, .how, #areas")].map((el) => el.className || el.id);
    expect(order).toEqual(["stats", "how", "areas"]);                        // between the data strip and the areas
    await ask("q");
    await screen.findByText("Turso gained the most stars.");
    expect(screen.queryByRole("region", { name: "Every answer shows its work." })).toBeNull();   // the real evidence is beside the answer
  });

  it("shows the question trends at the foot of the page, linked from the header", () => {
    const { container } = render(<App />);
    expect(screen.getByRole("link", { name: "Trends" })).toHaveAttribute("href", "#trends");
    expect(screen.queryByText(/other users care about/)).not.toBeInTheDocument();   // the sample is not "users"
    const frame = container.querySelector("#trends iframe");
    expect(frame).toHaveAttribute("src", "/trends.html?embed");
    window.dispatchEvent(new MessageEvent("message", { origin: window.location.origin,
                                                        data: { type: "fomo-trends-height", height: 1234 } }));
    window.dispatchEvent(new MessageEvent("message", { origin: "https://elsewhere.example",
                                                        data: { type: "fomo-trends-height", height: 1 } }));
    return waitFor(() => expect(frame.style.height).toBe("1234px"));
  });

  it("lists the tracked areas; one fills and focuses the question field and sends nothing", async () => {
    const fetch = vi.fn(() => reply(ANSWER));
    vi.stubGlobal("fetch", fetch);
    render(<App />);
    expect(screen.getByText(`${DOMAINS.domains.length} areas · ${DOMAINS.repos.toLocaleString("en-US")} repos. A repo in more than one area counts in each.`))
      .toBeInTheDocument();
    const area = screen.getByRole("button", { name: /^AI agents and agent frameworks, \d+ repos$/ });
    await userEvent.click(area);
    expect(screen.getByRole("textbox")).toHaveValue(
      "Which projects in AI agents and agent frameworks gained the most stars in the past 30 days?");
    expect(screen.getByRole("textbox")).toHaveFocus();
    expect(area).toHaveAttribute("aria-pressed", "true");
    expect(fetch).not.toHaveBeenCalled();
  });

  it("asks whether the answer helped and sends a comment when it did not", async () => {
    const fetch = vi.fn((url) => (url.endsWith("/ask") ? reply(ANSWER) : reply({ ok: true })));
    vi.stubGlobal("fetch", fetch);
    render(<App />);
    await ask("Which Rust databases are hot?");
    await screen.findByText("Turso gained the most stars.");
    await userEvent.click(screen.getByRole("button", { name: "No" }));
    await userEvent.type(screen.getByLabelText(/What was missing or wrong/), "The repo I want is not tracked");
    await userEvent.click(screen.getByRole("button", { name: "Send" }));
    expect(await screen.findByText("Thanks for the feedback.")).toBeInTheDocument();
    const [url, init] = fetch.mock.calls[1];
    expect(url).toMatch(/\/feedback$/);
    expect(JSON.parse(init.body)).toEqual({ session_id: "s1", helpful: false, comment: "The repo I want is not tracked" });
  });

  it("sends a plain yes, and says so when feedback cannot be sent", async () => {
    let feedbackOk = true;
    const fetch = vi.fn((url) => (url.endsWith("/ask") ? reply(ANSWER) : reply({}, feedbackOk ? 200 : 500)));
    vi.stubGlobal("fetch", fetch);
    render(<App />);
    await ask("q1");
    await screen.findByText("Turso gained the most stars.");
    await userEvent.click(screen.getByRole("button", { name: "Yes" }));
    expect(await screen.findByText("Thanks for the feedback.")).toBeInTheDocument();
    expect(JSON.parse(fetch.mock.calls[1][1].body)).toEqual({ session_id: "s1", helpful: true, comment: "" });
    feedbackOk = false;
    await ask("q2");                                             // a new answer gets a new question
    await userEvent.click(await screen.findByRole("button", { name: "Yes" }));
    expect(await screen.findByText(/Could not send the feedback/)).toBeInTheDocument();
  });

  it("says so when the server does not record feedback (the default)", async () => {
    vi.stubGlobal("fetch", vi.fn((url) => (url.endsWith("/ask") ? reply(ANSWER) : reply({ ok: true, recorded: false }))));
    render(<App />);
    await ask("q");
    await userEvent.click(await screen.findByRole("button", { name: "Yes" }));
    expect(await screen.findByText(/not recorded on this server/)).toBeInTheDocument();
  });

  it("tries the same question again after a failure", async () => {
    const fetch = vi.fn()
      .mockImplementationOnce(() => Promise.reject(new Error("Failed to fetch")))
      .mockReturnValueOnce(reply({ ...ANSWER, behavior: "error", answer: "The database is not available right now." }))
      .mockReturnValueOnce(reply(ANSWER));
    vi.stubGlobal("fetch", fetch);
    render(<App />);
    await ask("Which Rust databases are hot?");
    await userEvent.click(await screen.findByRole("button", { name: "Try again" }));
    expect(await screen.findByText("The database is not available right now.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Turso gained the most stars.")).toBeInTheDocument();
    expect(fetch.mock.calls.map((c) => JSON.parse(c[1].body).question)).toEqual(Array(3).fill("Which Rust databases are hot?"));
  });

  it("counts the seconds while it waits for an answer", async () => {
    let answer;
    vi.stubGlobal("fetch", vi.fn(() => new Promise((resolve) => { answer = resolve; })));
    render(<App />);
    await ask("slow question");
    expect(screen.getByRole("status")).toHaveTextContent(/Working on it\.\.\. 0 s/);
    answer({ ok: true, status: 200, json: () => Promise.resolve(ANSWER) });
    expect(await screen.findByText("Turso gained the most stars.")).toBeInTheDocument();
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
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

describe("theme, logo and layout", () => {
  // jsdom has no matchMedia: `light` is the system's colour scheme, `narrow` a phone-sized window
  function media({ light = false, narrow = false } = {}) {
    vi.stubGlobal("matchMedia", (query) => ({
      matches: query.includes("prefers-color-scheme") ? light : narrow, media: query,
      addEventListener: () => {}, removeEventListener: () => {},
    }));
  }

  afterEach(() => {
    window.localStorage.clear();
    delete document.documentElement.dataset.theme;
  });

  it("follows the system's theme until the visitor picks one, and keeps the choice", async () => {
    media({ light: true });
    const first = render(<App />);
    expect(document.documentElement.dataset.theme).toBe("light");
    await userEvent.click(screen.getByRole("button", { name: "Switch to dark theme" }));
    expect(document.documentElement.dataset.theme).toBe("dark");
    expect(window.localStorage.getItem(THEME_KEY)).toBe("dark");
    expect(screen.getByRole("button", { name: "Switch to light theme" })).toBeInTheDocument();
    first.unmount();
    render(<App />);                                   // the next visit: the choice, not the system's setting
    expect(document.documentElement.dataset.theme).toBe("dark");
  });

  it("is dark when the system says nothing, and tells the trends frame about a change", async () => {
    const { container } = render(<App />);
    expect(document.documentElement.dataset.theme).toBe("dark");
    const post = vi.spyOn(container.querySelector("#trends iframe").contentWindow, "postMessage");
    await userEvent.click(screen.getByRole("button", { name: "Switch to light theme" }));
    expect(post).toHaveBeenCalledWith({ type: "fomo-theme", theme: "light" }, window.location.origin);
  });

  it("draws the team's logo in the header and moves its eyes only while an answer is on its way", async () => {
    let answer;
    vi.stubGlobal("fetch", vi.fn(() => new Promise((resolve) => { answer = resolve; })));
    const { container } = render(<App />);
    const logo = screen.getByRole("img", { name: "FOMOsavior" });
    expect(container.querySelector(".site-header .logo-svg")).toBe(logo);
    expect(logo.querySelectorAll(".logo-eye")).toHaveLength(2);
    expect(logo).not.toHaveClass("is-busy");
    await ask("slow question");
    expect(logo).toHaveClass("is-busy");
    expect(screen.getByRole("status").querySelector(".mascot")).toHaveClass("is-busy");
    expect(container.querySelector(".ask-field .mascot")).toHaveClass("is-busy");   // the face in the field too
    expect(screen.getByRole("status")).not.toHaveTextContent(/plan|retriev|SQL|step/i);   // waiting, not made-up progress
    answer({ ok: true, status: 200, json: () => Promise.resolve(ANSWER) });
    await screen.findByText("Turso gained the most stars.");
    expect(logo).not.toHaveClass("is-busy");
  });

  it("sends one question however fast it is submitted", async () => {
    const fetch = vi.fn(() => new Promise(() => {}));
    vi.stubGlobal("fetch", fetch);
    render(<App />);
    const box = screen.getByRole("textbox");
    await userEvent.type(box, "one question");
    act(() => {                                        // twice before the page has drawn the disabled button
      box.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
      box.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    });
    expect(screen.getByRole("button", { name: "Thinking..." })).toBeDisabled();
    await userEvent.type(box, "{Enter}");
    expect(fetch).toHaveBeenCalledTimes(1);
  });

  it("leads with the slogan, keeps one H1 after the first question, and draws the field's face", async () => {
    vi.stubGlobal("fetch", vi.fn(() => reply(ANSWER)));
    const { container } = render(<App />);
    const h1 = screen.getByRole("heading", { level: 1 });
    expect(h1).toHaveTextContent("Escape the hype. Find the signal.");
    expect(h1.querySelector(".hl")).toHaveTextContent("signal");
    expect(screen.getByText(/Answers are built from tracked GitHub metrics and project docs/)).toBeInTheDocument();
    expect(container.querySelector(".hero .pixel-field")).toHaveAttribute("aria-hidden", "true");
    expect(container.querySelector(".hero-inner > .mascot")).toBeNull();          // no tile above the headline
    const face = container.querySelector(".ask-field .mascot");
    expect(face).toHaveAttribute("aria-hidden", "true");
    expect(face.nextElementSibling).toBe(screen.getByRole("textbox"));           // on the left, inside the field
    expect(container.querySelector(".tagline")).toBeNull();
    await ask("q");
    await screen.findByText("Turso gained the most stars.");
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    expect(container.querySelector(".pixel-field")).toBeNull();
  });

  it("the header's Areas link goes to the areas, and on a phone the menu holds Areas and Trends", async () => {
    media({ narrow: true });
    render(<App />);
    expect(screen.getByRole("link", { name: "Areas" })).toHaveAttribute("href", "#areas");
    expect(document.getElementById("areas")).toBe(screen.getByRole("region", { name: "Browse areas" }));
    const menu = screen.getByRole("button", { name: "Menu" });
    expect(menu).toHaveAttribute("aria-expanded", "false");
    await userEvent.click(menu);
    expect(menu).toHaveAttribute("aria-expanded", "true");
    expect(screen.getAllByRole("link", { name: "Trends" })).toHaveLength(2);     // the row's and the menu's
    await userEvent.keyboard("{Escape}");
    expect(menu).toHaveAttribute("aria-expanded", "false");
  });

  it("shows four areas of the first category on a phone, with the search and every way to the rest", async () => {
    media({ narrow: true });
    const { container } = render(<App />);
    expect(container.querySelectorAll("#areas .area-row")).toHaveLength(4);
    expect(screen.getByRole("searchbox", { name: "Search areas" })).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: `View all ${DOMAINS.domains.length} areas` }));
    expect(container.querySelectorAll("#areas .area-row")).toHaveLength(DOMAINS.domains.length);
  });

  it("an example chip fills and focuses the field and waits for the visitor to send it", async () => {
    const fetch = vi.fn(() => reply(ANSWER));
    vi.stubGlobal("fetch", fetch);
    render(<App />);
    for (const [i, example] of EXAMPLES.entries()) {
      // named by its label and the whole question (components.test.jsx has the exact names)
      const chip = screen.getByRole("button", { name: (name) => name.startsWith(CHIP_LABELS[i]) && name.endsWith(example) });
      expect(chip).toHaveTextContent(CHIP_LABELS[i]);                       // showing its short label
      await userEvent.click(chip);
      expect(screen.getByRole("textbox")).toHaveValue(example);
      expect(screen.getByRole("textbox")).toHaveFocus();
    }
    expect(fetch).not.toHaveBeenCalled();
  });

  it("keeps the example chips after the first answer, and they still only fill the field", async () => {
    const fetch = vi.fn(() => reply(ANSWER));
    vi.stubGlobal("fetch", fetch);
    render(<App />);
    await ask("Which Rust databases are hot?");
    await screen.findByText("Turso gained the most stars.");
    await userEvent.click(screen.getByRole("button", { name: "vLLM vs Ollama: Compare vLLM and Ollama." }));
    expect(screen.getByRole("textbox")).toHaveValue(EXAMPLES[1]);
    expect(fetch).toHaveBeenCalledTimes(1);
  });

  it("states its data from domains.json: areas, repos, dates and the release, none typed into the page", () => {
    const { container } = render(<App />);
    const stats = [...container.querySelectorAll(".stats .stat")]
      .map((s) => [s.querySelector("dt").textContent, s.querySelector("dd").textContent]);
    expect(stats).toEqual([
      ["tracked areas", `${DOMAINS.domains.length}`],
      // each repo once, though some are in two areas: the areas' own counts add up to more
      ["unique repos in these areas", DOMAINS.repos.toLocaleString("en-US")],
      ["repo metrics through", longDate(DOMAINS.as_of)],
    ]);
    const perArea = DOMAINS.domains.reduce((n, d) => n + (d.repo_count || 0), 0);
    expect(perArea).toBeGreaterThanOrEqual(DOMAINS.repos);
    expect(screen.getByText(/A repo in more than one area counts in each/)).toBeInTheDocument();
    const facts = [...container.querySelectorAll(".footer-facts > div")]
      .map((d) => [d.querySelector("dt").textContent, d.querySelector("dd").textContent]);
    expect(facts).toEqual([
      ["Repository metrics through", DOMAINS.as_of],
      ["Document corpus snapshot", `${DOMAINS.docs.generated_at} (not refreshed with the metrics)`],
      ["Data release", DOMAINS.data_version],
    ]);
    expect(container.querySelector(".site-footer .logo-svg")).toHaveAttribute("aria-hidden", "true");   // the header's logo names the site
    expect(screen.getByText("Answers are written by an AI model from this data and can be wrong. Check the evidence next to each answer."))
      .toBeInTheDocument();
    const foot = container.querySelector(".site-footer").textContent;
    expect(foot).toContain(DOMAINS.as_of);
    expect(foot).toContain(DOMAINS.data_version);
    // the documents are older than the metrics, and the page says so (training.domains --docs-manifest)
    expect(foot).toContain(DOMAINS.docs.generated_at);
    expect(foot).toMatch(/not refreshed with the metrics/);
    expect(screen.getByText(new RegExp(`Repo counts as of ${DOMAINS.as_of}`))).toBeInTheDocument();
    expect(longDate("2026-12-13")).toBe("Dec 13, 2026");
    expect(longDate("soon")).toBe("soon");
  });

  it("asks visitors to leave personal details out of a comment", async () => {
    vi.stubGlobal("fetch", vi.fn((url) => (url.endsWith("/ask") ? reply(ANSWER) : reply({ ok: true, recorded: false }))));
    render(<App />);
    await ask("q");
    await userEvent.click(await screen.findByRole("button", { name: "No" }));
    expect(screen.getByText(/please leave out personal details/)).toBeInTheDocument();
  });
});
