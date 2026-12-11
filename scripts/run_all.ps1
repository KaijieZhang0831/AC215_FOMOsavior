# Windows PowerShell version of run_all.sh: the whole pipeline in one command.
#   .\scripts\run_all.ps1              full run (config/areas.yaml)
#   .\scripts\run_all.ps1 -Sample      the 2-area sample (config/areas.sample.yaml, ~2 min); everything it writes, and
#                                      the database the agent then reads, is under data/sample/
#   .\scripts\run_all.ps1 -Serve       only (re)start agent-api + frontend on what is in data/
#                                      (-Sample -Serve: on what is in data/sample/)
#   .\scripts\run_all.ps1 -Demo        no GitHub token, no Google credentials: agent-api + frontend on synthetic data with
#                                      the offline fake LLM (docker-compose.demo.yml, the stack CI's end-to-end tests
#                                      use); prints the URLs once both answer
#   .\scripts\run_all.ps1 -DemoDown    stop the demo and remove its containers (its synthetic database goes with them)
# The stack counts as running only once agent-api answers and the metrics database it reads exists (GET /health);
# a missing database stops the script with a message. FOMO_START_TIMEOUT (seconds, default 180) bounds the wait.
param([switch]$Sample, [switch]$Serve, [switch]$Demo, [switch]$DemoDown)
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")

# the demo needs no .env, so it does not create one; it only reads AGENT_API_PORT / FRONTEND_PORT from an existing one
if (-not ($Demo -or $DemoDown) -and -not (Test-Path .env)) { Copy-Item .env.example .env }
if (Test-Path .env) {
  Get-Content .env | Where-Object { $_ -match '^\s*[A-Za-z_][A-Za-z0-9_]*=' } | ForEach-Object {
    $k, $v = $_ -split '=', 2
    if (-not (Test-Path "env:$k") -or [string]::IsNullOrEmpty((Get-Item "env:$k").Value)) { Set-Item "env:$k" $v }
  }
}

# ---- demo mode (README "Demo mode") ------------------------------------------------------------------------------
# docker-compose.demo.yml on its own: the stack CI starts for the end-to-end tests. -p repeats the file's `name:` so
# that a COMPOSE_PROJECT_NAME in .env cannot point the demo at the normal stack's containers.
# docker compose prints its progress on stderr. When this script's output goes to a file or a pipe (-Demo *> demo.log,
# -Demo 2>&1 | Tee-Object demo.log), Windows PowerShell 5.1 turns each of those lines into an error that "Stop" makes
# fatal, so here they are passed on as plain text and only docker's exit code ($LASTEXITCODE) decides.
function DemoCompose {
  $ErrorActionPreference = "Continue"
  & docker compose -p fomo-demo -f docker-compose.demo.yml @args 2>&1 | ForEach-Object { Write-Host "$_" }
}

function Start-Demo {
  if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    Write-Host "Docker is not installed: install Docker Desktop (or Docker Engine with Compose v2)."; exit 1
  }
  $previous = $ErrorActionPreference; $ErrorActionPreference = "Continue"   # docker info writes to stderr when it fails
  & docker info *> $null; $running = ($LASTEXITCODE -eq 0)
  $ErrorActionPreference = $previous
  if (-not $running) { Write-Host "Docker is not running: start Docker Desktop (or the Docker service) and run this again."; exit 1 }
  Write-Host "== demo: building and starting agent-api + frontend (docker-compose.demo.yml); agent-api builds its synthetic"
  Write-Host "   database inside its container, and the script waits until /health reports it"
  $timeout = if ($env:FOMO_DEMO_TIMEOUT) { $env:FOMO_DEMO_TIMEOUT } else { "300" }
  DemoCompose up -d --build --wait --wait-timeout $timeout
  if ($LASTEXITCODE -ne 0) {
    Write-Host "The demo did not become ready. Logs:"
    Write-Host "  docker compose -f docker-compose.demo.yml logs"
    exit 1
  }
  $ap = if ($env:AGENT_API_PORT) { $env:AGENT_API_PORT } else { "8000" }
  $fp = if ($env:FRONTEND_PORT) { $env:FRONTEND_PORT } else { "3000" }
  $api = "http://localhost:$ap"; $web = "http://localhost:$fp"
  $tries = if ($env:FOMO_DEMO_HOST_WAIT) { [int]$env:FOMO_DEMO_HOST_WAIT } else { 30 }
  $ready = $false
  for ($i = 0; $i -lt $tries -and -not $ready; $i++) {   # the same check from this machine, through the published ports
    try {
      $health = Invoke-RestMethod -Uri "$api/health" -TimeoutSec 5 -UseBasicParsing
      $null = Invoke-WebRequest -Uri "$web/" -TimeoutSec 5 -UseBasicParsing
      $ready = ($health.db_exists -eq $true)
    } catch { $ready = $false }
    if (-not $ready) { Start-Sleep -Seconds 1 }
  }
  if (-not $ready) {
    Write-Host "agent-api ($api/health with db_exists true) or the web app ($web) does not answer from this machine."; exit 1
  }
  Write-Host ""
  Write-Host "demo running: synthetic data and the offline fake LLM, no credentials (README `"Demo mode`")."
  Write-Host "  web app : $web"
  Write-Host "  API     : $api/docs      health: $api/health"
  Write-Host "  try     : Which Rust database projects gained the most stars in the past 30 days?   (answer with SQL and a table)"
  Write-Host "            What's the most popular Python package manager?   (clarifying question: reply `"GitHub stars`")"
  Write-Host "            What is uv?   (answer from the sample documents)"
  Write-Host "            Which companies use uv in production?   (refusal)"
  Write-Host "  stop    : .\scripts\run_all.ps1 -DemoDown"
}

function Stop-Demo {
  Write-Host "== demo: stopping and removing the demo containers (the synthetic database lives in agent-api's container)"
  if (-not (Get-Command docker -ErrorAction SilentlyContinue)) { Write-Host "   docker not found, no containers to stop"; return }
  DemoCompose down --remove-orphans
  if ($LASTEXITCODE -ne 0) { Write-Host "docker compose down failed (is Docker running?)"; exit 1 }
  Write-Host "demo stopped. Nothing was written on this machine; the images stay for a fast next start. To remove them too:"
  Write-Host "  docker compose -f docker-compose.demo.yml down --rmi local"
}

if ($Demo) { Start-Demo; exit 0 }
if ($DemoDown) { Stop-Demo; exit 0 }

# ---- the pipeline -------------------------------------------------------------------------------------------------

if (-not $Serve -and [string]::IsNullOrEmpty($env:GITHUB_TOKEN) -and -not (Test-Path secrets/github_token)) {
  Write-Host "No GitHub token. Put GITHUB_TOKEN=... in .env (git-ignored) or in secrets/github_token."; exit 1
}
if ([string]::IsNullOrEmpty($env:FOMO_RETRIEVER)) { $env:FOMO_RETRIEVER = "http" }
if ([string]::IsNullOrEmpty($env:FOMO_RETRIEVER_URL)) { $env:FOMO_RETRIEVER_URL = "http://rag-api:8001" }
if ($env:FOMO_LLM -ne "fake" -and [string]::IsNullOrEmpty($env:GCP_PROJECT) -and [string]::IsNullOrEmpty($env:GEMINI_API_KEY) -and [string]::IsNullOrEmpty($env:OPENAI_API_KEY)) {
  Write-Host "== no GCP_PROJECT, GEMINI_API_KEY or OPENAI_API_KEY in .env: the agent will use the offline fake LLM (FOMO_LLM=fake)"
  $env:FOMO_LLM = "fake"
}
# The parameter must not be called $Args: that is PowerShell's automatic variable for undeclared arguments, so a
# parameter of that name stays empty and every call would run a bare `docker compose`, which prints its help and
# exits 0 (src/agent/tests/test_startup.py checks the calls that reach docker).
function Run { param([string[]]$Words) & docker compose @Words; if ($LASTEXITCODE -ne 0) { throw "docker compose $($Words -join ' ') failed ($LASTEXITCODE)" } }

# -Sample points the corpus and the agent at data/sample/ for this run only. `$env:` changes outlive a script in the
# session that ran it, so the four settings are put back at the end: a later run without -Sample is a normal run, as
# with run_all.sh, where SAMPLE=1 lasts for one command.
$sampleSettings = "FOMO_AREAS", "FOMO_CORPUS_DB_PATH", "FOMO_CORPUS_DIR", "FOMO_DB_PATH"
$before = @{}; foreach ($name in $sampleSettings) { $before[$name] = [Environment]::GetEnvironmentVariable($name) }
try {
  $corpusDir = "/app/data"
  if ($Sample) {
    $env:FOMO_AREAS = "/app/config/areas.sample.yaml"; $env:FOMO_CORPUS_DB_PATH = "/app/data/sample/corpus.duckdb"
    $env:FOMO_CORPUS_DIR = "/app/data/sample"; $corpusDir = "/app/data/sample"
    # the corpus exports the metrics database next to its own database, so the agent has to read
    # data/sample/fomo.duckdb: its default, data/fomo.duckdb, belongs to the full run and does not exist on a fresh checkout
    $env:FOMO_DB_PATH = "/app/data/sample/fomo.duckdb"
    New-Item -ItemType Directory -Force data/sample | Out-Null
    Write-Host "== Sample: 2 areas from config/areas.sample.yaml, output under data/sample/ (the agent reads data/sample/fomo.duckdb)"
  }
  New-Item -ItemType Directory -Force data/logs, data/vector_db | Out-Null

  Write-Host "== building every image (corpus, rag, agent, frontend)"
  Run build
  if (-not $Serve) {
    Write-Host "== corpus: preflight"; Run run, --rm, corpus, check, --preflight
    foreach ($stage in "select", "ingest", "process", "publish") { Write-Host "== corpus: $stage"; Run run, --rm, corpus, $stage }
    Write-Host "== corpus: verify"; Run run, --rm, corpus, check, --post
    & docker compose run --rm corpus metrics
    Write-Host "== rag: index $corpusDir/docs.jsonl into data/vector_db"; Run run, --rm, rag, index, --input, "$corpusDir/docs.jsonl"
  }
  Write-Host "== serving: rag-api + agent-api + frontend"
  Run up, -d, rag-api, agent-api, frontend
  Run ps
  $fp = if ($env:FRONTEND_PORT) { $env:FRONTEND_PORT } else { "3000" }
  $ap = if ($env:AGENT_API_PORT) { $env:AGENT_API_PORT } else { "8000" }

  # ---- readiness: running means agent-api answers and the metrics database it was given exists --------------------
  # GET /health names the file agent-api opens (FOMO_DB_PATH) and says whether it is there. The container's own health
  # check asks the same question but only shows in `docker compose ps`; here a missing database stops the script.
  $api = "http://localhost:$ap"
  $timeout = if ($env:FOMO_START_TIMEOUT) { [int]$env:FOMO_START_TIMEOUT } else { 180 }
  $started = Get-Date
  $health = $null
  while (-not $health) {
    try {
      $answer = Invoke-RestMethod -Uri "$api/health" -TimeoutSec 5 -UseBasicParsing
      if ($null -eq $answer.db_exists) { throw "this is not agent-api's /health" }
      $health = $answer
    } catch {
      if (((Get-Date) - $started).TotalSeconds -ge $timeout) {
        Write-Host "agent-api does not answer on $api/health. Its state and logs: docker compose ps; docker compose logs agent-api"
        exit 1
      }
      Start-Sleep -Seconds 2
    }
  }
  if ($Sample -and $health.db -ne $env:FOMO_DB_PATH) {
    Write-Host "agent-api answers from $($health.db), not from the sample database $($env:FOMO_DB_PATH)."
    Write-Host "  Something else decides its database: a Compose override file, or another stack on port $ap."
    exit 1
  }
  if ($health.db_exists -ne $true) {
    Write-Host "agent-api is up, but the metrics database it reads does not exist: $($health.db)"
    if ($Sample) { Write-Host "  The sample run exports it: .\scripts\run_all.ps1 -Sample (without -Serve)." }
    else { Write-Host "  The pipeline exports it: .\scripts\run_all.ps1, or .\scripts\run_all.ps1 -Sample for the 2-area sample." }
    exit 1
  }

  Write-Host "`nrunning.`n  web app  : http://localhost:$fp`n  API      : $api/docs`n  database : $($health.db)   (the metrics database agent-api answers from)`n  stop     : docker compose down"
  if ($Sample) {
    Write-Host "  sample   : agent-api answers from the sample database; serve the full data again with .\scripts\run_all.ps1 -Serve"
    Write-Host "             one-off agent commands need the same setting: docker compose run --rm -e FOMO_DB_PATH=$($env:FOMO_DB_PATH) agent ask `"...`""
  }
} finally {
  foreach ($name in $sampleSettings) { [Environment]::SetEnvironmentVariable($name, $before[$name]) }
}
