// (2) Question box + Ask button, and example questions.
// An example only fills the box: the visitor sends it, so a click on a card never starts a model call by itself.
// The examples name projects and a metric the data has (uv, vLLM and Ollama are tracked; stars gained in 30 days
// comes from repo_trends), so the agent can answer them without asking back.
// The agent's tests read this list (src/agent/tests/test_demo.py): keep it a list of plain strings.
import { useEffect, useLayoutEffect, useRef } from "react";

export const EXAMPLES = [
  "What is uv?",
  "Compare vLLM and Ollama.",
  "Which AI agent frameworks gained the most stars in the past 30 days?",
  "Which Python projects have gained the most stars in the past 30 days?",
];
const MAX = 2000; // the API's limit (src/agent/agent/contracts.py)

// What kind of question each example is, and its icon (drawn here, no icon library). Shown on the cards only;
// a card's accessible name is its question.
const KINDS = [
  { label: "Project overview", icon: "M3 5.5C5.5 4 8.5 4 12 6c3.5-2 6.5-2 9-.5V19c-2.5-1.5-5.5-1.5-9 .5-3.5-2-6.5-2-9-.5z M12 6v13.5" },
  { label: "Compare two projects", icon: "M4 8h15 M15.5 4.5 19 8l-3.5 3.5 M20 16H5 M8.5 12.5 5 16l3.5 3.5" },
  { label: "Trending in an area", icon: "M3 17l6-6 4 4 8-8 M15 7h6v6" },
  { label: "Trending in a language", icon: "M8.5 7 3.5 12l5 5 M15.5 7l5 5-5 5 M13.5 4.5l-3 15" },
];

function Icon({ d }) {
  return (
    <svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" strokeWidth="1.9"
         strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false"><path d={d} /></svg>
  );
}

// The box grows with the question, so a long one is never cut off; past its maximum height (styles.css) it scrolls.
function fitHeight(box) {
  if (!box) return;
  box.style.height = "auto";
  if (box.scrollHeight) box.style.height = `${box.scrollHeight}px`;
}

export default function QuestionBox({ value, onChange, onSubmit, loading, placeholder }) {
  const box = useRef(null);
  useLayoutEffect(() => fitHeight(box.current), [value]);
  useEffect(() => {                                 // a narrower window wraps the text onto more lines
    const onResize = () => fitHeight(box.current);
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);

  // Enter asks; Shift+Enter starts a new line; the Enter that ends an input-method composition (e.g. typing
  // Chinese) does neither.
  function onKeyDown(e) {
    if (e.key !== "Enter" || e.shiftKey || e.nativeEvent.isComposing || e.keyCode === 229) return;
    e.preventDefault();
    onSubmit();
  }

  return (
    <div className="ask-block">
      <div className="ask">
        <div className="ask-row">
          <textarea
            ref={box}
            className="ask-input"
            rows={1}
            enterKeyHint="send"
            autoComplete="off"
            maxLength={MAX}
            aria-label="Your question"
            aria-describedby="ask-hint"
            placeholder={placeholder || "Ask about a project or a trend..."}
            value={value}
            onChange={(e) => onChange(e.target.value)}
            onKeyDown={onKeyDown}
          />
          <button type="button" className="btn primary ask-btn" onClick={onSubmit} disabled={loading}>
            {loading ? "Thinking..." : "Ask"}
          </button>
        </div>
      </div>
      <div className="examples">
        <div className="examples-head">
          <p className="examples-label" id="examples-label">Try an example</p>
          <p id="ask-hint" className="ask-hint">Enter to ask · Shift + Enter for a new line</p>
        </div>
        <div className="examples-grid" role="group" aria-labelledby="examples-label">
          {EXAMPLES.map((q, i) => (
            <button key={q} type="button" className="example" onClick={() => onChange(q)}>
              <span className="example-icon" aria-hidden="true"><Icon d={KINDS[i]?.icon || KINDS[0].icon} /></span>
              <span className="example-body">
                {KINDS[i] && <span className="example-kind" aria-hidden="true">{KINDS[i].label}</span>}
                <span className="example-q">{q}</span>
              </span>
            </button>
          ))}
        </div>
      </div>
    </div>
  );
}
