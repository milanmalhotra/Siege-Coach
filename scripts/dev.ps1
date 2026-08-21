# Starts the full dev environment: backend (child process, output to logs/) + frontend Vite
# dev server (this window).
#
# Usage (from anywhere): powershell -File scripts\dev.ps1
# UI lands at http://localhost:5173 talking to the backend on :8000.

$ErrorActionPreference = "Stop"
$repoRoot = Split-Path -Parent $PSScriptRoot

$logDir = Join-Path $repoRoot "logs"
if (-not (Test-Path $logDir)) { New-Item -ItemType Directory -Path $logDir | Out-Null }
$outLog = Join-Path $logDir "backend.out.log"
$errLog = Join-Path $logDir "backend.err.log"

# -ArgumentList joins its elements with spaces, so the script path needs its own quotes or it
# splits on the space in "Siege Coach" and powershell rejects the truncated path.
$backendScript = Join-Path $PSScriptRoot "dev-backend.ps1"

# The backend used to run in a detached -NoExit window, which swallowed startup failures whole.
# Redirecting to files keeps them readable, at the cost of no console to Ctrl+C.
$backend = Start-Process powershell `
    -ArgumentList "-NoProfile", "-File", "`"$backendScript`"" `
    -NoNewWindow -PassThru `
    -RedirectStandardOutput $outLog -RedirectStandardError $errLog

Write-Host "Backend starting (pid $($backend.Id)); logs: $outLog"

# A raw TCP connect, not Invoke-WebRequest: the latter honors the system proxy and resolves
# "localhost" to ::1 first on some machines, while uvicorn binds 127.0.0.1 only.
function Test-BackendListening {
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $client.Connect("127.0.0.1", 8000)
        return $true
    } catch {
        return $false
    } finally {
        $client.Dispose()
    }
}

$ready = $false
$deadline = (Get-Date).AddSeconds(60)
while ((Get-Date) -lt $deadline) {
    if ($backend.HasExited) { break }
    if (Test-BackendListening) { $ready = $true; break }
    Start-Sleep -Seconds 2
}

if (-not $ready) {
    if ($backend.HasExited) {
        Write-Host "Backend exited with code $($backend.ExitCode) before serving :8000." -ForegroundColor Red
    } else {
        Write-Host "Backend did not answer on :8000 within 60s." -ForegroundColor Red
        Stop-Process -Id $backend.Id -Force -ErrorAction SilentlyContinue
    }
    foreach ($log in @($errLog, $outLog)) {
        if ((Test-Path $log) -and (Get-Item $log).Length -gt 0) {
            Write-Host "--- $log ---"
            Get-Content $log -Tail 30
        }
    }
    exit 1
}

Write-Host "Backend ready on http://localhost:8000"

Set-Location (Join-Path $repoRoot "siege_coach_frontend")
npm run dev
