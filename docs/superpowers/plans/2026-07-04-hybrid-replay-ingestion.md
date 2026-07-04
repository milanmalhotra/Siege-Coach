# Hybrid Replay Ingestion Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ingest match replays locally with a patched r6-dissect binary (quota-free, forever) while continuing to upload to r6data for shot-level data until the ~50-upload lifetime quota dies.

**Architecture:** A new `agent/dissect_client.py` shells out to a patched r6-dissect.exe (single-door pattern, like `live_client.py` for HTTP). `replay_ingest.py` gains pure derive functions for dissect JSON and a two-stage ingestion flow: local parse always, r6data upload while quota lasts (r6data rows replace local rows on success). New kill-feed-derived coaching signals (headshot rate, opening kills, trades) work identically for both sources.

**Tech Stack:** Python 3 / psycopg2 / pytest (existing), Go 1.23+ (one-time build of the patched parser), PostgreSQL.

**Spec:** `docs/superpowers/specs/2026-07-04-hybrid-replay-ingestion-design.md` — read it first.

## Global Constraints

- **Branch:** create `hybrid-replay-ingestion` off `master` before Task 1. Do NOT work on `master` or on `match-history-routing`.
- **Coordination warning:** `agent/replay_ingest.py` and `tests/test_replay_ingest.py` were recently modified on the `match-history-routing` branch (adds `get_match_history()`). If that branch has merged to master, re-read both files before editing — line numbers in this plan may have shifted. The functions this plan modifies (`plan_ingestion`, `_ingest_one_folder`, `sync_replays`, `get_coaching_signals`, `derive_operator_round_stats`, `derive_engagements`) are otherwise untouched by that work.
- All LLM calls go through `agent/model.py` (not used here); all r6data HTTP through `agent/live_client.py`; all dissect subprocess calls through the new `agent/dissect_client.py`. Never bypass these.
- Pinned r6-dissect commit: `e6c2ca80f7f895e320ca0f8ded0f30136888ffac` (Y10S3, 2025-09-16).
- Clock semantics (verified empirically, do not "fix"): r6data timestamps count UP (elapsed); dissect kill-feed timestamps count DOWN (displayed round timer). Cross-source ordering uses `kill_sequence`; time windows use absolute deltas.
- The existing first-shooter heuristic in `derive_engagements()` is CORRECT (r6data clock is elapsed; the `[shot_time - 5, shot_time]` window is genuinely "before the kill"). Do not change its logic.
- Tests run with: `python -m pytest tests/ -v` from the repo root. DB-backed tests hit the real local Postgres (`DATABASE_URL` or `postgresql://localhost/siege_coach`) — this is the established convention in `tests/test_replay_ingest.py`.
- Env vars introduced here: `R6_DISSECT_PATH` (optional, default `tools/r6-dissect.exe`), `R6DATA_REPLAY_UPLOADS` (`on`/`off`, default `on`).
- Constants introduced here: `MAX_UPLOAD_ATTEMPTS = 3`, `TRADE_WINDOW_SECS = 10.0`, `MIN_KILLS_FOR_HEADSHOT_RATE = 10`.

---

### Task 1: Build the patched r6-dissect binary

**Files:**
- Create: `tools/build_dissect.ps1`
- Modify: `.gitignore` (append entries)

**Interfaces:**
- Produces: `tools/r6-dissect.exe` — CLI invoked as `r6-dissect.exe <match-folder> -o <out.json>`, exit 0 on success, JSON with `{"rounds": [...], "stats": [...]}`.
- Produces: `_dissect_match.json` at repo root — real-match fixture used by Tasks 4, 5.

**Background for the implementer:** stock r6-dissect v0.24.0 panics with `role unknown for operator ID <n>` on operators added after Y10S1 — 24 of the user's 30 current match folders fail this way. The pinned Y10S3 commit knows more operators, and the one-line patch below makes ALL future operators non-fatal (we never consume the role field; it only affects a cosmetic spawn-name fallback in dissect's own output).

- [ ] **Step 1: Verify Go toolchain (install if missing)**

Run: `go version`
Expected: `go version go1.23` or newer.
If missing: `winget install --id GoLang.Go -e`, then open a fresh shell and re-check. (Go 1.23+ required by r6-dissect's `go.mod`.)

- [ ] **Step 2: Write the build script**

Create `tools/build_dissect.ps1`:

```powershell
# Builds the patched r6-dissect binary Siege Coach uses for local replay parsing.
# Patch: unknown operator IDs must not crash parsing (upstream panics on operators
# newer than its hardcoded table; we return a default role because nothing in
# Siege Coach consumes the role field).
$ErrorActionPreference = "Stop"

$PinnedCommit = "e6c2ca80f7f895e320ca0f8ded0f30136888ffac"  # Y10S3, 2025-09-16
$SrcDir = Join-Path $PSScriptRoot "r6-dissect-src"

if (-not (Test-Path $SrcDir)) {
    git clone https://github.com/redraskal/r6-dissect $SrcDir
}
git -C $SrcDir fetch origin
git -C $SrcDir checkout --force $PinnedCommit

$RolesFile = Join-Path $SrcDir "dissect\operator_roles.go"
$Content = Get-Content $RolesFile -Raw
$PanicLine = 'panic(fmt.Sprintf("role unknown for operator ID %d", i))'

if ($Content.Contains($PanicLine)) {
    # fmt is imported solely for this panic -- remove both together or the build
    # fails on an unused import.
    $Content = $Content.Replace($PanicLine, 'return Attack // siege-coach patch: unknown (newer-season) operators must not crash parsing')
    $Content = $Content.Replace('import "fmt"', '')
    Set-Content $RolesFile $Content -Encoding utf8
} elseif (-not $Content.Contains("siege-coach patch")) {
    throw "Patch anchor not found in operator_roles.go -- upstream changed; update this script."
}

Push-Location $SrcDir
try {
    go build -o (Join-Path $PSScriptRoot "r6-dissect.exe") .
} finally {
    Pop-Location
}
Write-Host "Built $(Join-Path $PSScriptRoot 'r6-dissect.exe')"
```

Note: `return Attack` — `Attack` and `Defense` are the `TeamRole` constants in package `dissect` (see the usage `p.Operator.Role() == Defense` in `dissect/player.go`). If the build errors with `undefined: Attack`, check `dissect/team.go` for the actual constant name and adjust.

- [ ] **Step 3: Run the build**

Run: `powershell -File tools\build_dissect.ps1`
Expected: ends with `Built ...\tools\r6-dissect.exe`; the exe exists.

- [ ] **Step 4: Verify parse rate against real replays**

Run:

```powershell
$exe = "tools\r6-dissect.exe"
$dirs = Get-ChildItem "C:\Program Files (x86)\Steam\steamapps\common\Tom Clancy's Rainbow Six Siege\MatchReplay" -Directory
$ok = 0
foreach ($d in $dirs) {
    cmd /c "`"$exe`" `"$($d.FullName)`" -o `"$env:TEMP\dissect-check.json`" 2> `"$env:TEMP\dissect-err.txt`"" | Out-Null
    if ($LASTEXITCODE -eq 0) { $ok++ } else { Write-Host "FAIL: $($d.Name) -- $(Get-Content $env:TEMP\dissect-err.txt | Select-String 'panic:' | Select-Object -First 1)" }
}
Write-Host "parsed $ok of $($dirs.Count)"
```

Expected: ≥ 25 of ~30 parse (stock v0.24.0 managed only 5/30; the known-bad folder `Match-2026-07-03_19-28-13-12828`-era `index out of range` failure may persist — that is acceptable and expected for ~1 folder). If the rate is still ≤ 10/30, STOP and report — the patch didn't take.

- [ ] **Step 5: Generate the test fixture**

Run: `tools\r6-dissect.exe "C:\Program Files (x86)\Steam\steamapps\common\Tom Clancy's Rainbow Six Siege\MatchReplay\Match-2026-07-02_15-19-51-13688" -o _dissect_match.json`
Expected: exit 0; `_dissect_match.json` exists at repo root (same convention as the existing `_replay_response.json` fixture). Spot-check: it contains `"rounds"` with 3 entries and round 0 has 6 `Kill` events in `matchFeedback`.
(If that specific folder no longer exists on disk, use any folder that parses; then adjust the exact-count assertions in Tasks 4-5 to match the chosen match — the tests state which numbers are fixture-dependent.)

- [ ] **Step 6: Ignore build artifacts**

Append to `.gitignore`:

```
# r6-dissect local parser (built by tools/build_dissect.ps1, not committed)
tools/r6-dissect.exe
tools/r6-dissect-src/
```

- [ ] **Step 7: Commit**

```bash
git add tools/build_dissect.ps1 .gitignore _dissect_match.json
git commit -m "feat: build script for patched r6-dissect local replay parser"
```

---

### Task 2: Schema migration

**Files:**
- Modify: `db/schema.sql` (tables `replay_operator_round_stats` ~line 162, `replay_engagements` ~line 182, `replay_matches` ~line 151, `ingested_replays` ~line 143)
- Create: `db/migrate_hybrid_replay.sql`

**Interfaces:**
- Produces: nullable `shots_fired`/`shots_hit`; new columns `replay_operator_round_stats.headshots INTEGER`, `replay_engagements.time_in_seconds NUMERIC`, `replay_engagements.headshot BOOLEAN`, `replay_engagements.kill_sequence INTEGER`, `replay_matches.source TEXT NOT NULL DEFAULT 'r6data'`, `ingested_replays.upload_attempts INTEGER NOT NULL DEFAULT 0`.

- [ ] **Step 1: Write the migration file**

Create `db/migrate_hybrid_replay.sql`:

```sql
-- Hybrid replay ingestion (local r6-dissect + r6data). Run once against an existing DB:
--   psql "postgresql://localhost/siege_coach" -f db/migrate_hybrid_replay.sql
-- (db/schema.sql carries the same shape for fresh databases.)

-- Dissect-sourced rows have no shot data. NULL = "source cannot know", distinct from 0.
ALTER TABLE replay_operator_round_stats ALTER COLUMN shots_fired DROP NOT NULL;
ALTER TABLE replay_operator_round_stats ALTER COLUMN shots_hit DROP NOT NULL;
-- Headshot KILLS this round (both sources provide it; NULL on pre-migration rows).
ALTER TABLE replay_operator_round_stats ADD COLUMN IF NOT EXISTS headshots INTEGER;

-- Kill timing. CLOCK CAVEAT: r6data values count UP (elapsed secs); dissect values
-- count DOWN (displayed round timer). Never compare raw times across sources --
-- use kill_sequence for ordering and absolute deltas for windows.
ALTER TABLE replay_engagements ADD COLUMN IF NOT EXISTS time_in_seconds NUMERIC;
ALTER TABLE replay_engagements ADD COLUMN IF NOT EXISTS headshot BOOLEAN;
-- 0-based chronological rank of the kill within its round (0 = opening kill).
ALTER TABLE replay_engagements ADD COLUMN IF NOT EXISTS kill_sequence INTEGER;

-- 'r6data' (full shot-level analysis) or 'dissect' (local parse, kill feed only).
ALTER TABLE replay_matches ADD COLUMN IF NOT EXISTS source TEXT NOT NULL DEFAULT 'r6data';

-- Upload retry budget for 'local_only' matches. Backlog ingests are written with 3
-- (exhausted) so they are never uploaded; new matches start at 0.
ALTER TABLE ingested_replays ADD COLUMN IF NOT EXISTS upload_attempts INTEGER NOT NULL DEFAULT 0;
```

- [ ] **Step 2: Mirror the changes in `db/schema.sql`**

In `db/schema.sql`, make the equivalent edits so a fresh database gets the same shape:
- `replay_operator_round_stats`: change `shots_fired INTEGER NOT NULL` → `shots_fired INTEGER`, `shots_hit INTEGER NOT NULL` → `shots_hit INTEGER`; add `headshots INTEGER` after `deaths`. Update the comment above the table: shots columns are NULL for dissect-sourced rows (no shot data locally), and NULL accuracy already means "fired zero shots".
- `replay_engagements`: add `time_in_seconds NUMERIC`, `headshot BOOLEAN`, `kill_sequence INTEGER` after `outcome`, with the same clock-caveat comment as the migration file.
- `replay_matches`: add `source TEXT NOT NULL DEFAULT 'r6data'` after `rounds_count`, comment `-- 'r6data' | 'dissect'`.
- `ingested_replays`: add `upload_attempts INTEGER NOT NULL DEFAULT 0` after `match_id`; extend the status comment to `-- 'success' | 'failed' | 'skipped_backlog' | 'local_only'`.

- [ ] **Step 3: Apply the migration**

Run: `psql "postgresql://localhost/siege_coach" -f db/migrate_hybrid_replay.sql`
(Use the `DATABASE_URL` value from `.env` if it differs.)
Expected: 8 `ALTER TABLE` lines, no errors.

- [ ] **Step 4: Verify**

Run: `psql "postgresql://localhost/siege_coach" -c "\d replay_engagements" -c "\d ingested_replays"`
Expected: `time_in_seconds`, `headshot`, `kill_sequence` present; `upload_attempts` present with default 0.

- [ ] **Step 5: Run existing tests (must still pass)**

Run: `python -m pytest tests/test_replay_ingest.py -v`
Expected: all pass — the migration is purely additive/relaxing.

- [ ] **Step 6: Commit**

```bash
git add db/schema.sql db/migrate_hybrid_replay.sql
git commit -m "feat: schema for hybrid replay ingestion (nullable shots, kill timing, source)"
```

---

### Task 3: dissect_client.py

**Files:**
- Create: `agent/dissect_client.py`
- Create: `tests/test_dissect_ingest.py` (started here, extended in Tasks 4, 5)

**Interfaces:**
- Produces: `dissect_client.parse_match(folder: Path) -> dict` (raises `DissectError`), `dissect_client.is_available() -> bool`, `dissect_client.DissectError`. Later tasks monkeypatch `replay_ingest.dissect_client.parse_match`.

- [ ] **Step 1: Write failing tests**

Create `tests/test_dissect_ingest.py`:

```python
import json
import os
from pathlib import Path

import pytest

import dissect_client

DISSECT_FIXTURE_PATH = os.path.join(os.path.dirname(__file__), "..", "_dissect_match.json")


def _load_dissect_match():
    return json.loads(open(DISSECT_FIXTURE_PATH).read())


def test_parse_match_missing_exe_raises_dissect_error(monkeypatch, tmp_path):
    monkeypatch.setenv("R6_DISSECT_PATH", str(tmp_path / "nope.exe"))
    with pytest.raises(dissect_client.DissectError):
        dissect_client.parse_match(tmp_path)


def test_is_available_false_when_exe_missing(monkeypatch, tmp_path):
    monkeypatch.setenv("R6_DISSECT_PATH", str(tmp_path / "nope.exe"))
    assert dissect_client.is_available() is False


@pytest.mark.skipif(
    not dissect_client.is_available() or not os.getenv("R6_REPLAY_DIR"),
    reason="patched r6-dissect.exe or R6_REPLAY_DIR not available on this machine",
)
def test_parse_match_real_folder_integration():
    replay_dir = Path(os.environ["R6_REPLAY_DIR"])
    folders = sorted(p for p in replay_dir.iterdir() if p.is_dir() and p.name.startswith("Match-"))
    assert folders, "no Match-* folders to test against"
    # Some folders are unparseable (~1/30, deeper format error) -- find one that works.
    for folder in folders:
        try:
            result = dissect_client.parse_match(folder)
            break
        except dissect_client.DissectError:
            continue
    else:
        pytest.fail("no folder parsed successfully")
    assert "rounds" in result and len(result["rounds"]) >= 1
    round0 = result["rounds"][0]
    assert "matchFeedback" in round0 and "players" in round0 and "teams" in round0
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_dissect_ingest.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'dissect_client'`. (Note: existing tests import bare module names — `conftest.py`/pytest config already puts `agent/` on the path; follow whatever `tests/test_replay_ingest.py` relies on.)

- [ ] **Step 3: Implement**

Create `agent/dissect_client.py`:

```python
"""
Subprocess transport to the patched local r6-dissect binary. This is the only place in
the codebase that invokes the parser -- mirrors live_client.py's role as the single door
to r6data HTTP and model.py's role for LLM calls.

The binary is built by tools/build_dissect.ps1 (patched fork pinned at Y10S3 commit
e6c2ca80); it is NOT committed. If it's missing, callers should degrade gracefully --
check is_available() before planning local parsing work.
"""

import json
import os
import subprocess
import tempfile
from pathlib import Path

DEFAULT_EXE = Path(__file__).resolve().parent.parent / "tools" / "r6-dissect.exe"
PARSE_TIMEOUT_SECS = 120


class DissectError(Exception):
    pass


def _exe_path() -> Path:
    return Path(os.getenv("R6_DISSECT_PATH") or DEFAULT_EXE)


def is_available() -> bool:
    return _exe_path().exists()


def parse_match(folder: Path) -> dict:
    """
    Parses one Match-* folder (all its round .rec files) into the dissect match JSON:
    {"rounds": [...], "stats": [...]}. Raises DissectError on any failure -- missing
    binary, parser panic (stale-format replays), timeout, or unreadable output.
    """
    exe = _exe_path()
    if not exe.exists():
        raise DissectError(f"r6-dissect binary not found at {exe} -- run tools/build_dissect.ps1")

    with tempfile.TemporaryDirectory() as td:
        out_path = Path(td) / "match.json"
        try:
            proc = subprocess.run(
                [str(exe), str(folder), "-o", str(out_path)],
                capture_output=True, text=True, timeout=PARSE_TIMEOUT_SECS,
            )
        except (OSError, subprocess.TimeoutExpired) as e:
            raise DissectError(f"r6-dissect invocation failed on {folder.name}: {e}")
        if proc.returncode != 0:
            raise DissectError(
                f"r6-dissect exit {proc.returncode} on {folder.name}: {proc.stderr[-300:]}"
            )
        try:
            return json.loads(out_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as e:
            raise DissectError(f"r6-dissect produced unreadable JSON for {folder.name}: {e}")
```

- [ ] **Step 4: Run tests**

Run: `python -m pytest tests/test_dissect_ingest.py -v`
Expected: first two PASS; integration test PASSES (or SKIPS on a machine without the exe).

- [ ] **Step 5: Commit**

```bash
git add agent/dissect_client.py tests/test_dissect_ingest.py
git commit -m "feat: dissect_client, single door to the local replay parser"
```

---

### Task 4: derive_local_round_stats

**Files:**
- Modify: `agent/replay_ingest.py` (add after `derive_engagements`, ~line 120)
- Modify: `tests/test_dissect_ingest.py`

**Interfaces:**
- Consumes: dissect round JSON (`players[].username/operator.name/teamIndex`, `teams[].role` = `"Attack"|"Defense"`, `matchFeedback[]` with `type.name == "Kill"`, `username`, `target`, `headshot`, `timeInSeconds`).
- Produces: `derive_local_round_stats(round_json) -> List[dict]` with keys `username, operator, side, shots_fired(None), shots_hit(None), shot_accuracy_pct(None), kills, deaths, headshots`; helper `_dedup_kill_events(round_json) -> List[dict]` (also used by Task 5).

- [ ] **Step 1: Write failing tests**

Append to `tests/test_dissect_ingest.py`:

```python
import replay_ingest


def _synthetic_round():
    # Two players; Alice DBNOs Bob and finishes him -- upstream issue #115 means the
    # finish can appear as a second Kill event for the same victim; must count once.
    return {
        "teams": [
            {"name": "YOUR TEAM", "role": "Attack"},
            {"name": "ENEMY TEAM", "role": "Defense"},
        ],
        "players": [
            {"username": "Alice", "teamIndex": 0, "operator": {"name": "Ash", "id": 1}},
            {"username": "Bob", "teamIndex": 1, "operator": {"name": "Jager", "id": 2}},
        ],
        "matchFeedback": [
            {"type": {"name": "Kill", "id": 0}, "username": "Alice", "target": "Bob",
             "headshot": True, "time": "2:02", "timeInSeconds": 122},
            {"type": {"name": "Kill", "id": 0}, "username": "Alice", "target": "Bob",
             "headshot": False, "time": "1:55", "timeInSeconds": 115},
        ],
    }


def test_derive_local_round_stats_synthetic_round():
    rows = replay_ingest.derive_local_round_stats(_synthetic_round())
    by_username = {r["username"]: r for r in rows}

    alice = by_username["Alice"]
    assert alice["operator"] == "Ash"
    assert alice["side"] == "Attacker"
    assert alice["kills"] == 1          # duplicate Kill event for the same victim deduped
    assert alice["deaths"] == 0
    assert alice["headshots"] == 1      # earliest event for the victim carried headshot=True
    assert alice["shots_fired"] is None
    assert alice["shots_hit"] is None
    assert alice["shot_accuracy_pct"] is None

    bob = by_username["Bob"]
    assert bob["side"] == "Defender"
    assert bob["deaths"] == 1


def test_derive_local_round_stats_matches_fixture_match_totals():
    # dissect's own match-level "stats" block is authoritative -- summing our per-round
    # kills/deaths across all rounds must agree with it for every player.
    match = _load_dissect_match()
    totals = {}
    for round_json in match["rounds"]:
        for row in replay_ingest.derive_local_round_stats(round_json):
            t = totals.setdefault(row["username"], {"kills": 0, "deaths": 0})
            t["kills"] += row["kills"]
            t["deaths"] += row["deaths"]
    for stat in match["stats"]:
        assert totals[stat["username"]]["kills"] == stat["kills"], stat["username"]
        assert totals[stat["username"]]["deaths"] == stat["deaths"], stat["username"]
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_dissect_ingest.py -k derive_local_round -v`
Expected: FAIL with `AttributeError: module 'replay_ingest' has no attribute 'derive_local_round_stats'`.

- [ ] **Step 3: Implement**

In `agent/replay_ingest.py`, after `derive_engagements()`:

```python
def _dedup_kill_events(round_json: dict) -> List[dict]:
    """
    Kill-feed events for one dissect round, deduplicated to one per victim. The feed
    normally logs one Kill per death, but a DBNO followed by a finish can log two for
    the same victim (upstream r6-dissect issue #115) -- keep the EARLIEST (the feed is
    chronological), the moment the fight was actually decided.
    """
    by_victim = {}
    for event in round_json.get("matchFeedback", []):
        if event["type"]["name"] != "Kill":
            continue
        if event["target"] not in by_victim:
            by_victim[event["target"]] = event
    return list(by_victim.values())


def derive_local_round_stats(round_json: dict) -> List[dict]:
    """
    Dissect-sourced twin of derive_operator_round_stats(): one row per player for one
    round, from the kill feed alone. shots_fired/shots_hit/shot_accuracy_pct are None
    (NOT 0) -- the local parser has no shot data; that is r6data's proprietary layer.
    """
    kill_events = _dedup_kill_events(round_json)
    kills = Counter(e["username"] for e in kill_events)
    deaths = Counter(e["target"] for e in kill_events)
    headshots = Counter(e["username"] for e in kill_events if e.get("headshot"))

    teams = round_json["teams"]
    rows = []
    for p in round_json["players"]:
        username = p["username"]
        rows.append({
            "username": username,
            "operator": p["operator"]["name"],
            "side": "Attacker" if teams[p["teamIndex"]]["role"] == "Attack" else "Defender",
            "shots_fired": None,
            "shots_hit": None,
            "shot_accuracy_pct": None,
            "kills": kills.get(username, 0),
            "deaths": deaths.get(username, 0),
            "headshots": headshots.get(username, 0),
        })
    return rows
```

- [ ] **Step 4: Run tests**

Run: `python -m pytest tests/test_dissect_ingest.py -v`
Expected: all PASS. If `test_derive_local_round_stats_matches_fixture_match_totals` fails with an off-by-one on some player, inspect that player's Kill events in the fixture — if dissect's own stats disagree with its feed (known upstream wrong-attribution bug #115 on finished-DBNO kills), relax that one player with a comment, but investigate first; do not blanket-relax the test.

- [ ] **Step 5: Commit**

```bash
git add agent/replay_ingest.py tests/test_dissect_ingest.py
git commit -m "feat: derive per-round stats from dissect kill feed"
```

---

### Task 5: derive_local_engagements

**Files:**
- Modify: `agent/replay_ingest.py` (add after `derive_local_round_stats`)
- Modify: `tests/test_dissect_ingest.py`

**Interfaces:**
- Consumes: `_dedup_kill_events()` from Task 4.
- Produces: `derive_local_engagements(round_json) -> List[dict]` with keys `player_a, player_b, first_shooter(None), winner, outcome(None), time_in_seconds, headshot, kill_sequence`.

- [ ] **Step 1: Write failing tests**

Append to `tests/test_dissect_ingest.py`:

```python
def test_derive_local_engagements_synthetic_round():
    engagements = replay_ingest.derive_local_engagements(_synthetic_round())
    assert len(engagements) == 1  # DBNO + finish deduped to one kill
    e = engagements[0]
    assert e["player_a"] == "Alice"
    assert e["player_b"] == "Bob"
    assert e["winner"] == "Alice"
    assert e["first_shooter"] is None   # needs shot data; r6data-only
    assert e["outcome"] is None
    assert e["headshot"] is True
    assert e["time_in_seconds"] == 122
    assert e["kill_sequence"] == 0


def test_derive_local_engagements_fixture_round0_sequence():
    # Fixture round 0 has 6 kills; the dissect feed is chronological and its clock
    # counts DOWN, so kill_sequence ascends while time_in_seconds descends.
    round0 = _load_dissect_match()["rounds"][0]
    engagements = replay_ingest.derive_local_engagements(round0)
    assert len(engagements) == 6
    assert [e["kill_sequence"] for e in engagements] == list(range(6))
    times = [e["time_in_seconds"] for e in engagements]
    assert times == sorted(times, reverse=True)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_dissect_ingest.py -k derive_local_engagements -v`
Expected: FAIL with `AttributeError: ... no attribute 'derive_local_engagements'`.

- [ ] **Step 3: Implement**

In `agent/replay_ingest.py`, after `derive_local_round_stats()`:

```python
def derive_local_engagements(round_json: dict) -> List[dict]:
    """
    Dissect-sourced twin of derive_engagements(): one row per kill from the kill feed.
    first_shooter/outcome are None -- they require per-shot timestamps that only
    r6data's parser extracts. kill_sequence is the 0-based chronological rank of the
    kill in the round (the feed is chronological); note the dissect clock counts DOWN,
    so time_in_seconds DESCENDS as kill_sequence ascends.
    """
    engagements = []
    for sequence, event in enumerate(_dedup_kill_events(round_json)):
        engagements.append({
            "player_a": event["username"],
            "player_b": event["target"],
            "first_shooter": None,
            "winner": event["username"],
            "outcome": None,
            "time_in_seconds": event["timeInSeconds"],
            "headshot": bool(event.get("headshot")),
            "kill_sequence": sequence,
        })
    return engagements
```

- [ ] **Step 4: Run tests**

Run: `python -m pytest tests/test_dissect_ingest.py -v`
Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add agent/replay_ingest.py tests/test_dissect_ingest.py
git commit -m "feat: derive engagements from dissect kill feed"
```

---

### Task 6: r6data derives gain headshots, kill timing, kill_sequence

**Files:**
- Modify: `agent/replay_ingest.py` — `derive_operator_round_stats()` (~line 31) and `derive_engagements()` (~line 74)
- Modify: `tests/test_replay_ingest.py`

**Interfaces:**
- Produces: `derive_operator_round_stats()` rows gain `"headshots": int`; `derive_engagements()` rows gain `"time_in_seconds": float` (the killing shot's `shotTimeSecs`, ELAPSED clock), `"headshot": bool`, `"kill_sequence": int` (rank by ascending shot time). Existing keys and first-shooter logic unchanged.

- [ ] **Step 1: Write failing tests**

Append to `tests/test_replay_ingest.py` (after the existing derive tests, ~line 66):

```python
def test_derive_operator_round_stats_counts_headshot_kills():
    # GreasyJam's kill on chibbing.npc is a headshot in the fixture (the same
    # single-bullet kill the dedup test above relies on).
    round0 = _load_round0()
    rows = replay_ingest.derive_operator_round_stats(round0)
    by_username = {r["username"]: r for r in rows}
    assert by_username["GreasyJam"]["headshots"] >= 1
    assert by_username["Alpha11719"]["headshots"] == 0  # zero kills, zero headshots


def test_derive_engagements_adds_timing_headshot_and_sequence():
    round0 = _load_round0()
    engagements = replay_ingest.derive_engagements(round0)

    # r6data's clock counts UP (elapsed secs) -- verified via timerTicks.elapsedSecs
    # and ascending deathTimings -- so kill_sequence follows ascending time.
    by_sequence = sorted(engagements, key=lambda e: e["kill_sequence"])
    assert [e["kill_sequence"] for e in by_sequence] == list(range(len(engagements)))
    times = [e["time_in_seconds"] for e in by_sequence]
    assert times == sorted(times)

    # chibbing.npc died first in this round (shot at ~39.68s elapsed), to a headshot.
    opening = by_sequence[0]
    assert opening["player_b"] == "chibbing.npc"
    assert opening["kill_sequence"] == 0
    assert opening["headshot"] is True
    assert opening["time_in_seconds"] == pytest.approx(39.68, abs=0.05)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_replay_ingest.py -k "headshot or timing" -v`
Expected: FAIL with `KeyError: 'headshots'` / `KeyError: 'kill_sequence'`.

- [ ] **Step 3: Implement**

In `derive_operator_round_stats()`, replace the `distinct_kills` block (keep everything else):

```python
    # A single killing bullet can appear twice in "hits" (DBNO event + kill
    # confirmation, identical key) -- collapse to one kill and OR the headshot flags,
    # since either entry may carry the headshot marker.
    kill_headshots: Dict[tuple, bool] = {}
    for h in analysis["hits"]:
        if h["isKill"]:
            key = (h["shooterIndex"], h["victimIndex"], h["shotTimeSecs"])
            kill_headshots[key] = kill_headshots.get(key, False) or bool(h.get("headshot"))

    kills = Counter(shooter for shooter, _, _ in kill_headshots)
    deaths = Counter(victim for _, victim, _ in kill_headshots)
    headshot_kills = Counter(
        shooter for (shooter, _, _), is_hs in kill_headshots.items() if is_hs
    )
```

and add to each row dict: `"headshots": headshot_kills.get(idx, 0),`

In `derive_engagements()`, build the same `kill_headshots` dict in place of `distinct_kills`, then iterate kills in chronological order (r6data clock counts UP — elapsed seconds, empirically verified; this also makes iteration deterministic where the old set iteration was not):

```python
    ordered_kills = sorted(kill_headshots.keys(), key=lambda k: k[2])
    engagements = []
    for sequence, (shooter_idx, victim_idx, shot_time) in enumerate(ordered_kills):
        ...existing window/first-shooter logic unchanged...
        engagements.append({
            "player_a": players[shooter_idx],
            "player_b": players[victim_idx],
            "first_shooter": first_shooter,
            "winner": players[shooter_idx],
            "outcome": outcome,
            "time_in_seconds": shot_time,
            "headshot": kill_headshots[(shooter_idx, victim_idx, shot_time)],
            "kill_sequence": sequence,
        })
```

- [ ] **Step 4: Run the full replay test file**

Run: `python -m pytest tests/test_replay_ingest.py -v`
Expected: ALL pass — new tests plus every pre-existing test (the refactor must not change kills/deaths/first-shooter values).

- [ ] **Step 5: Commit**

```bash
git add agent/replay_ingest.py tests/test_replay_ingest.py
git commit -m "feat: headshots, kill timing, kill_sequence in r6data derives"
```

---

### Task 7: plan_ingestion — new action vocabulary

**Files:**
- Modify: `agent/replay_ingest.py` — `plan_ingestion()` (~line 130) and add `MAX_UPLOAD_ATTEMPTS = 3` beside the other module constants (~line 24)
- Modify: `tests/test_replay_ingest.py` — the three existing `plan_ingestion` tests (~lines 87-105)

**Interfaces:**
- Produces: `plan_ingestion(folders: List[Path], records: Dict[str, dict], is_first_run: bool) -> List[dict]` where `records` maps folder_name → `{"status": str, "upload_attempts": int}` (ALL rows, including 'failed') and actions are `"ingest_local" | "ingest_full" | "retry_upload"`. **Breaking change** to the old `(folders, already_seen: Set[str], is_first_run)` signature — Task 8 updates the caller.

- [ ] **Step 1: Rewrite the plan_ingestion tests**

Replace the three existing `test_plan_ingestion_*` tests with:

```python
def test_plan_ingestion_first_run_ingests_all_locally():
    folders = [Path("Match-A"), Path("Match-B")]
    plan = replay_ingest.plan_ingestion(folders, records={}, is_first_run=True)
    assert [item["action"] for item in plan] == ["ingest_local", "ingest_local"]
    assert [item["folder"] for item in plan] == folders


def test_plan_ingestion_new_folder_gets_full_ingestion():
    plan = replay_ingest.plan_ingestion(
        [Path("Match-A")], records={}, is_first_run=False)
    assert plan == [{"folder": Path("Match-A"), "action": "ingest_full"}]


def test_plan_ingestion_success_rows_are_skipped():
    records = {"Match-A": {"status": "success", "upload_attempts": 0}}
    assert replay_ingest.plan_ingestion([Path("Match-A")], records, is_first_run=False) == []


def test_plan_ingestion_failed_rows_are_retried_in_full():
    records = {"Match-A": {"status": "failed", "upload_attempts": 0}}
    plan = replay_ingest.plan_ingestion([Path("Match-A")], records, is_first_run=False)
    assert plan == [{"folder": Path("Match-A"), "action": "ingest_full"}]


def test_plan_ingestion_skipped_backlog_becomes_local_ingest():
    records = {"Match-A": {"status": "skipped_backlog", "upload_attempts": 0}}
    plan = replay_ingest.plan_ingestion([Path("Match-A")], records, is_first_run=False)
    assert plan == [{"folder": Path("Match-A"), "action": "ingest_local"}]


def test_plan_ingestion_local_only_retries_upload_until_attempts_exhausted():
    retryable = {"Match-A": {"status": "local_only", "upload_attempts": 2}}
    exhausted = {"Match-B": {"status": "local_only", "upload_attempts": 3}}
    plan = replay_ingest.plan_ingestion(
        [Path("Match-A"), Path("Match-B")], {**retryable, **exhausted}, is_first_run=False)
    assert plan == [{"folder": Path("Match-A"), "action": "retry_upload"}]
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_replay_ingest.py -k plan_ingestion -v`
Expected: FAIL — `plan_ingestion()` still has the old signature/actions.

- [ ] **Step 3: Implement**

Add near the other constants: `MAX_UPLOAD_ATTEMPTS = 3`

Replace `plan_ingestion()`:

```python
def plan_ingestion(folders: List[Path], records: Dict[str, dict], is_first_run: bool) -> List[dict]:
    """
    Pure decision logic, no DB/API/filesystem access. `records` maps folder_name ->
    {"status", "upload_attempts"} for EVERY row in ingested_replays. Actions:
      - "ingest_local": parse with the local dissect binary only, never upload. Used
        for backlog (skipped_backlog rows whose folder still exists) and for every
        folder found on the first run ever -- local parsing is quota-free, so the old
        skip-everything-on-first-run rule is replaced by ingest-locally-on-first-run.
      - "ingest_full": local parse + r6data upload (new folders, and 'failed' retries).
      - "retry_upload": re-attempt only the upload for a 'local_only' match while
        upload_attempts < MAX_UPLOAD_ATTEMPTS (backlog rows are written with the
        budget already exhausted, so they never reach here).
    """
    plan = []
    for folder in folders:
        record = records.get(folder.name)
        if record is None:
            action = "ingest_local" if is_first_run else "ingest_full"
        elif record["status"] == "skipped_backlog":
            action = "ingest_local"
        elif record["status"] == "failed":
            action = "ingest_full"
        elif (record["status"] == "local_only"
                and record["upload_attempts"] < MAX_UPLOAD_ATTEMPTS):
            action = "retry_upload"
        else:
            continue
        plan.append({"folder": folder, "action": action})
    return plan
```

- [ ] **Step 4: Run tests**

Run: `python -m pytest tests/test_replay_ingest.py -k plan_ingestion -v`
Expected: all 6 PASS. (Other tests in the file that call `sync_replays` may now break — that's Task 8's caller update; run only the `-k plan_ingestion` subset here.)

- [ ] **Step 5: Commit**

```bash
git add agent/replay_ingest.py tests/test_replay_ingest.py
git commit -m "feat: plan_ingestion vocabulary for hybrid local/upload ingestion"
```

---

### Task 8: Two-stage ingestion flow

**Files:**
- Modify: `agent/replay_ingest.py` — replace `_ingest_one_folder()` (~line 152) and `sync_replays()` (~line 238); add `import dissect_client` next to `import live_client`
- Modify: `tests/test_replay_ingest.py` — the four existing `_ingest_one_folder` DB tests
- Modify: `tests/test_dissect_ingest.py` — new DB tests

**Interfaces:**
- Consumes: `dissect_client.parse_match/is_available/DissectError` (Task 3), derives (Tasks 4-6), `plan_ingestion` (Task 7), `live_client.upload_replay` (existing).
- Produces: `_ingest_full(conn, folder)`, `_ingest_local(conn, folder, upload_attempts_on_success)`, `_attempt_upload(conn, folder)`, `uploads_enabled()`; `sync_replays()` dispatches the three actions. `_ingest_one_folder` is DELETED (its r6data insert body moves into `_insert_r6data_rows`).

- [ ] **Step 1: Update the four existing `_ingest_one_folder` DB tests**

They exercise the r6data path. Rename them to target `_ingest_full` and add a monkeypatch making local parsing unavailable so only the upload path runs, preserving each test's original intent (success persists rows / malformed response → failed / failed→success retry / failed→failed retry). For each of the four tests:

```python
    monkeypatch.setattr(replay_ingest.dissect_client, "is_available", lambda: False)
```

and change the call `replay_ingest._ingest_one_folder(db_conn, folder)` → `replay_ingest._ingest_full(db_conn, folder)`. In the success-path test, additionally assert the source marker:

```python
        cur.execute("SELECT source FROM replay_matches WHERE match_id = %s", (TEST_MATCH_ID,))
        assert cur.fetchone() == ("r6data",)
```

- [ ] **Step 2: Write new DB tests for the hybrid paths**

Append to `tests/test_dissect_ingest.py`:

```python
HYBRID_TEST_PREFIX = "test-hybrid-"


@pytest.fixture
def db_conn():
    conn = replay_ingest.get_conn()
    yield conn
    conn.close()


def _fake_dissect_match(match_id):
    round0 = dict(_synthetic_round())
    round0.update({
        "matchID": match_id,
        "timestamp": "2026-07-04T12:00:00Z",
        "map": {"name": "Clubhouse", "id": 1},
        "gamemode": {"name": "QuickMatchBomb", "id": 2},
    })
    return {"rounds": [round0], "stats": []}


def _cleanup_hybrid_rows(conn, folder_name, match_id):
    cur = conn.cursor()
    cur.execute("DELETE FROM replay_engagements WHERE match_id = %s", (match_id,))
    cur.execute("DELETE FROM replay_operator_round_stats WHERE match_id = %s", (match_id,))
    cur.execute("DELETE FROM replay_matches WHERE match_id = %s", (match_id,))
    cur.execute("DELETE FROM ingested_replays WHERE folder_name = %s", (folder_name,))
    conn.commit()


def test_ingest_local_persists_dissect_rows(tmp_path, monkeypatch, db_conn):
    match_id = HYBRID_TEST_PREFIX + "local"
    folder = tmp_path / "Match-hybrid-local"
    folder.mkdir()
    (folder / "Match-hybrid-local-R01.rec").write_bytes(b"fake")
    monkeypatch.setattr(
        replay_ingest.dissect_client, "parse_match", lambda f: _fake_dissect_match(match_id))
    monkeypatch.setattr(replay_ingest.dissect_client, "is_available", lambda: True)

    _cleanup_hybrid_rows(db_conn, folder.name, match_id)
    try:
        replay_ingest._ingest_local(db_conn, folder, upload_attempts_on_success=3)

        cur = db_conn.cursor()
        cur.execute(
            "SELECT status, match_id, upload_attempts FROM ingested_replays WHERE folder_name = %s",
            (folder.name,))
        assert cur.fetchone() == ("local_only", match_id, 3)

        cur.execute("SELECT source, map, mode FROM replay_matches WHERE match_id = %s", (match_id,))
        assert cur.fetchone() == ("dissect", "Clubhouse", "QuickMatchBomb")

        cur.execute(
            "SELECT shots_fired, kills, deaths, headshots FROM replay_operator_round_stats "
            "WHERE match_id = %s AND username = 'Alice'", (match_id,))
        assert cur.fetchone() == (None, 1, 0, 1)

        cur.execute(
            "SELECT player_a, player_b, first_shooter, headshot, kill_sequence "
            "FROM replay_engagements WHERE match_id = %s", (match_id,))
        assert cur.fetchone() == ("Alice", "Bob", None, True, 0)
    finally:
        _cleanup_hybrid_rows(db_conn, folder.name, match_id)


def test_ingest_full_upload_replaces_local_rows(tmp_path, monkeypatch, db_conn):
    # Local parse writes dissect rows; the successful upload must REPLACE them with
    # r6data rows (source flips, children re-derived), not duplicate them.
    match_id = HYBRID_TEST_PREFIX + "replace"
    folder = tmp_path / "Match-hybrid-replace"
    folder.mkdir()
    (folder / "Match-hybrid-replace-R01.rec").write_bytes(b"fake")

    monkeypatch.setattr(
        replay_ingest.dissect_client, "parse_match", lambda f: _fake_dissect_match(match_id))
    monkeypatch.setattr(replay_ingest.dissect_client, "is_available", lambda: True)

    r6_round0 = json.loads(open(os.path.join(
        os.path.dirname(__file__), "..", "_replay_response.json")).read())["rounds"][0]
    fake_response = {
        "matchID": match_id,
        "match": {"started_at_utc": "2026-07-04T12:00:00.000Z", "map": "Theme Park",
                  "mode": "QuickMatchBomb", "rounds_count": 1},
        "rounds": [r6_round0],
    }
    monkeypatch.setattr(replay_ingest.live_client, "upload_replay", lambda paths: fake_response)

    _cleanup_hybrid_rows(db_conn, folder.name, match_id)
    try:
        replay_ingest._ingest_full(db_conn, folder)

        cur = db_conn.cursor()
        cur.execute("SELECT status FROM ingested_replays WHERE folder_name = %s", (folder.name,))
        assert cur.fetchone() == ("success",)

        cur.execute("SELECT source, map FROM replay_matches WHERE match_id = %s", (match_id,))
        assert cur.fetchone() == ("r6data", "Theme Park")

        # No leftover dissect rows: Alice/Bob came from the synthetic local round.
        cur.execute(
            "SELECT count(*) FROM replay_operator_round_stats "
            "WHERE match_id = %s AND username IN ('Alice', 'Bob')", (match_id,))
        assert cur.fetchone()[0] == 0
    finally:
        _cleanup_hybrid_rows(db_conn, folder.name, match_id)


def test_ingest_full_upload_failure_leaves_local_only_and_counts_attempt(
        tmp_path, monkeypatch, db_conn):
    match_id = HYBRID_TEST_PREFIX + "uploadfail"
    folder = tmp_path / "Match-hybrid-uploadfail"
    folder.mkdir()
    (folder / "Match-hybrid-uploadfail-R01.rec").write_bytes(b"fake")

    monkeypatch.setattr(
        replay_ingest.dissect_client, "parse_match", lambda f: _fake_dissect_match(match_id))
    monkeypatch.setattr(replay_ingest.dissect_client, "is_available", lambda: True)

    def boom(paths):
        raise replay_ingest.live_client.R6DataAPIError(500, "kaput")
    monkeypatch.setattr(replay_ingest.live_client, "upload_replay", boom)

    _cleanup_hybrid_rows(db_conn, folder.name, match_id)
    try:
        replay_ingest._ingest_full(db_conn, folder)

        cur = db_conn.cursor()
        cur.execute(
            "SELECT status, upload_attempts FROM ingested_replays WHERE folder_name = %s",
            (folder.name,))
        assert cur.fetchone() == ("local_only", 1)

        cur.execute("SELECT source FROM replay_matches WHERE match_id = %s", (match_id,))
        assert cur.fetchone() == ("dissect",)  # local data retained
    finally:
        _cleanup_hybrid_rows(db_conn, folder.name, match_id)


def test_ingest_full_uploads_disabled_stays_local_only(tmp_path, monkeypatch, db_conn):
    match_id = HYBRID_TEST_PREFIX + "nouploads"
    folder = tmp_path / "Match-hybrid-nouploads"
    folder.mkdir()
    (folder / "Match-hybrid-nouploads-R01.rec").write_bytes(b"fake")

    monkeypatch.setattr(
        replay_ingest.dissect_client, "parse_match", lambda f: _fake_dissect_match(match_id))
    monkeypatch.setattr(replay_ingest.dissect_client, "is_available", lambda: True)
    monkeypatch.setenv("R6DATA_REPLAY_UPLOADS", "off")

    def must_not_be_called(paths):
        raise AssertionError("upload_replay must not be called when uploads are off")
    monkeypatch.setattr(replay_ingest.live_client, "upload_replay", must_not_be_called)

    _cleanup_hybrid_rows(db_conn, folder.name, match_id)
    try:
        replay_ingest._ingest_full(db_conn, folder)
        cur = db_conn.cursor()
        cur.execute(
            "SELECT status, upload_attempts FROM ingested_replays WHERE folder_name = %s",
            (folder.name,))
        assert cur.fetchone() == ("local_only", 0)  # no attempt burned
    finally:
        _cleanup_hybrid_rows(db_conn, folder.name, match_id)


def test_ingest_full_both_paths_fail_records_failed(tmp_path, monkeypatch, db_conn):
    match_id = HYBRID_TEST_PREFIX + "bothfail"
    folder = tmp_path / "Match-hybrid-bothfail"
    folder.mkdir()
    (folder / "Match-hybrid-bothfail-R01.rec").write_bytes(b"fake")

    def dissect_boom(f):
        raise replay_ingest.dissect_client.DissectError("stale format")
    monkeypatch.setattr(replay_ingest.dissect_client, "parse_match", dissect_boom)
    monkeypatch.setattr(replay_ingest.dissect_client, "is_available", lambda: True)
    monkeypatch.setattr(
        replay_ingest.live_client, "upload_replay",
        lambda paths: {"match": {}, "rounds": []})  # malformed -> KeyError inside

    _cleanup_hybrid_rows(db_conn, folder.name, match_id)
    try:
        replay_ingest._ingest_full(db_conn, folder)
        cur = db_conn.cursor()
        cur.execute("SELECT status FROM ingested_replays WHERE folder_name = %s", (folder.name,))
        assert cur.fetchone() == ("failed",)
    finally:
        _cleanup_hybrid_rows(db_conn, folder.name, match_id)
```

- [ ] **Step 3: Run tests to verify they fail**

Run: `python -m pytest tests/test_dissect_ingest.py tests/test_replay_ingest.py -v`
Expected: new tests FAIL (`no attribute '_ingest_local'` etc.); updated old tests FAIL (`no attribute '_ingest_full'`).

- [ ] **Step 4: Implement**

In `agent/replay_ingest.py`: add `import dissect_client` next to `import live_client`. Then replace `_ingest_one_folder()` with:

```python
def uploads_enabled() -> bool:
    """Manual kill-switch for r6data replay uploads (set R6DATA_REPLAY_UPLOADS=off once
    the lifetime quota is exhausted -- the API's quota-error shape is unknown until we
    hit it, so detection stays manual for now)."""
    return os.getenv("R6DATA_REPLAY_UPLOADS", "on").lower() != "off"


def _record_status(cur, folder_name, status, match_id=None, upload_attempts=0):
    cur.execute(
        """
        INSERT INTO ingested_replays (folder_name, status, match_id, upload_attempts)
        VALUES (%s, %s, %s, %s)
        ON CONFLICT (folder_name) DO UPDATE
            SET status = EXCLUDED.status, match_id = EXCLUDED.match_id,
                upload_attempts = EXCLUDED.upload_attempts, processed_at = now()
        """,
        (folder_name, status, match_id, upload_attempts),
    )


def _delete_match_children(cur, match_id):
    cur.execute("DELETE FROM replay_engagements WHERE match_id = %s", (match_id,))
    cur.execute("DELETE FROM replay_operator_round_stats WHERE match_id = %s", (match_id,))


def _insert_round_rows(cur, match_id, round_number, stat_rows, engagement_rows):
    for row in stat_rows:
        cur.execute(
            """
            INSERT INTO replay_operator_round_stats
                (match_id, round_number, username, operator, side, shots_fired,
                 shots_hit, shot_accuracy_pct, kills, deaths, headshots)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (match_id, round_number, row["username"], row["operator"], row["side"],
             row["shots_fired"], row["shots_hit"], row["shot_accuracy_pct"],
             row["kills"], row["deaths"], row["headshots"]),
        )
    for eng in engagement_rows:
        cur.execute(
            """
            INSERT INTO replay_engagements
                (match_id, round_number, player_a, player_b, first_shooter, winner,
                 outcome, time_in_seconds, headshot, kill_sequence)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (match_id, round_number, eng["player_a"], eng["player_b"],
             eng["first_shooter"], eng["winner"], eng["outcome"],
             eng["time_in_seconds"], eng["headshot"], eng["kill_sequence"]),
        )


def _ingest_local(conn, folder: Path, upload_attempts_on_success: int) -> Optional[str]:
    """
    Parses one folder with the local dissect binary and persists dissect-sourced rows.
    Returns the match_id on success, None on failure (caller decides what failure
    means -- it is NOT recorded as 'failed' here, because the upload path may still
    succeed). upload_attempts_on_success: 0 for new matches (upload still pending),
    MAX_UPLOAD_ATTEMPTS for backlog (never uploaded -- the retry rule must skip them).
    """
    cur = conn.cursor()
    try:
        match_json = dissect_client.parse_match(folder)
        rounds = match_json["rounds"]
        if not rounds:
            return None
        header = rounds[0]
        match_id = header["matchID"]

        cur.execute(
            """
            INSERT INTO replay_matches (match_id, played_at, map, mode, rounds_count, source)
            VALUES (%s, %s, %s, %s, %s, 'dissect')
            ON CONFLICT (match_id) DO NOTHING
            """,
            (match_id, header["timestamp"], header["map"]["name"],
             header["gamemode"]["name"], len(rounds)),
        )
        # blue_score/orange_score stay NULL: dissect reports "YOUR TEAM"/"ENEMY TEAM"
        # with no defined mapping onto r6data's blue/orange convention.
        for round_number, round_json in enumerate(rounds):
            _insert_round_rows(
                cur, match_id, round_number,
                derive_local_round_stats(round_json),
                derive_local_engagements(round_json),
            )
        _record_status(cur, folder.name, "local_only", match_id, upload_attempts_on_success)
        conn.commit()
        return match_id
    except Exception:
        conn.rollback()
        return None


def _attempt_upload(conn, folder: Path) -> bool:
    """
    Uploads one folder to r6data. On success, r6data-derived rows REPLACE whatever is
    there (r6data data is a strict superset of dissect data). On failure, increments
    upload_attempts on the existing row (if any) and returns False -- never raises.
    """
    cur = conn.cursor()
    round_files = sorted(folder.glob("*.rec"))
    if not round_files:
        return False
    try:
        response = live_client.upload_replay(round_files)
        match_id = response["matchID"]
        match_meta = response["match"]
        cur.execute(
            """
            INSERT INTO replay_matches (match_id, played_at, map, mode, rounds_count,
                                        blue_score, orange_score, source)
            VALUES (%s, %s, %s, %s, %s, %s, %s, 'r6data')
            ON CONFLICT (match_id) DO UPDATE
                SET played_at = EXCLUDED.played_at, map = EXCLUDED.map,
                    mode = EXCLUDED.mode, rounds_count = EXCLUDED.rounds_count,
                    blue_score = EXCLUDED.blue_score, orange_score = EXCLUDED.orange_score,
                    source = 'r6data'
            """,
            (match_id, match_meta.get("started_at_utc"), match_meta.get("map"),
             match_meta.get("mode"), match_meta.get("rounds_count"),
             match_meta.get("blue_score"), match_meta.get("orange_score")),
        )
        _delete_match_children(cur, match_id)
        for round_number, round_data in enumerate(response["rounds"]):
            _insert_round_rows(
                cur, match_id, round_number,
                derive_operator_round_stats(round_data),
                derive_engagements(round_data),
            )
        _record_status(cur, folder.name, "success", match_id)
        conn.commit()
        return True
    except Exception:
        conn.rollback()
        cur.execute(
            "UPDATE ingested_replays SET upload_attempts = upload_attempts + 1, "
            "processed_at = now() WHERE folder_name = %s",
            (folder.name,),
        )
        conn.commit()
        return False


def _ingest_full(conn, folder: Path) -> None:
    """New-folder path: local parse first (quota-free), then the r6data upload while
    quota lasts. Any combination of outcomes resolves to a status; never raises."""
    local_match_id = None
    if dissect_client.is_available():
        local_match_id = _ingest_local(conn, folder, upload_attempts_on_success=0)

    uploaded = False
    if uploads_enabled():
        uploaded = _attempt_upload(conn, folder)

    if not uploaded and local_match_id is None:
        cur = conn.cursor()
        _record_status(cur, folder.name, "failed")
        conn.commit()
```

Note on `blue_score`/`orange_score`: the current `_ingest_one_folder` INSERT may already include these columns (added by recent work) — preserve whatever the current master version inserts; the code above shows them explicitly.

Then replace the plan-dispatch section of `sync_replays()` (keep its outer try/except and docstring contract):

```python
            cur.execute("SELECT COUNT(*) FROM ingested_replays")
            is_first_run = cur.fetchone()[0] == 0

            cur.execute("SELECT folder_name, status, upload_attempts FROM ingested_replays")
            records = {
                name: {"status": status, "upload_attempts": attempts}
                for name, status, attempts in cur.fetchall()
            }

            local_parsing = dissect_client.is_available()
            if not local_parsing:
                print("[local replay parsing unavailable: r6-dissect binary not built -- "
                      "run tools/build_dissect.ps1]")

            for item in plan_ingestion(folders, records, is_first_run):
                folder, action = item["folder"], item["action"]
                if action == "ingest_local":
                    if local_parsing:
                        _ingest_local(conn, folder,
                                      upload_attempts_on_success=MAX_UPLOAD_ATTEMPTS)
                    elif folder.name not in records:
                        # No parser and never uploaded: preserve the old first-run
                        # behavior so the folder isn't silently forgotten.
                        _record_status(cur, folder.name, "skipped_backlog")
                        conn.commit()
                elif action == "ingest_full":
                    if local_parsing:
                        _ingest_full(conn, folder)
                    elif uploads_enabled():
                        # Degraded mode: exactly today's upload-only path.
                        if not _attempt_upload(conn, folder):
                            _record_status(cur, folder.name, "failed")
                            conn.commit()
                elif action == "retry_upload" and uploads_enabled():
                    _attempt_upload(conn, folder)
```

- [ ] **Step 5: Run the full suite**

Run: `python -m pytest tests/ -v`
Expected: ALL pass (new hybrid tests, updated `_ingest_full` tests, everything pre-existing).

- [ ] **Step 6: Commit**

```bash
git add agent/replay_ingest.py tests/test_replay_ingest.py tests/test_dissect_ingest.py
git commit -m "feat: two-stage hybrid ingestion (local dissect + r6data upload)"
```

---

### Task 9: Quota-proof coaching signals

**Files:**
- Modify: `agent/replay_ingest.py` — constants (~line 24) and `get_coaching_signals()` (~line 295)
- Modify: `tests/test_dissect_ingest.py`

**Interfaces:**
- Consumes: `replay_engagements.time_in_seconds/headshot/kill_sequence`, `replay_operator_round_stats.headshots` (Tasks 2, 6, 8).
- Produces: `get_coaching_signals()` result gains keys `"headshot_rate"`, `"opening"`, `"trades"` (each `dict | None`). Existing keys unchanged — `agent.py` serializes the whole dict into the prompt, so no caller changes.

- [ ] **Step 1: Write failing tests**

Append to `tests/test_dissect_ingest.py` (reuses the `db_conn` fixture defined in this file):

```python
SIGNALS_USERNAME = "HybridSignalsUser"


def _insert_signal_fixture_match(conn, match_id, rounds):
    """rounds: list of engagement-row lists; also writes one round-stat row per round
    for SIGNALS_USERNAME so total_rounds/opening denominators line up."""
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO replay_matches (match_id, played_at, map, mode, rounds_count, source)
        VALUES (%s, '2026-07-01', 'Bank', 'QuickMatchBomb', %s, 'dissect')
        ON CONFLICT (match_id) DO NOTHING
        """,
        (match_id, len(rounds)),
    )
    for round_number, engagements in enumerate(rounds):
        user_kills = sum(1 for e in engagements if e[0] == SIGNALS_USERNAME)
        user_headshots = sum(1 for e in engagements if e[0] == SIGNALS_USERNAME and e[4])
        user_deaths = sum(1 for e in engagements if e[1] == SIGNALS_USERNAME)
        cur.execute(
            """
            INSERT INTO replay_operator_round_stats
                (match_id, round_number, username, operator, side, shots_fired, shots_hit,
                 shot_accuracy_pct, kills, deaths, headshots)
            VALUES (%s, %s, %s, 'Ash', 'Attacker', NULL, NULL, NULL, %s, %s, %s)
            """,
            (match_id, round_number, SIGNALS_USERNAME, user_kills, user_deaths, user_headshots),
        )
        for seq, (killer, victim, time_secs, _outcome_unused, headshot) in enumerate(engagements):
            cur.execute(
                """
                INSERT INTO replay_engagements
                    (match_id, round_number, player_a, player_b, first_shooter, winner,
                     outcome, time_in_seconds, headshot, kill_sequence)
                VALUES (%s, %s, %s, %s, NULL, %s, NULL, %s, %s, %s)
                """,
                (match_id, round_number, killer, victim, killer, time_secs, headshot, seq),
            )
    conn.commit()


def _cleanup_signal_rows(conn, match_ids):
    cur = conn.cursor()
    cur.execute("DELETE FROM replay_engagements WHERE match_id = ANY(%s)", (match_ids,))
    cur.execute("DELETE FROM replay_operator_round_stats WHERE match_id = ANY(%s)", (match_ids,))
    cur.execute("DELETE FROM replay_matches WHERE match_id = ANY(%s)", (match_ids,))
    conn.commit()


def test_new_signals_full_happy_path(db_conn, monkeypatch):
    # The user only has 3 deaths here; drop the per-bucket trade gate so the trades
    # dict is asserted rather than gated to None (the gate itself is covered by
    # test_new_signals_absent_when_no_kill_sequence_data and the r6data-era tests).
    monkeypatch.setattr(replay_ingest, "MIN_ENGAGEMENTS_FOR_WIN_RATE", 3)

    # 12 rounds across 2 matches (>= MIN_COACHING_ROUNDS). Engagement tuple format:
    # (killer, victim, time_in_seconds, unused, headshot). Dissect countdown clock:
    # larger time = earlier. Per round:
    #   - USER gets the opening kill (seq 0) in rounds 0-2 of match A (3 opening kills)
    #   - USER is the opening DEATH in round 3 of match A
    #   - USER's kill at t=100 is answered at t=95 (killer dies within 5s -> traded)
    #     in rounds 0-1 of match A; his round-2 kill (t=100, next event t=60) is not.
    match_a = [
        [(SIGNALS_USERNAME, "Enemy1", 120, None, True),  ("Enemy2", "Mate1", 110, None, False),
         (SIGNALS_USERNAME, "Enemy3", 100, None, False), ("Enemy4", SIGNALS_USERNAME, 95, None, False)],
        [(SIGNALS_USERNAME, "Enemy1", 130, None, True),  (SIGNALS_USERNAME, "Enemy2", 100, None, False),
         ("Enemy3", SIGNALS_USERNAME, 95, None, False)],
        [(SIGNALS_USERNAME, "Enemy1", 140, None, False), (SIGNALS_USERNAME, "Enemy2", 100, None, True),
         ("Enemy3", SIGNALS_USERNAME, 60, None, False)],
        [("Enemy1", SIGNALS_USERNAME, 150, None, False)],
        [], [],
    ]
    # Match B needs at least one kill: the opening denominator only counts rounds from
    # matches that HAVE kill_sequence data (per-match EXISTS), so an all-quiet match
    # would be excluded entirely and the denominator would be 6, not 12. The enemy-only
    # kill doesn't touch any user bucket.
    match_b = [[("Enemy9", "Enemy8", 100, None, False)], [], [], [], [], []]
    try:
        _insert_signal_fixture_match(db_conn, "hybrid-signals-a", match_a)
        _insert_signal_fixture_match(db_conn, "hybrid-signals-b", match_b)

        result = replay_ingest.get_coaching_signals(SIGNALS_USERNAME)

        assert result is not None
        # Headshot rate: 6 kills, 3 headshots -> 50%. Below MIN_KILLS_FOR_HEADSHOT_RATE
        # (10) -> None. Verify gate first, then the computed shape via the gate override
        # test below.
        assert result["headshot_rate"] is None

        # Opening: 12 rounds total, but only rounds with a kill have a seq-0 row;
        # rounds 0-3 of match A have kills. USER opening kills rounds 0,1,2 -> 3;
        # opening death round 3 -> 1. Rates over ALL 12 rounds.
        assert result["opening"] == {
            "kill_rate": 25.0, "death_rate": 8.33, "rounds": 12,
        }

        # Trades (window 10s, absolute delta):
        # USER deaths: r0 t=95 (prev USER kill t=100 -- his own kill doesn't trade his
        #   death; no one kills Enemy4 after -> NOT traded), r1 t=95 (Enemy3 never dies
        #   -> NOT traded), r3 t=150 (no other kills -> NOT traded). 0/3 traded.
        # USER kills answered within 10s: r0 kill t=100 -> USER dies t=95 (delta 5,
        #   traded), r1 kill t=100 -> USER dies t=95 (delta 5, traded), r2 kill t=100
        #   -> USER dies t=60 (delta 40, not traded). Openers (120/130/140) untraded.
        # kills bucket: 6 kills, 2 traded -> 33.33%.
        assert result["trades"] == {
            "deaths_traded_pct": 0.0, "deaths": 3,
            "kills_traded_pct": 33.33, "kills": 6,
        }
    finally:
        _cleanup_signal_rows(db_conn, ["hybrid-signals-a", "hybrid-signals-b"])


def test_headshot_rate_present_above_minimum_kills(db_conn, monkeypatch):
    monkeypatch.setattr(replay_ingest, "MIN_KILLS_FOR_HEADSHOT_RATE", 3)
    match = [
        [(SIGNALS_USERNAME, "Enemy1", 120, None, True),
         (SIGNALS_USERNAME, "Enemy2", 110, None, True),
         (SIGNALS_USERNAME, "Enemy3", 100, None, False)],
    ] + [[] for _ in range(9)]
    try:
        _insert_signal_fixture_match(db_conn, "hybrid-signals-hs", match)
        result = replay_ingest.get_coaching_signals(SIGNALS_USERNAME)
        assert result["headshot_rate"] == {"overall": 66.67, "kills": 3}
    finally:
        _cleanup_signal_rows(db_conn, ["hybrid-signals-hs"])


def test_new_signals_absent_when_no_kill_sequence_data(db_conn):
    # Pre-migration rows (kill_sequence NULL everywhere) must yield None for the new
    # signals rather than nonsense -- and existing signals must be unaffected.
    match_id = "hybrid-signals-legacy"
    cur = db_conn.cursor()
    try:
        cur.execute(
            "INSERT INTO replay_matches (match_id, played_at, map, mode, rounds_count) "
            "VALUES (%s, '2026-07-01', 'Bank', 'QuickMatchBomb', 1) ON CONFLICT DO NOTHING",
            (match_id,))
        for i in range(10):
            cur.execute(
                """
                INSERT INTO replay_operator_round_stats
                    (match_id, round_number, username, operator, side, shots_fired,
                     shots_hit, shot_accuracy_pct, kills, deaths)
                VALUES (%s, %s, %s, 'Ash', 'Attacker', 10, 5, 50.0, 1, 0)
                """,
                (match_id, i, "LegacyOnlyUser"))
        db_conn.commit()

        result = replay_ingest.get_coaching_signals("LegacyOnlyUser")
        assert result is not None
        assert result["opening"] is None
        assert result["trades"] is None
        assert result["headshot_rate"] is None   # headshots column NULL on legacy rows
        assert result["shot_accuracy"]["Attacker"]["average"] == 50.0
    finally:
        _cleanup_signal_rows(db_conn, [match_id])
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_dissect_ingest.py -k signals -v`
Expected: FAIL with `KeyError: 'headshot_rate'` (existing `get_coaching_signals` lacks the new keys).

- [ ] **Step 3: Implement**

Add constants beside the existing ones:

```python
TRADE_WINDOW_SECS = 10.0
MIN_KILLS_FOR_HEADSHOT_RATE = 10
MIN_ROUNDS_FOR_OPENING = MIN_COACHING_ROUNDS  # same bar as the overall gate
```

Inside `get_coaching_signals()`, before the final `return`, add the three computations, and add the three keys to the returned dict:

```python
            # --- headshot rate (quota-proof: both sources fill headshots) ---
            cur.execute(
                """
                SELECT COALESCE(SUM(kills), 0), COALESCE(SUM(headshots), 0)
                FROM replay_operator_round_stats
                WHERE LOWER(username) = LOWER(%s) AND headshots IS NOT NULL
                """,
                (username,),
            )
            hs_kills, hs_headshots = cur.fetchone()
            headshot_rate = None
            if hs_kills >= MIN_KILLS_FOR_HEADSHOT_RATE:
                headshot_rate = {
                    "overall": round(hs_headshots / hs_kills * 100, 2),
                    "kills": int(hs_kills),
                }

            # --- opening kills / deaths (kill_sequence = 0 is the round's first kill;
            #     matches without kill_sequence data (pre-migration) are excluded from
            #     numerator AND denominator) ---
            cur.execute(
                """
                SELECT COUNT(*) FROM replay_operator_round_stats ror
                WHERE LOWER(ror.username) = LOWER(%s)
                  AND EXISTS (SELECT 1 FROM replay_engagements re
                              WHERE re.match_id = ror.match_id
                                AND re.kill_sequence IS NOT NULL)
                """,
                (username,),
            )
            sequenced_rounds = cur.fetchone()[0]
            opening = None
            if sequenced_rounds >= MIN_ROUNDS_FOR_OPENING:
                cur.execute(
                    """
                    SELECT
                        COUNT(*) FILTER (WHERE LOWER(player_a) = LOWER(%s)),
                        COUNT(*) FILTER (WHERE LOWER(player_b) = LOWER(%s))
                    FROM replay_engagements
                    WHERE kill_sequence = 0
                      AND (LOWER(player_a) = LOWER(%s) OR LOWER(player_b) = LOWER(%s))
                    """,
                    (username, username, username, username),
                )
                opening_kills, opening_deaths = cur.fetchone()
                opening = {
                    "kill_rate": round(opening_kills / sequenced_rounds * 100, 2),
                    "death_rate": round(opening_deaths / sequenced_rounds * 100, 2),
                    "rounds": sequenced_rounds,
                }

            # --- trades (absolute time delta works on both clock conventions: a dead
            #     player can't get a later kill, so |delta| only matches real trades) ---
            cur.execute(
                """
                SELECT e.match_id, e.round_number, e.player_a, e.player_b, e.time_in_seconds
                FROM replay_engagements e
                WHERE e.time_in_seconds IS NOT NULL
                  AND e.match_id IN (
                      SELECT DISTINCT match_id FROM replay_engagements
                      WHERE LOWER(player_a) = LOWER(%s) OR LOWER(player_b) = LOWER(%s))
                """,
                (username, username),
            )
            all_kills = cur.fetchall()
            by_round: Dict[tuple, list] = {}
            for m_id, rnd, killer, victim, t in all_kills:
                by_round.setdefault((m_id, rnd), []).append((killer, victim, float(t)))

            def _died_within_window(round_kills, player, kill_time):
                return any(
                    victim is not None and victim.lower() == player.lower()
                    and abs(t - kill_time) <= TRADE_WINDOW_SECS
                    for _, victim, t in round_kills
                )

            deaths_total = deaths_traded = kills_total = kills_answered = 0
            for round_kills in by_round.values():
                for killer, victim, t in round_kills:
                    if victim.lower() == username.lower():
                        deaths_total += 1
                        if _died_within_window(round_kills, killer, t):
                            deaths_traded += 1
                    if killer.lower() == username.lower():
                        kills_total += 1
                        if _died_within_window(round_kills, username, t):
                            kills_answered += 1

            trades = None
            if (deaths_total >= MIN_ENGAGEMENTS_FOR_WIN_RATE
                    and kills_total >= MIN_ENGAGEMENTS_FOR_WIN_RATE):
                trades = {
                    "deaths_traded_pct": round(deaths_traded / deaths_total * 100, 2),
                    "deaths": deaths_total,
                    "kills_traded_pct": round(kills_answered / kills_total * 100, 2),
                    "kills": kills_total,
                }
```

and extend the return dict:

```python
                "headshot_rate": headshot_rate,
                "opening": opening,
                "trades": trades,
```

Careful with the trades edge visible in the happy-path test: the user's own death row (`victim == user`) must not mark the user's kill as "answered" unless the *user* actually died within the window of *that kill's* time — the code above checks `_died_within_window(round_kills, username, t)` against the user's death rows, which naturally includes it. Walk through the test's expected numbers before running.

- [ ] **Step 4: Run the full suite**

Run: `python -m pytest tests/ -v`
Expected: ALL pass, including every pre-existing `get_coaching_signals` test (the new keys are additive; `None` when gated).

- [ ] **Step 5: Commit**

```bash
git add agent/replay_ingest.py tests/test_dissect_ingest.py
git commit -m "feat: quota-proof coaching signals (headshot rate, opening, trades)"
```

---

### Task 10: Config, docs, changelog

**Files:**
- Modify: `.env.example`
- Modify: `README.md`
- Modify: `CHANGELOG.md`

- [ ] **Step 1: Env vars**

Append to `.env.example`:

```
# Local replay parsing (hybrid ingestion). Defaults shown; both optional.
# R6_DISSECT_PATH=tools/r6-dissect.exe
# Set to off once the r6data lifetime upload quota is exhausted.
# R6DATA_REPLAY_UPLOADS=on
```

- [ ] **Step 2: README attribution + pipeline note**

In `README.md`, in the section that describes replay ingestion (or the credits/attribution section next to the Kaggle CC BY-SA note), add:

```markdown
Local replay parsing uses a patched build of [r6-dissect](https://github.com/redraskal/r6-dissect)
(MIT License, © Benjamin Ryan) — see `tools/build_dissect.ps1`. Matches are parsed
locally for kill-feed data (quota-free), and additionally uploaded to r6data for
shot-level analysis while the lifetime upload quota lasts.
```

- [ ] **Step 3: CHANGELOG entry**

Add a section to `CHANGELOG.md` following its existing format, covering: hybrid ingestion motivation (r6data ~50-upload lifetime cap), the spike numbers (5/30 stock → expected ~29/30 patched), what data each source provides, the new signals, and the clock-semantics finding (r6data elapsed vs dissect countdown).

- [ ] **Step 4: Commit**

```bash
git add .env.example README.md CHANGELOG.md
git commit -m "docs: hybrid replay ingestion config, attribution, changelog"
```

---

### Task 11: End-to-end smoke against real data

**Files:** none created — verification only. Requires the built exe (Task 1) and migrated DB (Task 2).

- [ ] **Step 1: Full test suite**

Run: `python -m pytest tests/ -v`
Expected: all pass.

- [ ] **Step 2: Real backlog ingestion, uploads OFF**

This runs the actual feature against the real replay folder — with uploads disabled so NO quota is spent. It genuinely mutates `ingested_replays` (backlog → `local_only`), which is the intended production behavior.

```powershell
$env:R6DATA_REPLAY_UPLOADS = "off"
python -c "import sys; sys.path.insert(0, 'agent'); import os; from dotenv import load_dotenv; load_dotenv(); import replay_ingest; replay_ingest.sync_replays(os.getenv('R6_REPLAY_DIR'))"
```

Expected: completes without raising; prints nothing alarming (a `[replay ingestion skipped: ...]` line means failure — investigate).

- [ ] **Step 3: Verify the data landed**

Run:

```powershell
psql "postgresql://localhost/siege_coach" -c "SELECT source, count(*) FROM replay_matches GROUP BY source;" -c "SELECT status, count(*) FROM ingested_replays GROUP BY status;" -c "SELECT count(*) FROM replay_operator_round_stats WHERE shots_fired IS NULL;"
```

Expected: `dissect` matches appear (roughly the number of parseable backlog folders); `local_only` rows in `ingested_replays`; dissect-sourced round rows with NULL `shots_fired`. Roughly 1 folder may end up `failed` (the known deep-parse failure) — acceptable.

- [ ] **Step 4: Coaching signals sanity check**

```powershell
python -c "import sys; sys.path.insert(0, 'agent'); import os, json; from dotenv import load_dotenv; load_dotenv(); import replay_ingest; print(json.dumps(replay_ingest.get_coaching_signals(os.getenv('R6_USERNAME', 'YOUR-UPLAY-NAME')), indent=2))"
```

(Substitute the user's actual in-game username if `R6_USERNAME` isn't set.) Expected: JSON with `headshot_rate`/`opening`/`trades` populated or cleanly `None` — never an exception.

- [ ] **Step 5: Invoke the project verification skill**

Use superpowers:verification-before-completion before declaring the feature done, then the eval skill if an eval run is part of the merge bar per CLAUDE.md.
