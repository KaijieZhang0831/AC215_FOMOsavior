"""Read interface for other teams. Reads the files the daemon publishes; never touches the database.

    from corpus.api import docs, hot
    rows = docs()                                   # every current document, list of dicts
    rows = docs(since="2026-10-15", types=["readme", "release_note"], areas=["llm-agents"])
    top  = hot("rl-embodied")                       # today's hot list for one area (or all areas)

Files: data/docs.jsonl (one document per line), data/hot.json. Refreshed by the daemon after every step.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

DATA_DIR = Path(os.environ.get("FOMO_CORPUS_DB_PATH", "data/corpus.duckdb")).parent


def docs(since: str | None = None, types: list[str] | None = None, areas: list[str] | None = None,
         repos: list[str] | None = None, data_dir: Path | str | None = None) -> list[dict]:
    """Current documents. `since` = observed at/after this ISO timestamp (compare with valid_from), for incremental pulls."""
    path = Path(data_dir or DATA_DIR) / "docs.jsonl"
    if not path.exists():
        raise FileNotFoundError(f"{path} not found: the daemon has not published yet")
    t, a, r = (set(types) if types else None), (set(areas) if areas else None), (set(repos) if repos else None)
    out = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            d = json.loads(line)
            if (t and d["doc_type"] not in t) or (a and d["domain"] not in a) or (r and d["repo_name"] not in r):
                continue
            if since and str(d["valid_from"]) < since:
                continue
            out.append(d)
    return out


def hot(area: str | None = None, data_dir: Path | str | None = None) -> list[dict]:
    """Today's hot projects: rank, repo_name, stars, stars_30d, burst, language, description, first_seen (+ area)."""
    path = Path(data_dir or DATA_DIR) / "hot.json"
    if not path.exists():
        raise FileNotFoundError(f"{path} not found: the daemon has not published yet")
    hot_by_area = json.loads(path.read_text(encoding="utf-8"))["hot"]
    if area:
        return [{"area": area, **r} for r in hot_by_area.get(area, [])]
    return [{"area": k, **r} for k, rows in hot_by_area.items() for r in rows]
