"""Freeze what the agent's answer step would see for each agent-written benchmark item.

    python -m training evidence --snapshot DIR     DIR holds fomo.duckdb and docs.duckdb (the frozen snapshot)
    python -m training evidence --snapshot DIR --bench benchmark/questions/questions_ms3_multiturn.json

Each benchmark file has its own results file (OUTS). For a multi-turn item only the last turn's queries are
stored: the earlier turns reach the answer prompt as conversation text, not as result rows.

The tuning examples (build_sft.py) use the agent's own answer prompt, which shows query results. Those come
from re-running each item's evidence SQL on the snapshot the benchmark was written on (data version
fa1124059b1db141, as_of 2026-10-28), and every result is checked against the item's evidence_result_sha, so a
wrong snapshot cannot slip in. The results are stored in benchmark/query_results/ (committed, a few MB), so building
the tuning files later needs neither the 300 MB snapshot nor the bucket.

Only answer and partial items are stored: clarify and refuse are decided by the plan step and never reach
the answer step. Per query: the SQL, columns, the first MAX_ROWS rows (what the answer prompt shows) and the
row count; per evidence document: its type, repo, title and the start of its text.
"""
from __future__ import annotations

import hashlib
import json
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

MAX_ROWS = 30        # agent.prompts.MAX_PROMPT_ROWS: rows beyond this are only counted in the prompt
DOC_CHARS = 4000     # start of each evidence document kept as context
OUT = "benchmark/query_results/ms3_query_results.json"
OUTS = {"questions_ms3.json": OUT,
        "questions_ms3_multiturn.json": "benchmark/query_results/ms3_multiturn_query_results.json"}


def out_for(bench_path: Path) -> str:
    """Where the results of this benchmark file go (benchmark/query_results/<stem>_query_results.json otherwise)."""
    name = Path(bench_path).name
    return OUTS.get(name) or f"benchmark/query_results/{Path(name).stem.removeprefix('questions_')}_query_results.json"


def plain(v):
    if isinstance(v, (date, datetime)):
        return v.isoformat()
    if isinstance(v, Decimal):
        return float(v)
    return v


def result_sha(cols: list[str], rows: list[list]) -> str:
    """The hash the benchmark's gate stored as evidence_result_sha."""
    return hashlib.sha256(json.dumps([cols, rows], default=str).encode()).hexdigest()[:16]


def connect(snapshot: Path, as_of: str):
    import duckdb
    con = duckdb.connect(str(snapshot / "fomo.duckdb"), read_only=True)
    con.execute(f"ATTACH '{(snapshot / 'docs.duckdb').as_posix()}' AS d (READ_ONLY)")
    con.execute(f"SET VARIABLE as_of = DATE '{as_of}'")
    return con


def collect(bench: dict, con) -> dict:
    items, mismatched = {}, []
    for q in bench["questions"]:
        if q["expected_behavior"] not in ("answer", "partial"):
            continue
        shas = q.get("evidence_result_sha") or []
        queries = []
        for i, sql in enumerate(q.get("evidence_sql") or []):
            cur = con.execute(sql)
            cols = [d[0] for d in cur.description]
            rows = [[plain(v) for v in r] for r in cur.fetchall()]
            sha = result_sha(cols, rows)
            if i < len(shas) and shas[i] and shas[i] != sha:
                mismatched.append(f"{q['id']} sql {i}")
            queries.append({"sql": sql, "columns": cols, "rows": rows[:MAX_ROWS], "n_rows": len(rows),
                            "sha_ok": i < len(shas) and shas[i] == sha})
        docs = []
        for doc_id in q.get("evidence_docs") or []:
            r = con.execute("SELECT doc_type, repo_name, title, text FROM d.docs WHERE doc_id = ?", [doc_id]).fetchone()
            if r:
                docs.append({"doc_id": doc_id, "doc_type": r[0], "repo_name": r[1], "title": r[2],
                             "text": (r[3] or "")[:DOC_CHARS]})
        items[q["id"]] = {"queries": queries, "docs": docs}
    return {"benchmark": bench["version"], "data_version": bench["data_version"], "as_of": bench["snapshot_date"],
            "max_rows": MAX_ROWS, "doc_chars": DOC_CHARS, "mismatched": mismatched, "items": items}


def write(bench_path: Path, snapshot: Path, out: Path) -> dict:
    bench = json.loads(bench_path.read_text(encoding="utf-8"))
    con = connect(snapshot, bench["snapshot_date"])
    data = collect(bench, con)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, ensure_ascii=False, default=str, separators=(",", ":")) + "\n",
                   encoding="utf-8", newline="\n")
    return data
