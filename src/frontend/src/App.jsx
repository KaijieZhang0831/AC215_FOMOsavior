// App.jsx - the whole page. Holds the state and passes data down to components.
//
// Two core React ideas:
//   1. Component: a function that returns markup, e.g. <AnswerCard />
//   2. State: values stored with useState; when they change, the page re-renders
//
// The API is the agent's POST /ask (src/agent/agent/api.py). Every response has a
// `behavior`: answer | partial | clarify | refuse | error (see src/agent/agent/contracts.py).
//
// Layout, top to bottom: header (logo, Areas, Trends, theme, New chat) / the hero: headline, the question field
// with the logo's face and the example chips, the data in three numbers / "Every answer shows its work." (before
// the first question) or the answer with its evidence / the tracked areas (categories, the first few of one, a
// search over all) / question trends / the foot: the logo, a caution, and which data the page shows.
import { useEffect, useRef, useState } from "react";
import { ask, forgetSession } from "./api.js";
import { useTheme } from "./theme.js";
import Logo, { Mascot } from "./components/Logo.jsx";
import SiteHeader from "./components/SiteHeader.jsx";
import PixelField from "./components/PixelField.jsx";
import HowItWorks from "./components/HowItWorks.jsx";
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
  const sending = useRef(false);                         // true from the click until the response: one request at a time
  const askBox = useRef(null);
  const field = useRef(null);                            // the question's text area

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

  // An area fills the question field, focuses it and brings it back into view (the areas sit below it); nothing
  // is sent. No smooth scrolling for visitors who asked for less motion.
  function pickDomain(d) {
    setDomain(d.id);
    setQuestion(d.example);
    const still = typeof window.matchMedia === "function" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    askBox.current?.scrollIntoView?.({ block: "center", behavior: still ? "auto" : "smooth" });
    field.current?.focus({ preventScroll: true });
  }

  const behavior = result?.behavior;
  const isAnswer = behavior === "answer" || behavior === "partial";
  const started = Boolean(result || loading || error);   // a question was asked: the hero makes room for the answer
  const repos = DOMAINS.repos;

  return (
    <div className="app">
      <SiteHeader busy={loading} theme={theme} onToggleTheme={toggleTheme} onNewChat={newChat} />

      <main className="main">
        <section className={`hero${started ? " is-compact" : ""}`} aria-labelledby="hero-title">
          {!started && <PixelField />}
          <div className="hero-inner">
            {/* the page's one H1; after the first question it stays for screen readers only */}
            <h1 id="hero-title" className={started ? "sr-only" : undefined}>
              <span className="h1-line">Escape the hype.</span>{" "}
              <span className="h1-line">Find the <span className="hl">signal</span>.</span>
            </h1>
            {!started && (
              <p className="lede">
                Ask anything about open-source projects and trends. Answers are built from tracked GitHub metrics and
                project docs, with evidence you can verify.
              </p>
            )}
            <div ref={askBox} className="ask-wrap">
              <QuestionBox
                value={question}
                onChange={setQuestion}
                onSubmit={() => submit()}
                loading={loading}
                inputRef={field}
                placeholder={behavior === "clarify" ? "Type your answer to the question above..." : undefined}
              />
            </div>
            {!started && (
              <>
                {/* "repos" is every repo ranked in an area (repo_trends), counted once even when it is in two areas;
                    the counts in "Browse areas" count it in each (training.domains). All three come from domains.json. */}
                <dl className="stats">
                  <div className="stat"><dt>tracked areas</dt><dd>{DOMAINS.domains.length}</dd></div>
                  {repos != null && (
                    <div className="stat"><dt>unique repos in these areas</dt><dd>{repos.toLocaleString("en-US")}</dd></div>
                  )}
                  {DOMAINS.as_of && (
                    <div className="stat"><dt>repo metrics through</dt><dd>{longDate(DOMAINS.as_of)}</dd></div>
                  )}
                </dl>
              </>
            )}
          </div>
        </section>

        <div className="page">
          {!started && <HowItWorks />}
          {started && (
            <section className={`results${isAnswer ? " has-evidence" : ""}`}>
              <div className="results-main">
                {loading && (
                  <div className="card progress" role="status">
                    <Mascot busy size="sm" />
                    <div>
                      <div className="progress-text">Working on it<span className="dots"><span>.</span><span>.</span><span>.</span></span> <span aria-hidden="true">{elapsed} s</span></div>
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

          <DomainsPanel domains={DOMAINS.domains} repos={repos} asOf={DOMAINS.as_of} selected={domain}
                        onSelect={pickDomain} />

          <TrendsSection theme={theme} />
        </div>
      </main>

      {/* The foot reads the data's days and release from domains.json: the documents are an older snapshot than the
          metrics, and the page says so. */}
      <footer className="site-footer">
        <div className="footer-inner">
          <div className="footer-brand">
            <span className="footer-logo"><Logo decorative /></span>
            <p className="footer-note">
              Answers are written by an AI model from this data and can be wrong. Check the evidence next to each answer.
            </p>
          </div>
          <dl className="footer-facts">
            {DOMAINS.as_of && <div><dt>Repository metrics through</dt><dd>{DOMAINS.as_of}</dd></div>}
            {DOMAINS.docs?.generated_at && (
              <div>
                <dt>Document corpus snapshot</dt>
                <dd>{DOMAINS.docs.generated_at} <span className="footer-aside">(not refreshed with the metrics)</span></dd>
              </div>
            )}
            {DOMAINS.data_version && <div><dt>Data release</dt><dd data-fact="release">{DOMAINS.data_version}</dd></div>}
          </dl>
        </div>
      </footer>
    </div>
  );
}
