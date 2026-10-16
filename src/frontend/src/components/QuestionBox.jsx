// (2) Question box + Ask button
const EXAMPLES = [
  "Which Rust database projects gained the most stars in the past 30 days?",
  "What's the most popular Python package manager?",
  "What is uv?",
  "Which companies use uv in production?",
];

export default function QuestionBox({ value, onChange, onSubmit, loading, placeholder }) {
  return (
    <div className="card">
      <div className="ask-row">
        <input
          className="ask-input"
          placeholder={placeholder || "Ask about open-source trends..."}
          value={value}
          onChange={(e) => onChange(e.target.value)}
          onKeyDown={(e) => e.key === "Enter" && onSubmit()}
        />
        <button className="btn primary" onClick={onSubmit} disabled={loading}>
          {loading ? "Thinking..." : "Ask"}
        </button>
      </div>
      <div className="examples">
        {EXAMPLES.map((q) => (
          <button key={q} className="chip" onClick={() => onChange(q)}>{q}</button>
        ))}
      </div>
    </div>
  );
}
