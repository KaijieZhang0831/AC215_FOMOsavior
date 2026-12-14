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

import { safeHref } from "../links.js";

// What the answer rests on, most useful first: the documents it cited (retrieval), how recent the data is, the
// SQL; the definition, latency and time per step are folded away under "Details".
export default function EvidencePanel({ result }) {
  const { definition, data_window, sql, sources, trace } = result;
  const retrieved = trace?.retrieved_ids?.length ?? null;
  return (
    <div className="card evidence">
      <h3>What this answer is based on</h3>

      <div className="sources">
        <div className="label">Documents cited</div>
        {sources?.length > 0 ? (
          sources.map((s) => {
            const href = safeHref(s.url);
            return (
              <div key={s.id} className="ctx">
                <span className="tag">{s.source}</span>{" "}
                {href ? <a href={href} target="_blank" rel="noopener noreferrer">{s.title || s.id}</a> : (s.title || s.id)}
              </div>
            );
          })
        ) : (
          <p className="muted small">None: this answer comes from the metrics database only.</p>
        )}
        {retrieved !== null && (
          <p className="muted small retrieval-note">
            {retrieved} document{retrieved === 1 ? "" : "s"} retrieved, {sources?.length || 0} cited
            {trace?.retrieval_error ? ` · retrieval failed: ${trace.retrieval_error}` : ""}
          </p>
        )}
      </div>

      {data_window?.end && (
        <p className="data-cover">
          <span className="label">Data</span>
          {data_window.start ? `${data_window.start} → ${data_window.end}` : `up to ${data_window.end}`}
        </p>
      )}

      {sql && (
        <details>
          <summary>Show SQL</summary>
          <div className="sql-head">
            <button className="btn small" onClick={() => navigator.clipboard.writeText(sql)}>Copy</button>
          </div>
          <pre className="sql">{sql}</pre>
        </details>
      )}

      {(definition || trace) && (
        <details className="details">
          <summary>Details</summary>
          <dl>
            {definition && (<><dt>Definition</dt><dd>{definition}</dd></>)}
            {trace && (<><dt>Latency</dt><dd>{trace.latency_ms} ms · {trace.model}</dd></>)}
          </dl>
          <StepTimes steps={trace?.steps_ms} total={trace?.latency_ms} />
        </details>
      )}
    </div>
  );
}
