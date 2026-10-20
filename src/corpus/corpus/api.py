"""Read interface for other teams. Reads the files the daemon publishes; never touches the database.

    from corpus.api import docs, hot, version
    rows = docs()                                   # every current document, list of dicts
    rows = docs(since="2026-10-15", types=["readme", "release_note"], areas=["llm-agents"])
    top  = hot("rl-embodied")                       # today's hot list for one area (or all areas)
    version()                                       # {data_version, generated_at, n_docs, files: {day: ...}, ...}

Files: data/docs/<day>.jsonl.gz (the daily ledger DVC tracks; current state = latest event per doc_id),
data/docs.jsonl (the same current state in one plain file), data/hot.json. Refreshed by the daemon after every stage.
"""
from __future__ import annotations

import gzip
import json
import os
from pathlib import Path

DATA_DIR = Path(os.environ.get("FOMO_CORPUS_DB_PATH", "data/corpus.duckdb")).parent


def _current_from_ledger(ddir: Path) -> dict[str, dict]:
    """Fold the daily files: the latest event per doc_id wins; a tombstone removes the document."""
    state: dict[str, dict] = {}
    for path in sorted(ddir.glob("*.jsonl.gz")):              # chronological: file names are dates
        with gzip.open(path, "rt", encoding="utf-8") as f:
            for line in f:
                ev = json.loads(line)
                if ev.get("tombstone"):
                    cur = state.get(ev["doc_id"])
                    if cur is not None and str(cur["valid_from"]) == ev["closes"]:   # removes exactly the version it closed
                        state.pop(ev["doc_id"], None)
                else:
                    cur = state.get(ev["doc_id"])
                    if cur is None or str(cur["valid_from"]) <= str(ev["valid_from"]):
                        ev["valid_to"] = None
                        state[ev["doc_id"]] = ev
    return state


def docs(since: str | None = None, types: list[str] | None = None, areas: list[str] | None = None,
         repos: list[str] | None = None, data_dir: Path | str | None = None) -> list[dict]:
    """Current documents. `since` = observed at/after this ISO timestamp (compare with valid_from), for incremental pulls."""
    base = Path(data_dir or DATA_DIR)
    ddir, flat = base / "docs", base / "docs.jsonl"
    if ddir.is_dir() and any(ddir.glob("*.jsonl.gz")):
        records = list(_current_from_ledger(ddir).values())
    elif flat.exists():
        with open(flat, encoding="utf-8") as f:
            records = [json.loads(line) for line in f]
    else:
        raise FileNotFoundError(f"neither {ddir} nor {flat} found: the daemon has not published yet")
    t, a, r = (set(types) if types else None), (set(areas) if areas else None), (set(repos) if repos else None)
    out = []
    for d in records:
        if (t and d["doc_type"] not in t) or (a and d["domain"] not in a) or (r and d["repo_name"] not in r):
            continue
        if since and str(d["valid_from"]) < since:
            continue
        out.append(d)
    out.sort(key=lambda d: (d["domain"] or "", d["repo_name"], d["doc_type"], d["doc_id"]))
    return out


def version(data_dir: Path | str | None = None) -> dict:
    """The dataset version behind the published files: {data_version, generated_at, n_docs, contract_invalid, files, ...}."""
    path = Path(data_dir or DATA_DIR) / "docs.manifest.json"
    if not path.exists():
        raise FileNotFoundError(f"{path} not found: the daemon has not published yet")
    return json.loads(path.read_text(encoding="utf-8"))


def hot(area: str | None = None, data_dir: Path | str | None = None) -> list[dict]:
    """Today's hot projects: rank, repo_name, stars, stars_30d, burst, language, description, first_seen (+ area)."""
    path = Path(data_dir or DATA_DIR) / "hot.json"
    if not path.exists():
        raise FileNotFoundError(f"{path} not found: the daemon has not published yet")
    hot_by_area = json.loads(path.read_text(encoding="utf-8"))["hot"]
    if area:
        return [{"area": area, **r} for r in hot_by_area.get(area, [])]
    return [{"area": k, **r} for k, rows in hot_by_area.items() for r in rows]
