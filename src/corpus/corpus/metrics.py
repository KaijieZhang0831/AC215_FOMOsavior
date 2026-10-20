"""Quantitative metrics and distribution checks for the pipeline (lecture 11, "data monitoring").

Two kinds of check, as the lecture distinguishes them:
  rules      - a value must satisfy a target (coverage >= 90 %, no area above 20 % of the documents, ...)
  drift      - today's distribution compared with the previous run's, so a slow slide is noticed even
               when every rule still passes. Categorical shares use Jensen-Shannon divergence (0..1,
               base 2); binned numbers use the population stability index (PSI < 0.1 stable, > 0.2 shifted).
Every metric is stored in `metric` (trendable), every distribution in `distribution` (the baseline for
the next run). Thresholds live in TARGETS so they can be tuned in one place.
"""
from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta

from .clean import RESIDUE
from .client import utcnow

RESIDUE_SQL = RESIDUE.pattern          # the same definition of "HTML residue" as the contract and the checks
JSD_WARN = 0.10
PSI_WARN = 0.20
TARGETS = {
    # name: (comparison, threshold, severity)   comparison: "<=" or ">="
    "coverage.readme_share": (">=", 0.90, "error"),
    "coverage.release_share": (">=", 0.50, "warn"),
    "balance.max_area_share": ("<=", 0.20, "warn"),
    "balance.entropy": (">=", 0.80, "warn"),
    "balance.areas_below_10_docs": ("<=", 0, "warn"),
    "quality.html_residue_rate": ("<=", 0.001, "warn"),
    "quality.contract_invalid": ("<=", 0, "error"),
    "quality.duplicate_current": ("<=", 0, "error"),
    "freshness.state_checked_48h_share": (">=", 0.95, "warn"),
    "selection.burst_share": ("<=", 0.10, "warn"),
    "drift.area_share_jsd": ("<=", JSD_WARN, "warn"),
    "drift.doc_type_share_jsd": ("<=", JSD_WARN, "warn"),
    "drift.n_chars_psi": ("<=", PSI_WARN, "warn"),
    "drift.stars_30d_psi": ("<=", PSI_WARN, "warn"),
}


@dataclass
class Metric:
    name: str
    value: float | None
    target: str = ""
    ok: bool | None = None       # None = informational
    severity: str = "info"


# ---------- math ----------

def jsd(p: dict, q: dict) -> float:
    """Jensen-Shannon divergence between two share dicts (keys = buckets), base 2, in [0, 1]."""
    keys = set(p) | set(q)
    eps = 1e-12
    pv = {k: p.get(k, 0.0) + eps for k in keys}
    qv = {k: q.get(k, 0.0) + eps for k in keys}
    sp, sq = sum(pv.values()), sum(qv.values())
    pv = {k: v / sp for k, v in pv.items()}
    qv = {k: v / sq for k, v in qv.items()}
    m = {k: 0.5 * (pv[k] + qv[k]) for k in keys}
    kl = lambda a, b: sum(a[k] * math.log2(a[k] / b[k]) for k in keys)  # noqa: E731
    return 0.5 * kl(pv, m) + 0.5 * kl(qv, m)


def psi(p: dict, q: dict) -> float:
    """Population stability index of two binned share dicts (q = baseline)."""
    keys = set(p) | set(q)
    eps = 1e-6
    return sum((p.get(k, 0.0) + eps - (q.get(k, 0.0) + eps)) * math.log((p.get(k, 0.0) + eps) / (q.get(k, 0.0) + eps)) for k in keys)


def entropy_norm(shares: dict) -> float:
    vals = [v for v in shares.values() if v > 0]
    if len(vals) <= 1:
        return 0.0
    return -sum(v * math.log(v) for v in vals) / math.log(len(vals))


def shares(counter: Counter) -> dict:
    total = sum(counter.values())
    return {k: v / total for k, v in counter.items()} if total else {}


def chars_bucket(n: int) -> str:
    return "<1k" if n < 1000 else "1-5k" if n < 5000 else "5-20k" if n < 20000 else ">20k"


def stars_bucket(n: int | None) -> str:
    n = n or 0
    return "<50" if n < 50 else "50-200" if n < 200 else "200-1k" if n < 1000 else "1k-10k" if n < 10000 else ">10k"


# ---------- distributions ----------

def current_distributions(con) -> dict[str, dict]:
    d = {}
    d["area_share"] = shares(Counter(dict(con.execute(
        "SELECT domain, count(*) FROM doc WHERE valid_to IS NULL GROUP BY 1").fetchall())))
    d["doc_type_share"] = shares(Counter(dict(con.execute(
        "SELECT doc_type, count(*) FROM doc WHERE valid_to IS NULL GROUP BY 1").fetchall())))
    d["lang_share"] = shares(Counter(dict(con.execute(
        "SELECT lang, count(*) FROM doc WHERE valid_to IS NULL GROUP BY 1").fetchall())))
    d["n_chars"] = shares(Counter(chars_bucket(n) for (n,) in con.execute(
        "SELECT n_chars FROM doc WHERE valid_to IS NULL").fetchall()))
    d["stars_30d"] = shares(Counter(stars_bucket(s) for (s,) in con.execute(
        "SELECT stars_30d FROM area_member WHERE status IN ('hot','seed')").fetchall()))
    return d


def previous_distributions(con, before_run: str) -> dict[str, dict]:
    row = con.execute("SELECT run_id FROM distribution WHERE run_id != ? ORDER BY measured_at DESC LIMIT 1", [before_run]).fetchone()
    if not row:
        return {}
    out: dict[str, dict] = {}
    for dim, bucket, share in con.execute("SELECT dimension, bucket, share FROM distribution WHERE run_id = ?", [row[0]]).fetchall():
        out.setdefault(dim, {})[bucket] = share
    return out


# ---------- metrics ----------

def compute(con, run_id: str, now: datetime | None = None, contract_invalid: int | None = None) -> list[Metric]:
    now = now or utcnow()
    ms: list[Metric] = []
    one = lambda sql, *p: con.execute(sql, list(p)).fetchone()[0]  # noqa: E731

    tracked = one("SELECT count(DISTINCT repo_name) FROM area_member") or 0
    hot = one("SELECT count(*) FROM area_member WHERE status IN ('hot','seed')") or 0
    n_docs = one("SELECT count(*) FROM doc WHERE valid_to IS NULL") or 0
    with_type = lambda t: one("SELECT count(DISTINCT repo_name) FROM doc WHERE valid_to IS NULL AND doc_type = ?", t)  # noqa: E731

    # coverage
    ms.append(Metric("coverage.readme_share", with_type("readme") / tracked if tracked else None))
    ms.append(Metric("coverage.release_share", with_type("release_note") / tracked if tracked else None))
    ms.append(Metric("coverage.hn_share", with_type("hn_story") / tracked if tracked else None))

    # balance of documents across areas
    dist = current_distributions(con)
    area = dist["area_share"]
    ms.append(Metric("balance.max_area_share", max(area.values()) if area else None))
    ms.append(Metric("balance.entropy", entropy_norm(area) if area else None))
    ms.append(Metric("balance.areas_below_10_docs", one(
        "SELECT count(*) FROM (SELECT domain FROM doc WHERE valid_to IS NULL GROUP BY 1 HAVING count(*) < 10)")))

    # quality
    ms.append(Metric("quality.html_residue_rate", one(
        "SELECT count(*) FROM doc WHERE valid_to IS NULL AND regexp_matches(text, ?, 'si')", RESIDUE_SQL) / n_docs if n_docs else None))
    ms.append(Metric("quality.duplicate_current", one(
        "SELECT count(*) FROM (SELECT doc_id FROM doc WHERE valid_to IS NULL GROUP BY 1 HAVING count(*) > 1)")))
    if contract_invalid is not None:
        ms.append(Metric("quality.contract_invalid", contract_invalid))
    ms.append(Metric("quality.versions_per_doc", one("SELECT count(*) * 1.0 / count(DISTINCT doc_id) FROM doc") if n_docs else None))

    # freshness
    ms.append(Metric("freshness.state_checked_48h_share", one(
        "SELECT count(*) FROM source_cursor WHERE source = 'gh_repo' AND last_run_at >= ?", now - timedelta(hours=48)) / tracked if tracked else None))
    ms.append(Metric("freshness.median_doc_age_days", one(
        "SELECT median(date_diff('hour', valid_from, ?)) / 24.0 FROM doc WHERE valid_to IS NULL", now) if n_docs else None))

    # selection
    ms.append(Metric("selection.burst_share", one("SELECT count(*) FROM area_member WHERE status IN ('hot','seed') AND burst") / hot if hot else None))
    ms.append(Metric("selection.hot_projects", hot))
    ms.append(Metric("volume.current_docs", n_docs))

    # cost of the latest fetch run
    last = con.execute("SELECT quota_used, n_docs_new, n_docs_changed FROM ingest_run WHERE kind = 'fetch' ORDER BY started_at DESC LIMIT 1").fetchone()
    if last:
        q, new, chg = last
        ms.append(Metric("cost.points_last_fetch", q))
        ms.append(Metric("cost.points_per_new_doc", (q or 0) / (new + chg) if (new or 0) + (chg or 0) else None))

    # drift against the previous run's distributions
    prev = previous_distributions(con, run_id)
    if prev:
        for dim, name, fn in (("area_share", "drift.area_share_jsd", jsd), ("doc_type_share", "drift.doc_type_share_jsd", jsd),
                              ("n_chars", "drift.n_chars_psi", psi), ("stars_30d", "drift.stars_30d_psi", psi)):
            if dim in prev and dist.get(dim):
                ms.append(Metric(name, fn(dist[dim], prev[dim])))

    # store today's distributions as tomorrow's baseline
    for dim, sh in dist.items():
        counts = Counter()
        for bucket, s in sh.items():
            con.execute("INSERT INTO distribution VALUES (?, ?, ?, ?, ?, ?)", [run_id, now, dim, bucket, s, None])

    # evaluate targets and store
    for m in ms:
        if m.name in TARGETS and m.value is not None:
            cmp, thr, sev = TARGETS[m.name]
            m.ok = (m.value <= thr) if cmp == "<=" else (m.value >= thr)
            m.target = f"{cmp} {thr}"
            m.severity = sev
        con.execute("INSERT INTO metric VALUES (?, ?, ?, ?, ?, ?, ?)", [run_id, now, m.name, m.value, m.target, m.ok, m.severity])
    return ms


def summary(ms: list[Metric]) -> str:
    bad = [m for m in ms if m.ok is False]
    return f"{len(ms)} metrics, {len(bad)} outside target" + (": " + ", ".join(f"{m.name}={m.value:.3g} ({m.target})" for m in bad) if bad else "")
