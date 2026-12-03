param(
    [Parameter(Mandatory = $true)]
    [string]$RepoRoot,
    [Parameter(Mandatory = $true)]
    [ValidateSet("video", "content")]
    [string]$Queue
)

$ErrorActionPreference = "Stop"
$repoRoot = (Resolve-Path $RepoRoot).Path
$runDir = Join-Path $repoRoot ".run"
$logDir = Join-Path $repoRoot "logs"
$pidPath = Join-Path $runDir "worker-$Queue.pid"
$stdoutPath = Join-Path $logDir "worker-$Queue.out.log"
$stderrPath = Join-Path $logDir "worker-$Queue.err.log"
$backendDir = Join-Path $repoRoot "backend"
$cudaBinDir = Join-Path $repoRoot "tools\cuda\bin"

Set-Content -Path $pidPath -Value $PID -Encoding ascii
Set-Location -LiteralPath $backendDir
if (Test-Path -LiteralPath $cudaBinDir) {
    $env:PATH = "$cudaBinDir;$env:PATH"
}

try {
    $command = 'uv run --no-sync python -m celery -A app.workers.celery_app:celery_app worker -Q {0} --pool=threads -c 2 -n {0}@project-a -l info 1>"{1}" 2>"{2}"' -f $Queue, $stdoutPath, $stderrPath
    & cmd.exe /c $command
    exit $LASTEXITCODE
} finally {
    Remove-Item -LiteralPath $pidPath -Force -ErrorAction SilentlyContinue
}
