"""Corpus dashboard: one page, read-only. Reads data/dashboard.json, which the daemon precomputes.

    uv run --group dashboard streamlit run dashboard/app.py                                   (from src/corpus)
    docker compose -f src/corpus/docker-compose.yml --profile dashboard up -d corpus-dashboard  -> http://localhost:8501
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pandas as pd
import streamlit as st

DATA = Path(os.environ.get("FOMO_CORPUS_DB_PATH", "data/corpus.duckdb")).parent / "dashboard.json"
TOP_ROWS = 40

st.set_page_config(page_title="FOMOsavior corpus", layout="wide")


@st.cache_data(ttl=60)
def load(mtime: float) -> dict:
    return json.loads(DATA.read_text(encoding="utf-8"))


if not DATA.exists():
    st.error(f"{DATA} not found yet. Start the daemon and refresh.")
    st.stop()
D = load(DATA.stat().st_mtime)
m = D["metrics"]
failed = [c for c in D["checks"] if not c["ok"] and c["severity"] == "error"]

# 1. where we are
st.title("FOMOsavior corpus")
pm = D.get("pipeline_metrics", [])
pm_bad = [x for x in pm if x["ok"] is False]
c = st.columns(6)
c[0].metric("Areas", m["areas"])
c[1].metric("Hot projects", m["hot"], f"+{m['retained']} retained" if m["retained"] else None)
c[2].metric("Documents", m["docs"], f"{m['repos_with_docs']}/{m['tracked']} projects covered")
c[3].metric("Data version", (D.get("data_version") or "—")[:16])
c[4].metric("Last run", str(m["last_run"] or "—")[:16])
c[5].metric("Checks", "all ok" if not failed and not pm_bad else f"{len(failed) + len(pm_bad)} off target")
st.caption(f"published {D['generated_at']} · refreshed by the daemon after every stage and every 15 min during a fetch")

# 2. what is hot right now
st.subheader("Hottest projects this month, all areas")
hot = pd.DataFrame([{"area": a, **r} for a, rows in D["hot"].items() for r in rows])
if hot.empty:
    st.info("No ranking yet.")
else:
    hot = hot.sort_values("stars_30d", ascending=False).head(TOP_ROWS)
    hot["burst"] = hot["burst"].map({True: "⚠", False: "", None: ""})
    st.dataframe(hot[["area", "repo_name", "stars_30d", "stars", "burst", "language", "description"]],
                 width="stretch", hide_index=True, height=420)

# 3. what the corpus holds
left, right = st.columns(2)
with left:
    st.subheader("Documents per area")
    st.bar_chart(pd.DataFrame(D["docs_by_area"]).set_index("area"), height=320)
with right:
    st.subheader("Documents observed per day")
    st.bar_chart(pd.DataFrame(D["docs_per_day"]).set_index("date"), height=320)

# 4. is it running, and is the data healthy
left, right = st.columns(2)
with left:
    st.subheader("Recent runs")
    runs = pd.DataFrame(D["runs"]).head(6)
    if not runs.empty:
        cols = [c for c in ["kind", "finished_at", "quota_used", "n_docs_new", "n_docs_changed", "data_version", "error"] if c in runs]
        st.dataframe(runs[cols], width="stretch", hide_index=True)
with right:
    st.subheader("Pipeline metrics (coverage, balance, drift, cost)")
    if pm:
        t = pd.DataFrame(pm)
        t["status"] = t["ok"].map({True: "ok", False: "off target", None: ""})
        t["value"] = t["value"].map(lambda v: "" if v is None else f"{v:.4g}")
        st.dataframe(t[["name", "value", "target", "status"]], width="stretch", hide_index=True, height=260)
    else:
        st.caption("no metrics yet: the process stage writes them")
if failed:
    st.error("Failed checks: " + "; ".join(f"{c['name']} — {c['detail']}" for c in failed))
