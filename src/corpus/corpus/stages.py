"""The pipeline as four stages, each runnable alone (one container per stage in docker-compose) or in a row.

  select   which projects each area follows today                       (rank.rank_areas)
  ingest   fetch README / release notes / HN for every tracked project   (pipeline.run_all)
  process  bring stored texts up to the current cleaning rules, validate them against the contract,
           compute metrics and distribution drift, stamp a dataset version
  publish  write docs.jsonl, hot.json, dashboard.json with that version

Every stage logs an ingest_run row with the data_version it produced or consumed.
"""
from __future__ import annotations

import logging
from datetime import datetime

from . import metrics as metrics_mod
from .clean import clean_md
from .client import utcnow
from .contract import validate
from .store import Doc, RepoRef, upsert_doc
from .versioning import compute_version, current_version, record_version

log = logging.getLogger("corpus.stages")


def reclean(con, now: datetime, batch: int = 2000) -> dict:
    """Re-apply clean_md to every current document; texts the rules now treat differently become new versions.

    This is the 'preprocess' step made repeatable: cleaning rules can change after the fetch, and this
    brings the stored texts in line without touching the network. (It works on the stored text; the
    untouched API payloads are kept in raw_fetch for a full re-derivation if ever needed.)"""
    changed = unchanged = dropped = 0
    offset = 0
    while True:
        rows = con.execute(
            "SELECT doc_id, doc_type, source, source_url, repo_id, repo_name, domain, title, text, event_time, fetch_id, meta "
            "FROM doc WHERE valid_to IS NULL ORDER BY doc_id LIMIT ? OFFSET ?", [batch, offset]).fetchall()
        if not rows:
            break
        offset += len(rows)
        for doc_id, doc_type, source, url, repo_id, repo_name, domain, title, text, event_time, fetch_id, meta in rows:
            new_text = clean_md(text)
            if new_text == text:
                unchanged += 1
                continue
            if len(new_text) < 80:
                con.execute("UPDATE doc SET valid_to = ? WHERE doc_id = ? AND valid_to IS NULL", [now, doc_id])
                dropped += 1
                continue
            import json as _json
            d = Doc(doc_id, doc_type, source, url, RepoRef(repo_id, repo_name, domain), title, new_text, event_time, fetch_id,
                    _json.loads(meta) if meta else {})
            upsert_doc(con, d, now)
            changed += 1
    return {"changed": changed, "unchanged": unchanged, "dropped": dropped}


def validate_current(con, batch: int = 2000) -> tuple[int, list[str]]:
    """Validate every current document against the contract. Returns (invalid count, first reasons)."""
    import json as _json
    cols = ["doc_id", "doc_type", "source", "source_url", "repo_id", "repo_name", "domain", "title", "text", "lang", "n_chars",
            "event_time", "valid_from", "valid_to", "content_hash", "fetch_id", "meta"]
    invalid, reasons, offset = 0, [], 0
    while True:
        rows = con.execute(f"SELECT {', '.join(cols)} FROM doc WHERE valid_to IS NULL ORDER BY doc_id LIMIT ? OFFSET ?", [batch, offset]).fetchall()
        if not rows:
            break
        offset += len(rows)
        for row in rows:
            rec = dict(zip(cols, row))
            rec["meta"] = _json.loads(rec["meta"]) if rec.get("meta") else {}
            why = validate(rec)
            if why:
                invalid += 1
                if len(reasons) < 5:
                    reasons.append(f"{rec['doc_id']}: {why}")
    return invalid, reasons


def process(con, run_id: str, data_dir, now: datetime | None = None) -> dict:
    now = now or utcnow()
    rc = reclean(con, now)
    log.info("process: reclean changed %d, unchanged %d, dropped %d", rc["changed"], rc["unchanged"], rc["dropped"])
    invalid, reasons = validate_current(con)
    for r in reasons:
        log.warning("contract: %s", r)
    ms = metrics_mod.compute(con, run_id, now, contract_invalid=invalid)
    log.info("metrics: %s", metrics_mod.summary(ms))
    info = compute_version(con)
    version = record_version(con, info, data_dir, now)
    log.info("data version %s: %d docs, %d projects", version, info["n_docs"], info["n_projects"])
    return {**rc, "contract_invalid": invalid, "metrics": ms, "version": version}


def version_or_none(con) -> str | None:
    return current_version(con)
