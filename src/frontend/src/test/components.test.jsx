// Unit tests: each component rendered on its own with a fixed AgentResponse (shape: src/agent/agent/contracts.py).
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { useState } from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import AnswerCard from "../components/AnswerCard.jsx";
import EvidencePanel, { StepTimes, copyText } from "../components/EvidencePanel.jsx";
import Markdown, { blocks } from "../components/Markdown.jsx";
import ErrorCard from "../components/ErrorCard.jsx";
import QuestionBox, { CHIP_LABELS, EXAMPLES } from "../components/QuestionBox.jsx";
import PixelField, { PIXELS } from "../components/PixelField.jsx";
import RefusalCard from "../components/RefusalCard.jsx";
import ClarifyRow from "../components/ClarifyRow.jsx";
import DomainsPanel from "../components/DomainsPanel.jsx";

const TABLE = { columns: ["repo_name", "stars_30d"], rows: [["tursodatabase/turso", 1200], ["surrealdb/surrealdb", null]],
                truncated: false };

describe("QuestionBox", () => {
  it("submits on the Ask button and on Enter", async () => {
    const onSubmit = vi.fn();
    render(<QuestionBox value="What is uv?" onChange={() => {}} onSubmit={onSubmit} loading={false} />);
    await userEvent.click(screen.getByRole("button", { name: "Ask" }));
    await userEvent.type(screen.getByRole("textbox"), "{Enter}");
    expect(onSubmit).toHaveBeenCalledTimes(2);
  });

  it("shows a loading state and disables the button while waiting", () => {
    render(<QuestionBox value="q" onChange={() => {}} onSubmit={() => {}} loading={true} />);
    expect(screen.getByRole("button", { name: "Thinking..." })).toBeDisabled();
  });

  it("fills the box from an example question", async () => {
    const onChange = vi.fn();
    render(<QuestionBox value="" onChange={onChange} onSubmit={() => {}} loading={false} />);
    await userEvent.click(screen.getByRole("button", { name: "What is uv?" }));
    expect(onChange).toHaveBeenCalledWith("What is uv?");
  });

  // what assistive technology announces for each chip: the words on it, then the question it fills in
  const CHIP_NAMES = [
    "What is uv?",
    "vLLM vs Ollama: Compare vLLM and Ollama.",
    "Rising AI agents: Which AI agent frameworks gained the most stars in the past 30 days?",
    "Rising Python repos: Which Python projects have gained the most stars in the past 30 days?",
  ];

  it("shows the examples as one row of chips: a short label, a click only fills", async () => {
    const onChange = vi.fn();
    const onSubmit = vi.fn();
    render(<QuestionBox value="" onChange={onChange} onSubmit={onSubmit} loading={false} />);
    const group = screen.getByRole("group", { name: "Example questions" });
    const chips = [...group.querySelectorAll("button.chip")];
    expect(chips.map((c) => c.textContent)).toEqual(["What is uv?", "vLLM vs Ollama", "Rising AI agents", "Rising Python repos"]);
    expect(CHIP_LABELS).toHaveLength(EXAMPLES.length);
    for (const [i, chip] of chips.entries()) {
      expect(screen.getByRole("button", { name: CHIP_NAMES[i] })).toBe(chip);
      await userEvent.click(chip);
      expect(onChange).toHaveBeenLastCalledWith(EXAMPLES[i]);
      expect(screen.getByRole("textbox")).toHaveFocus();
    }
    expect(onSubmit).not.toHaveBeenCalled();
  });

  it("names each chip by the words on it and then the whole question (WCAG 2.5.3 Label in Name)", () => {
    render(<QuestionBox value="" onChange={() => {}} onSubmit={() => {}} loading={false} />);
    const chips = [...screen.getByRole("group", { name: "Example questions" }).querySelectorAll("button.chip")];
    expect(chips).toHaveLength(CHIP_NAMES.length);
    for (const [i, chip] of chips.entries()) {
      expect(chip).toHaveAccessibleName(CHIP_NAMES[i]);
      expect(CHIP_NAMES[i].startsWith(chip.textContent)).toBe(true);   // the name begins with the visible label
      expect(CHIP_NAMES[i].endsWith(EXAMPLES[i])).toBe(true);          // and ends with the question it fills in
      expect(chip).toHaveAttribute("title", EXAMPLES[i]);              // the tooltip shows the question alone
    }
    // a label that is the question itself is not said twice
    expect(chips[0]).toHaveAccessibleName("What is uv?");
  });

  it("puts the logo's face inside the field, decorative, and moves its eyes only while waiting", () => {
    const { container, rerender } = render(<QuestionBox value="" onChange={() => {}} onSubmit={() => {}} loading={false} />);
    const face = container.querySelector(".ask-field > .mascot");
    expect(face).toHaveAttribute("aria-hidden", "true");
    expect(face).not.toHaveClass("is-busy");
    expect(face.querySelectorAll(".logo-eye")).toHaveLength(2);
    rerender(<QuestionBox value="q" onChange={() => {}} onSubmit={() => {}} loading={true} />);
    expect(face).toHaveClass("is-busy");
    expect(screen.getByRole("button", { name: "Thinking..." })).toBeDisabled();
  });

  it("keeps a long question whole: the box is a text area that grows with it", () => {
    const long = "Which open-source workflow orchestration projects gained the most stars in the past 30 days? ".repeat(4);
    const { rerender } = render(<QuestionBox value="" onChange={() => {}} onSubmit={() => {}} loading={false} />);
    const box = screen.getByRole("textbox", { name: "Your question" });
    expect(box.tagName).toBe("TEXTAREA");
    expect(box).toHaveAttribute("maxLength", "2000");
    // jsdom lays nothing out: this box reports a height that grows with its text, as a browser's does
    Object.defineProperty(box, "scrollHeight", { configurable: true, get() { return 52 + 26 * Math.floor(this.value.length / 80); } });
    rerender(<QuestionBox value="short" onChange={() => {}} onSubmit={() => {}} loading={false} />);
    expect(box.style.height).toBe("52px");
    rerender(<QuestionBox value={long} onChange={() => {}} onSubmit={() => {}} loading={false} />);
    expect(box).toHaveValue(long);
    expect(box.style.height).toBe(`${52 + 26 * Math.floor(long.length / 80)}px`);
  });

  it("asks on Enter, starts a new line on Shift+Enter, and does nothing on the Enter that ends a composition", async () => {
    function Box({ onSubmit }) {
      const [text, setText] = useState("");
      return <QuestionBox value={text} onChange={setText} onSubmit={onSubmit} loading={false} />;
    }
    const onSubmit = vi.fn();
    render(<Box onSubmit={onSubmit} />);
    const box = screen.getByRole("textbox", { name: "Your question" });
    await userEvent.type(box, "first line{Shift>}{Enter}{/Shift}second line");
    expect(box).toHaveValue("first line\nsecond line");
    expect(onSubmit).not.toHaveBeenCalled();
    fireEvent.keyDown(box, { key: "Enter", isComposing: true });     // e.g. choosing a Chinese word
    fireEvent.keyDown(box, { key: "Enter", keyCode: 229 });
    expect(onSubmit).not.toHaveBeenCalled();
    await userEvent.type(box, "{Enter}");
    expect(onSubmit).toHaveBeenCalledTimes(1);
    expect(box).toHaveValue("first line\nsecond line");              // Enter sent it, it did not add a line
    expect(box).toHaveAccessibleDescription("Enter to ask · Shift+Enter for a new line");
  });
});

describe("PixelField", () => {
  it("is static decoration: hidden from assistive technology, violet noise at 5-30%, three to five signal pixels", () => {
    const { container } = render(<PixelField />);
    const field = container.firstChild;
    expect(field).toHaveAttribute("aria-hidden", "true");
    expect(field.querySelectorAll(".pixel-signal rect")).toHaveLength(PIXELS.signal);
    expect(PIXELS.signal).toBeGreaterThanOrEqual(3);
    expect(PIXELS.signal).toBeLessThanOrEqual(5);
    expect(field.querySelectorAll(".pixel-noise rect")).toHaveLength(PIXELS.noise);
    expect(PIXELS.opacity[0]).toBeGreaterThanOrEqual(0.05);
    expect(PIXELS.opacity[1]).toBeLessThanOrEqual(0.3);
    expect(field.querySelector("animate, animateTransform, set, script, image, use")).toBeNull();   // nothing moves or loads
    for (const rect of field.querySelectorAll("rect")) {
      expect([rect.getAttribute("width"), rect.getAttribute("height")]).toEqual(["8", "8"]);
    }
  });
});

describe("AnswerCard", () => {
  it("shows the answer and the result table, with a dash for missing values", () => {
    render(<AnswerCard result={{ behavior: "answer", answer: "Turso leads.", table: TABLE }} />);
    expect(screen.getByText("Turso leads.")).toBeInTheDocument();
    expect(screen.getByRole("columnheader", { name: "stars_30d" })).toBeInTheDocument();
    expect(screen.getByRole("cell", { name: "1200" })).toBeInTheDocument();
    expect(screen.getByRole("cell", { name: "–" })).toBeInTheDocument();
  });

  it("marks a partial answer", () => {
    render(<AnswerCard result={{ behavior: "partial", answer: "Only stars.", table: null }} />);
    expect(screen.getByText("Partial answer")).toBeInTheDocument();
  });

  it("says so when the query returned no rows", () => {
    render(<AnswerCard result={{ behavior: "answer", answer: "None.", table: { columns: ["a"], rows: [], truncated: false } }} />);
    expect(screen.getByText("The query returned no matching rows.")).toBeInTheDocument();
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
  });
});

describe("EvidencePanel", () => {
  it("shows the definition, data window, SQL and linked sources", () => {
    render(<EvidencePanel result={{
      definition: "stars gained in 30 days", data_window: { start: "2026-09-28", end: "2026-10-28" },
      sql: "SELECT 1", trace: { latency_ms: 1234, model: "gemini-3.8-flash" },
      sources: [{ id: "readme:astral-sh/uv", source: "github_readme", title: "uv README", url: "https://github.com/astral-sh/uv" }],
    }} />);
    expect(screen.getByText("stars gained in 30 days")).toBeInTheDocument();
    expect(screen.getByText("SELECT 1")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "uv README" })).toHaveAttribute("href", "https://github.com/astral-sh/uv");
  });

  it("links only plain http(s) sources", () => {
    render(<EvidencePanel result={{ sources: [
      { id: "1", source: "hn_story", title: "Bad link", url: "javascript:alert(1)" },
      { id: "2", source: "readme", title: "Good link", url: "https://github.com/a/b" }] }} />);
    expect(screen.queryByRole("link", { name: "Bad link" })).not.toBeInTheDocument();
    expect(screen.getByText("Bad link")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Good link" })).toHaveAttribute("rel", "noopener noreferrer");
  });

  it("says when no document was cited, and how many were retrieved", () => {
    render(<EvidencePanel result={{ sql: "SELECT 1", sources: [], data_window: { end: "2026-10-28" },
      trace: { latency_ms: 10, model: "fake", retrieved_ids: ["a", "b", "c"], retrieval_error: null } }} />);
    expect(screen.getByText(/comes from the metrics database only/)).toBeInTheDocument();
    expect(screen.getByText(/3 documents retrieved, 0 cited/)).toBeInTheDocument();
    expect(screen.getByText("up to 2026-10-28")).toBeInTheDocument();
  });
});

describe("DomainsPanel", () => {
  // twelve areas in one category and three in another: more than the first nine of a category
  const AREAS = [
    ...Array.from({ length: 12 }, (_, i) => ({
      id: `d${i}`, name: i === 10 ? "Rust databases" : `Data area ${i + 1}`, description: i === 10 ? "Rust databases - engines" : `data ${i}`,
      group: "data and systems", repo_count: 30 + i, example: `Which projects in area ${i + 1} gained the most stars?`,
    })),
    { id: "w", name: "World models", description: "World models - simulators", group: "AI", repo_count: 7, example: "w?" },
    { id: "r", name: "Robotics", description: "Robotics - robots", group: "AI", repo_count: 5, example: "r?" },
    { id: "s", name: "Speech", description: "Speech - audio", group: "AI", repo_count: null, example: "s?" },
  ];
  const rows = () => [...document.querySelectorAll(".area-row")];
  const panel = (props = {}) => render(
    <DomainsPanel domains={AREAS} repos={40} asOf="2026-12-13" selected={null} onSelect={() => {}} {...props} />);

  afterEach(() => vi.unstubAllGlobals());

  it("starts with the first nine areas of the first category, a head line from the data and counts in the rows", () => {
    panel();
    expect(screen.getByRole("heading", { level: 2, name: "Browse areas" })).toBeInTheDocument();
    expect(screen.getByText("15 areas · 40 repos. A repo in more than one area counts in each.")).toBeInTheDocument();
    const tabs = screen.getAllByRole("tab");
    expect(tabs.map((t) => t.textContent)).toEqual(["Data and systems 12", "AI 3"]);
    expect(tabs.map((t) => t.getAttribute("aria-selected"))).toEqual(["true", "false"]);
    expect(rows()).toHaveLength(9);
    expect(screen.getByRole("button", { name: "Data area 1, 30 repos" })).toBeInTheDocument();
    expect(screen.queryByText(/tracked repos/)).toBeNull();                       // the head line explains the number
    expect(screen.getByText(/Repo counts as of 2026-12-13/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Show all 12" })).toHaveAttribute("aria-expanded", "false");
    expect(screen.getByRole("button", { name: "View all 15 areas" })).toBeInTheDocument();
  });

  it("switches category by click and by the arrow keys, Home and End", async () => {
    panel();
    const [data, ai] = screen.getAllByRole("tab");
    await userEvent.click(ai);
    expect(ai).toHaveAttribute("aria-selected", "true");
    expect(rows().map((r) => r.getAttribute("aria-label"))).toEqual(["World models, 7 repos", "Robotics, 5 repos", "Speech"]);
    expect(screen.queryByRole("button", { name: /^Show all/ })).toBeNull();      // three areas: nothing more to show
    await userEvent.keyboard("{ArrowRight}");                                   // wraps around to the first
    expect(data).toHaveAttribute("aria-selected", "true");
    expect(data).toHaveFocus();
    await userEvent.keyboard("{End}");
    expect(ai).toHaveFocus();
    await userEvent.keyboard("{Home}");
    expect(data).toHaveAttribute("aria-selected", "true");
    expect([data.tabIndex, ai.tabIndex]).toEqual([0, -1]);                      // one tab stop for the list of tabs
  });

  it("shows all of a category and fewer again, the toggle keeping the focus", async () => {
    panel();
    const toggle = screen.getByRole("button", { name: "Show all 12" });
    await userEvent.click(toggle);
    expect(rows()).toHaveLength(12);
    expect(toggle).toHaveTextContent("Show fewer");
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    await userEvent.click(toggle);
    expect(rows()).toHaveLength(9);
    expect(toggle).toHaveTextContent("Show all 12");
    expect(toggle).toHaveFocus();
  });

  it("views all areas, grouped under their categories, and goes back", async () => {
    panel();
    const all = screen.getByRole("button", { name: "View all 15 areas" });
    await userEvent.click(all);
    expect(rows()).toHaveLength(15);
    expect(screen.getAllByRole("heading", { level: 3 }).map((h) => h.textContent)).toEqual(["Data and systems 12", "AI 3"]);
    expect(all).toHaveTextContent("Show fewer");
    await userEvent.click(all);
    expect(rows()).toHaveLength(9);
    expect(all).toHaveFocus();
  });

  it("searches every area whatever is shown, marks the match, and Escape or Clear brings the view back", async () => {
    panel();
    await userEvent.click(screen.getAllByRole("tab")[1]);                       // AI selected
    const search = screen.getByRole("searchbox", { name: "Search areas" });
    await userEvent.type(search, "rust");                                       // in the other, unselected category
    expect(screen.getByRole("status")).toHaveTextContent("1 area match “rust”");
    expect(screen.getByRole("button", { name: "Rust databases, 40 repos" }).querySelector("mark")).toHaveTextContent("Rust");
    expect(screen.getByRole("tablist")).toHaveClass("is-dim");
    await userEvent.clear(search);
    await userEvent.type(search, "simulat");                                    // found by its description
    expect(screen.getByRole("button", { name: "World models, 7 repos" })).toBeInTheDocument();
    await userEvent.keyboard("{Escape}");
    expect(search).toHaveValue("");
    expect(screen.getAllByRole("tab")[1]).toHaveAttribute("aria-selected", "true");   // the tab from before
    await userEvent.type(search, "data area 1");
    expect(rows().length).toBe(3);                                              // 1, 10 and 12
    await userEvent.click(screen.getByRole("button", { name: "Clear search" }));
    expect(search).toHaveValue("");
    expect(rows().map((r) => r.getAttribute("aria-label"))[0]).toBe("World models, 7 repos");
  });

  it("says when nothing matches, with a button that clears the search", async () => {
    panel();
    await userEvent.type(screen.getByRole("searchbox", { name: "Search areas" }), "zzz");
    expect(screen.getByText("No areas match “zzz”.")).toBeInTheDocument();
    const clears = screen.getAllByRole("button", { name: "Clear search" });  // the field's x, and the one under the message
    expect(clears).toHaveLength(2);
    await userEvent.click(clears[1]);
    expect(rows()).toHaveLength(9);
  });

  it("reports the area picked and marks it as pressed", async () => {
    const onSelect = vi.fn();
    panel({ onSelect, selected: "d1" });
    expect(screen.getByRole("button", { name: "Data area 2, 31 repos" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("button", { name: "Data area 1, 30 repos" })).toHaveAttribute("aria-pressed", "false");
    await userEvent.click(screen.getByRole("button", { name: "Data area 3, 32 repos" }));
    expect(onSelect).toHaveBeenCalledWith(AREAS[2]);
  });

  it("shows the first four on a phone", () => {
    vi.stubGlobal("matchMedia", (query) => ({ matches: query.includes("max-width"), media: query,
                                              addEventListener: () => {}, removeEventListener: () => {} }));
    panel();
    expect(rows()).toHaveLength(4);
    expect(screen.getByRole("button", { name: "Show all 12" })).toBeInTheDocument();
  });

  it("leaves every area a plain button, and no part of the section scrolls on its own", async () => {
    panel();
    await userEvent.click(screen.getByRole("button", { name: "View all 15 areas" }));
    expect(rows().every((r) => r.tagName === "BUTTON" && r.tabIndex === 0)).toBe(true);
    // the style sheet as text (Vitest hands a test an empty string for an imported .css file)
    const css = fs.readFileSync(path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../styles.css"), "utf8");
    for (const rule of [".areas", ".area-panel", ".area-list"]) {
      const body = new RegExp(`\\${rule} \\{([^}]*)\\}`).exec(css)[1];
      expect(body, rule).not.toMatch(/max-height|overflow/);
    }
  });
});

describe("clarify, refuse and error cards", () => {
  it("shows the clarifying question", () => {
    render(<ClarifyRow message="Stars or downloads?" />);
    expect(screen.getByText("Stars or downloads?")).toBeInTheDocument();
  });

  it("shows why the agent cannot answer", () => {
    render(<RefusalCard result={{ answer: "No company data." }} />);
    expect(screen.getByText("No company data.")).toBeInTheDocument();
  });

  it("shows the error for the user and the details for debugging", () => {
    render(<ErrorCard result={{ answer: "Something failed.", error: "SQL failed twice" }} />);
    expect(screen.getByText("Something failed.")).toBeInTheDocument();
    expect(screen.getByText("SQL failed twice")).toBeInTheDocument();
  });
});


describe("StepTimes and data freshness", () => {
  it("draws one bar per step in workflow order, and nothing without steps", () => {
    const { container } = render(<StepTimes steps={{ answer: 300, retrieve: 100, plan: 600 }} total={1000} />);
    expect([...container.querySelectorAll(".step-name")].map((e) => e.textContent)).toEqual(["retrieve", "plan", "answer"]);
    expect(container.querySelectorAll(".step-bar span")[1].style.width).toBe("60%");
    expect(render(<StepTimes steps={{}} />).container).toBeEmptyDOMElement();
  });

  it("says how recent the data is", () => {
    render(<AnswerCard result={{ behavior: "answer", answer: "a", table: null, sql: "SELECT 1",
                                 data_window: { start: "2026-09-28", end: "2026-10-28" } }} />);
    expect(screen.getByText("Metrics data up to 2026-10-28")).toBeInTheDocument();
  });
});

describe("Markdown", () => {
  it("lays out the light markdown a model writes", () => {
    const { container } = render(
      <Markdown text={"Top projects:\n\n- **a/b** gained 10\n* c/d\n\n1. first\n2. second\n\nUse `uv add`.\nSecond line."} />);
    expect(container.querySelectorAll("ul li")).toHaveLength(2);
    expect(container.querySelector("strong")).toHaveTextContent("a/b");
    expect(container.querySelectorAll("ol li")).toHaveLength(2);
    expect(container.querySelector("code")).toHaveTextContent("uv add");
    expect(container.querySelectorAll("p")[1].querySelector("br")).not.toBeNull();     // a line break is kept
  });

  it("shows markup and links in an answer as text, never as elements", () => {
    const text = '<img src=x onerror="alert(1)"> [click](javascript:alert(1)) <script>alert(1)</script>';
    const { container } = render(<Markdown text={text} />);
    expect(container.querySelector("img, a, script")).toBeNull();
    expect(container.textContent).toBe(text);
  });

  it("leaves names with underscores and lone stars alone", () => {
    const { container } = render(<Markdown text="stars_30d and repo_trends, 2 * 3 * 4" />);
    expect(container.querySelector("em, strong")).toBeNull();
    expect(container.textContent).toBe("stars_30d and repo_trends, 2 * 3 * 4");
    expect(blocks("```\nSELECT 1\n```")).toEqual([{ type: "code", lines: ["SELECT 1"] }]);
    expect(blocks(null)).toEqual([]);
  });
});

describe("the redesigned cards", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("links a repo name to GitHub and nothing else in the table", () => {
    render(<AnswerCard result={{ behavior: "answer", answer: "a", sql: "SELECT 1", table: {
      columns: ["repo_name", "note"], truncated: false,
      rows: [["astral-sh/uv", "x/y"], ["javascript:alert(1)//a/b", "https://evil.example/a"]] } }} />);
    expect(screen.getByRole("link", { name: "astral-sh/uv" })).toHaveAttribute("href", "https://github.com/astral-sh/uv");
    expect(screen.getAllByRole("link")).toHaveLength(1);
    expect(screen.getByRole("link")).toHaveAttribute("rel", "noopener noreferrer");
  });

  it("gives the metrics' date only to an answer that ran a query", () => {
    const window_ = { start: "2026-03-31", end: "2026-12-13" };
    render(<AnswerCard result={{ behavior: "answer", answer: "From the README.", table: null, sql: "", data_window: window_ }} />);
    expect(screen.queryByText(/Metrics data up to/)).not.toBeInTheDocument();
  });

  it("folds the evidence away and back", async () => {
    render(<EvidencePanel result={{ sql: "SELECT 1", sources: [], definition: "stars gained in 30 days" }} />);
    const toggle = screen.getByRole("button", { name: /What this answer is based on/ });
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByText("Measured as")).toBeInTheDocument();
    await userEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByText("SELECT 1")).not.toBeInTheDocument();
    await userEvent.click(toggle);
    expect(screen.getByText("SELECT 1")).toBeInTheDocument();
  });

  it("copies with the clipboard API when the page has one", async () => {
    const writeText = vi.fn(() => Promise.resolve());
    vi.stubGlobal("navigator", { clipboard: { writeText } });
    expect(await copyText("SELECT 1")).toBe(true);
    expect(writeText).toHaveBeenCalledWith("SELECT 1");
  });

  it("copies the older way without it, as on the cluster's plain http address", async () => {
    vi.stubGlobal("navigator", {});
    document.execCommand = vi.fn(() => true);
    expect(await copyText("SELECT 1")).toBe(true);
    expect(document.execCommand).toHaveBeenCalledWith("copy");
    expect(document.querySelector("textarea")).toBeNull();              // the helper element is gone again
    document.execCommand = vi.fn(() => { throw new Error("refused"); });
    expect(await copyText("SELECT 1")).toBe(false);
    delete document.execCommand;
  });
});
