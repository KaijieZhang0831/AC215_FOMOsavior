// App.jsx - the whole page. Holds the state and passes data down to components.
//
// Two core React ideas:
//   1. Component: a function that returns markup, e.g. <AnswerCard />
//   2. State: values stored with useState; when they change, the page re-renders
//
// The API is the agent's POST /ask (src/agent/agent/api.py). Every response has a
// `behavior`: answer | partial | clarify | refuse | error (see src/agent/agent/contracts.py).
import { useState } from "react";
import { ask, forgetSession } from "./api.js";
import DomainsPanel from "./components/DomainsPanel.jsx";
import QuestionBox from "./components/QuestionBox.jsx";
import ClarifyRow from "./components/ClarifyRow.jsx";
import AnswerCard from "./components/AnswerCard.jsx";
import EvidencePanel from "./components/EvidencePanel.jsx";
import RefusalCard from "./components/RefusalCard.jsx";
import ErrorCard from "./components/ErrorCard.jsx";

// Tracked domains (static for now; the corpus follows 63 areas, see config/areas.yaml). Lives outside the component.
const DOMAINS = [
  { id: "rust-database", name: "Rust databases", repo_count: 11 },
  { id: "python-packaging", name: "Python packaging", repo_count: 6 },
];

// The API's health check, for the error message. VITE_API_URL=/ (Kubernetes) means this page's own address.
function healthUrl() {
  const base = (import.meta.env.VITE_API_URL || "http://localhost:8000").replace(/\/+$/, "");
  return new URL(`${base}/health`, window.location.href).href;
}

export default function App() {
  const [domain, setDomain] = useState("rust-database"); // selected domain
  const [question, setQuestion] = useState("");          // text in the question box
  const [result, setResult] = useState(null);            // AgentResponse from the API
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);              // API not reachable, or too many questions (429)
  const [sessionId, setSessionId] = useState(null);      // keeps the conversation going

  // Called by the Ask button
  async function submit() {
    if (!question.trim()) return;
    setLoading(true);
    setError(null);
    try {
      const resp = await ask(question, sessionId); // send the question and wait for the answer
      setResult(resp);                             // show the answer
      setSessionId(resp.session_id);               // remember the conversation
      if (resp.behavior === "clarify") setQuestion(""); // empty box for the user's reply
    } catch (e) {
      // 429: the API is up but limits how many questions it takes; its message says how long to wait
      if (e.rateLimited) setError(e.message);
      else setError(`Cannot reach the agent API: ${e.message}. Make sure it is running (${healthUrl()})`);
    } finally {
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

  const behavior = result?.behavior;
  const isAnswer = behavior === "answer" || behavior === "partial";

  return (
    <div className="page">
      <header className="header">
        <div>
          <picture className="logo">
            <source srcSet="/logo/fomosavior_logo_pill_eyes_dark_bg.svg" media="(prefers-color-scheme: light)" />
            <img src="/logo/fomosavior_logo_pill_eyes.svg" alt="FOMOsavior" />
          </picture>
          <span className="tagline">Know what&apos;s actually trending before you jump in</span>
        </div>
        <button className="btn" onClick={newChat}>New chat</button>
      </header>

      <main className="grid">
        <DomainsPanel domains={DOMAINS} selected={domain} onSelect={setDomain} />

        <section className="center">
          <QuestionBox
            value={question}
            onChange={setQuestion}
            onSubmit={submit}
            loading={loading}
            placeholder={behavior === "clarify" ? "Type your answer to the question above..." : undefined}
          />
          {error && <div className="card error">{error}</div>}

          {/* Show a different card depending on behavior */}
          {behavior === "clarify" && <ClarifyRow message={result.answer} />}
          {isAnswer && <AnswerCard result={result} />}
          {behavior === "refuse" && <RefusalCard result={result} />}
          {behavior === "error" && <ErrorCard result={result} />}
        </section>

        <aside className="right">
          {isAnswer ? (
            <EvidencePanel result={result} />
          ) : (
            <div className="card muted">
              Ask a question. The SQL, metric definition, data window and sources behind each answer show up here.
            </div>
          )}
        </aside>
      </main>
    </div>
  );
}
