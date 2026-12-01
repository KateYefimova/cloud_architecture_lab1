param(
    [int] $Shards = 2,
    [int] $Replicas = 3,
    [string] $Python = ""
)

$root = Split-Path $PSScriptRoot -Parent
if (-not $Python) {
    $candidates = @((Join-Path $root ".venv\Scripts\python.exe"), (Join-Path $root "..\milestone2\.venv\Scripts\python.exe"))
    $Python = $candidates | Where-Object { Test-Path $_ } | Select-Object -First 1
    if (-not $Python) { throw "No virtualenv found. Create one: python -m venv .venv; .\.venv\Scripts\python.exe -m pip install -r requirements.txt -r requirements-dev.txt" }
}
$Python = (Resolve-Path $Python).Path
$logs = Join-Path $PSScriptRoot "local-logs"
New-Item -ItemType Directory -Force $logs | Out-Null
$pidFile = Join-Path $logs "pids.txt"
if (Test-Path $pidFile) { Write-Warning "A cluster may already be running; run .\scripts\stop-local.ps1 first."; return }

$started = @()
$started += Start-Process $Python -ArgumentList "-m uvicorn coordinator:app --host 127.0.0.1 --port 8000 --log-level warning" `
    -WorkingDirectory $root -PassThru -WindowStyle Hidden `
    -RedirectStandardError (Join-Path $logs "coordinator.log") -RedirectStandardOutput (Join-Path $logs "coordinator.out")
Start-Sleep -Seconds 2

$port = 8001
$letters = "abcdefghij".ToCharArray()
foreach ($s in 1..$Shards) {
    foreach ($i in 0..($Replicas - 1)) {
        $rid = "shard-$s-$($letters[$i])"
        $env:SHARD_ID = "shard-$s"
        $env:REPLICA_ID = $rid
        $env:SHARD_URL = "http://127.0.0.1:$port"
        $env:COORDINATOR_URL = "http://127.0.0.1:8000"
        $started += Start-Process $Python -ArgumentList "-m uvicorn shard:app --host 127.0.0.1 --port $port --log-level warning" `
            -WorkingDirectory $root -PassThru -WindowStyle Hidden `
            -RedirectStandardError (Join-Path $logs "$rid.log") -RedirectStandardOutput (Join-Path $logs "$rid.out")
        Write-Host ("{0,-10} -> http://127.0.0.1:{1}" -f $rid, $port)
        $port++
        Start-Sleep -Milliseconds 500
    }
}
Remove-Item Env:SHARD_ID, Env:REPLICA_ID, Env:SHARD_URL, Env:COORDINATOR_URL -ErrorAction SilentlyContinue
$started.Id | Set-Content $pidFile

Start-Sleep -Seconds 4
try {
    $h = Invoke-RestMethod "http://127.0.0.1:8000/health"
    Write-Host ""
    Write-Host "Coordinator http://127.0.0.1:8000  shards=$($h.shards) replicas=$($h.replicas)"
} catch {
    Write-Warning "Coordinator does not answer yet; see $logs\coordinator.log"
}
