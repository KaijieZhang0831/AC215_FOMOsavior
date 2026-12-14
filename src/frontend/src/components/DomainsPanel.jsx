// (1) The areas the corpus tracks, grouped as in config/areas.yaml, with a search box. A panel that folds:
// open on a wide screen, folded on a phone (App decides), so 63 areas never push the question box off the screen.
// Open, it lists every area at full length: the page scrolls, the list has no scrollbar of its own.
// The list is src/domains.json, written offline by `python -m training.domains --db fomo.duckdb`.
// Clicking an area fills the question box with an example question about it.
import { useState } from "react";

const Chevron = () => (
  <svg className="chevron" viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor"
       strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
    <path d="M6 9l6 6 6-6" />
  </svg>
);

const SearchIcon = () => (
  <svg className="domain-search-icon" viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor"
       strokeWidth="2" strokeLinecap="round" aria-hidden="true" focusable="false">
    <circle cx="11" cy="11" r="6.5" /><path d="M16 16l4.5 4.5" />
  </svg>
);

export default function DomainsPanel({ domains, asOf, selected, onSelect, defaultOpen = true, open: shown, onOpenChange }) {
  const [own, setOwn] = useState(defaultOpen);
  const open = shown ?? own;                         // App may hold the state (its Areas link opens the panel)
  const setOpen = (next) => {
    const value = typeof next === "function" ? next(open) : next;
    if (shown === undefined) setOwn(value);
    onOpenChange?.(value);
  };
  const [query, setQuery] = useState("");
  const q = query.trim().toLowerCase();
  const matching = q
    ? domains.filter((d) => `${d.id} ${d.name} ${d.description || ""}`.toLowerCase().includes(q))
    : domains;
  const groups = [];
  for (const d of matching) {
    const last = groups[groups.length - 1];
    if (last && last.name === (d.group || "")) last.items.push(d);
    else groups.push({ name: d.group || "", items: [d] });
  }
  return (
    <nav id="areas" className={`card domains${open ? " is-open" : ""}`} aria-label="Tracked areas">
      <h2 className="panel-title">
        <button type="button" className="collapse-toggle" aria-expanded={open} aria-controls="domains-body"
                onClick={() => setOpen((o) => !o)}>
          <span className="panel-name">Browse areas</span>
          <span className="muted small">{domains.length} tracked areas</span>
          <Chevron />
        </button>
      </h2>
      {open && (
        <div id="domains-body" className="domains-body">
          <div className="domain-search-wrap">
            <SearchIcon />
            <input className="domain-search" type="search" placeholder="Search areas…" value={query}
                   aria-label="Search areas" onChange={(e) => setQuery(e.target.value)} />
          </div>
          <div className="domain-list">
            {groups.map((g) => (
              <div key={g.name || "other"} className="domain-section">
                {g.name && <h3 className="domain-group">{g.name} <span className="domain-group-n">{g.items.length}</span></h3>}
                <div className="domain-grid">
                  {g.items.map((d) => (
                    <button key={d.id} type="button" title={d.description}
                            className={`domain ${d.id === selected ? "active" : ""}`} onClick={() => onSelect(d)}>
                      <div className="domain-name">{d.name}</div>
                      {d.repo_count != null && <div className="muted small">{d.repo_count} tracked repos</div>}
                    </button>
                  ))}
                </div>
              </div>
            ))}
            {!matching.length && <p className="muted small">No area matches “{query}”.</p>}
          </div>
          {asOf && (
            <p className="muted small domain-foot">
              Repo counts as of {asOf}; a repo in more than one area counts in each. Click an area for an example question.
            </p>
          )}
        </div>
      )}
    </nav>
  );
}
