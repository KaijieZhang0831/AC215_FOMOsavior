// (1) Sidebar: the areas the corpus tracks, grouped as in config/areas.yaml, with a search box.
// The list is src/domains.json, written offline by `python -m training.domains --db fomo.duckdb`.
// Clicking an area fills the question box with an example question about it.
import { useState } from "react";

export default function DomainsPanel({ domains, asOf, selected, onSelect }) {
  const [query, setQuery] = useState("");
  const q = query.trim().toLowerCase();
  const shown = q
    ? domains.filter((d) => `${d.id} ${d.name} ${d.description || ""}`.toLowerCase().includes(q))
    : domains;
  const groups = [];
  for (const d of shown) {
    const last = groups[groups.length - 1];
    if (last && last.name === (d.group || "")) last.items.push(d);
    else groups.push({ name: d.group || "", items: [d] });
  }
  return (
    <nav className="card domains">
      <h3>Domains <span className="muted small">{domains.length} tracked areas</span></h3>
      <input className="domain-search" type="search" placeholder="Search areas…" value={query}
             aria-label="Search areas" onChange={(e) => setQuery(e.target.value)} />
      <div className="domain-list">
        {groups.map((g) => (
          <div key={g.name || "other"}>
            {g.name && <div className="domain-group">{g.name}</div>}
            {g.items.map((d) => (
              <button key={d.id} title={d.description}
                      className={`domain ${d.id === selected ? "active" : ""}`} onClick={() => onSelect(d)}>
                <div className="domain-name">{d.name}</div>
                {d.repo_count != null && <div className="muted small">{d.repo_count} tracked repos</div>}
              </button>
            ))}
          </div>
        ))}
        {!shown.length && <p className="muted small">No area matches “{query}”.</p>}
      </div>
      {asOf && <p className="muted small domain-foot">Repo counts as of {asOf}. Click an area for an example question.</p>}
    </nav>
  );
}
