# Windows PowerShell version of run_all.sh: the whole pipeline in one command.
#   .\scripts\run_all.ps1              full run (config/areas.yaml)
#   .\scripts\run_all.ps1 -Sample      the 2-area sample (config/areas.sample.yaml, ~2 min)
#   .\scripts\run_all.ps1 -Serve       only (re)start agent-api + frontend on what is in data/
param([switch]$Sample, [switch]$Serve)
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")

if (-not (Test-Path .env)) { Copy-Item .env.example .env }
Get-Content .env | Where-Object { $_ -match '^\s*[A-Za-z_][A-Za-z0-9_]*=' } | ForEach-Object {
  $k, $v = $_ -split '=', 2
  if (-not (Test-Path "env:$k") -or [string]::IsNullOrEmpty((Get-Item "env:$k").Value)) { Set-Item "env:$k" $v }
}

if (-not $Serve -and [string]::IsNullOrEmpty($env:GITHUB_TOKEN) -and -not (Test-Path secrets/github_token)) {
  Write-Host "No GitHub token. Put GITHUB_TOKEN=... in .env (git-ignored) or in secrets/github_token."; exit 1
}
if ([string]::IsNullOrEmpty($env:FOMO_RETRIEVER)) { $env:FOMO_RETRIEVER = "corpus" }
if ($env:FOMO_LLM -ne "fake" -and [string]::IsNullOrEmpty($env:GCP_PROJECT) -and [string]::IsNullOrEmpty($env:GEMINI_API_KEY)) {
  Write-Host "== no GCP_PROJECT or GEMINI_API_KEY in .env: the agent will use the offline fake LLM (FOMO_LLM=fake)"
  $env:FOMO_LLM = "fake"
}
$corpusDir = "/app/data"
if ($Sample) {
  $env:FOMO_AREAS = "/app/config/areas.sample.yaml"; $env:FOMO_CORPUS_DB_PATH = "/app/data/sample/corpus.duckdb"
  $env:FOMO_CORPUS_DIR = "/app/data/sample"; $corpusDir = "/app/data/sample"
  New-Item -ItemType Directory -Force data/sample | Out-Null
  Write-Host "== Sample: 2 areas from config/areas.sample.yaml, output under data/sample/"
}
New-Item -ItemType Directory -Force data/logs, data/vector_db | Out-Null

function Run { param([string[]]$Args) & docker compose @Args; if ($LASTEXITCODE -ne 0) { throw "docker compose $($Args -join ' ') failed ($LASTEXITCODE)" } }

Write-Host "== building every image (collector, corpus, rag, agent, frontend)"
Run build
if (-not $Serve) {
  Write-Host "== corpus: preflight"; Run run, --rm, corpus, check, --preflight
  foreach ($stage in "select", "ingest", "process", "publish") { Write-Host "== corpus: $stage"; Run run, --rm, corpus, $stage }
  Write-Host "== corpus: verify"; Run run, --rm, corpus, check, --post
  & docker compose run --rm corpus metrics
  Write-Host "== collector: refresh data/fomo.duckdb"; Run run, --rm, collector, run; Run run, --rm, collector, status
  Write-Host "== rag: index $corpusDir/docs.jsonl into data/vector_db"; Run run, --rm, rag, index, --input, "$corpusDir/docs.jsonl"
}
Write-Host "== serving: agent-api + frontend"
Run up, -d, agent-api, frontend
Run ps
$fp = if ($env:FRONTEND_PORT) { $env:FRONTEND_PORT } else { "3000" }
$ap = if ($env:AGENT_API_PORT) { $env:AGENT_API_PORT } else { "8000" }
Write-Host "`nrunning.`n  web app : http://localhost:$fp`n  API     : http://localhost:$ap/docs`n  stop    : docker compose down"
