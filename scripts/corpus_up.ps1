# One command (Windows PowerShell): start the corpus daemon and the dashboard. Same as corpus_up.sh.
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")

if (-not (Test-Path .env)) { Copy-Item .env.example .env }
$inEnv = Select-String -Path .env -Pattern '^GITHUB_TOKEN=.+' -Quiet
$inFile = (Test-Path secrets\github_token) -and ((Get-Item secrets\github_token).Length -gt 0)
if (-not ($inEnv -or $inFile)) {
    Write-Host "No GitHub token. Put it in .env (GITHUB_TOKEN=...) or in secrets\github_token. Both are git-ignored."
    exit 1
}
New-Item -ItemType Directory -Force data\logs | Out-Null
$dc = @("compose", "--env-file", ".env", "-f", "src/corpus/docker-compose.yml")

if (Select-String -Path .env -Pattern '^CORPUS_IMAGE=.+' -Quiet) {
    Write-Host "== pulling the corpus image from CORPUS_IMAGE"
    docker @dc pull corpus
    $build = @()
} else {
    Write-Host "== building the corpus image"
    docker @dc build corpus
    $build = @("--build")
}
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "== preflight (config, token, GitHub API, quota, disk, schema)"
docker @dc run --rm corpus check --preflight
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "== live smoke test (one real project into a temp database, verify, delete)"
docker @dc run --rm corpus selftest
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "== starting the daemon and the dashboard"
docker @dc --profile daemon --profile dashboard up -d @build corpus-daemon corpus-dashboard
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host ""
Write-Host "running."
Write-Host "  dashboard : http://localhost:8501"
Write-Host "  logs      : docker compose --env-file .env -f src/corpus/docker-compose.yml logs -f corpus-daemon   (also data\logs\corpus.log)"
Write-Host "  status    : docker compose --env-file .env -f src/corpus/docker-compose.yml run --rm corpus status"
Write-Host "  stop      : docker compose --env-file .env -f src/corpus/docker-compose.yml --profile daemon --profile dashboard down"
