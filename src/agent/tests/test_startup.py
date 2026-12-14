"""Start-up of the default stack: `scripts/run_all.sh` and `scripts/run_all.ps1` without --demo.

Which metrics database the agent is given in sample mode and in normal mode, and whether the scripts notice a
missing or a wrong one before they say "running". The corpus exports the metrics database next to its own
database, so the two settings have to move together: a sample run that writes data/sample/fomo.duckdb while the
agent opens data/fomo.duckdb starts a stack that cannot answer.

Docker is not needed, as in test_demo.py: the scripts run in a copy of the checkout against a stand-in `docker`
that records its arguments and the settings it was called with, and their readiness check talks to a local port:
the real API, or a stand-in for its GET /health that names the database as the container would. The data steps
themselves (GitHub, the corpus, the index) are not run here.
"""
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path, PurePosixPath

import pytest
import yaml
from fastapi.testclient import TestClient

from agent.api import create_app
from test_demo import BASE, BASH, DEMO_ENV, POWERSHELL, ROOT, SHELLS, UP, serving_api, serving_page

CORPUS = yaml.safe_load((ROOT / "src/corpus/docker-compose.yml").read_text(encoding="utf-8"))
AGENT_DB = BASE["services"]["agent-api"]["environment"]["FOMO_DB_PATH"]              # ${FOMO_DB_PATH:-...}
CORPUS_DB = CORPUS["services"]["publish"]["environment"]["FOMO_CORPUS_DB_PATH"]      # ${FOMO_CORPUS_DB_PATH:-...}
SETTINGS = ("FOMO_DB_PATH", "FOMO_CORPUS_DB_PATH", "FOMO_CORPUS_DIR", "FOMO_AREAS")  # what sample mode changes
NORMAL_DB, SAMPLE_DB = "/app/data/fomo.duckdb", "/app/data/sample/fomo.duckdb"       # as the containers name them
FULL_RUN_DB = b"the full run's database"
MODES = pytest.mark.parametrize("sample", [True, False], ids=["sample", "normal"])
# never taken from the shell the tests run in
HOST_ENV = (*SETTINGS, "SAMPLE", "GITHUB_TOKEN", "GCP_PROJECT", "GEMINI_API_KEY", "OPENAI_API_KEY", "FOMO_LLM", "FOMO_START_TIMEOUT",
            "FOMO_DEMO_TIMEOUT", "COMPOSE_FILE", "COMPOSE_PROJECT_NAME")

# the stand-in docker: one line per call, "<arguments>|NAME=value|...", and progress on stderr like the real one
STUB_SH = ("#!/usr/bin/env bash\n"
           "printf '%s" + "|%s=%s" * len(SETTINGS) + "\\n' \"$*\" "
           + " ".join(f'{name} "${{{name}:-}}"' for name in SETTINGS) + ' >> "$STUB_LOG"\n'
           'if [ "${1:-}" = "compose" ]; then echo " Container fomosavior-agent-api-1 Started" >&2; fi\n'
           "exit 0\n")
STUB_CMD = ("@echo off\r\n"
            '>>"%STUB_LOG%" echo %*' + "".join(f"^|{name}=%{name}%" for name in SETTINGS) + "\r\n"
            'if "%~1"=="compose" echo  Container fomosavior-agent-api-1 Started 1>&2\r\n'
            "exit /b 0\r\n")


def interpolate(value: str, settings: dict) -> str:
    """What Compose makes of ${NAME:-default}: the variable when it is set and not empty, otherwise the default."""
    return re.sub(r"\$\{(\w+):-([^}]*)\}", lambda m: settings.get(m.group(1)) or m.group(2), value)


def exported_next_to(corpus_db: str) -> str:
    """Where `corpus publish` writes the metrics database: next to the corpus's own database (corpus/__main__.py)."""
    return str(PurePosixPath(corpus_db).parent / "fomo.duckdb")


def pipeline_calls(sample: bool, serve: bool = False) -> list[str]:
    """The docker calls of one run, in order; the same from both scripts."""
    folder = "/app/data/sample" if sample else "/app/data"
    data_steps = [] if serve else [
        "compose run --rm corpus check --preflight",
        *(f"compose run --rm corpus {stage}" for stage in ("select", "ingest", "process", "publish")),
        "compose run --rm corpus check --post",
        "compose run --rm corpus metrics",
        f"compose run --rm rag index --input {folder}/docs.jsonl"]
    return ["compose build", *data_steps, "compose up -d rag-api agent-api frontend", "compose ps"]


def health_answer(db: str, exists: bool) -> dict:
    return {"status": "ok", "llm": "fake", "model": "fake", "retriever": "http", "db": db, "db_exists": exists,
            "model_stopped": None, "demand_log": False}


@contextmanager
def agent_health(db: str, exists: bool = True):
    """A stand-in for agent-api's GET /health on a local port. It names the database as the container would
    (/app/data/...), which the real API started by a test cannot: there the file is somewhere under the temp folder."""
    body = json.dumps(health_answer(db, exists), separators=(",", ":")).encode()

    class Health(BaseHTTPRequestHandler):
        def do_GET(self):
            found = self.path == "/health"
            self.send_response(200 if found else 404)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body) if found else 0))
            self.end_headers()
            if found:
                self.wfile.write(body)

        def log_message(self, *args):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Health)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield httpd.server_address[1]
    finally:
        httpd.shutdown()
        thread.join(timeout=5)


@pytest.fixture
def repo(tmp_path):
    """The files the scripts read, in a throwaway copy, with a full run's database that must survive.

    No file in the copy is executable: run_all.sh must not depend on the executable bit of the script it starts.
    Until 2026-11-24 git recorded no bit for scripts/snapshot.sh, so on Linux the run stopped at that step; a zip
    download loses the bit as well. A Windows checkout and a Docker Desktop mount show every file as executable,
    which is why only a Linux run from a git clone could see it."""
    copy = tmp_path / "repo"
    for name in ("scripts/run_all.sh", "scripts/run_all.ps1", "scripts/snapshot.sh", "docker-compose.yml",
                 "docker-compose.demo.yml", ".env.example"):
        (copy / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / name, copy / name)
        (copy / name).chmod(0o644)
    (copy / "data").mkdir()
    (copy / "data/fomo.duckdb").write_bytes(FULL_RUN_DB)
    return copy


def configure(repo: Path, api_port: int, token: bool = False) -> None:
    """Give the copy a .env: .env.example with the port the test's API listens on (run_all.sh takes the port from
    .env) and, for a run that includes the data steps, a placeholder where the GitHub token goes."""
    text = (ROOT / ".env.example").read_text(encoding="utf-8")
    text = re.sub(r"(?m)^AGENT_API_PORT=.*$", f"AGENT_API_PORT={api_port}", text)
    if token:
        text = re.sub(r"(?m)^GITHUB_TOKEN=.*$", "GITHUB_TOKEN=placeholder-not-a-token", text)
    (repo / ".env").write_text(text, encoding="utf-8", newline="\n")


def start(shell: str, repo: Path, tmp_path: Path, *modes: str, sample: bool = False, again: tuple | None = None,
          api_port: int = 1, web_port: int = 1, env: dict | None = None):
    """Run the start script in `repo` against the stand-in docker. modes: "serve", "demo". `again` runs it a second
    time in the same shell session, with those modes and without sample mode. Returns the finished process and the
    docker calls as (arguments, settings) pairs."""
    stub = tmp_path / f"bin-{shell}"
    stub.mkdir(exist_ok=True)
    if shell == "powershell" and sys.platform == "win32":
        (stub / "docker.cmd").write_text(STUB_CMD, encoding="ascii", newline="")
    else:
        (stub / "docker").write_text(STUB_SH, encoding="utf-8", newline="\n")
        (stub / "docker").chmod(0o755)
    log = tmp_path / f"docker-{shell}.log"
    log.write_text("", encoding="utf-8")

    if shell == "bash":
        script = (repo / "scripts/run_all.sh").as_posix()

        def run(run_modes, run_sample):
            return f"""{'SAMPLE=1 ' if run_sample else ''}"$BASH" '{script}' {' '.join('--' + m for m in run_modes)}"""
        runs = [run(modes, sample)] + ([run(again, False)] if again is not None else [])
        command = [BASH, "-c", "; ".join(runs)]
    else:
        script = repo / "scripts/run_all.ps1"

        def run(run_modes, run_sample):
            flags = ["-" + m.capitalize() for m in run_modes] + (["-Sample"] if run_sample else [])
            return f"& '{script}' {' '.join(flags)}"
        runs = [run(modes, sample)] + ([run(again, False)] if again is not None else [])
        policy = ["-ExecutionPolicy", "Bypass"] if sys.platform == "win32" else []
        command = [POWERSHELL, "-NoProfile", "-NonInteractive", *policy, "-Command",
                   "; ".join(runs) + "; exit $LASTEXITCODE"]

    run_env = {k: v for k, v in os.environ.items() if k not in HOST_ENV}
    run_env.update(PATH=str(stub) + os.pathsep + run_env.get("PATH", ""), STUB_LOG=log.as_posix(),
                   AGENT_API_PORT=str(api_port), FRONTEND_PORT=str(web_port), FOMO_START_TIMEOUT="4",
                   FOMO_DEMO_HOST_WAIT="5", **(env or {}))
    done = subprocess.run(command, cwd=tmp_path, env=run_env, capture_output=True, text=True, timeout=300)
    calls = []
    for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.strip():
            arguments, *pairs = line.strip().split("|")
            calls.append((arguments.strip(), dict(pair.split("=", 1) for pair in pairs)))
    return done, calls


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


# ---- the two settings, as the files define them ----------------------------------------------------------------

def test_by_default_the_agent_reads_the_file_the_corpus_exports():
    assert BASE["services"]["agent"]["environment"]["FOMO_DB_PATH"] == AGENT_DB      # one setting for both agent services
    assert interpolate(AGENT_DB, {}) == NORMAL_DB
    assert exported_next_to(interpolate(CORPUS_DB, {})) == NORMAL_DB
    # the rule exported_next_to() stands for; if the corpus exports somewhere else, the agent's setting has to follow
    corpus_cli = (ROOT / "src/corpus/corpus/__main__.py").read_text(encoding="utf-8")
    assert 'metrics_db.build(con, db.DB_PATH.parent / "fomo.duckdb")' in corpus_cli


def test_both_scripts_set_the_same_sample_settings():
    bash = (ROOT / "scripts/run_all.sh").read_text(encoding="utf-8")
    powershell = (ROOT / "scripts/run_all.ps1").read_text(encoding="utf-8")
    sample = {}
    for name in SETTINGS:
        (sample[name],) = set(re.findall(rf"\b{name}=(/app/\S+)", bash))
        (in_powershell,) = set(re.findall(rf'\$env:{name} = "(/app/[^"]+)"', powershell))
        assert sample[name] == in_powershell, name
    assert interpolate(AGENT_DB, sample) == exported_next_to(interpolate(CORPUS_DB, sample)) == SAMPLE_DB


def test_run_all_starts_its_helper_scripts_through_bash():
    # `./scripts/snapshot.sh` as a command needs the file's executable bit. Without it the run stopped there on
    # Linux with "Permission denied", after the data steps and before the stack was started.
    # The runs below show that only on a file system that keeps the bit, so the script's text is checked as well.
    script = (ROOT / "scripts/run_all.sh").read_text(encoding="utf-8")
    direct = [line.strip() for line in script.splitlines() if re.match(r"\s*(\./)?scripts/\w+\.sh\b", line)]
    assert direct == []
    assert re.search(r"(?m)^\s*bash \./scripts/snapshot\.sh$", script)


def test_git_records_every_shell_script_as_executable():
    # The README and the scripts' own hints start them directly (./scripts/corpus_up.sh, scripts/deploy_rag.sh ...),
    # which works on Linux and macOS only when git records the executable bit. The bit is read from git's index:
    # the file system cannot be trusted for it (Windows shows every file as executable).
    git = shutil.which("git")
    if not git or not (ROOT / ".git").exists():
        pytest.skip("not a git checkout")
    listed = subprocess.run([git, "ls-files", "--stage", "--", "scripts"], cwd=ROOT, capture_output=True, text=True)
    if listed.returncode != 0:
        pytest.skip(f"git cannot read this checkout: {listed.stderr.strip()}")
    modes = {line.split("\t", 1)[1]: line.split()[0] for line in listed.stdout.splitlines() if line.endswith(".sh")}
    assert "scripts/run_all.sh" in modes and "scripts/snapshot.sh" in modes
    assert {path: mode for path, mode in modes.items() if mode != "100755"} == {}
    for path in modes:                                          # and each one names its interpreter
        assert (ROOT / path).read_text(encoding="utf-8").startswith("#!/usr/bin/env bash\n"), path


def test_the_stand_in_health_answer_has_the_shape_of_the_real_one(db_path, tmp_path):
    for path in (db_path, tmp_path / "missing.duckdb"):
        real = TestClient(create_app(db_path=path)).get("/health")
        assert set(real.json()) == set(health_answer("", True))
        assert real.json()["db"] == str(path) and real.json()["db_exists"] == path.exists()
        # run_all.sh reads the answer as text: no space after the colon, as FastAPI writes it
        assert f'"db_exists":{str(path.exists()).lower()}' in real.text and '"db":"' in real.text


# ---- a whole run: every container gets one configuration, and the agent's database is the one this run exports ----

@pytest.mark.parametrize("shell", SHELLS)
@MODES
def test_the_agent_is_given_the_database_the_run_exports(shell, sample, repo, tmp_path):
    expected = SAMPLE_DB if sample else NORMAL_DB
    with agent_health(expected) as api:
        configure(repo, api, token=True)
        done, calls = start(shell, repo, tmp_path, sample=sample, api_port=api)
    out = done.stdout + done.stderr
    assert done.returncode == 0 and "running." in out and expected in out, out
    assert [arguments for arguments, _ in calls] == pipeline_calls(sample)

    (settings,) = {tuple(sorted(s.items())) for _, s in calls}  # the corpus, the index and the agent: one configuration
    settings = dict(settings)
    corpus_db, agent_db = interpolate(CORPUS_DB, settings), interpolate(AGENT_DB, settings)
    assert agent_db == exported_next_to(corpus_db) == expected
    published = PurePosixPath(settings["FOMO_CORPUS_DIR"] or "/app/data")   # where the index and the agent look for docs.jsonl
    assert published == PurePosixPath(corpus_db).parent
    assert (repo / "data/fomo.duckdb").read_bytes() == FULL_RUN_DB          # a sample run never touches the full run's


@pytest.mark.parametrize("shell", SHELLS)
@MODES
def test_serve_keeps_the_mode_and_needs_no_token(shell, sample, repo, tmp_path):
    expected = SAMPLE_DB if sample else NORMAL_DB
    with agent_health(expected) as api:
        configure(repo, api)
        done, calls = start(shell, repo, tmp_path, "serve", sample=sample, api_port=api)
    out = done.stdout + done.stderr
    assert done.returncode == 0 and "running." in out and "No GitHub token" not in out, out
    assert [arguments for arguments, _ in calls] == pipeline_calls(sample, serve=True)
    up = next(settings for arguments, settings in calls if arguments.startswith("compose up"))
    assert interpolate(AGENT_DB, up) == expected
    assert expected in out                                      # it says which database is being served
    assert ("sample database" in out) == sample                 # and, in sample mode, how to get back to the full data


@pytest.mark.parametrize("shell", SHELLS)
def test_a_sample_run_does_not_change_the_next_run(shell, repo, tmp_path):
    # in one shell session: a sample run, then a normal one. PowerShell keeps $env: changes after a script ends,
    # so run_all.ps1 has to put its sample settings back; and a setting the user made themselves must come back too
    mine = "/app/data/mine.duckdb"
    with agent_health(SAMPLE_DB) as api:
        configure(repo, api)
        done, calls = start(shell, repo, tmp_path, "serve", sample=True, again=("serve",), api_port=api,
                            env={"FOMO_DB_PATH": mine})
    assert done.returncode == 0, done.stdout + done.stderr
    assert [arguments for arguments, _ in calls] == pipeline_calls(True, serve=True) + pipeline_calls(False, serve=True)
    first, second = (settings for arguments, settings in calls if arguments.startswith("compose up"))
    assert first["FOMO_DB_PATH"] == SAMPLE_DB and first["FOMO_CORPUS_DIR"] == "/app/data/sample"
    assert second == {"FOMO_DB_PATH": mine, "FOMO_CORPUS_DB_PATH": "", "FOMO_CORPUS_DIR": "", "FOMO_AREAS": ""}


# ---- readiness: "running" is said only when the agent has the database of this mode ----------------------------

@pytest.mark.parametrize("shell", SHELLS)
@MODES
def test_a_missing_database_stops_the_script_and_is_named(shell, sample, repo, tmp_path):
    expected = SAMPLE_DB if sample else NORMAL_DB
    with agent_health(expected, exists=False) as api:           # the API answers, but has no database
        configure(repo, api)
        done, calls = start(shell, repo, tmp_path, "serve", sample=sample, api_port=api)
    out = done.stdout + done.stderr
    assert done.returncode == 1 and "running." not in out, out
    assert f"does not exist: {expected}" in out
    script = "./scripts/run_all.sh" if shell == "bash" else r".\scripts\run_all.ps1"
    assert f"{'SAMPLE=1 ' if shell == 'bash' and sample else ''}{script}" in out      # and how to get one
    assert [arguments for arguments, _ in calls] == pipeline_calls(sample, serve=True)
    assert (repo / "data/fomo.duckdb").read_bytes() == FULL_RUN_DB and not (repo / "data/sample/fomo.duckdb").exists()


@pytest.mark.parametrize("shell", SHELLS)
def test_sample_mode_does_not_accept_an_agent_on_another_database(shell, repo, tmp_path):
    # e.g. a Compose override file that fixes FOMO_DB_PATH: the full run's database exists, but it is not the sample
    with agent_health(NORMAL_DB) as api:
        configure(repo, api)
        done, _ = start(shell, repo, tmp_path, "serve", sample=True, api_port=api)
    out = done.stdout + done.stderr
    assert done.returncode == 1 and "running." not in out, out
    assert f"answers from {NORMAL_DB}, not from the sample database {SAMPLE_DB}" in out


@pytest.mark.parametrize("shell", SHELLS)
def test_an_api_that_does_not_answer_is_not_called_a_missing_database(shell, repo, tmp_path):
    port = free_port()                                          # nothing listens here
    configure(repo, port)
    done, _ = start(shell, repo, tmp_path, "serve", api_port=port)
    out = done.stdout + done.stderr
    assert done.returncode == 1 and "running." not in out, out
    assert f"does not answer on http://localhost:{port}/health" in out and "does not exist" not in out


@pytest.mark.parametrize("shell", SHELLS)
def test_the_scripts_understand_the_real_api(shell, repo, tmp_path, db_path):
    with serving_api(db_path) as api:                           # normal mode: any database the agent names is its own
        configure(repo, api)
        done, _ = start(shell, repo, tmp_path, "serve", api_port=api)
    out = done.stdout + done.stderr
    assert done.returncode == 0 and "running." in out and db_path.name in out, out

    with serving_api(tmp_path / "missing.duckdb") as api:
        configure(repo, api)
        done, _ = start(shell, repo, tmp_path, "serve", api_port=api)
    out = done.stdout + done.stderr
    assert done.returncode == 1 and "running." not in out and "does not exist" in out and "missing.duckdb" in out, out


# ---- the demo is a different stack ------------------------------------------------------------------------------

@pytest.mark.parametrize("shell", SHELLS)
def test_sample_mode_does_not_reach_the_demo(shell, repo, tmp_path, db_path):
    assert "${" not in DEMO_ENV["FOMO_DB_PATH"]                 # the demo's database is fixed in its own file
    with serving_api(db_path) as api, serving_page(tmp_path) as web:
        done, calls = start(shell, repo, tmp_path, "demo", sample=True, api_port=api, web_port=web)
    out = done.stdout + done.stderr
    assert done.returncode == 0 and "demo running" in out, out
    assert [arguments for arguments, _ in calls] == ["info", UP]
    assert all(value == "" for _, settings in calls for value in settings.values())
    assert not (repo / ".env").exists() and sorted(p.name for p in (repo / "data").iterdir()) == ["fomo.duckdb"]
