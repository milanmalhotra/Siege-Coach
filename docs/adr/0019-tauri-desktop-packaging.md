# ADR-0019: Desktop packaging — Tauri shell, PyInstaller sidecar, embedded Postgres

**Status:** Accepted (2026-08-19)

## Context

Siege Coach is distributed to testers as an installable Windows app (epic #229). The runtime
is three very different stacks: a React UI, a Python backend with an editable r6-rec-parser
dependency, and PostgreSQL. Testers cannot be asked to install Python 3.14, Node or Postgres.
Replays are on Windows machines only, so a single-platform installer is acceptable.

## Decision

Three layers, each packaged with its own native tool, composed by the Tauri shell:

- **Shell:** Tauri 2 (`siege_coach_desktop/`). A thin Rust window that spawns the sidecar,
  waits for the port it publishes at `%LOCALAPPDATA%\SiegeCoach\port`, and navigates its
  webview there. No IPC, no frontend framework of its own; a static loading page while the
  sidecar starts. NSIS installer, per-user install mode.
- **Sidecar:** the entire backend frozen by PyInstaller (`sidecar.spec`) as a one-folder
  build. `python -m siege_coach_backend.desktop` is the entry point: it joins a kill-on-close
  Windows job (`winjob.py`), brings up the embedded Postgres, runs the first-run seed restore,
  and serves the API plus the built React bundle from one loopback origin.
- **Database:** zonky's `embedded-postgres-binaries` (the trimmed EDB build: postgres, initdb,
  pg_ctl) run as a child process on a private loopback port with trust auth
  (`embedded_pg.py`). Data lives in `%LOCALAPPDATA%\SiegeCoach\pgdata`. Requires the pgvector
  removal (ADR-0017).

Cleanup is delegated to the OS: the shell kills the sidecar on window close, and the sidecar's
job object guarantees Postgres dies with it however the sidecar exits.

## Consequences

- One double-clickable installer; no runtime prerequisites beyond WebView2 (in Windows 11).
- Dev workflow is untouched: uvicorn + Vite + system Postgres, none of the packaging on the
  hot path. Each layer is testable unfrozen (`tests/test_embedded_pg.py` runs the real
  binaries; the frozen exe was verified manually end to end).
- Accepted downsides: Windows-only; a large installer (Postgres ~100 MB unpacked, the frozen
  backend ~113 MB, the 74.7 MB seed); two runtimes (Rust toolchain at build time, Python
  frozen at run time); and PyInstaller's usual class of import-discovery issues, mitigated by
  pinning hidden imports in the spec and smoke-testing the frozen exe.
- Trust auth on the embedded server is loopback-only and single-user; the SELECT-only agent
  role is kept for least privilege, not secrecy (its password is a constant).
