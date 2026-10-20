// Error card: something broke on the agent side (no LLM credentials, database missing, ...).
// `answer` is for the user; `error` has details for debugging.
export default function ErrorCard({ result }) {
  return (
    <div className="card error">
      <div className="label">Something went wrong</div>
      <p>{result.answer}</p>
      {result.error && (
        <details>
          <summary>Details</summary>
          <pre className="sql">{result.error}</pre>
        </details>
      )}
    </div>
  );
}
