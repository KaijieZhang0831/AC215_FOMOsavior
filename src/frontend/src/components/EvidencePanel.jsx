// (5) Evidence panel: how the answer was measured, the SQL behind it, and cited sources.
// Each block is shown only if the response has it (context answers have no SQL, SQL answers may have no sources).
export default function EvidencePanel({ result }) {
  const { definition, data_window, sql, sources, trace } = result;
  return (
    <div className="card evidence">
      <h3>How this was measured</h3>
      <dl>
        {definition && (<><dt>Definition</dt><dd>{definition}</dd></>)}
        {data_window?.start && (<><dt>Data window</dt><dd>{data_window.start} → {data_window.end}</dd></>)}
        {trace && (<><dt>Latency</dt><dd>{trace.latency_ms} ms · {trace.model}</dd></>)}
      </dl>

      {sql && (
        <details>
          <summary>Show SQL</summary>
          <div className="sql-head">
            <button className="btn small" onClick={() => navigator.clipboard.writeText(sql)}>Copy</button>
          </div>
          <pre className="sql">{sql}</pre>
        </details>
      )}

      {sources?.length > 0 && (
        <div className="sources">
          <div className="label">Sources</div>
          {sources.map((s) => (
            <div key={s.id} className="ctx">
              <span className="tag">{s.source}</span>{" "}
              {s.url ? <a href={s.url} target="_blank" rel="noreferrer">{s.title || s.id}</a> : (s.title || s.id)}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
