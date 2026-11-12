"""Monitoring as code (config/monitoring/, scripts/setup_monitoring.sh) checked against the logs the API writes.

Cloud Logging and Cloud Monitoring evaluate the metric filters, never our code, so a renamed log field or a
changed severity would empty a metric without any error. These tests make the API log real /ask requests (api.py
through logs.JsonFormatter: the line Cloud Run reads from stdout), turn each line into the LogEntry Cloud Logging
stores, and run the metric filters and extractors on it. Offline: no GCP, no LLM.
"""
import json
import logging
import operator
import re
from pathlib import Path
from typing import get_args

import pytest
import yaml
from fastapi.testclient import TestClient

from agent import logs
from agent.api import create_app
from agent.contracts import Behavior
from agent.llm import get_llm
from agent.retrieval import FakeRetriever

ROOT = Path(__file__).resolve().parents[3]
CONFIG = ROOT / "config/monitoring"
DEPLOY = (ROOT / "scripts/deploy_cloudrun.sh").read_text(encoding="utf-8")
SCRIPT = (ROOT / "scripts/setup_monitoring.sh").read_text(encoding="utf-8")
SERVICE = re.search(r"^AGENT_SVC=(\S+)", DEPLOY, re.M).group(1)
TIMEOUT_MS = int(re.search(r"--timeout (\d+)", DEPLOY).group(1)) * 1000

METRIC_FILES = sorted((CONFIG / "metrics").glob("*.yaml"))
POLICY_FILES = sorted((CONFIG / "policies").glob("*.yaml"))
METRICS = {p.stem: yaml.safe_load(p.read_text(encoding="utf-8")) for p in METRIC_FILES}
POLICIES = {p.stem: yaml.safe_load(p.read_text(encoding="utf-8")) for p in POLICY_FILES}
ERRORS, LATENCY = METRICS["fomo_agent_ask_errors"], METRICS["fomo_agent_ask_latency"]


# ---------- the part of the Logging query language the metric filters use ----------

SEVERITY = {"DEFAULT": 0, "DEBUG": 100, "INFO": 200, "NOTICE": 300, "WARNING": 400, "ERROR": 500,
            "CRITICAL": 600, "ALERT": 700, "EMERGENCY": 800}
OPS = {"=": operator.eq, "!=": operator.ne, ">=": operator.ge, ">": operator.gt, "<=": operator.le, "<": operator.lt}
CLAUSE = re.compile(r'(?P<path>[A-Za-z_][\w.]*)(?P<op>>=|<=|!=|=|>|<)(?P<value>"[^"]*"|[A-Z]+|-?\d+(?:\.\d+)?)')


def clauses(query: str) -> list[tuple[str, str, str]]:
    """The `field OP value` comparisons of a filter joined by AND, the only form these files use: anything else
    (OR, NOT, parentheses, the : operator) fails here instead of being half understood."""
    out = []
    for part in query.split(" AND "):
        m = CLAUSE.fullmatch(part.strip())
        assert m, f"unsupported filter clause {part!r} in {query!r}"
        out.append((m["path"], m["op"], m["value"]))
    return out


def field(entry: dict, path: str):
    for key in path.split("."):
        if not isinstance(entry, dict) or key not in entry:
            return None
        entry = entry[key]
    return entry


def matches(query: str, entry: dict) -> bool:
    for path, op, value in clauses(query):
        got = field(entry, path)
        if got is None:
            return False
        if path == "severity":
            got, value = SEVERITY[got], SEVERITY[value]
        elif value.startswith('"'):
            got, value = str(got), value[1:-1]
        else:
            value = float(value)
        if not OPS[op](got, value):
            return False
    return True


def extract(expr: str, entry: dict):
    """EXTRACT(field) as a logs-based metric applies it: the field's value, None when the entry has none."""
    m = re.fullmatch(r"EXTRACT\(([\w.]+)\)", expr)
    assert m, f"unsupported extractor {expr!r}"
    return field(entry, m.group(1))


def log_entry(line: str, service: str = SERVICE) -> dict:
    """The LogEntry Cloud Logging stores for one JSON line on a Cloud Run container's stdout: `severity` becomes
    the entry's severity and the rest stays in jsonPayload (a stored one: docs/ms3_evidence/cloud_logging.txt)."""
    payload = json.loads(line)
    return {"resource": {"type": "cloud_run_revision", "labels": {"service_name": service}},
            "severity": payload.pop("severity"), "jsonPayload": payload}


@pytest.fixture
def entries(db_path, tmp_path, caplog) -> dict[str, dict]:
    """The LogEntry of one /ask request per outcome the API logs differently."""
    fake = get_llm("fake")

    def answer_step_fails(prompt):   # the result is written out instead of the LLM's answer
        if prompt.startswith("TASK: answer"):
            raise RuntimeError("429 quota exhausted")
        return fake(prompt)

    def llm_down(prompt):            # the agent cannot even plan
        raise RuntimeError("503 unavailable")

    apps = {"answered": create_app(db_path=db_path, llm=fake, retriever=FakeRetriever()),
            "degraded": create_app(db_path=db_path, llm=answer_step_fails, retriever=FakeRetriever()),
            "failed": create_app(db_path=db_path, llm=llm_down, retriever=FakeRetriever()),
            "no_database": create_app(db_path=tmp_path / "missing.duckdb", llm=fake)}
    out = {}
    for name, app in apps.items():
        caplog.clear()
        with caplog.at_level(logging.INFO, logger="agent.api"):
            TestClient(app).post("/ask", json={"question": "Which repos have the most stars?"})
        (record,) = [r for r in caplog.records if r.name == "agent.api"]
        out[name] = log_entry(logs.JsonFormatter().format(record))
    return out


# ---------- the files ----------

def one_line(path: Path, key: str, quote: str) -> str | None:
    """The value of a top-level `key: <quote>...<quote>` line, as setup_monitoring.sh reads it with sed."""
    m = re.search(rf"^{key}: {quote}(.*){quote}$", path.read_text(encoding="utf-8"), re.M)
    return m.group(1) if m else None


def test_metric_files_are_logs_based_metrics():
    assert METRICS and set(METRICS) >= {"fomo_agent_ask_errors", "fomo_agent_ask_latency"}
    for path in METRIC_FILES:
        m = METRICS[path.stem]
        assert re.fullmatch(r"[a-z][a-z0-9_]*", path.stem), path   # the file name is the metric name
        assert set(m) <= {"description", "filter", "metricDescriptor", "valueExtractor", "labelExtractors",
                          "bucketOptions"}, path
        assert m["description"] and one_line(path, "filter", "'") == m["filter"], path
        d = m["metricDescriptor"]
        assert d["metricKind"] == "DELTA" and d["valueType"] in ("INT64", "DISTRIBUTION"), path
        if d["valueType"] == "INT64":   # a counter: one per matching entry, nothing to extract
            assert "valueExtractor" not in m and "bucketOptions" not in m, path
        else:
            b = m["bucketOptions"]["exponentialBuckets"]
            assert m["valueExtractor"] and b["numFiniteBuckets"] > 0 and b["growthFactor"] > 1 and b["scale"] > 0
        labels = {lab["key"] for lab in d.get("labels", [])}
        assert labels == set(m.get("labelExtractors", {})), path   # every label needs an extractor


ALIGNERS = {"INT64": {"ALIGN_SUM", "ALIGN_DELTA"},   # count of events per window, valid for DELTA INT64
            "DISTRIBUTION": {"ALIGN_PERCENTILE_99", "ALIGN_PERCENTILE_95", "ALIGN_PERCENTILE_50"}}
REDUCERS = {"INT64": {"REDUCE_SUM"}, "DISTRIBUTION": {"REDUCE_MAX", "REDUCE_MEAN"}}


def test_alert_policies_watch_these_metrics_with_valid_aggregations():
    label = re.search(r"^LABEL=(\S+)", SCRIPT, re.M).group(1)
    names = [p["displayName"] for p in POLICIES.values()]
    assert POLICIES and len(names) == len(set(names))   # the script tells policies apart by displayName
    for path in POLICY_FILES:
        p = POLICIES[path.stem]
        assert one_line(path, "displayName", '"') == p["displayName"], path
        assert p["userLabels"]["managed_by"] == label and p["enabled"] is True, path
        for c in p["conditions"]:
            t = c["conditionThreshold"]
            metric = re.search(r'metric\.type="logging\.googleapis\.com/user/([\w.-]+)"', t["filter"]).group(1)
            assert metric in METRICS, (path, metric)
            m = METRICS[metric]
            resource = dict((f, v) for f, _, v in clauses(m["filter"]))["resource.type"]
            assert f"resource.type={resource}" in t["filter"], path   # the metric's points carry that resource
            kind = m["metricDescriptor"]["valueType"]
            for a in t["aggregations"]:
                assert re.fullmatch(r"\d+s", a["alignmentPeriod"]) and int(a["alignmentPeriod"][:-1]) >= 60
                assert a["perSeriesAligner"] in ALIGNERS[kind] and a["crossSeriesReducer"] in REDUCERS[kind], path
            assert t["comparison"] in ("COMPARISON_GT", "COMPARISON_GE") and re.fullmatch(r"\d+s", t["duration"])
            if kind == "DISTRIBUTION":   # a threshold in the metric's unit that a request can reach before it times out
                assert m["metricDescriptor"]["unit"] == "ms" and 0 < t["thresholdValue"] < TIMEOUT_MS, path


def test_alert_conditions_use_a_duration_cloud_monitoring_accepts():
    # Cloud Monitoring takes whole minutes only, and refuses evaluationMissingData with a duration under 60 s:
    # "Conditions setting evaluation_missing_data must have a non-zero duration" (the first apply, 2026-11-12)
    for path in POLICY_FILES:
        for c in POLICIES[path.stem]["conditions"]:
            t = c["conditionThreshold"]
            m = re.fullmatch(r"(\d+)s", t["duration"])
            assert m and int(m.group(1)) % 60 == 0, (path, t["duration"])
            if "evaluationMissingData" in t:
                assert int(m.group(1)) >= 60, (path, t["duration"])


# ---------- the files against the logs ----------

def test_the_api_logs_each_outcome_with_its_severity(entries):
    logged = {k: (e["severity"], e["jsonPayload"]["event"], e["jsonPayload"]["behavior"]) for k, e in entries.items()}
    assert logged == {"answered": ("INFO", "ask", "answer"), "degraded": ("WARNING", "ask", "answer"),
                      "failed": ("ERROR", "ask", "error"), "no_database": ("ERROR", "ask", "error")}


def test_filters_and_extractors_name_fields_the_api_logs(entries):
    logged = set().union(*(e["jsonPayload"] for e in entries.values()))
    for name, m in METRICS.items():
        paths = [p for p, _, _ in clauses(m["filter"])]
        paths += [re.fullmatch(r"EXTRACT\(([\w.]+)\)", x).group(1)
                  for x in [m.get("valueExtractor"), *m.get("labelExtractors", {}).values()] if x]
        for p in paths:
            if p.startswith("jsonPayload."):
                assert p.removeprefix("jsonPayload.") in logged, (name, p)
            else:
                assert p in ("resource.type", "resource.labels.service_name", "severity"), (name, p)


def test_error_metric_counts_failed_requests_only(entries):
    counted = {k for k, e in entries.items() if matches(ERRORS["filter"], e)}
    assert counted == {"failed", "no_database"}   # a degraded answer (WARNING) is not a failure
    frontend = {**entries["failed"], "resource": {"type": "cloud_run_revision",
                                                  "labels": {"service_name": "fomo-frontend"}}}
    assert not matches(ERRORS["filter"], frontend)   # another service's errors are not agent-api's


def test_latency_metric_records_a_number_for_every_answered_request(entries):
    for name in ("answered", "degraded", "failed"):
        e = entries[name]
        assert matches(LATENCY["filter"], e), name
        value = extract(LATENCY["valueExtractor"], e)
        assert isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0, (name, value)
        assert extract(LATENCY["labelExtractors"]["behavior"], e) in get_args(Behavior), name
    # the database-down entry has no latency: the extraction fails, so Cloud Logging records nothing for it
    assert matches(LATENCY["filter"], entries["no_database"])
    assert extract(LATENCY["valueExtractor"], entries["no_database"]) is None


def test_metrics_watch_the_deployed_service_and_its_json_logs():
    for name, m in METRICS.items():
        c = dict((p, v) for p, _, v in clauses(m["filter"]))
        assert c["resource.type"] == '"cloud_run_revision"', name
        assert c["resource.labels.service_name"] == f'"{SERVICE}"', name
    assert re.search(rf"^AGENT_SVC={re.escape(SERVICE)}\b", SCRIPT, re.M)
    assert "FOMO_LOG_FORMAT=json" in DEPLOY   # text lines would leave jsonPayload empty and every metric at zero


def test_latency_buckets_span_sub_second_to_the_request_timeout():
    b = LATENCY["bucketOptions"]["exponentialBuckets"]
    top = b["scale"] * b["growthFactor"] ** b["numFiniteBuckets"]   # upper bound of the last finite bucket
    assert b["scale"] <= 1000 and top >= TIMEOUT_MS   # every request that can finish lands in a finite bucket


def test_metrics_match_a_log_entry_cloud_logging_stored():
    stored = ROOT / "docs/ms3_evidence/cloud_logging.txt"   # `gcloud logging read` output, 2026-11-06
    if not stored.exists():
        pytest.skip("no stored log entry in docs/ms3_evidence/")
    e = yaml.safe_load(stored.read_text(encoding="utf-8"))
    assert e["severity"] == "INFO" and e["resource"]["labels"]["service_name"] == SERVICE
    assert matches(LATENCY["filter"], e) and extract(LATENCY["valueExtractor"], e) == e["jsonPayload"]["latency_ms"]
    assert not matches(ERRORS["filter"], e)
