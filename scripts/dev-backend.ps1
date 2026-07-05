# Starts the Siege Coach backend the right way: kills any stale server holding :8000
# (a non---reload uvicorn serving old code has bitten three times), then runs uvicorn
# through the project venv's Python -- the system python is a broken 3.8 whose psycopg2
# can't load the Postgres client DLLs.
#
# Usage (from anywhere): powershell -File scripts\dev-backend.ps1

$ErrorActionPreference = "Stop"
$repoRoot = Split-Path -Parent $PSScriptRoot

Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue |
    Select-Object -ExpandProperty OwningProcess -Unique |
    ForEach-Object {
        Write-Host "Stopping stale process $_ on :8000"
        Stop-Process -Id $_ -Force
    }

Set-Location (Join-Path $repoRoot "agent")
& (Join-Path $repoRoot "venv\Scripts\python.exe") -m uvicorn server:app --reload --port 8000
