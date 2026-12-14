// (1) Browse areas: the corpus's areas in the categories of config/areas.yaml (src/domains.json, written offline by
// `python -m training.domains --db fomo.duckdb`). By default the first areas of one category (9; 4 on a phone),
// then "Show all N" for the category and "View all 63 areas" for every category; a search that looks through all
// of them whatever is shown. Nothing scrolls inside the section: the page does.
// Picking an area fills the question field with an example question about it (App); it never sends anything.
import { useLayoutEffect, useMemo, useRef, useState } from "react";

const LIMIT = 9;
const LIMIT_PHONE = 4;

const isPhone = () => typeof window.matchMedia === "function" && window.matchMedia("(max-width: 720px)").matches;
const label = (name) => (name ? name[0].toUpperCase() + name.slice(1) : "Other");   // "data and systems" -> "Data and systems"

function categories(domains) {
  const out = [];
  for (const d of domains) {
    const name = d.group || "";
    const last = out.find((g) => g.name === name);
    if (last) last.items.push(d);
    else out.push({ name, items: [d] });
  }
  return out;
}

const SearchIcon = () => (
  <svg className="area-search-icon" viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor"
       strokeWidth="2" strokeLinecap="round" aria-hidden="true" focusable="false">
    <circle cx="11" cy="11" r="6.5" /><path d="M16 16l4.5 4.5" />
  </svg>
);
const Chevron = () => (
  <svg className="area-chevron" viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor"
       strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false"><path d="M9 6l6 6-6 6" /></svg>
);

// the part of a name that matches the search, marked
function Marked({ text, query }) {
  const i = query ? text.toLowerCase().indexOf(query) : -1;
  if (i < 0) return text;
  return <>{text.slice(0, i)}<mark>{text.slice(i, i + query.length)}</mark>{text.slice(i + query.length)}</>;
}

function Rows({ items, selected, onSelect, query }) {
  return (
    <ul className="area-list">
      {items.map((d) => (
        <li key={d.id}>
          <button type="button" className="area-row" aria-pressed={d.id === selected} title={d.description}
                  aria-label={d.repo_count != null ? `${d.name}, ${d.repo_count} repos` : d.name} onClick={() => onSelect(d)}>
            <span className="area-name"><Marked text={d.name} query={query} /></span>
            {d.repo_count != null && <span className="area-count">{d.repo_count}</span>}
            <Chevron />
          </button>
        </li>
      ))}
    </ul>
  );
}

export default function DomainsPanel({ domains, repos, asOf, selected, onSelect }) {
  const groups = useMemo(() => categories(domains), [domains]);
  const [tab, setTab] = useState(0);
  const [mode, setMode] = useState("first");          // first | category | all
  const [query, setQuery] = useState("");
  const [limit] = useState(() => (isPhone() ? LIMIT_PHONE : LIMIT));
  const tabs = useRef([]);
  const keep = useRef(null);                           // the toggle pressed to show fewer, and where it was

  // Showing fewer shortens the list above the toggle: scroll by as much, so the toggle (which keeps the focus)
  // stays where it was on the screen.
  useLayoutEffect(() => {
    const k = keep.current;
    keep.current = null;
    if (!k || !k.el.isConnected) return;
    const moved = k.el.getBoundingClientRect().top - k.top;
    if (moved) window.scrollBy(0, moved);
  });
  function fewer(e) {
    keep.current = { el: e.currentTarget, top: e.currentTarget.getBoundingClientRect().top };
    setMode("first");
  }

  const q = query.trim().toLowerCase();
  const current = groups[tab] || { name: "", items: [] };
  const matches = q ? domains.filter((d) => `${d.id} ${d.name} ${d.description || ""}`.toLowerCase().includes(q)) : [];

  function pick(i) {
    setTab(i);
    setMode("first");
    setQuery("");
  }
  // arrow keys move between the categories (and select them); Home and End go to the first and the last
  function onTabKey(e, i) {
    const n = groups.length;
    const next = { ArrowRight: (i + 1) % n, ArrowLeft: (i - 1 + n) % n, Home: 0, End: n - 1 }[e.key];
    if (next === undefined) return;
    e.preventDefault();
    pick(next);
    tabs.current[next]?.focus();
  }

  const grouped = (items) => groups.map((g) => {
    const mine = items.filter((d) => (d.group || "") === g.name);
    if (!mine.length) return null;
    return (
      <div key={g.name || "other"} className="area-group">
        <h3 className="area-group-title">{label(g.name)} <span className="area-group-n">{mine.length}</span></h3>
        <Rows items={mine} selected={selected} onSelect={onSelect} query={q} />
      </div>
    );
  });

  return (
    <section id="areas" className="areas" aria-labelledby="areas-title">
      <div className="section-head areas-head">
        <div>
          <h2 id="areas-title" className="section-title">Browse areas</h2>
          <p className="section-sub">
            {domains.length} areas{repos != null ? ` · ${repos.toLocaleString("en-US")} repos` : ""}. A repo in more than
            one area counts in each.
          </p>
        </div>
        <div className="area-search">
          <SearchIcon />
          <input type="search" className="area-search-input" placeholder="Search areas…" value={query}
                 aria-label="Search areas" onChange={(e) => setQuery(e.target.value)}
                 onKeyDown={(e) => { if (e.key === "Escape") { e.preventDefault(); setQuery(""); } }} />
          {query && (
            <button type="button" className="area-search-clear" aria-label="Clear search" onClick={() => setQuery("")}>
              <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="2.2"
                   strokeLinecap="round" aria-hidden="true" focusable="false"><path d="M6 6l12 12M18 6L6 18" /></svg>
            </button>
          )}
        </div>
      </div>

      <div className={`area-tabs${q || mode === "all" ? " is-dim" : ""}`} role="tablist" aria-label="Area categories">
        {groups.map((g, i) => (
          <button key={g.name || "other"} ref={(el) => { tabs.current[i] = el; }} type="button" role="tab"
                  id={`area-tab-${i}`} aria-selected={i === tab} aria-controls="area-panel" tabIndex={i === tab ? 0 : -1}
                  className="area-tab" onClick={() => pick(i)} onKeyDown={(e) => onTabKey(e, i)}>
            {label(g.name)} <span className="area-tab-n">{g.items.length}</span>
          </button>
        ))}
      </div>

      <div id="area-panel" role="tabpanel" aria-labelledby={`area-tab-${tab}`} className="area-panel">
        {q ? (
          <>
            <p className="area-matches" role="status">
              {matches.length ? `${matches.length} area${matches.length === 1 ? "" : "s"} match “${query.trim()}”` : ""}
            </p>
            {matches.length ? grouped(matches) : (
              <div className="area-empty">
                <p>No areas match “{query.trim()}”.</p>
                <button type="button" className="btn small" onClick={() => setQuery("")}>Clear search</button>
              </div>
            )}
          </>
        ) : mode === "all" ? grouped(domains) : (
          <Rows items={mode === "category" ? current.items : current.items.slice(0, limit)} selected={selected}
                onSelect={onSelect} query="" />
        )}
      </div>

      {!q && (
        <div className="area-controls">
          {mode !== "all" && current.items.length > limit && (
            <button type="button" className="btn small" aria-expanded={mode === "category"} aria-controls="area-panel"
                    onClick={(e) => (mode === "category" ? fewer(e) : setMode("category"))}>
              {mode === "category" ? "Show fewer" : `Show all ${current.items.length}`}
            </button>
          )}
          <button type="button" className="btn small" aria-expanded={mode === "all"} aria-controls="area-panel"
                  onClick={(e) => (mode === "all" ? fewer(e) : setMode("all"))}>
            {mode === "all" ? "Show fewer" : `View all ${domains.length} areas`}
          </button>
        </div>
      )}
      {asOf && <p className="area-foot">Repo counts as of {asOf}. Pick an area to start from an example question.</p>}
    </section>
  );
}
