import copy
import json
from pathlib import Path

import pytest

from agent import sqlguard
from agent.fakes import build_fake_db

ROOT = Path(__file__).resolve().parents[3]
BENCH = ROOT / "benchmark/questions/questions_ms2.json"
BENCH_ZUN = ROOT / "benchmark/questions/questions_ms2_zun.json"  # Zun Cao's rubric questions (format of questions_ms2_kaijie.json)
AGENT_ENV = ["FOMO_LLM", "GEMINI_API_KEY", "OPENAI_API_KEY", "OPENAI_BASE_URL", "FOMO_RETRIEVER", "FOMO_RETRIEVER_URL", "FOMO_FAKE_CHUNKS",
             "FOMO_CORPUS_DIR", "FOMO_TODAY", "LLM_MODEL", "GCP_LOCATION", "LLM_ANSWER_MODEL", "GCP_ANSWER_LOCATION",
             "FOMO_DATA_BUCKET", "FOMO_LOG_FORMAT", "K_SERVICE",
             "FOMO_RATE_PER_CLIENT", "FOMO_RATE_GLOBAL", "FOMO_DAILY_CAP", "FOMO_FORWARDED_HOPS",
             "FOMO_EVAL_MAX_CALLS", "FOMO_EVAL_DAILY_CALLS", "GCP_PROJECT", "FOMO_DEMAND_LOG"]


@pytest.fixture(autouse=True)
def hermetic_env(monkeypatch, tmp_path):
    """Tests never pick up a developer's FOMO_LLM=fake, real keys, etc. from the shell. Benchmark runs in tests
    do not pause between calls and count them in a file of their own (agent/budget.py); test_budget.py sets both."""
    for name in AGENT_ENV:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("FOMO_EVAL_MIN_INTERVAL_S", "0")
    monkeypatch.setenv("FOMO_EVAL_LEDGER", str(tmp_path / "llm_calls.json"))


@pytest.fixture(scope="session")
def db_path(tmp_path_factory):
    """Synthetic snapshot 2026-04-01..2026-10-14 (agent/fakes.py); every gold SQL runs on it."""
    return build_fake_db(tmp_path_factory.mktemp("db") / "fomo.duckdb")


@pytest.fixture
def con(db_path):
    c = sqlguard.connect_readonly(db_path)
    yield c
    c.close()


@pytest.fixture
def bench():
    return copy.deepcopy(json.loads(BENCH.read_text()))


@pytest.fixture
def bench_zun():
    return copy.deepcopy(json.loads(BENCH_ZUN.read_text()))
