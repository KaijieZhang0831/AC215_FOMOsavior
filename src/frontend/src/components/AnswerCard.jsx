// (4) Answer card: the answer text, a "partial" note, and the result table if there is one
export default function AnswerCard({ result }) {
  const { behavior, answer, table } = result;
  return (
    <div className="card">
      <div className="label">{behavior === "partial" ? "Partial answer" : "Answer"}</div>
      <p className="answer">{answer}</p>
      {behavior === "partial" && (
        <p className="muted small">Only part of this question can be answered with the data we have.</p>
      )}

      {/* Only answers that came from SQL have a table */}
      {table && table.rows.length === 0 && (
        <p className="muted small">The query returned no matching rows.</p>
      )}
      {table && table.rows.length > 0 && (
        <div className="table-wrap">
          <table>
            <thead>
              <tr>{table.columns.map((c) => <th key={c}>{c}</th>)}</tr>
            </thead>
            <tbody>
              {table.rows.map((row, i) => (
                <tr key={i}>
                  {row.map((cell, j) => <td key={j}>{cell === null ? "–" : String(cell)}</td>)}
                </tr>
              ))}
            </tbody>
          </table>
          {table.truncated && <p className="muted small">Showing the first rows only.</p>}
        </div>
      )}
    </div>
  );
}
