// (2) Question box + Ask button, and example questions.
// An example only fills the box: the visitor sends it, so a tap on a chip never starts a model call by itself.
// The examples name projects and a metric the data has (uv, vLLM and Ollama are tracked; stars gained in 30 days
// comes from repo_trends), so the agent can answer them without asking back.
export const EXAMPLES = [
  "What is uv?",
  "Compare vLLM and Ollama.",
  "Which AI agent frameworks gained the most stars in the past 30 days?",
  "Which Python projects have gained the most stars in the past 30 days?",
];
const MAX = 2000; // the API's limit (src/agent/agent/contracts.py)

export default function QuestionBox({ value, onChange, onSubmit, loading, placeholder, inputRef }) {
  return (
    <div className="ask">
      <div className="ask-row">
        <input
          ref={inputRef}
          className="ask-input"
          type="text"
          enterKeyHint="send"
          autoComplete="off"
          maxLength={MAX}
          aria-label="Your question"
          placeholder={placeholder || "Ask about a project or a trend..."}
          value={value}
          onChange={(e) => onChange(e.target.value)}
          onKeyDown={(e) => e.key === "Enter" && onSubmit()}
        />
        <button type="button" className="btn primary ask-btn" onClick={onSubmit} disabled={loading}>
          {loading ? "Thinking..." : "Ask"}
        </button>
      </div>
      <div className="examples">
        <span className="examples-label" aria-hidden="true">Try</span>
        {EXAMPLES.map((q) => (
          <button key={q} type="button" className="chip" onClick={() => onChange(q)}>{q}</button>
        ))}
      </div>
    </div>
  );
}
