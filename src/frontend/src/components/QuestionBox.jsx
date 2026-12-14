// (2) The question field: the logo's face, the question, the Ask button; and the example questions as chips.
// An example only fills (and focuses) the field: the visitor sends it, so a click never starts a model call.
// The examples name projects and a metric the data has (uv, vLLM and Ollama are tracked; stars gained in 30 days
// comes from repo_trends), so the agent can answer them without asking back.
// The agent's tests read this list (src/agent/tests/test_demo.py): keep it a list of plain strings.
import { useEffect, useLayoutEffect, useRef } from "react";
import { Mascot } from "./Logo.jsx";

export const EXAMPLES = [
  "What is uv?",
  "Compare vLLM and Ollama.",
  "Which AI agent frameworks gained the most stars in the past 30 days?",
  "Which Python projects have gained the most stars in the past 30 days?",
];
// what each chip shows. Its accessible name starts with these words and goes on with the whole question it fills
// in, so a screen reader announces the question and a voice-control user can say what is written on the chip
// (WCAG 2.5.3 Label in Name). The tooltip keeps the question alone.
export const CHIP_LABELS = ["What is uv?", "vLLM vs Ollama", "Rising AI agents", "Rising Python repos"];
const chipName = (label, question) => (question.startsWith(label) ? question : `${label}: ${question}`);
const MAX = 2000; // the API's limit (src/agent/agent/contracts.py)

const Arrow = () => (
  <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="2.2"
       strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false"><path d="M5 12h14M13 6l6 6-6 6" /></svg>
);

// The field grows with the question, so a long one is never cut off; past its maximum height (styles.css) it scrolls.
function fitHeight(box) {
  if (!box) return;
  box.style.height = "auto";
  if (box.scrollHeight) box.style.height = `${box.scrollHeight}px`;
}

export default function QuestionBox({ value, onChange, onSubmit, loading, placeholder, inputRef }) {
  const box = useRef(null);
  useLayoutEffect(() => fitHeight(box.current), [value]);
  useEffect(() => {                                 // a narrower window wraps the text onto more lines
    const onResize = () => fitHeight(box.current);
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);
  useEffect(() => {                                 // App focuses the field after an area is picked
    if (inputRef) inputRef.current = box.current;
  });

  // Enter asks; Shift+Enter starts a new line; the Enter that ends an input-method composition (e.g. typing
  // Chinese) does neither.
  function onKeyDown(e) {
    if (e.key !== "Enter" || e.shiftKey || e.nativeEvent.isComposing || e.keyCode === 229) return;
    e.preventDefault();
    onSubmit();
  }

  return (
    <div className="ask-block">
      <div className="ask-field">
        <Mascot busy={loading} size="field" />
        <textarea
          ref={box}
          className="ask-input"
          rows={1}
          enterKeyHint="send"
          autoComplete="off"
          maxLength={MAX}
          aria-label="Your question"
          aria-describedby="ask-hint"
          placeholder={placeholder || "Ask about a project or a trend…"}
          value={value}
          onChange={(e) => onChange(e.target.value)}
          onKeyDown={onKeyDown}
        />
        <button type="button" className="btn primary ask-btn" onClick={onSubmit} disabled={loading}>
          {loading ? "Thinking..." : <><span className="ask-btn-text">Ask</span><Arrow /></>}
        </button>
      </div>
      <p id="ask-hint" className="ask-hint">Enter to ask · Shift+Enter for a new line</p>
      <div className="suggestions" role="group" aria-label="Example questions">
        <span className="suggestions-label" aria-hidden="true">Try</span>
        {EXAMPLES.map((q, i) => {
          const label = CHIP_LABELS[i] || q;
          return (
            <button key={q} type="button" className="chip" aria-label={chipName(label, q)} title={q}
                    onClick={() => { onChange(q); box.current?.focus(); }}>
              {label}
            </button>
          );
        })}
      </div>
    </div>
  );
}
