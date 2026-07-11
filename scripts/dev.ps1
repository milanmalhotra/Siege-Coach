# Starts the full dev environment: backend (new window, via dev-backend.ps1, which also
# clears any stale :8000 process) + frontend Vite dev server (this window).
#
# Usage (from anywhere): powershell -File scripts\dev.ps1
# UI lands at http://localhost:5173 talking to the backend on :8000.

$ErrorActionPreference = "Stop"
$repoRoot = Split-Path -Parent $PSScriptRoot

Start-Process powershell -ArgumentList "-NoExit", "-File", (Join-Path $PSScriptRoot "dev-backend.ps1")

Set-Location (Join-Path $repoRoot "siege_coach_frontend")
npm run dev
