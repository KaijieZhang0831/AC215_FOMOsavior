// (5) Evidence panel: what the answer rests on, most useful first: the documents it cited, how it was measured,
// the dates of the metrics data, then the SQL and the technical details, both folded until asked for.
// Each block is shown only if the response has it (context answers have no SQL, SQL answers may have no sources).
// The whole panel folds too. Time per workflow step (trace.steps_ms) is what the API measured for this answer,
// shown after it arrived: one bar each for retrieve, schema, plan, retry, query, answer.
import { useState } from "react";
import { safeHref } from "../links.js";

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

// navigator.clipboard exists only on https and localhost; the cluster's address is plain http, so fall back to
// the older way (select and copy). true when the text was copied.
export async function copyText(text) {
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    // refused: try the older way
  }
  const area = document.createElement("textarea");
  area.value = text;
  area.setAttribute("readonly", "");
  area.style.position = "fixed";
  area.style.opacity = "0";
  document.body.appendChild(area);
  area.select();
  let ok = false;
  try {
    ok = typeof document.execCommand === "function" && document.execCommand("copy");
  } catch {
    ok = false;
  }
  area.remove();
  return ok;
}

const Chevron = () => (
  <svg className="chevron" viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor"
       strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
    <path d="M6 9l6 6 6-6" />
  </svg>
);

export default function EvidencePanel({ result, defaultOpen = true }) {
  const { definition, data_window, sql, sources, trace } = result;
  const [open, setOpen] = useState(defaultOpen);
  const [copied, setCopied] = useState(null);         // null | true | false, after Copy was pressed
  const retrieved = trace?.retrieved_ids?.length ?? null;
  return (
    <section className={`card evidence${open ? " is-open" : ""}`} aria-label="Evidence">
      <h3 className="panel-title">
        <button type="button" className="collapse-toggle" aria-expanded={open} aria-controls="evidence-body"
                onClick={() => setOpen((o) => !o)}>
          <span className="panel-name">What this answer is based on</span>
          <Chevron />
        </button>
      </h3>

      {open && (
        <div id="evidence-body" className="evidence-body">
          <div className="sources">
            <div className="label">Documents cited</div>
            {sources?.length > 0 ? (
              <ul className="source-list">
                {sources.map((s) => {
                  const href = safeHref(s.url);
                  return (
                    <li key={s.id} className="ctx">
                      <span className="tag">{s.source}</span>{" "}
                      {href ? <a href={href} target="_blank" rel="noopener noreferrer">{s.title || s.id}</a> : (s.title || s.id)}
                    </li>
                  );
                })}
              </ul>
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

          {definition && (
            <div className="evidence-block">
              <div className="label">Measured as</div>
              <p className="definition">{definition}</p>
            </div>
          )}

          {data_window?.end && (
            <p className="data-cover">
              <span className="label">Metrics data</span>
              <span className="data-range">
                {data_window.start ? `${data_window.start} → ${data_window.end}` : `up to ${data_window.end}`}
              </span>
            </p>
          )}

          {sql && (
            <details>
              <summary>Show SQL</summary>
              <div className="sql-head">
                <span className="muted small" aria-live="polite">
                  {copied === true ? "Copied" : copied === false ? "Could not copy: select the text instead" : ""}
                </span>
                <button type="button" className="btn small" onClick={async () => setCopied(await copyText(sql))}>Copy</button>
              </div>
              <pre className="sql" tabIndex={0}>{sql}</pre>
            </details>
          )}

          {trace && (
            <details className="details">
              <summary>Details</summary>
              <dl>
                <dt>Latency</dt><dd>{trace.latency_ms} ms · {trace.model}</dd>
              </dl>
              <StepTimes steps={trace?.steps_ms} total={trace?.latency_ms} />
            </details>
          )}
        </div>
      )}
    </section>
  );
}
