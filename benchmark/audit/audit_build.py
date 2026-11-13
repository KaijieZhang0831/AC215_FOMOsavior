"""Build the human audit packet for a random sample of benchmark test questions.

For each sampled question it re-runs the evidence SQL on the frozen snapshot, checks every
key_fact against the result it cites, and raises flags for things a person should look at
(cut-off lists, exact-name lookups, unmentioned bursts, comparative wording). The human
judgment (keep / fix / drop) is left blank in audit_sheet.csv.

usage: python audit_build.py <questions_ms3_kaijie_cc.json> <fomo.duckdb> <out_dir> [docs.jsonl.gz]
The evidence SQL reads getvariable('as_of') (the snapshot date) and d.docs (docs.jsonl of the same
data version); without the docs file, questions that cite documents are reported as "docs missing".
"""
import csv, json, random, re, sys
from pathlib import Path
import duckdb

SEED, N = 20261106, 30
TEST_IDS = ("006 013 014 016 018 031 035 041 044 055 073 074 090 091 098 114 117 128 132 138 150 158 164 "
            "166 171 178 185 195 196 197 204 207 208 212 219 221 235 239 248 252 260 265 268 276 281 288 "
            "295 303 309 314 317 318 332 335 339 345 349 359 362 372 380 389 391 394 399 403 408 411 412 "
            "422 423 433 440 445 455 459 467 470 471 475 480 486 489 492 494").split()
COMPARATIVE = r"\b(top|leads?|leader|most|least|only|tiny|small|large|fastest|biggest|largest|dominat\w*|overtak\w*|ahead|behind|more than|less than)\b"

def sample_ids():
    ids = ["kcc_" + i for i in TEST_IDS]
    return sorted(random.Random(SEED).sample(ids, N))

def run(con, sql):
    try:
        cur = con.execute(sql)
        return [d[0] for d in cur.description], cur.fetchall(), None
    except Exception as e:  # noqa: BLE001
        return [], [], f"{type(e).__name__}: {e}"

def cells(rows):
    for r in rows:
        for v in r:
            yield v

def norm(x):
    return re.sub(r"[\s|*/]+", " ", str(x)).strip().lower()

def matches(value, rows):
    if value in (0, "0") and not rows:          # "none found" facts: an empty result is the evidence
        return True
    for c in cells(rows):
        if isinstance(value, bool) or isinstance(c, bool):
            if str(c).strip().lower() == str(value).strip().lower(): return True
        elif isinstance(value, (int, float)) and isinstance(c, (int, float)):
            if abs(float(c) - float(value)) <= max(0.051, abs(float(value)) * 1e-6): return True
        elif str(c).strip().lower() == str(value).strip().lower():
            return True
        elif re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(value)) and str(c).startswith(str(value)):
            return True                            # a date fact against a timestamp cell
        elif isinstance(value, str) and isinstance(c, str) and len(value) >= 4 and \
                norm(value).rstrip(" s") in norm(c):
            return True                            # a quoted phrase or value inside a longer text cell
        elif str(value).strip().lower() in ("true", "false") and str(c).strip().lower() == str(value).strip().lower():
            return True
    return False

def fmt_table(cols, rows, limit=25):
    if not cols: return "(no result)"
    out = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for r in rows[:limit]:
        out.append("| " + " | ".join(str(v).replace("|", "/")[:60] for v in r) + " |")
    if len(rows) > limit: out.append(f"... {len(rows) - limit} more rows")
    return "\n".join(out)

def main(qfile, db, out_dir, docs=None):
    out = Path(out_dir); out.mkdir(parents=True, exist_ok=True)
    bench = json.loads(Path(qfile).read_text(encoding="utf-8"))
    con = duckdb.connect()                        # in-memory; the snapshot is attached read-only
    con.execute(f"ATTACH '{db}' AS fomo (READ_ONLY)")
    con.execute("USE fomo")
    con.execute(f"SET VARIABLE as_of = DATE '{bench['snapshot_date']}'")
    con.execute("ATTACH ':memory:' AS d")
    if docs:
        con.execute(f"CREATE TABLE d.docs AS SELECT * FROM read_json_auto('{docs}')")
    db_version = con.execute("SELECT corpus_data_version FROM export_meta").fetchone()[0]
    assert db_version == bench["data_version"], f"data version mismatch: db {db_version} vs bench {bench['data_version']}"
    by_id = {q["id"]: q for q in bench["questions"]}
    sheet, md = [], [f"# Audit packet: {N} sampled test questions\n\nseed {SEED}, data_version {db_version}\n"]
    for qid in sample_ids():
        q = by_id[qid]
        results = [run(con, s) for s in q.get("evidence_sql") or []]
        kf_lines, kf_bad = [], 0
        for kf in q.get("key_facts") or []:
            i = kf.get("sql_index", 0)
            ok = i < len(results) and matches(kf["value"], results[i][1])
            kf_bad += not ok
            kf_lines.append(f"- {'OK ' if ok else 'MISMATCH'} [{i}] {kf['fact']} = {kf['value']}")
        flags = []
        ref = q.get("reference_answer") or ""
        for s, (cols, rows, err) in zip(q.get("evidence_sql") or [], results):
            if err: flags.append("docs missing (need docs.jsonl.gz)" if "d.docs" in err else "SQL error")
            if re.search(r"\blimit\b|rank\s*<=?\s*\d+", s, re.I): flags.append("cut-off list: check what is beyond the limit")
            if re.search(r"repo_name\s*=\s*'", s, re.I): flags.append("exact-name lookup: check name variants")
            if "burst" in [c.lower() for c in cols]:
                b = cols.index(next(c for c in cols if c.lower() == "burst"))
                if any(r[b] is True for r in rows) and "burst" not in ref.lower() and "spike" not in ref.lower():
                    flags.append("a result row has burst=true but the answer does not mention it")
        if re.search(COMPARATIVE, ref, re.I): flags.append("comparative wording: check against the distribution")
        flags = sorted(set(flags))
        sheet.append({"id": qid, "category": q.get("category"), "expected_behavior": q.get("expected_behavior"),
                      "difficulty": q.get("difficulty"), "key_facts": len(q.get("key_facts") or []),
                      "key_fact_mismatches": kf_bad, "auto_flags": "; ".join(flags),
                      "verdict (keep/fix/drop)": "", "issues": "", "checked_by": "", "date": ""})
        md += [f"\n---\n\n## {qid} · {q.get('category')} · expected **{q.get('expected_behavior')}** · {q.get('difficulty')}\n",
               f"**Question:** {q.get('question')}\n", f"**Intent:** {q.get('intent')}\n",
               f"**Window:** {json.dumps(q.get('window'), ensure_ascii=False)}\n",
               f"**Definitions:** {json.dumps(q.get('definitions'), ensure_ascii=False)}\n",
               "**Must address:**\n" + "\n".join(f"- {m}" for m in q.get("must_address") or []) + "\n",
               "**Red flags:**\n" + "\n".join(f"- {m}" for m in q.get("red_flags") or []) + "\n",
               f"**Trap:** {q.get('trap')}\n", f"**Reference answer:** {ref}\n",
               "**Key facts vs re-run SQL:**\n" + ("\n".join(kf_lines) or "- (none)") + "\n",
               "**Auto flags:**\n" + ("\n".join(f"- {f}" for f in flags) or "- (none)") + "\n"]
        for i, (s, (cols, rows, err)) in enumerate(zip(q.get("evidence_sql") or [], results)):
            md += [f"**SQL [{i}]:**\n```sql\n{s}\n```\n", (f"ERROR: {err}\n" if err else fmt_table(cols, rows) + "\n")]
        if q.get("evidence_docs"):
            md.append("**Evidence docs:** " + json.dumps(q["evidence_docs"], ensure_ascii=False)[:800] + "\n")
        md.append("**Verdict:** keep / fix / drop  \n**Issues:**\n")
    with open(out / "audit_sheet.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(sheet[0])); w.writeheader(); w.writerows(sheet)
    (out / "audit_packet.md").write_text("\n".join(md), encoding="utf-8")
    print(f"{len(sheet)} questions, data_version {db_version}; key-fact mismatches in "
          f"{sum(1 for r in sheet if r['key_fact_mismatches'])} questions")
    for r in sheet: print(r["id"], r["expected_behavior"], r["category"], "| mismatches", r["key_fact_mismatches"], "|", r["auto_flags"])

if __name__ == "__main__":
    main(*sys.argv[1:5])
