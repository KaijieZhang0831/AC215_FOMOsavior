"""The Domains list of the page, written offline: the corpus's areas and how many repos each one tracks.

    python -m training.domains --db fomo.duckdb [--areas config/areas.yaml] [--out src/frontend/src/domains.json]

Names, descriptions and groups come from config/areas.yaml (the "# ---------- group ----------" comments,
in the file's order); repo counts from a metrics snapshot opened read-only (repo_trends, status hot, seed or
retained). Without --db the counts are left out. The page imports the JSON at build time, so the list
changes when this runs again and the frontend is deployed. Reads and writes local files only.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

AREAS_YAML = Path(__file__).resolve().parents[3] / "config" / "areas.yaml"
OUT = Path(__file__).resolve().parents[3] / "src" / "frontend" / "src" / "domains.json"
_GROUP = re.compile(r"^\s*#\s*-{3,}\s*(.+?)\s*-{3,}\s*$")
_AREA = re.compile(r"^  ([a-z0-9][a-z0-9-]*):\s*$")


def groups(text: str) -> dict[str, str]:
    """Area -> the group heading above it in areas.yaml."""
    found, current = {}, ""
    for line in text.splitlines():
        if m := _GROUP.match(line):
            current = m.group(1)
        elif m := _AREA.match(line):
            found[m.group(1)] = current
    return found


def repo_counts(db: Path | str) -> tuple[dict[str, int], str | None]:
    import duckdb

    con = duckdb.connect(str(db), read_only=True)
    try:
        rows = con.execute("SELECT area, count(DISTINCT repo_name) FROM repo_trends "
                           "WHERE status IN ('hot', 'seed', 'retained') GROUP BY area").fetchall()
        as_of = con.execute("SELECT max(measured_at) FROM repo_trends").fetchone()[0]
    finally:
        con.close()
    return dict(rows), as_of.date().isoformat() if as_of else None


def domains(areas_path: Path | str = AREAS_YAML, db: Path | str | None = None) -> dict:
    import yaml

    text = Path(areas_path).read_text(encoding="utf-8")
    areas = yaml.safe_load(text)["areas"]
    heading = groups(text)
    counts, as_of = repo_counts(db) if db else ({}, None)
    items = []
    for area_id, a in areas.items():
        description = (a.get("description") or "").strip()
        name = description.split(" - ")[0].strip() or area_id.replace("-", " ")
        items.append({"id": area_id, "name": name, "description": description, "group": heading.get(area_id, ""),
                      "repo_count": counts.get(area_id),
                      "example": f"Which projects in {name} gained the most stars in the past 30 days?"})
    return {"as_of": as_of, "domains": items}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m training.domains", description=__doc__.split("\n\n")[0])
    p.add_argument("--areas", type=Path, default=AREAS_YAML)
    p.add_argument("--db", type=Path, help="metrics snapshot (fomo.duckdb), opened read-only, for the repo counts")
    p.add_argument("--out", type=Path, default=OUT)
    args = p.parse_args(argv)
    if args.db and not args.db.exists():
        p.error(f"--db: no such file {args.db}")
    data = domains(args.areas, args.db)
    args.out.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    counted = sum(d["repo_count"] is not None for d in data["domains"])
    print(f"wrote {len(data['domains'])} areas ({counted} with repo counts, as of {data['as_of']}) to {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
