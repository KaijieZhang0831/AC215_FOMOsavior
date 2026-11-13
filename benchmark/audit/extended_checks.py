"""Extra look-ups a human auditor needs for flagged items: the full hot list of every area a cut-off
query names, and a fuzzy name search for every repo an exact-name query names.
usage: python extended_checks.py <questions.json> <fomo.duckdb> <out.md> <id> [<id> ...]"""
import json, re, sys
from pathlib import Path
import duckdb

qfile, db, out, ids = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4:]
qs = {q["id"]: q for q in json.loads(Path(qfile).read_text(encoding="utf-8"))["questions"]}
con = duckdb.connect(); con.execute(f"ATTACH '{db}' AS fomo (READ_ONLY)"); con.execute("USE fomo")

def table(sql):
    cur = con.execute(sql); cols = [d[0] for d in cur.description]; rows = cur.fetchall()
    lines = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    lines += ["| " + " | ".join(str(v).replace("|", "/")[:70] for v in r) + " |" for r in rows] or ["| (no rows) |"]
    return "\n".join(lines)

md = ["# Extended checks for flagged audit items\n"]
for qid in ids:
    q = qs[qid]; sqls = " ".join(q.get("evidence_sql") or [])
    md.append(f"\n---\n\n## {qid}: {q['question']}\n")
    if re.search(r"\blimit\b|rank\s*<=?\s*\d+", sqls, re.I):
        for area in sorted(set(re.findall(r"area\s*=\s*'([^']+)'", sqls))):
            md += [f"**Full hot list of `{area}`** (the original query was cut off):\n",
                   table(f"SELECT rank, repo_name, stars_30d, stars, burst, language, left(description, 70) AS description "
                         f"FROM repo_trends WHERE area = '{area}' AND status = 'hot' ORDER BY rank") + "\n"]
    for name in sorted(set(re.findall(r"repo_name\s*(?:=|IN\s*\()\s*'([^']+)'", sqls, re.I))):
        short = name.split("/")[-1].lower()
        md += [f"**Fuzzy name search for `{name}`** (anything whose name contains `{short}`):\n",
               table(f"SELECT t.repo_name, t.area, t.status, t.rank, t.stars_30d, t.stars FROM repo_trends t "
                     f"WHERE lower(t.repo_name) LIKE '%{short}%' UNION ALL SELECT r.repo_name, r.domain, 'in repos only', NULL, NULL, r.stars_total "
                     f"FROM repos r WHERE lower(r.repo_name) LIKE '%{short}%' AND r.repo_name NOT IN (SELECT repo_name FROM repo_trends) ORDER BY 1") + "\n"]
Path(out).write_text("\n".join(md), encoding="utf-8"); print("wrote", out)
