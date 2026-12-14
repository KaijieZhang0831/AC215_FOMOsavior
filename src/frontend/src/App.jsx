// App.jsx - the whole page. Holds the state and passes data down to components.
//
// Two core React ideas:
//   1. Component: a function that returns markup, e.g. <AnswerCard />
//   2. State: values stored with useState; when they change, the page re-renders
//
// The API is the agent's POST /ask (src/agent/agent/api.py). Every response has a
// `behavior`: answer | partial | clarify | refuse | error (see src/agent/agent/contracts.py).
//
// Layout, top to bottom: header (logo, Trends, New chat, theme) / hero with the question box / the answer with
// its evidence / the tracked areas (folded on a phone) / question trends / where the data comes from.
import { useEffect, useRef, useState } from "react";
import { ask, forgetSession } from "./api.js";
import { useTheme } from "./theme.js";
import Logo, { Mascot } from "./components/Logo.jsx";
import ThemeToggle from "./components/ThemeToggle.jsx";
import DomainsPanel from "./components/DomainsPanel.jsx";
import QuestionBox from "./components/QuestionBox.jsx";
import ClarifyRow from "./components/ClarifyRow.jsx";
import AnswerCard from "./components/AnswerCard.jsx";
import EvidencePanel from "./components/EvidencePanel.jsx";
import RefusalCard from "./components/RefusalCard.jsx";
import ErrorCard from "./components/ErrorCard.jsx";
import Feedback from "./components/Feedback.jsx";
import TrendsSection from "./components/TrendsSection.jsx";

// The areas the corpus tracks (config/areas.yaml) with repo counts from a metrics snapshot, written offline by
// `python -m training.domains --db fomo.duckdb`; imported at build time. Every number the page shows about the
// data (areas, repos, dates, the release) is read from this file: none is typed into the page.
import DOMAINS from "./domains.json";

// The API's health check, for the error message. VITE_API_URL=/ (Kubernetes) means this page's own address.
function healthUrl() {
  const base = (import.meta.env.VITE_API_URL || "http://localhost:8000").replace(/\/+$/, "");
  return new URL(`${base}/health`, window.location.href).href;
}

// A phone-sized window when the page loads: the areas start folded there.
function isNarrow() {
  return typeof window.matchMedia === "function" && window.matchMedia("(max-width: 720px)").matches;
}

// "2026-12-13" -> "Dec 13, 2026" (the date as written in the data, no time zone shift)
export function longDate(iso) {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso || "");
  if (!m) return iso || "";
  return new Date(Date.UTC(+m[1], +m[2] - 1, +m[3])).toLocaleDateString("en-US",
    { year: "numeric", month: "short", day: "numeric", timeZone: "UTC" });
}

export default function App() {
  const [domain, setDomain] = useState(null);           // the area clicked last
  const [question, setQuestion] = useState("");          // text in the question box
  const [result, setResult] = useState(null);            // AgentResponse from the API
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);              // API not reachable, or too many questions (429)
  const [sessionId, setSessionId] = useState(null);      // keeps the conversation going
  const [asked, setAsked] = useState("");                // the last question sent, for "Try again"
  const [answers, setAnswers] = useState(0);             // counts responses, so each gets a fresh feedback row
  const [elapsed, setElapsed] = useState(0);             // seconds since the question was sent
  const [theme, toggleTheme] = useTheme();
  const [narrow] = useState(isNarrow);
  const sending = useRef(false);                         // true from the click until the response: one request at a time
  const askBox = useRef(null);

  // while waiting: count the seconds, so a slow answer does not look like a frozen page
  useEffect(() => {
    if (!loading) return undefined;
    setElapsed(0);
    const timer = setInterval(() => setElapsed((s) => s + 1), 1000);
    return () => clearInterval(timer);
  }, [loading]);

  // Called by the Ask button and by Enter. `sending` is checked before React has drawn the disabled button,
  // so two quick presses still send one question.
  async function submit(text = question) {
    if (!text.trim() || sending.current) return;
    sending.current = true;
    setLoading(true);
    setError(null);
    setAsked(text);
    try {
      const resp = await ask(text, sessionId);     // send the question and wait for the answer
      setResult(resp);                             // show the answer
      setAnswers((n) => n + 1);
      setSessionId(resp.session_id);               // remember the conversation
      if (resp.behavior === "clarify") setQuestion(""); // empty box for the user's reply
    } catch (e) {
      // 429: the API is up but limits how many questions it takes; its message says how long to wait
      if (e.rateLimited) setError(e.message);
      else setError(`Cannot reach the agent API: ${e.message}. Make sure it is running (${healthUrl()})`);
    } finally {
      sending.current = false;
      setLoading(false);
    }
  }

  // "New chat": forget the conversation on the server and clear the page
  async function newChat() {
    if (sessionId) await forgetSession(sessionId).catch(() => {});
    setSessionId(null);
    setResult(null);
    setQuestion("");
    setError(null);
  }

  // an area fills the question box and brings it back into view (the areas sit below it)
  function pickDomain(d) {
    setDomain(d.id);
    setQuestion(d.example);
    askBox.current?.scrollIntoView?.({ block: "center", behavior: "smooth" });
  }

  const behavior = result?.behavior;
  const isAnswer = behavior === "answer" || behavior === "partial";
  const started = Boolean(result || loading || error);   // a question was asked: the hero makes room for the answer
  const repos = DOMAINS.repos;

  return (
    <div className="app">
      <header className="site-header">
        <div className="site-header-inner">
          <a className="brand" href="/"><Logo busy={loading} /></a>
          <span className="tagline">Know what&apos;s actually trending before you jump in</span>
          <nav className="site-nav" aria-label="Site">
            <a className="nav-link" href="#trends">Trends</a>
            <button type="button" className="btn nav-btn" onClick={newChat} aria-label="New chat">
              <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="2.4"
                   strokeLinecap="round" aria-hidden="true" focusable="false"><path d="M12 5v14M5 12h14" /></svg>
              <span className="nav-btn-text">New chat</span>
            </button>
            <ThemeToggle theme={theme} onToggle={toggleTheme} />
          </nav>
        </div>
      </header>

      <main className="page">
        <section className={`hero${started ? " is-compact" : ""}`}>
          {!started && (
            <div className="hero-intro">
              <Mascot />
              <h1>Find your next great <span className="hl">open-source</span> project.</h1>
              <p className="lede">
                Explore open-source projects, compare technologies, and discover emerging trends with AI-powered insights.
              </p>
            </div>
          )}
          <div ref={askBox} className="ask-wrap">
            <QuestionBox
              value={question}
              onChange={setQuestion}
              onSubmit={() => submit()}
              loading={loading}
              placeholder={behavior === "clarify" ? "Type your answer to the question above..." : undefined}
            />
          </div>
          {!started && (
            <>
              {/* "repos" is every repo ranked in an area (repo_trends), counted once even when it is in two areas;
                  the counts in "Browse areas" count it in each (training.domains) */}
              <ul className="facts" aria-label="What the data covers">
                <li className="fact"><b className="fact-value">{DOMAINS.domains.length}</b> <span className="fact-label">areas tracked</span></li>
                {repos != null && (
                  <li className="fact">
                    <b className="fact-value">{repos.toLocaleString("en-US")}</b> <span className="fact-label">repos in these areas</span>
                  </li>
                )}
                {DOMAINS.as_of && (
                  <li className="fact fact-date">
                    <span className="fact-label">repo metrics through</span> <b className="fact-value">{longDate(DOMAINS.as_of)}</b>
                  </li>
                )}
              </ul>
              <p className="muted small hero-note">
                Every answer shows its work. The SQL, metric definition, data window and sources behind each answer
                show up next to it.
              </p>
            </>
          )}
        </section>

        {started && (
          <section className={`results${isAnswer ? " has-evidence" : ""}`}>
            <div className="results-main">
              {loading && (
                <div className="card progress" role="status">
                  <Mascot busy size="sm" />
                  <div>
                    <div className="progress-text">Working on it… <span aria-hidden="true">{elapsed} s</span></div>
                    <div className="muted small">One request to the agent. This usually takes about 20 seconds.</div>
                  </div>
                </div>
              )}
              {error && (
                <div className="card error" role="alert">
                  <p className="error-text">{error}</p>
                  {asked && <div><button type="button" className="btn small" onClick={() => submit(asked)}>Try again</button></div>}
                </div>
              )}

              {/* Show a different card depending on behavior */}
              {behavior === "clarify" && <ClarifyRow message={result.answer} />}
              {isAnswer && <AnswerCard result={result} />}
              {behavior === "refuse" && <RefusalCard result={result} />}
              {behavior === "error" && <ErrorCard result={result} onRetry={asked ? () => submit(asked) : undefined} />}
              {(isAnswer || behavior === "refuse") && !loading && <Feedback key={answers} sessionId={result.session_id} />}
            </div>

            {isAnswer && (
              <aside className="results-side">
                <EvidencePanel key={answers} result={result} />
              </aside>
            )}
          </section>
        )}

        <DomainsPanel domains={DOMAINS.domains} asOf={DOMAINS.as_of} selected={domain} onSelect={pickDomain}
                      defaultOpen={!narrow} />

        <TrendsSection theme={theme} />
      </main>

      <footer className="site-footer">
        <p>
          Repo metrics{DOMAINS.as_of ? <> through <b>{DOMAINS.as_of}</b></> : null}
          {DOMAINS.data_version ? <> (data release <code>{DOMAINS.data_version}</code>)</> : null}.
          {DOMAINS.docs?.generated_at ? (
            <> Project documents (READMEs, release notes, Hacker News posts) are a reviewed snapshot
              of <b>{DOMAINS.docs.generated_at}</b>; they were not refreshed with the metrics.</>
          ) : null}
        </p>
        <p>Answers are written by an AI model from this data and can be wrong: check the evidence next to each answer.</p>
      </footer>
    </div>
  );
}
