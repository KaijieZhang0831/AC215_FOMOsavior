// (4) Answer card: the answer text, a "partial" note, and the result table if there is one.
// The text and the table are shown as the API sent them; only the layout is the page's (Markdown.jsx).
import Markdown from "./Markdown.jsx";

// owner/name as GitHub writes it: the only cell value that becomes a link, and only to github.com
const REPO = /^[A-Za-z0-9][A-Za-z0-9-]{0,38}\/[A-Za-z0-9._-]{1,100}$/;

function Cell({ value, column }) {
  if (value === null) return "–";
  if (typeof value === "string" && /repo/i.test(column) && REPO.test(value)) {
    return <a href={`https://github.com/${value}`} target="_blank" rel="noopener noreferrer">{value}</a>;
  }
  return String(value);
}

export default function AnswerCard({ result }) {
  const { behavior, answer, table, data_window, sql } = result;
  // a column of numbers (and gaps) is set flush right, heading included
  const numeric = (table?.columns || []).map((_, j) => table.rows.some((r) => typeof r[j] === "number")
    && table.rows.every((r) => r[j] === null || typeof r[j] === "number"));
  return (
    <article className="card answer-card">
      <div className="label">{behavior === "partial" ? "Partial answer" : "Answer"}</div>
      <Markdown text={answer} className="answer" />
      {/* the dates are the metrics database's: an answer read from documents does not get them */}
      {data_window?.end && (sql || table) && (
        <p className="muted small freshness">Metrics data up to {data_window.end}</p>
      )}
      {behavior === "partial" && (
        <p className="muted small">Only part of this question can be answered with the data we have.</p>
      )}

      {/* Only answers that came from SQL have a table */}
      {table && table.rows.length === 0 && (
        <p className="muted small">The query returned no matching rows.</p>
      )}
      {table && table.rows.length > 0 && (
        <>
          <div className="table-wrap" tabIndex={0} role="region" aria-label="Query result">
            <table>
              <thead>
                <tr>{table.columns.map((c, j) => <th key={c} scope="col" className={numeric[j] ? "num" : undefined}>{c}</th>)}</tr>
              </thead>
              <tbody>
                {table.rows.map((row, i) => (
                  <tr key={i}>
                    {row.map((cell, j) => (
                      <td key={j} className={numeric[j] ? "num" : typeof cell === "string" && cell.length > 48 ? "wrap" : undefined}>
                        <Cell value={cell} column={table.columns[j] || ""} />
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {table.truncated && <p className="muted small">Showing the first rows only.</p>}
        </>
      )}
    </article>
  );
}
