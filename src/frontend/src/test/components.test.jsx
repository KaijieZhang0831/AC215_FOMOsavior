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

  it("shows the examples as one row of chips: a short label, the whole question as its name, a click only fills", async () => {
    const onChange = vi.fn();
    const onSubmit = vi.fn();
    render(<QuestionBox value="" onChange={onChange} onSubmit={onSubmit} loading={false} />);
    const group = screen.getByRole("group", { name: "Example questions" });
    const chips = [...group.querySelectorAll("button.chip")];
    expect(chips.map((c) => c.textContent)).toEqual(["What is uv?", "vLLM vs Ollama", "Rising AI agents", "Rising Python repos"]);
    expect(CHIP_LABELS).toHaveLength(EXAMPLES.length);
    for (const [i, chip] of chips.entries()) {
      expect(screen.getByRole("button", { name: EXAMPLES[i] })).toBe(chip);
      await userEvent.click(chip);
      expect(onChange).toHaveBeenLastCalledWith(EXAMPLES[i]);
      expect(screen.getByRole("textbox")).toHaveFocus();
    }
    expect(onSubmit).not.toHaveBeenCalled();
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
  const DOMAINS = [
    { id: "a", name: "Rust databases", description: "Rust databases - engines", group: "data", repo_count: 11, example: "Which projects in Rust databases…?" },
    { id: "b", name: "Python packaging", description: "Python packaging - installers", group: "data", repo_count: 6, example: "e" },
    { id: "c", name: "World models", description: "World models - simulators", group: "AI", repo_count: null, example: "e" },
  ];

  it("lists the areas in their groups and reports the one clicked", async () => {
    const onSelect = vi.fn();
    render(<DomainsPanel domains={DOMAINS} asOf="2026-10-28" selected="a" onSelect={onSelect} />);
    expect(screen.getByText("11 tracked repos")).toBeInTheDocument();
    expect(screen.getByText("3 tracked areas")).toBeInTheDocument();
    expect(screen.getByText("data")).toBeInTheDocument();
    expect(screen.getByText(/Repo counts as of 2026-10-28/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /Python packaging/ }));
    expect(onSelect).toHaveBeenCalledWith(DOMAINS[1]);
  });

  it("filters the areas by the search box", async () => {
    render(<DomainsPanel domains={DOMAINS} selected={null} onSelect={() => {}} />);
    await userEvent.type(screen.getByRole("searchbox", { name: "Search areas" }), "simulat");
    expect(screen.getByRole("button", { name: /World models/ })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Rust databases/ })).not.toBeInTheDocument();
    await userEvent.type(screen.getByRole("searchbox"), "zzz");
    expect(screen.getByText(/No area matches/)).toBeInTheDocument();
  });

  it("heads each group with how many areas it has, and lists them all without a scrollbar of its own", () => {
    render(<DomainsPanel domains={DOMAINS} asOf="2026-10-28" selected={null} onSelect={() => {}} />);
    expect(screen.getByRole("heading", { level: 3, name: "data 2" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { level: 3, name: "AI 1" })).toBeInTheDocument();
    expect(screen.getByText(/a repo in more than one area counts in each/)).toBeInTheDocument();
    // the style sheet as text (Vitest hands a test an empty string for an imported .css file)
    const css = fs.readFileSync(path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../styles.css"), "utf8");
    const list = /\.domain-list \{([^}]*)\}/.exec(css)[1];
    expect(list).not.toMatch(/max-height|overflow/);                   // the page scrolls, not the list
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

  it("starts the areas folded when asked to", () => {
    render(<DomainsPanel domains={[{ id: "a", name: "Rust databases", group: "data", repo_count: 1, example: "e" }]}
                         selected={null} onSelect={() => {}} defaultOpen={false} />);
    expect(screen.getByRole("button", { name: /Browse areas/ })).toHaveAttribute("aria-expanded", "false");
    expect(screen.getByText("1 tracked areas")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Rust databases/ })).not.toBeInTheDocument();
  });
});
