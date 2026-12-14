"""The Domains list of the page, written offline: the corpus's areas and how many repos each one tracks.

    python -m training.domains --db fomo.duckdb [--docs-manifest docs.manifest.json]
                               [--areas config/areas.yaml] [--out src/frontend/src/domains.json]

Names, descriptions and groups come from config/areas.yaml (the "# ---------- group ----------" comments,
in the file's order); repo counts from a metrics snapshot opened read-only (repo_trends, status hot, seed or
retained). Without --db the counts are left out. The page imports the JSON at build time, so the list
changes when this runs again and the frontend is deployed. Reads and writes local files only.

The file also says which data it was written from, so the page states that instead of a typed-in number:
"as_of" (the day the counts were measured), "data_version" (the release the snapshot says it is, export_meta),
"repos" (all repos in the areas) and, with --docs-manifest, "docs": the version and day of the documents that
are served next to the snapshot. Metrics and documents can be of different days; the page says both.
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
_TRACKED = "status IN ('hot', 'seed', 'retained')"


def groups(text: str) -> dict[str, str]:
    """Area -> the group heading above it in areas.yaml."""
    found, current = {}, ""
    for line in text.splitlines():
        if m := _GROUP.match(line):
            current = m.group(1)
        elif m := _AREA.match(line):
            found[m.group(1)] = current
    return found


def snapshot_version(con) -> str | None:
    """The data release a metrics snapshot says it is (export_meta, newest row), or None: a synthetic snapshot
    has no such row, and a snapshot from before the table existed has no such table."""
    try:
        row = con.execute("SELECT corpus_data_version FROM export_meta ORDER BY exported_at DESC LIMIT 1").fetchone()
    except Exception:  # noqa: BLE001 - no export_meta in this snapshot
        return None
    return row[0] if row else None


def snapshot_facts(db: Path | str) -> dict:
    """From a metrics snapshot opened read-only: repos per area, all repos in the areas, the day the numbers
    were measured and the snapshot's data release."""
    import duckdb

    con = duckdb.connect(str(db), read_only=True)
    try:
        rows = con.execute(f"SELECT area, count(DISTINCT repo_name) FROM repo_trends WHERE {_TRACKED} GROUP BY area").fetchall()
        repos = con.execute(f"SELECT count(DISTINCT repo_name) FROM repo_trends WHERE {_TRACKED}").fetchone()[0]
        as_of = con.execute("SELECT max(measured_at) FROM repo_trends").fetchone()[0]
        version = snapshot_version(con)
    finally:
        con.close()
    return {"counts": dict(rows), "repos": repos, "as_of": as_of.date().isoformat() if as_of else None,
            "data_version": version}


def docs_facts(manifest: Path | str) -> dict:
    """Version, day and size of the documents a docs.manifest.json describes (the corpus's export)."""
    m = json.loads(Path(manifest).read_text(encoding="utf-8"))
    return {"data_version": m.get("data_version"), "generated_at": str(m.get("generated_at") or "")[:10] or None,
            "n_docs": m.get("n_docs")}


def domains(areas_path: Path | str = AREAS_YAML, db: Path | str | None = None,
            docs_manifest: Path | str | None = None) -> dict:
    import yaml

    text = Path(areas_path).read_text(encoding="utf-8")
    areas = yaml.safe_load(text)["areas"]
    heading = groups(text)
    facts = snapshot_facts(db) if db else {"counts": {}, "repos": None, "as_of": None, "data_version": None}
    items = []
    for area_id, a in areas.items():
        description = (a.get("description") or "").strip()
        name = description.split(" - ")[0].strip() or area_id.replace("-", " ")
        items.append({"id": area_id, "name": name, "description": description, "group": heading.get(area_id, ""),
                      "repo_count": facts["counts"].get(area_id),
                      "example": f"Which projects in {name} gained the most stars in the past 30 days?"})
    return {"as_of": facts["as_of"], "data_version": facts["data_version"], "repos": facts["repos"],
            "docs": docs_facts(docs_manifest) if docs_manifest else None, "domains": items}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m training.domains", description=__doc__.split("\n\n")[0])
    p.add_argument("--areas", type=Path, default=AREAS_YAML)
    p.add_argument("--db", type=Path, help="metrics snapshot (fomo.duckdb), opened read-only, for the repo counts")
    p.add_argument("--docs-manifest", type=Path,
                   help="docs.manifest.json of the documents served with the snapshot: the page states their day")
    p.add_argument("--out", type=Path, default=OUT)
    args = p.parse_args(argv)
    for flag, path in (("--db", args.db), ("--docs-manifest", args.docs_manifest)):
        if path and not path.exists():
            p.error(f"{flag}: no such file {path}")
    data = domains(args.areas, args.db, args.docs_manifest)
    args.out.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    counted = sum(d["repo_count"] is not None for d in data["domains"])
    print(f"wrote {len(data['domains'])} areas ({counted} with repo counts, as of {data['as_of']}, "
          f"data release {data['data_version']}) to {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
