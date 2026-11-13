"""Assign every benchmark question to train / validation / test, once, and freeze the result.

Rules (the reason for each is in src/training/README.md):
  - The team's hand-made sets (questions_ms2*.json, questions_monica_rag.json) are always test: they are
    the benchmark we report, so nothing in them may be trained on.
  - Agent-written sets (questions_ms3.json, questions_ms3_multiturn.json) are split by *group*, not by question: questions
    about the same project (or, without one, the same area) share a group, and a group goes wholly to one
    split. Otherwise a question about project X in train would leak the answer to another question about
    X in test even when the wording differs.
  - A group's split comes from sha256(salt + group); the salt is fixed, so rerunning gives the same split
    and nobody can move items after seeing scores. Change SALT (and VERSION) only to make a new split.

    python -m training split            writes benchmark/splits/split_v1.json
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

VERSION = "split_v1"
SALT = "fomosavior-ms3-2026-10-29"
TEST_ONLY = ("questions_ms2.json", "questions_ms2_zun.json", "questions_ms2_kaijie.json",
             "questions_ms2_ivy.json", "questions_monica_rag.json")
SHARES = (("test", 0.20), ("validation", 0.10), ("train", 0.70))   # cumulative order matters
REPO_IN_SQL = re.compile(r"'([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)'")
AREA_IN_SQL = re.compile(r"area\s*(?:=|IN\s*\()\s*'([a-z0-9-]+)'", re.I)


def group_of(q: dict) -> str:
    """The project (or area) a question is about, from the literals in its evidence SQL (for a multi-turn item,
    the SQL of every turn, so a conversation lands in the same split as single-turn questions on its topic)."""
    sql = " ".join([*(q.get("evidence_sql") or []), *(s for t in q.get("history") or [] for s in t.get("evidence_sql") or [])])
    repos = sorted({r.lower() for r in REPO_IN_SQL.findall(sql)})
    if repos:
        return f"repo:{repos[0]}"
    areas = sorted({a.lower() for a in AREA_IN_SQL.findall(sql)})
    if areas:
        return f"area:{areas[0]}"
    return f"id:{q['id']}"


def bucket(group: str, salt: str = SALT) -> str:
    x = int(hashlib.sha256(f"{salt}|{group}".encode()).hexdigest()[:12], 16) / 16 ** 12
    edge = 0.0
    for name, share in SHARES:
        edge += share
        if x < edge:
            return name
    return SHARES[-1][0]


def assign(record_dir: Path) -> dict:
    assignments, groups = {}, {}
    for path in sorted(record_dir.glob("questions_*.json")):
        bench = json.loads(path.read_text(encoding="utf-8"))
        for q in bench["questions"]:
            if path.name in TEST_ONLY:
                assignments[q["id"]], groups[q["id"]] = "test", f"file:{path.name}"
            else:
                g = group_of(q)
                assignments[q["id"]], groups[q["id"]] = bucket(g), g
    counts = {s: sum(1 for v in assignments.values() if v == s) for s, _ in SHARES}
    return {"version": VERSION, "salt": SALT, "test_only_files": list(TEST_ONLY),
            "shares": dict(SHARES), "counts": counts, "assignments": assignments, "groups": groups}


def write(record_dir: Path, out: Path) -> dict:
    split = assign(record_dir)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(split, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    return split
