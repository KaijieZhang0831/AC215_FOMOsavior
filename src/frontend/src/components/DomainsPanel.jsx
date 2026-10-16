// (1) Sidebar: tracked domains
export default function DomainsPanel({ domains, selected, onSelect }) {
  return (
    <nav className="card domains">
      <h3>Domains</h3>
      {domains.map((d) => (
        <button
          key={d.id}
          className={`domain ${d.id === selected ? "active" : ""}`}
          onClick={() => onSelect(d.id)}
        >
          <div className="domain-name">{d.name}</div>
          <div className="muted small">{d.repo_count} tracked repos</div>
        </button>
      ))}
    </nav>
  );
}
