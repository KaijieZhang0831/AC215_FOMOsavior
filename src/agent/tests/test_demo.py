"""Demo mode (README "Demo mode"): docker-compose.demo.yml, `scripts/run_all.sh --demo`, `scripts/run_all.ps1 -Demo`.

docker-compose.demo.yml is also the stack CI starts for the browser tests (src/frontend/e2e/). Docker is not needed
here: the compose files are read as YAML; the demo's database and API run in process; and the two scripts run in a
copy of the checkout against a stand-in `docker` that records its arguments, with the real API and a page served on
local ports, so their readiness checks talk to live HTTP servers.
"""
import os
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from datetime import date, timedelta
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import duckdb
import pytest
import uvicorn
import yaml
from fastapi.testclient import TestClient

from agent import fakes, sqlguard
from agent.__main__ import main as agent_cli
from agent.api import create_app

ROOT = Path(__file__).resolve().parents[3]
BASE = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
DEMO = yaml.safe_load((ROOT / "docker-compose.demo.yml").read_text(encoding="utf-8"))
CI = yaml.safe_load((ROOT / ".github/workflows/test.yml").read_text(encoding="utf-8"))
DEMO_API = DEMO["services"]["agent-api"]
DEMO_WEB = DEMO["services"]["frontend"]
DEMO_ENV = DEMO_API["environment"]
STARTUP = DEMO_API["command"][0].replace("$$", "$")   # compose turns $$ into $ before the shell sees it
COMPOSE = "compose -p fomo-demo -f docker-compose.demo.yml"
UP = f"{COMPOSE} up -d --build --wait --wait-timeout 300"


def fake_db_argv(out: Path) -> list[str]:
    """The fake-db call agent-api makes at every start, writing to `out` instead."""
    words = shlex.split(STARTUP)
    argv = words[words.index("fake-db"):words.index("&&")]
    return [str(out) if w == "$FOMO_DB_PATH" else w for w in argv]


def frontend_examples() -> list[str]:
    """The example questions the web app offers as chips (QuestionBox.jsx)."""
    src = (ROOT / "src/frontend/src/components/QuestionBox.jsx").read_text(encoding="utf-8")
    return re.findall(r'"((?:[^"\\]|\\.)*)"', re.search(r"const EXAMPLES = \[(.*?)\];", src, re.S).group(1))


@pytest.fixture(scope="module")
def demo_db(tmp_path_factory):
    out = tmp_path_factory.mktemp("demo") / "demo.duckdb"
    assert agent_cli(fake_db_argv(out)) == 0
    return out


# ---- the demo stack --------------------------------------------------------------------------------------------

def test_the_demo_stack_runs_offline_in_its_own_project_with_no_credentials_or_host_data():
    assert DEMO["name"] == "fomo-demo"                          # never the normal stack's containers
    assert set(DEMO["services"]) == {"agent-api", "frontend"}
    assert DEMO_ENV["FOMO_LLM"] == "fake" and DEMO_ENV["FOMO_RETRIEVER"] == "fake"
    for service in DEMO["services"].values():
        assert "env_file" not in service                        # nothing from .env reaches the containers
        assert not {"GCP_PROJECT", "GEMINI_API_KEY", "GOOGLE_APPLICATION_CREDENTIALS", "GITHUB_TOKEN"} & set(
            service.get("environment", {}))
        assert service.get("restart", "no") == "no"             # a demo that fails stops and says so
    db = DEMO_ENV["FOMO_DB_PATH"]
    assert db.startswith("/tmp/") and Path(db).name != "fomo.duckdb"   # inside the container, never the real snapshot
    (schema,) = DEMO_API["volumes"]                             # the only mount: no data/, no secrets/
    source, target, mode = schema.split(":")
    assert (ROOT / source).is_file() and mode == "ro"
    assert target == "/app/" + fakes.SCHEMA.relative_to(ROOT).as_posix()   # where fake-db looks inside the image
    assert "volumes" not in DEMO_WEB
    assert DEMO_WEB["depends_on"]["agent-api"]["condition"] == "service_healthy"
    assert DEMO_API["ports"] == ["${AGENT_API_PORT:-8000}:8000"] and DEMO_WEB["ports"] == ["${FRONTEND_PORT:-3000}:80"]
    assert DEMO_WEB["build"]["args"]["VITE_API_URL"] == "http://localhost:${AGENT_API_PORT:-8000}"


def test_the_scripts_start_the_same_stack_as_the_ci_browser_tests():
    start = next(s["run"] for s in CI["jobs"]["e2e"]["steps"] if "docker-compose.demo.yml up" in s.get("run", ""))
    assert "-f docker-compose.demo.yml" in start and "--wait" in start
    for script in ("scripts/run_all.sh", "scripts/run_all.ps1"):
        assert "docker compose -p fomo-demo -f docker-compose.demo.yml" in (ROOT / script).read_text(encoding="utf-8")


def test_the_demo_database_has_fixed_dates_and_the_same_metrics_at_every_start(demo_db, tmp_path, monkeypatch):
    serve = STARTUP.split("&&")[-1].strip()
    assert serve == "exec python -m agent serve --host 0.0.0.0 --port 8000"   # only once fake-db has succeeded
    argv = fake_db_argv(demo_db)
    end = date.fromisoformat(argv[argv.index("--end") + 1])
    assert date.fromisoformat(DEMO_ENV["FOMO_TODAY"]) == end + timedelta(days=1)   # "today" does not move either
    assert "--force" in argv                                    # a stopped container that starts again rebuilds it

    again = tmp_path / "again.duckdb"
    queries = ["SELECT repo_name, domain, stars_total FROM repos ORDER BY ALL",
               "SELECT * FROM repo_daily_metrics ORDER BY ALL",
               "SELECT * FROM repo_trends ORDER BY ALL",
               "SELECT min(fetched_at), max(fetched_at), count(*), sum(stars_total) FROM repo_snapshots"]
    for _ in range(2):                                          # built fresh, then rebuilt over the old file
        assert agent_cli(fake_db_argv(again)) == 0
        for q in queries:
            with duckdb.connect(str(demo_db), read_only=True) as a, duckdb.connect(str(again), read_only=True) as b:
                assert a.execute(q).fetchall() == b.execute(q).fetchall(), q

    monkeypatch.setattr(sqlguard, "DB_PATH", again)             # FOMO_DB_PATH pointing at --out, as in the container:
    assert agent_cli(fake_db_argv(again)) == 1                  # fake-db refuses, hence `env -u FOMO_DB_PATH`


def test_the_demo_answers_the_web_apps_example_questions_through_post_ask(demo_db, monkeypatch):
    for name in ("FOMO_LLM", "FOMO_RETRIEVER", "FOMO_TODAY"):
        monkeypatch.setenv(name, DEMO_ENV[name])
    client = TestClient(create_app(db_path=demo_db))
    health = client.get("/health").json()
    assert health["db_exists"] and health["llm"] == "fake" and health["retriever"] == "fake"

    # Every chip is answered: a question a visitor taps should not be asked back or refused. The fake LLM asks
    # back on the same vague words ("popular", "active", "best", "trending") the planner is told to ask about,
    # so a chip with one of them fails here. Clarify and refuse are still shown: e2e/app.spec.js asks for them.
    examples = frontend_examples()
    replies = {q: client.post("/ask", json={"question": q}).json() for q in examples}
    assert len(examples) >= 3 and {q: r["behavior"] for q, r in replies.items()} == {q: "answer" for q in examples}
    assert any(r["table"] and r["table"]["rows"] for r in replies.values())                 # one from the database
    assert any(r["sources"] and not r["table"] for r in replies.values())                   # one from a document
    clarify = client.post("/ask", json={"question": "What's the most popular Python package manager?"}).json()
    assert clarify["behavior"] == "clarify"
    follow_up = client.post("/ask", json={"question": "GitHub stars", "session_id": clarify["session_id"]}).json()
    assert follow_up["behavior"] == "answer" and follow_up["table"]["rows"]

    # the page on http://localhost:3000 calls the API on another port, so the browser asks first (CORS)
    preflight = client.options("/ask", headers={"Origin": "http://localhost:3000",
                                                "Access-Control-Request-Method": "POST"})
    assert preflight.status_code == 200 and preflight.headers["access-control-allow-origin"] in ("*",
                                                                                                "http://localhost:3000")


# ---- readiness -------------------------------------------------------------------------------------------------

@contextmanager
def serving_api(db_path: Path):
    server = uvicorn.Server(uvicorn.Config(create_app(db_path=db_path), host="127.0.0.1", port=0, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.02)
    assert server.started, "the API did not start"
    try:
        yield server.servers[0].sockets[0].getsockname()[1]
    finally:
        server.should_exit = True
        thread.join(timeout=5)


@contextmanager
def serving_page(folder: Path):
    (folder / "index.html").write_text("<!doctype html><title>FOMOsavior</title>", encoding="utf-8")

    class Quiet(SimpleHTTPRequestHandler):
        def log_message(self, *args):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), partial(Quiet, directory=str(folder)))
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield httpd.server_address[1]
    finally:
        httpd.shutdown()
        thread.join(timeout=5)


def test_agent_api_is_healthy_only_when_it_answers_and_has_its_database(demo_db, tmp_path, monkeypatch):
    check = BASE["services"]["agent-api"]["healthcheck"]
    assert DEMO_API["healthcheck"]["test"] == check["test"]     # the demo stack uses the same checks
    assert DEMO_WEB["healthcheck"]["test"] == BASE["services"]["frontend"]["healthcheck"]["test"]
    assert check["test"][:3] == ["CMD", "python", "-c"]
    monkeypatch.setenv("FOMO_LLM", "fake")

    def healthy(port: int) -> bool:
        code = check["test"][3].replace("127.0.0.1:8000", f"127.0.0.1:{port}")
        return subprocess.run([sys.executable, "-c", code], capture_output=True, timeout=30).returncode == 0

    with serving_api(demo_db) as port:
        assert healthy(port)
    with serving_api(tmp_path / "missing.duckdb") as port:     # the API answers, but has no database
        assert not healthy(port)
    assert not healthy(port)                                    # nothing listens any more


# ---- the scripts, against a stand-in docker --------------------------------------------------------------------

# like the real docker compose, the stand-in writes its progress to stderr
STUB_SH = """#!/usr/bin/env bash
printf '%s\\n' "$*" >> "$STUB_LOG"
if [ "${1:-}" = "info" ] && [ "${STUB_DOCKER_DOWN:-0}" = "1" ]; then exit 1; fi
if [ "${1:-}" = "compose" ]; then echo " Container fomo-demo-agent-api-1 Healthy" >&2; fi
exit 0
"""
STUB_CMD = """@echo off\r
>>"%STUB_LOG%" echo %*\r
if "%~1"=="info" if "%STUB_DOCKER_DOWN%"=="1" exit /b 1\r
if "%~1"=="compose" echo  Container fomo-demo-agent-api-1 Healthy 1>&2\r
exit /b 0\r
"""


def find_bash() -> str | None:
    bash = shutil.which("bash")
    if sys.platform != "win32":
        return bash
    if bash and "system32" not in bash.lower() and "windowsapps" not in bash.lower():
        return bash                                             # Git Bash; WSL's bash.exe would run it in Linux
    git = shutil.which("git")                                   # <Git>/cmd/git.exe -> <Git>/bin/bash.exe
    candidate = Path(git).parents[1] / "bin/bash.exe" if git else None
    return str(candidate) if candidate and candidate.is_file() else None


BASH = find_bash()
POWERSHELL = shutil.which("pwsh") or (shutil.which("powershell") if sys.platform == "win32" else None)
needs_bash = pytest.mark.skipif(not BASH, reason="no bash (Git Bash on Windows)")
needs_powershell = pytest.mark.skipif(not POWERSHELL, reason="no PowerShell")


@needs_bash
def test_agent_apis_startup_command_builds_the_database_it_then_serves(tmp_path):
    # the container's own command, up to `&&`, in a shell with FOMO_DB_PATH set as in the container
    build = STARTUP.split("&&")[0].strip()
    env = dict(os.environ, FOMO_DB_PATH=(tmp_path / "demo.duckdb").as_posix(),
               PATH=str(Path(sys.executable).parent) + os.pathsep + os.environ.get("PATH", ""))
    for _ in range(2):                                          # the first start, then a restart over the old file
        done = subprocess.run([BASH, "-c", build], env=env, capture_output=True, text=True, timeout=120)
        assert done.returncode == 0, done.stdout + done.stderr
    with duckdb.connect(env["FOMO_DB_PATH"], read_only=True) as con:
        assert con.execute("SELECT count(*) FROM repos").fetchone()[0] > 0

    without_unset = build.removeprefix("env -u FOMO_DB_PATH ")   # what agent-api ran before: fake-db refused
    done = subprocess.run([BASH, "-c", without_unset], env=env, capture_output=True, text=True, timeout=120)
    assert done.returncode == 1 and "refusing" in done.stdout


@pytest.fixture
def checkout(tmp_path):
    """The files the scripts read, in a throwaway copy, with a user database that must survive."""
    repo = tmp_path / "repo"
    for name in ("scripts/run_all.sh", "scripts/run_all.ps1", "docker-compose.yml", "docker-compose.demo.yml",
                 ".env.example"):
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / name, repo / name)
    (repo / "data").mkdir()
    (repo / "data/fomo.duckdb").write_bytes(b"the real snapshot")
    return repo


def untouched(checkout: Path) -> bool:
    """data/ holds only the user's database, unchanged, and no .env was created."""
    return (sorted(p.name for p in (checkout / "data").iterdir()) == ["fomo.duckdb"]
            and (checkout / "data/fomo.duckdb").read_bytes() == b"the real snapshot"
            and not (checkout / ".env").exists())


def run_script(shell: str, checkout: Path, tmp_path: Path, args: list[str], api_port: int = 1, web_port: int = 1,
               docker_running: bool = True, redirected: bool = False) -> tuple[subprocess.CompletedProcess, list[str]]:
    stub = tmp_path / f"bin-{shell}"
    stub.mkdir(exist_ok=True)
    if shell == "powershell" and sys.platform == "win32":
        (stub / "docker.cmd").write_text(STUB_CMD, encoding="ascii")
    else:
        (stub / "docker").write_text(STUB_SH, encoding="utf-8", newline="\n")
        (stub / "docker").chmod(0o755)
    if shell == "bash":
        command = [BASH, (checkout / "scripts/run_all.sh").as_posix(), *args]
    else:
        script = checkout / "scripts/run_all.ps1"
        run = (["-Command", f"& '{script}' {' '.join(args)} *> '{tmp_path / 'ps-output.log'}'; exit $LASTEXITCODE"]
               if redirected else ["-File", str(script), *args])   # redirected: all output to a log, as with -Demo *> demo.log
        policy = ["-ExecutionPolicy", "Bypass"] if sys.platform == "win32" else []
        command = [POWERSHELL, "-NoProfile", "-NonInteractive", *policy, *run]
    log = tmp_path / f"docker-{shell}.log"
    log.write_text("", encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k not in ("GITHUB_TOKEN", "FOMO_DEMO_TIMEOUT", "COMPOSE_FILE",
                                                            "COMPOSE_PROJECT_NAME")}
    env.update(PATH=str(stub) + os.pathsep + env.get("PATH", ""), STUB_LOG=log.as_posix(),
               STUB_DOCKER_DOWN="0" if docker_running else "1", AGENT_API_PORT=str(api_port),
               FRONTEND_PORT=str(web_port), FOMO_DEMO_HOST_WAIT="5")
    done = subprocess.run(command, cwd=tmp_path, env=env, capture_output=True, text=True, timeout=180)
    calls = [c.strip() for c in log.read_text(encoding="utf-8", errors="replace").splitlines() if c.strip()]
    return done, calls


SHELLS = [pytest.param("bash", marks=needs_bash), pytest.param("powershell", marks=needs_powershell)]


@pytest.mark.parametrize("shell", SHELLS)
def test_demo_starts_without_any_token_and_reports_the_urls_once_both_answer(shell, checkout, tmp_path, demo_db):
    with serving_api(demo_db) as api, serving_page(tmp_path) as web:
        done, calls = run_script(shell, checkout, tmp_path, ["--demo" if shell == "bash" else "-Demo"], api, web)
    out = done.stdout + done.stderr
    assert done.returncode == 0, out
    assert calls == ["info", UP]                                # no corpus run, no GitHub, no Google
    assert f"http://localhost:{web}" in out and f"http://localhost:{api}/docs" in out and "No GitHub token" not in out
    assert untouched(checkout)                                  # the demo writes nothing on the host


@needs_powershell
def test_powershell_demo_keeps_working_when_its_output_goes_to_a_log(checkout, tmp_path, demo_db):
    # docker compose prints its progress on stderr; with `-Demo *> demo.log` Windows PowerShell 5.1 made those lines
    # errors, and the script's "Stop" ended it on the first one, before the demo was up
    def output(done):   # the log (*> writes UTF-16 in Windows PowerShell, UTF-8 in pwsh) and anything on the console
        raw = (tmp_path / "ps-output.log").read_bytes()
        text = raw.decode("utf-16" if raw.startswith(b"\xff\xfe") else "utf-8-sig", errors="replace")
        return text + done.stdout + done.stderr

    with serving_api(demo_db) as api, serving_page(tmp_path) as web:
        done, calls = run_script("powershell", checkout, tmp_path, ["-Demo"], api, web, redirected=True)
    out = output(done)
    assert done.returncode == 0 and "demo running" in out, out
    assert calls == ["info", UP] and "Container fomo-demo-agent-api-1 Healthy" in out   # compose's progress is kept

    done, calls = run_script("powershell", checkout, tmp_path, ["-DemoDown"], redirected=True)
    out = output(done)
    assert done.returncode == 0 and "demo stopped" in out, out
    assert calls == [f"{COMPOSE} down --remove-orphans"]


@pytest.mark.parametrize("shell", SHELLS)
def test_demo_does_not_report_success_while_the_api_has_no_database(shell, checkout, tmp_path):
    with serving_api(tmp_path / "missing.duckdb") as api, serving_page(tmp_path) as web:
        done, calls = run_script(shell, checkout, tmp_path, ["--demo" if shell == "bash" else "-Demo"], api, web)
    out = done.stdout + done.stderr
    assert done.returncode != 0 and "demo running" not in out
    assert "db_exists true" in out and calls == ["info", UP]


@pytest.mark.parametrize("shell", SHELLS)
def test_demo_stops_with_a_clear_message_when_docker_is_not_running(shell, checkout, tmp_path):
    done, calls = run_script(shell, checkout, tmp_path, ["--demo" if shell == "bash" else "-Demo"], docker_running=False)
    assert done.returncode == 1 and "Docker is not running" in done.stdout + done.stderr
    assert calls == ["info"]


@pytest.mark.parametrize("shell", SHELLS)
def test_demo_down_removes_the_demo_containers_and_touches_no_files(shell, checkout, tmp_path):
    done, calls = run_script(shell, checkout, tmp_path, ["--demo-down" if shell == "bash" else "-DemoDown"])
    assert done.returncode == 0 and "demo stopped" in done.stdout + done.stderr, done.stdout + done.stderr
    assert calls == [f"{COMPOSE} down --remove-orphans"]
    assert untouched(checkout)


@pytest.mark.parametrize("shell", SHELLS)
def test_the_full_pipeline_still_needs_a_github_token(shell, checkout, tmp_path):
    done, calls = run_script(shell, checkout, tmp_path, [])
    assert done.returncode == 1 and "No GitHub token" in done.stdout + done.stderr
    assert calls == []                                          # it stops before building anything
