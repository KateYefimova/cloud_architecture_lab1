$pidFile = Join-Path $PSScriptRoot "local-logs\pids.txt"
if (-not (Test-Path $pidFile)) { Write-Host "No local cluster is running."; return }
$stopped = 0
foreach ($id in Get-Content $pidFile) {
    try { Stop-Process -Id ([int]$id) -Force -ErrorAction Stop; $stopped++ } catch { }
}
Remove-Item $pidFile
Write-Host "Stopped $stopped processes."
