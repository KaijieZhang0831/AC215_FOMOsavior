// (5) Evidence panel: how the answer was measured, the SQL behind it, and cited sources.
// Each block is shown only if the response has it (context answers have no SQL, SQL answers may have no sources).
// Time per workflow step (trace.steps_ms): retrieve, schema, plan, retry, query, answer, as one bar each.
const STEP_ORDER = ["retrieve", "schema", "plan", "retry", "query", "answer"];
export function StepTimes({ steps, total }) {
  const entries = Object.entries(steps || {}).sort(
    ([a], [b]) => (STEP_ORDER.indexOf(a) + 1 || 99) - (STEP_ORDER.indexOf(b) + 1 || 99));
  if (!entries.length) return null;
  const max = Math.max(total || 0, ...entries.map(([, ms]) => ms), 1);
  return (
    <div className="steps">
      <div className="label">Time per step</div>
      {entries.map(([name, ms]) => (
        <div key={name} className="step">
          <span className="step-name">{name}</span>
          <span className="step-bar"><span style={{ width: `${Math.max(2, (100 * ms) / max)}%` }} /></span>
          <span className="step-ms">{ms} ms</span>
        </div>
      ))}
    </div>
  );
}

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
      <StepTimes steps={trace?.steps_ms} total={trace?.latency_ms} />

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
