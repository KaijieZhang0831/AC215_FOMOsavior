"""Dataset versions: a content fingerprint of the current corpus, recorded per run and per published file.

Same idea as DVC (lecture 11): the version is a hash of content, so two identical corpora get the same
version and any change gets a new one. `data_version` = sha256 over the sorted (doc_id, content_hash)
pairs of all current documents, first 16 hex chars. Every pipeline stage logs the version it produced
or consumed (ingest_run.data_version), and every published file carries it. `corpus snapshot` prints
the matching `dvc add` / `git tag` commands so the files can also be pinned with DVC.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime
from pathlib import Path

from .client import utcnow


def compute_version(con) -> dict:
    rows = con.execute("SELECT doc_id, content_hash FROM doc WHERE valid_to IS NULL ORDER BY doc_id").fetchall()
    h = hashlib.sha256()
    for doc_id, ch in rows:
        h.update(f"{doc_id}:{ch}\n".encode())
    by_type = dict(con.execute("SELECT doc_type, count(*) FROM doc WHERE valid_to IS NULL GROUP BY 1 ORDER BY 1").fetchall())
    by_area = dict(con.execute("SELECT domain, count(*) FROM doc WHERE valid_to IS NULL GROUP BY 1 ORDER BY 1").fetchall())
    n_projects = con.execute("SELECT count(DISTINCT repo_id) FROM doc WHERE valid_to IS NULL").fetchone()[0]
    return {"version": h.hexdigest()[:16], "n_docs": len(rows), "n_projects": n_projects,
            "by_type": by_type, "by_area": by_area}


def record_version(con, info: dict, data_dir: Path | str, now: datetime | None = None) -> str:
    """Write the version row and a manifest file data/versions/<version>.json. Returns the version."""
    now = now or utcnow()
    manifest = {**info, "created_at": now.isoformat()}
    con.execute("INSERT OR IGNORE INTO data_version VALUES (?, ?, ?, ?, ?)",
                [info["version"], now, info["n_docs"], info["n_projects"], json.dumps(manifest, default=str)])
    vdir = Path(data_dir) / "versions"
    vdir.mkdir(parents=True, exist_ok=True)
    (vdir / f"{info['version']}.json").write_text(json.dumps(manifest, indent=1, default=str), encoding="utf-8")
    return info["version"]


def current_version(con) -> str | None:
    row = con.execute("SELECT version FROM data_version ORDER BY created_at DESC LIMIT 1").fetchone()
    return row[0] if row else None


def file_sha256(path: Path | str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


PINNED_FILES = ["data/docs", "data/hot.json", "data/docs.manifest.json"]   # the daily ledger directory, not docs.jsonl


def pin_with_dvc(repo_root: Path | str, version: str, push_data: bool = True, git_commit: bool = True,
                 git_push: bool = False, run=None) -> dict:
    """Bind the dataset version to DVC + git, the lecture-11 flow, non-interactively:

        dvc add <published files>   -> fingerprints them, writes data/docs.jsonl.dvc etc.
        dvc push                    -> uploads the file contents to the DVC remote (the bucket)
        git commit + git tag        -> records the pointer files under the tag corpus_<version>
        git push --atomic           -> optional (needs push rights in the environment)

    Runs at the end of every daemon cycle when CORPUS_DVC=1. Returns {"status": ok|skipped|failed, "detail": ...}.
    Skips with a reason (not an error) when dvc / git are not installed or `dvc init` has not been done,
    so a missing remote never breaks the data pipeline itself."""
    import shutil
    import subprocess

    repo_root = Path(repo_root)
    run = run or (lambda cmd: subprocess.run(cmd, cwd=repo_root, capture_output=True, text=True))
    if not shutil.which("dvc"):
        return {"status": "skipped", "detail": "dvc not installed (uv sync --group dvc)"}
    if not (repo_root / ".dvc").is_dir():
        return {"status": "skipped", "detail": "DVC not initialised: run `dvc init` and `dvc remote add -d ...` at the repo root once"}
    existing = [f for f in PINNED_FILES if (repo_root / f).exists()]
    if not existing:
        return {"status": "skipped", "detail": "nothing published yet"}
    pointers = [f + ".dvc" for f in existing]
    steps: list[list[str]] = [["dvc", "add", *existing]]
    if push_data:
        # explicit targets: data/ is git-ignored, and a bare `dvc push` does not collect pointer files from it
        # (it reports "Everything is up to date" and uploads nothing)
        steps.append(["dvc", "push", *pointers])
    if git_commit and shutil.which("git"):
        # .gitignore files only when dvc add created or changed them (data/.gitignore usually does not exist)
        steps.append(["git", "add", *pointers, *[g for g in (".gitignore", "data/.gitignore") if (repo_root / g).exists()]])
        steps.append(["git", "commit", "-m", f"corpus data {version}"])
        steps.append(["git", "tag", "-a", f"corpus_{version}", "-m", f"corpus dataset {version}"])
        if git_push:
            steps.append(["git", "push", "--atomic", "origin", "HEAD", f"corpus_{version}"])
    done = []
    for cmd in steps:
        r = run(cmd)
        out = (r.stdout or "") + (r.stderr or "")
        if r.returncode != 0:
            if cmd[:2] == ["git", "commit"] and "nothing to commit" in out:
                done.append(" ".join(cmd[:2]) + " (no change)")
                continue
            if cmd[:2] == ["git", "tag"] and "already exists" in out:
                done.append("git tag (exists)")
                continue
            return {"status": "failed", "detail": f"{' '.join(cmd[:2])}: {out.strip()[-300:]}", "done": done}
        done.append(" ".join(cmd[:2]))
    return {"status": "ok", "detail": f"corpus_{version}: " + ", ".join(done), "done": done}


def dvc_hint(version: str) -> str:
    return ("To pin this version with DVC (lecture 11):\n"
            "  dvc add data/docs data/hot.json data/docs.manifest.json      # the daily ledger directory: a day's file never changes, so each day is stored once\n"
            "  git add data/docs.dvc data/hot.json.dvc data/docs.manifest.json.dvc\n"
            f"  git commit -m \"corpus data {version}\" && git tag -a corpus_{version} -m \"corpus {version}\"\n"
            "  dvc push")
