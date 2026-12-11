// Unit tests: each component rendered on its own with a fixed AgentResponse (shape: src/agent/agent/contracts.py).
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import AnswerCard from "../components/AnswerCard.jsx";
import EvidencePanel from "../components/EvidencePanel.jsx";
import ErrorCard from "../components/ErrorCard.jsx";
import QuestionBox from "../components/QuestionBox.jsx";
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
});

describe("DomainsPanel", () => {
  it("lists the domains and reports the one clicked", async () => {
    const onSelect = vi.fn();
    render(<DomainsPanel domains={[{ id: "a", name: "Rust databases", repo_count: 11 }, { id: "b", name: "Python packaging", repo_count: 6 }]}
                         selected="a" onSelect={onSelect} />);
    expect(screen.getByText("11 tracked repos")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: /Python packaging/ }));
    expect(onSelect).toHaveBeenCalledWith("b");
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
