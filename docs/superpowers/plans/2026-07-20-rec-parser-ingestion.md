# r6-rec-parser Ingestion Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace r6data's replay-upload endpoint with local, quota-free r6-rec-parser ingestion
for match/round/kill/weapon/engagement data, and make stale/legacy rows self-heal via a
parser-version-mismatch backfill trigger.

**Architecture:** In-process import of r6-rec-parser (editable local dependency) through a new
single-door client (`rec_parser_client.py`), feeding new pure derivation functions
(`derive_local_round_stats`/`derive_local_engagements`) that mirror the existing r6data-sourced
functions' output shape exactly, so every downstream consumer (coaching signals, Impact Score,
match history/detail, `replay_match_player_summary`) needs zero changes.

**Tech Stack:** Python 3.14 (both repos), psycopg2, pytest. r6-rec-parser installed as
`pip install -e ../r6-rec-parser`.

## Global Constraints

- Design spec: `docs/superpowers/specs/2026-07-20-rec-parser-ingestion-design.md` — every task
  below implements a piece of it; consult it for the "why" behind any step.
- Full replacement, not hybrid: r6data's replay-upload is no longer called for new/backfilled
  matches. r6data's *other* API functions (`fetch_stats`, `fetch_account_info`, etc. in
  `r6data_client.py`) are untouched.
- r6-rec-parser's kill/round-outcome data (`matchFeedback`) is 100%-eval-parity trusted; its
  per-hit/per-shot shooter attribution (`hits[]`/`shots[].shooter`) carries known limitations
  (r6-rec-parser issues #4/#6) — `None` or, rarely, wrong. Never derive kills/deaths from
  `hits[]`/`shots[]`; always from `matchFeedback`.
- **r6-rec-parser's `timeInSeconds`/`timeSecs` fields are a COUNTDOWN clock** (decreases as the
  round progresses) — opposite of r6data's elapsed/count-up convention. Every task touching
  time comparisons must get the direction right; see Task 6 for the worked-through math.
- Every new/changed pure function gets a docstring in the existing codebase's style (see
  `derive_operator_round_stats`/`derive_engagements` for precedent) and a matching test.
- Run all Siege Coach commands via `venv\Scripts\python` (see CLAUDE.md).
- Never commit real `.env` values or the `Saved Border Match/` replay folder (now gitignored).
- Branch: this plan continues on `rec-parser-ingestion-design` (already has the approved spec
  committed) — do not create a new branch.

---

### Task 1: Add r6-rec-parser as an editable dependency

**Files:**
- Modify: `requirements.txt`
- Modify: `pyproject.toml`

**Interfaces:**
- Produces: `recparser` importable from Siege Coach's venv (`from recparser.match import
  parse_match`, `from recparser import PARSER_VERSION`).

- [ ] **Step 1: Add the editable dependency line**

Edit `requirements.txt`, add at the end:

```
-e ../r6-rec-parser
```

- [ ] **Step 2: Bump the Python floor to match reality**

Edit `pyproject.toml`, change:

```toml
requires-python = ">=3.10"
```

to:

```toml
requires-python = ">=3.14"
```

Add a one-line comment above it: `# r6-rec-parser (editable dep) needs 3.14+ for stdlib compression.zstd`

- [ ] **Step 3: Install and verify**

Run: `venv\Scripts\python -m pip install -r requirements.txt`
Expected: installs `r6-rec-parser` in editable mode, no errors.

Run: `venv\Scripts\python -c "from recparser.match import parse_match; from recparser import PARSER_VERSION; print(PARSER_VERSION)"`
Expected: prints `0.2.0` (or whatever the current r6-rec-parser version is), no import errors.

- [ ] **Step 4: Commit**

```bash
git add requirements.txt pyproject.toml
git commit -m "build: add r6-rec-parser as an editable local dependency"
```

---

### Task 2: `rec_parser_client.py` — the single-door wrapper

**Files:**
- Create: `siege_coach_backend/clients/rec_parser_client.py`
- Test: `tests/clients/test_rec_parser_client.py`

**Interfaces:**
- Consumes: `recparser.match.parse_match(folder, strict=False) -> dict` (from Task 1's dependency).
- Produces: `parse_match_local(folder: Path) -> dict` (raises `RecParserError`),
  `RecParserError(Exception)`, `current_parser_version() -> str`.

- [ ] **Step 1: Write the failing tests**

Create `tests/clients/test_rec_parser_client.py`:

```python
import os
from pathlib import Path
from unittest.mock import patch

import pytest

from siege_coach_backend.clients.rec_parser_client import (
    RecParserError, current_parser_version, parse_match_local,
)

BORDER = Path(os.environ.get(
    "REC_SAMPLE_BORDER",
    r"C:\Users\mnm04\Desktop\Siege Coach\Saved Border Match"
    r"\Match-2026-07-11_19-40-20-14148",
))


def test_current_parser_version_returns_a_string():
    assert isinstance(current_parser_version(), str)
    assert current_parser_version()


def test_parse_match_local_raises_recparsererror_on_missing_folder(tmp_path):
    with pytest.raises(RecParserError):
        parse_match_local(tmp_path / "does-not-exist")


def test_parse_match_local_raises_recparsererror_on_empty_folder(tmp_path):
    with pytest.raises(RecParserError):
        parse_match_local(tmp_path)


def test_parse_match_local_wraps_import_error(tmp_path):
    with patch(
        "siege_coach_backend.clients.rec_parser_client.parse_match",
        side_effect=ImportError("no recparser"),
    ):
        with pytest.raises(RecParserError):
            parse_match_local(tmp_path)


@pytest.mark.skipif(not BORDER.exists(), reason="real Border sample not present")
def test_parse_match_local_real_folder():
    d = parse_match_local(BORDER)
    assert d["matchID"] == "a3e58861-8764-4cd9-a9e3-5740ebe2ac1c"
    assert len(d["rounds"]) == 3
    assert d["parserVersion"] == current_parser_version()
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `venv\Scripts\python -m pytest tests/clients/test_rec_parser_client.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'siege_coach_backend.clients.rec_parser_client'`

- [ ] **Step 3: Write the implementation**

Create `siege_coach_backend/clients/rec_parser_client.py`:

```python
"""Single door for r6-rec-parser (issue #66/Phase 4). The only place in this codebase that
imports recparser directly -- everything downstream (derive_local_round_stats,
derive_local_engagements, the ingestion loop) only ever talks to parse_match_local(). Mirrors
r6data_client.py's role for the HTTP API and anthropic_client.py's for LLM calls."""
import logging
from pathlib import Path

from recparser import PARSER_VERSION
from recparser.errors import StreamError
from recparser.match import parse_match

logger = logging.getLogger(__name__)


class RecParserError(Exception):
    """Raised for any r6-rec-parser failure (missing/empty folder, decode error, or the
    dependency not being importable at all) -- callers never see recparser's own exception
    types directly."""


def current_parser_version() -> str:
    return PARSER_VERSION


def parse_match_local(folder: Path) -> dict:
    """Parses one match folder with r6-rec-parser in lenient mode (strict=False) -- a
    per-round decode issue is recorded in that round's "_errors" list rather than aborting
    the whole match. Raises RecParserError on anything that prevents getting usable data at
    all: missing folder, no .rec files, or a hard parse failure."""
    try:
        return parse_match(folder, strict=False)
    except (StreamError, FileNotFoundError, ValueError) as e:
        raise RecParserError(f"r6-rec-parser failed for {folder}: {e}") from e
    except ImportError as e:
        raise RecParserError(f"r6-rec-parser is not installed/importable: {e}") from e
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `venv\Scripts\python -m pytest tests/clients/test_rec_parser_client.py -v`
Expected: PASS (5 passed, or 4 passed + 1 skipped if the real Border folder is absent)

- [ ] **Step 5: Commit**

```bash
git add siege_coach_backend/clients/rec_parser_client.py tests/clients/test_rec_parser_client.py
git commit -m "feat: rec_parser_client.py single-door wrapper for r6-rec-parser"
```

---

### Task 3: Schema migration

**Files:**
- Modify: `db/schema.sql` (append at end, matching the file's re-runnable `ALTER TABLE ... ADD
  COLUMN IF NOT EXISTS` idiom)
- Test: `tests/db/test_schema.py` (create if it doesn't exist; check first)

**Interfaces:**
- Produces: `replay_matches.source TEXT NOT NULL DEFAULT 'r6data'`,
  `replay_engagements.time_in_seconds NUMERIC`, `replay_engagements.kill_sequence INTEGER`.

- [ ] **Step 1: Check for an existing schema test file**

Run: `venv\Scripts\python -c "import os; print(os.path.exists('tests/db/test_schema.py'))"`

If `True`, read it first and add to it in Step 3 instead of creating a new file — match its
existing style (likely connects to a test DB and asserts `information_schema.columns`).

- [ ] **Step 2: Append the schema changes**

Edit `db/schema.sql`, append at the end of the file:

```sql
-- Issue #66 (r6-rec-parser ingestion): distinguishes which parser produced a match's rows.
-- parser_version alone is ambiguous between the two systems' version strings (r6data's are
-- like "r6-parser-1.0.0", r6-rec-parser's is bare "0.2.0") -- this column is explicit instead
-- of inferring source from string shape.
ALTER TABLE replay_matches ADD COLUMN IF NOT EXISTS source TEXT NOT NULL DEFAULT 'r6data';

-- Issue #66: kill timing/ordering for #60's future killfeed, and useful now for ordering.
-- CLOCK CAVEAT: r6-rec-parser's time_in_seconds is the countdown clock (matches r6-dissect);
-- r6data's is elapsed/count-up. Cross-source ordering must use kill_sequence, not raw time
-- deltas -- the two sources' time_in_seconds values are not directly comparable.
ALTER TABLE replay_engagements ADD COLUMN IF NOT EXISTS time_in_seconds NUMERIC;
ALTER TABLE replay_engagements ADD COLUMN IF NOT EXISTS kill_sequence INTEGER;
```

- [ ] **Step 3: Write a schema test**

If `tests/db/test_schema.py` exists, add these test functions to it (matching its existing
connection/style). If it doesn't exist, create it:

```python
"""Schema smoke tests: columns this codebase depends on actually exist after db/schema.sql
runs. Connects to the real test DB (DATABASE_URL) -- run db/schema.sql against it first if
these fail with "column does not exist"."""
from siege_coach_backend.data.connection import get_conn


def _column_exists(table: str, column: str) -> bool:
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT 1 FROM information_schema.columns WHERE table_name = %s AND column_name = %s",
            (table, column),
        )
        return cur.fetchone() is not None
    finally:
        conn.close()


def test_replay_matches_has_source_column():
    assert _column_exists("replay_matches", "source")


def test_replay_engagements_has_time_in_seconds_column():
    assert _column_exists("replay_engagements", "time_in_seconds")


def test_replay_engagements_has_kill_sequence_column():
    assert _column_exists("replay_engagements", "kill_sequence")
```

- [ ] **Step 4: Apply the schema and run the test**

Run: `venv\Scripts\python -c "from siege_coach_backend.data.connection import get_conn; c = get_conn(); cur = c.cursor(); cur.execute(open('db/schema.sql').read()); c.commit()"`
Expected: no errors.

Run: `venv\Scripts\python -m pytest tests/db/test_schema.py -v`
Expected: PASS (3 passed, plus any pre-existing tests in that file)

- [ ] **Step 5: Commit**

```bash
git add db/schema.sql tests/db/test_schema.py
git commit -m "feat: schema for r6-rec-parser ingestion (source, engagement timing columns)"
```

---

### Task 4: `derive_local_round_stats()` — kills, deaths, telemetry guard

**Files:**
- Modify: `siege_coach_backend/data/replay_ingest.py`
- Test: `tests/data/test_replay_ingest.py`

**Interfaces:**
- Produces: `derive_local_round_stats(round_json: dict) -> List[dict]` (partial — this task
  covers `username`/`kills`/`deaths`/`shots_fired`/`shots_hit`/`shot_accuracy_pct`/
  `headshots`/`headshot_pct`; Task 5 adds `operator`/`side`/`primary_weapon`/`secondary_weapon`/
  `is_clutch` to the same function).
- Consumes: r6-rec-parser's round dict shape — `matchFeedback` (list of
  `{"type": {"name": "Kill"|..., "id": int}, "username"?: str, "target"?: str,
  "headshot"?: bool, "time": str, "timeInSeconds": float}`), `hits` (list of
  `{"shooter": str|None, "victim": str, "timeSecs": float, "headshot": bool, "isKill": bool,
  ...}`), `shots` (list of `{"shooter": str|None, "shooterUnknownReason": str|None,
  "timeSecs": float, "hit": {...}|None}`).

- [ ] **Step 1: Write the failing tests**

Add to `tests/data/test_replay_ingest.py` (near the existing `derive_operator_round_stats`
tests, following the same hand-built-dict style as `ZERO_SHOTS_ROUND`):

```python
# --- derive_local_round_stats (issue #66: r6-rec-parser ingestion) ---------------------------

def _kill_event(username, target, time_in_seconds, headshot=False):
    return {"type": {"name": "Kill", "id": 0}, "username": username, "target": target,
            "headshot": headshot, "time": "0:00", "timeInSeconds": time_in_seconds}


def _shot(shooter, time_secs, hit=None):
    return {"shooter": shooter, "shooterUnknownReason": None if shooter else "no_kill_anchor",
            "timeSecs": time_secs, "hit": hit}


def _hit(shooter, victim, time_secs, headshot=False, is_kill=False):
    return {"shooter": shooter, "victim": victim, "timeSecs": time_secs,
            "hpBefore": 100.0, "hpAfter": 0.0 if is_kill else 76.0, "maxHp": 100.0,
            "damage": 24.0, "headshot": headshot, "isKill": is_kill,
            "shooterUnknownReason": None}


LOCAL_ROUND_BASIC = {
    "players": [
        {"username": "alice", "teamIndex": 0, "operator": {"name": "Ash", "id": 1}},
        {"username": "bob", "teamIndex": 1, "operator": {"name": "Rook", "id": 2}},
    ],
    "teams": [
        {"name": "YOUR TEAM", "startingScore": 0, "score": 1, "won": True, "role": "Attack"},
        {"name": "ENEMY TEAM", "startingScore": 1, "score": 0, "won": False, "role": "Defense"},
    ],
    "matchFeedback": [_kill_event("alice", "bob", 140.0, headshot=True)],
    "hits": [_hit("alice", "bob", 140.0, headshot=True, is_kill=True)],
    "shots": [_shot("alice", 141.0), _shot("alice", 140.0, hit={"victim": "bob", "damage": 24.0, "isKill": True})],
    "loadouts": [
        {"username": "alice", "operator": {"name": "Ash", "id": 1},
         "primaryWeapon": "R4-C", "secondaryWeapon": "M45 MEUSOC", "gadgets": []},
        {"username": "bob", "operator": {"name": "Rook", "id": 2},
         "primaryWeapon": "MP5", "secondaryWeapon": "P9", "gadgets": []},
    ],
}


def test_derive_local_round_stats_kills_deaths_from_matchfeedback():
    rows = replay_ingest.derive_local_round_stats(LOCAL_ROUND_BASIC)
    by_username = {r["username"]: r for r in rows}
    assert by_username["alice"]["kills"] == 1
    assert by_username["alice"]["deaths"] == 0
    assert by_username["bob"]["kills"] == 0
    assert by_username["bob"]["deaths"] == 1


def test_derive_local_round_stats_shots_and_accuracy():
    rows = replay_ingest.derive_local_round_stats(LOCAL_ROUND_BASIC)
    alice = {r["username"]: r for r in rows}["alice"]
    assert alice["shots_fired"] == 2
    assert alice["shots_hit"] == 1
    assert alice["shot_accuracy_pct"] == 50.0
    assert alice["headshots"] == 1
    assert alice["headshot_pct"] == 100.0


def test_derive_local_round_stats_telemetry_missing_guard():
    # bob's killer (alice) has real shots/hits, but bob himself never fires -- this is the
    # ordinary "genuinely fired nothing" case, not telemetry-missing. To test the guard we
    # need a player with a KILL (from matchFeedback) but zero shots[] entries attributed to
    # them by name -- the r6-rec-parser no_kill_anchor case (issue #4).
    round_json = {
        **LOCAL_ROUND_BASIC,
        "matchFeedback": [_kill_event("bob", "alice", 140.0)],
        "shots": [_shot(None, 140.0)],  # bob's shot exists but has no attributed shooter
        "hits": [],
    }
    rows = replay_ingest.derive_local_round_stats(round_json)
    bob = {r["username"]: r for r in rows}["bob"]
    assert bob["kills"] == 1
    assert bob["shots_fired"] is None
    assert bob["shots_hit"] is None
    assert bob["shot_accuracy_pct"] is None
    assert bob["headshots"] is None
    assert bob["headshot_pct"] is None


def test_derive_local_round_stats_zero_shots_without_kills_stays_zero():
    round_json = {**LOCAL_ROUND_BASIC, "matchFeedback": [], "shots": [], "hits": []}
    rows = replay_ingest.derive_local_round_stats(round_json)
    alice = {r["username"]: r for r in rows}["alice"]
    assert alice["shots_fired"] == 0
    assert alice["shots_hit"] == 0
    assert alice["shot_accuracy_pct"] is None
    assert alice["headshots"] == 0
    assert alice["headshot_pct"] is None
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `venv\Scripts\python -m pytest tests/data/test_replay_ingest.py -k local_round_stats -v`
Expected: FAIL with `AttributeError: module 'siege_coach_backend.data.replay_ingest' has no attribute 'derive_local_round_stats'`

- [ ] **Step 3: Write the minimal implementation**

Add to `siege_coach_backend/data/replay_ingest.py`, after the existing
`derive_operator_round_stats` function (do not modify that function):

```python
SIDE_BY_TEAM_ROLE = {"Attack": "Attacker", "Defense": "Defender"}


def derive_local_round_stats(round_json: dict) -> List[dict]:
    """
    Issue #66 (r6-rec-parser ingestion). Given one round's r6-rec-parser dict (matchFeedback,
    hits, shots, loadouts, players, teams all required), returns one row per player, the SAME
    shape as derive_operator_round_stats(): {"username", "operator", "side", "shots_fired",
    "shots_hit", "shot_accuracy_pct", "kills", "deaths", "headshots", "headshot_pct",
    "primary_weapon", "secondary_weapon", "is_clutch"}.

    Kills/deaths come from matchFeedback Kill events (r6-rec-parser's 100%-eval-parity kill
    feed, independently decoded and validated against r6-dissect) -- NEVER from hits[]/shots[],
    whose "shooter" field can be None (r6-rec-parser issue #4, no kill anchor that match) or,
    rarely, wrong in a cross-firefight edge case (issue #6). Neither issue touches
    matchFeedback.

    shots_fired/shots_hit/headshots come from shots[]/hits[] by shooter username, with the same
    telemetry-missing-vs-genuinely-zero guard as derive_operator_round_stats: a player with
    >=1 kill (from matchFeedback) but zero shots ever attributed to them by name gets an
    unknown accuracy family (None), not a false zero. Here that's r6-rec-parser's
    no_kill_anchor case surfacing, not literally-missing data -- same NULL convention either
    way, so no consumer-visible difference.

    primary_weapon/secondary_weapon come straight from loadouts[] as-is (no name
    normalization -- see the design spec's weapon-name casing caveat).
    """
    match_feedback = round_json["matchFeedback"]
    kills = [u for u in match_feedback if u["type"]["name"] == "Kill"]
    kills_by_name = Counter(u["username"] for u in kills if u.get("username"))
    deaths_by_name = Counter(u["target"] for u in kills if u.get("target"))

    shots_fired = Counter(s["shooter"] for s in round_json["shots"] if s["shooter"])
    distinct_hits = {
        (h["shooter"], h["victim"], h["timeSecs"]) for h in round_json["hits"] if h["shooter"]
    }
    shots_hit = Counter(shooter for shooter, _, _ in distinct_hits)
    headshot_by_hit = {
        (h["shooter"], h["victim"], h["timeSecs"]): h["headshot"]
        for h in round_json["hits"] if h["shooter"]
    }
    headshots = Counter(shooter for (shooter, _, _), is_hs in headshot_by_hit.items() if is_hs)

    loadout_by_name = {lo["username"]: lo for lo in round_json["loadouts"]}
    teams = round_json["teams"]

    rows = []
    for p in round_json["players"]:
        name = p["username"]
        fired = shots_fired.get(name, 0)
        hit = shots_hit.get(name, 0)
        hs = headshots.get(name, 0)
        kills_n = kills_by_name.get(name, 0)
        telemetry_missing = kills_n > 0 and fired == 0
        loadout = loadout_by_name.get(name, {})
        team_role = teams[p["teamIndex"]].get("role", "")
        rows.append({
            "username": name,
            "operator": p["operator"]["name"],
            "side": SIDE_BY_TEAM_ROLE.get(team_role),
            "shots_fired": None if telemetry_missing else fired,
            "shots_hit": None if telemetry_missing else hit,
            "shot_accuracy_pct": (None if telemetry_missing or fired == 0
                                   else round(hit / fired * 100, 2)),
            "kills": kills_n,
            "deaths": deaths_by_name.get(name, 0),
            "headshots": None if telemetry_missing else hs,
            "headshot_pct": (None if telemetry_missing or hit == 0
                              else round(hs / hit * 100, 2)),
            "primary_weapon": loadout.get("primaryWeapon"),
            "secondary_weapon": loadout.get("secondaryWeapon"),
            "is_clutch": False,  # Task 5 replaces this with _derive_local_clutches()
        })
    return rows
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `venv\Scripts\python -m pytest tests/data/test_replay_ingest.py -k local_round_stats -v`
Expected: PASS (4 passed)

- [ ] **Step 5: Commit**

```bash
git add siege_coach_backend/data/replay_ingest.py tests/data/test_replay_ingest.py
git commit -m "feat: derive_local_round_stats() kills/deaths/shots from r6-rec-parser data"
```

---

### Task 5: `derive_local_round_stats()` — clutch detection

**Files:**
- Modify: `siege_coach_backend/data/replay_ingest.py`
- Test: `tests/data/test_replay_ingest.py`

**Interfaces:**
- Produces: `_derive_local_clutches(round_json: dict) -> Dict[str, bool]`; wires its result
  into `derive_local_round_stats()`'s `is_clutch` field (replacing Task 4's `False` placeholder).

- [ ] **Step 1: Write the failing test**

Add to `tests/data/test_replay_ingest.py`:

```python
# Clutch scenario: alice's team (0) starts with 2 players (alice, ally). ally dies first,
# leaving alice the sole survivor on team 0 while enemies are still alive. alice then wins
# the round (team 0's "won": True) -- a real clutch.
CLUTCH_ROUND = {
    "players": [
        {"username": "alice", "teamIndex": 0, "operator": {"name": "Ash", "id": 1}},
        {"username": "ally", "teamIndex": 0, "operator": {"name": "Sledge", "id": 3}},
        {"username": "bob", "teamIndex": 1, "operator": {"name": "Rook", "id": 2}},
    ],
    "teams": [
        {"name": "YOUR TEAM", "startingScore": 0, "score": 1, "won": True, "role": "Attack"},
        {"name": "ENEMY TEAM", "startingScore": 1, "score": 0, "won": False, "role": "Defense"},
    ],
    # countdown clock: HIGHER timeInSeconds = EARLIER in real time. ally dies at 150 (early),
    # bob dies at 50 (later) -- so real order is ally's death, then bob's.
    "matchFeedback": [
        _kill_event("bob", "ally", 150.0),
        _kill_event("alice", "bob", 50.0),
    ],
    "hits": [], "shots": [],
    "loadouts": [],
}


def test_derive_local_round_stats_clutch_detected():
    rows = replay_ingest.derive_local_round_stats(CLUTCH_ROUND)
    alice = {r["username"]: r for r in rows}["alice"]
    assert alice["is_clutch"] is True


def test_derive_local_round_stats_no_clutch_when_never_sole_survivor():
    bob_kills_nobody = {
        **CLUTCH_ROUND,
        "matchFeedback": [_kill_event("alice", "bob", 50.0)],
    }
    rows = replay_ingest.derive_local_round_stats(bob_kills_nobody)
    ally = {r["username"]: r for r in rows}["ally"]
    assert ally["is_clutch"] is False
```

- [ ] **Step 2: Run test to verify it fails**

Run: `venv\Scripts\python -m pytest tests/data/test_replay_ingest.py -k clutch_detected -v`
Expected: FAIL — `alice["is_clutch"]` is `False` (Task 4's placeholder), not `True`.

- [ ] **Step 3: Write the implementation**

Add to `siege_coach_backend/data/replay_ingest.py`, just above `derive_local_round_stats`:

```python
def _derive_local_clutches(round_json: dict) -> Dict[str, bool]:
    """Local-parser equivalent of derive_clutches(): {username: is_clutch} for every player
    who was ever the sole living member of their team during the round -- True only if they
    were also alive at the round's end AND their team won. Ported from r6data's
    deathTimings/outcome.winningTeam shape to r6-rec-parser's matchFeedback Kill events
    (target=victim, timeInSeconds=death time) and teams[].won (a boolean per team here,
    not an index) -- otherwise identical logic to derive_clutches().

    COUNTDOWN CLOCK: matchFeedback's timeInSeconds decreases as the round progresses, so real
    chronological order is DESCENDING timeInSeconds -- the opposite of derive_clutches()'s
    sort direction against r6data's elapsed clock.
    """
    players = round_json["players"]
    team_of = {p["username"]: p["teamIndex"] for p in players}
    team_size = Counter(team_of.values())
    winning_team = next(i for i, t in enumerate(round_json["teams"]) if t["won"])

    deaths_in_order = sorted(
        (u for u in round_json["matchFeedback"]
         if u["type"]["name"] == "Kill" and u.get("target")),
        key=lambda u: u["timeInSeconds"],
        reverse=True,  # countdown clock: descending value = real chronological order
    )
    all_who_die = {u["target"] for u in deaths_in_order}
    dead_so_far: Dict[int, set] = {}
    result: Dict[str, bool] = {}

    for death in deaths_in_order:
        victim = death["target"]
        team = team_of[victim]
        dead_so_far.setdefault(team, set()).add(victim)
        alive_count = team_size[team] - len(dead_so_far[team])
        if alive_count == 1:
            survivor = next(
                u for u, t in team_of.items() if t == team and u not in dead_so_far[team]
            )
            enemies_alive = any(
                t != team and u not in dead_so_far.get(t, set())
                for u, t in team_of.items()
            )
            if enemies_alive:
                result[survivor] = (survivor not in all_who_die) and (team == winning_team)

    return result
```

Then in `derive_local_round_stats`, replace:

```python
    loadout_by_name = {lo["username"]: lo for lo in round_json["loadouts"]}
    teams = round_json["teams"]

    rows = []
```

with:

```python
    loadout_by_name = {lo["username"]: lo for lo in round_json["loadouts"]}
    teams = round_json["teams"]
    clutches = _derive_local_clutches(round_json)

    rows = []
```

And replace the `"is_clutch": False,` line with:

```python
            "is_clutch": clutches.get(name, False),
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `venv\Scripts\python -m pytest tests/data/test_replay_ingest.py -k "local_round_stats or clutch" -v`
Expected: PASS (7 passed — the 4 from Task 4 plus these 2, plus verify the earlier 4 still pass)

- [ ] **Step 5: Commit**

```bash
git add siege_coach_backend/data/replay_ingest.py tests/data/test_replay_ingest.py
git commit -m "feat: clutch detection in derive_local_round_stats()"
```

---

### Task 6: `derive_local_engagements()`

**Files:**
- Modify: `siege_coach_backend/data/replay_ingest.py`
- Test: `tests/data/test_replay_ingest.py`

**Interfaces:**
- Produces: `derive_local_engagements(round_json: dict, window_secs: float =
  ENGAGEMENT_WINDOW_SECS) -> List[dict]` — rows shaped `{"player_a", "player_b",
  "first_shooter", "winner", "outcome", "headshot", "is_trade", "time_in_seconds",
  "kill_sequence"}`.
- Consumes: same round dict shape as Task 4 (`matchFeedback`, `shots`).

- [ ] **Step 1: Write the failing tests**

Add to `tests/data/test_replay_ingest.py`:

```python
# --- derive_local_engagements (issue #66) ------------------------------------------------

def test_derive_local_engagements_basic_fields():
    engs = replay_ingest.derive_local_engagements(LOCAL_ROUND_BASIC)
    (e,) = engs
    assert e["player_a"] == "alice"
    assert e["player_b"] == "bob"
    assert e["winner"] == "alice"
    assert e["headshot"] is True
    assert e["is_trade"] is False
    assert e["time_in_seconds"] == 140.0
    assert e["kill_sequence"] == 0


def test_derive_local_engagements_kill_sequence_is_feed_order():
    round_json = {
        **LOCAL_ROUND_BASIC,
        "matchFeedback": [
            _kill_event("alice", "bob", 150.0),
            _kill_event("bob", "alice", 50.0),
        ],
    }
    engs = replay_ingest.derive_local_engagements(round_json)
    assert [e["kill_sequence"] for e in engs] == [0, 1]


def test_derive_local_engagements_no_return_fire():
    # alice fires only well before the kill (outside the window); bob never fires at all.
    round_json = {
        **LOCAL_ROUND_BASIC,
        "matchFeedback": [_kill_event("alice", "bob", 140.0)],
        "shots": [_shot("alice", 140.0)],  # alice's kill shot itself, no return fire from bob
    }
    engs = replay_ingest.derive_local_engagements(round_json)
    (e,) = engs
    assert e["first_shooter"] == "alice"
    assert e["outcome"] == "shooter_won_no_return_fire"


def test_derive_local_engagements_shooter_fired_first_countdown_aware():
    # Countdown clock: kill at 140.0. alice (killer) fired at 141.0 (1s BEFORE the kill --
    # higher countdown value). bob (victim) fired at 140.5 (0.5s before the kill, but LATER
    # than alice's shot in real time -- lower countdown value than alice's, higher than the
    # kill). alice fired first in real time -> shooter_won_after_return_fire.
    round_json = {
        **LOCAL_ROUND_BASIC,
        "matchFeedback": [_kill_event("alice", "bob", 140.0)],
        "shots": [_shot("alice", 141.0), _shot("bob", 140.5)],
    }
    engs = replay_ingest.derive_local_engagements(round_json)
    (e,) = engs
    assert e["first_shooter"] == "alice"
    assert e["outcome"] == "shooter_won_after_return_fire"


def test_derive_local_engagements_victim_fired_first_countdown_aware():
    # Same shape, but bob (victim) fired at 141.5 -- EARLIER in real time than alice's 141.0
    # shot (higher countdown value) -- bob got the drop, alice still won.
    round_json = {
        **LOCAL_ROUND_BASIC,
        "matchFeedback": [_kill_event("alice", "bob", 140.0)],
        "shots": [_shot("alice", 141.0), _shot("bob", 141.5)],
    }
    engs = replay_ingest.derive_local_engagements(round_json)
    (e,) = engs
    assert e["first_shooter"] == "bob"
    assert e["outcome"] == "shooter_won_despite_taking_first_shot"


def test_derive_local_engagements_honesty_guard_no_kill_anchor():
    # alice has a kill but zero shots[] entries attributed to her by name (issue #4's
    # no_kill_anchor case) -- first_shooter/outcome must be None, not a guessed
    # "shooter_won_no_return_fire".
    round_json = {
        **LOCAL_ROUND_BASIC,
        "matchFeedback": [_kill_event("alice", "bob", 140.0)],
        "shots": [_shot(None, 140.0)],
    }
    engs = replay_ingest.derive_local_engagements(round_json)
    (e,) = engs
    assert e["first_shooter"] is None
    assert e["outcome"] is None


def test_derive_local_engagements_skips_events_missing_username_or_target():
    round_json = {**LOCAL_ROUND_BASIC, "matchFeedback": [
        {"type": {"name": "Kill", "id": 0}, "time": "0:00", "timeInSeconds": 140.0},
    ]}
    engs = replay_ingest.derive_local_engagements(round_json)
    assert engs == []
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `venv\Scripts\python -m pytest tests/data/test_replay_ingest.py -k local_engagements -v`
Expected: FAIL with `AttributeError: ... has no attribute 'derive_local_engagements'`

- [ ] **Step 3: Write the implementation**

Add to `siege_coach_backend/data/replay_ingest.py`, after `derive_local_round_stats`:

```python
def derive_local_engagements(
    round_json: dict, window_secs: float = ENGAGEMENT_WINDOW_SECS,
) -> List[dict]:
    """
    Issue #66 (r6-rec-parser ingestion). Local-parser equivalent of derive_engagements(). One
    row per kill: {"player_a" (killer), "player_b" (victim), "first_shooter", "winner",
    "outcome", "headshot", "is_trade", "time_in_seconds", "kill_sequence"}.

    Kills enumerate from matchFeedback (r6-rec-parser's 100%-eval-parity kill feed) -- every
    real kill gets a row. "kill_sequence" is the kill's 0-based rank in matchFeedback's own
    list order (feed order).

    COUNTDOWN CLOCK: r6-rec-parser's timeInSeconds/timeSecs DECREASE as the round progresses
    (matches r6-dissect), the opposite of r6data's elapsed-time convention
    derive_engagements() was written against. "Within window_secs BEFORE the kill" therefore
    means a HIGHER countdown value than the kill's own timestamp, not lower -- every
    comparison below is intentionally inverted from derive_engagements()'s, not a
    copy-paste-with-renamed-fields.

    "first_shooter"/"outcome": same derived-heuristic semantics as derive_engagements()
    (comparing shot timestamps in the window before the kill) -- possible for local data now
    that r6-rec-parser decodes real per-shot timing (the original hybrid-replay-ingestion
    design's "no local shot-level parsing" non-goal no longer applies). Same honesty guard: a
    killer with zero shots ever attributed to them in the round (r6-rec-parser issue #4's
    no_kill_anchor case) gets first_shooter/outcome = None rather than a false
    "shooter_won_no_return_fire".

    "is_trade" is always False this pass, matching derive_engagements() (Siege Coach issue
    #23).
    """
    kills = [u for u in round_json["matchFeedback"] if u["type"]["name"] == "Kill"]

    shots_by_name: Dict[str, List[float]] = {}
    for s in round_json["shots"]:
        if s["shooter"]:
            shots_by_name.setdefault(s["shooter"], []).append(s["timeSecs"])

    engagements = []
    for kill_sequence, event in enumerate(kills):
        killer = event.get("username")
        victim = event.get("target")
        if not killer or not victim:
            continue
        kill_time = event["timeInSeconds"]

        if not shots_by_name.get(killer):
            first_shooter = None
            outcome = None
        else:
            # countdown clock: "within window_secs BEFORE the kill" = timeInSeconds in
            # [kill_time, kill_time + window_secs] (higher value = earlier in real time)
            window_end = kill_time + window_secs
            killer_shots = [t for t in shots_by_name[killer] if kill_time <= t <= window_end]
            victim_shots = [t for t in shots_by_name.get(victim, []) if kill_time <= t <= window_end]

            killer_first_shot = max(killer_shots) if killer_shots else kill_time
            victim_first_shot = max(victim_shots) if victim_shots else None

            if victim_first_shot is not None:
                if victim_first_shot > killer_first_shot:
                    first_shooter = victim
                    outcome = "shooter_won_despite_taking_first_shot"
                else:
                    first_shooter = killer
                    outcome = "shooter_won_after_return_fire"
            else:
                first_shooter = killer
                outcome = "shooter_won_no_return_fire"

        engagements.append({
            "player_a": killer,
            "player_b": victim,
            "first_shooter": first_shooter,
            "winner": killer,
            "outcome": outcome,
            "headshot": event.get("headshot", False),
            "is_trade": False,
            "time_in_seconds": kill_time,
            "kill_sequence": kill_sequence,
        })
    return engagements
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `venv\Scripts\python -m pytest tests/data/test_replay_ingest.py -k local_engagements -v`
Expected: PASS (7 passed)

Run the full file to confirm nothing broke: `venv\Scripts\python -m pytest tests/data/test_replay_ingest.py -v`
Expected: all existing tests plus all new `local_*` tests pass.

- [ ] **Step 5: Commit**

```bash
git add siege_coach_backend/data/replay_ingest.py tests/data/test_replay_ingest.py
git commit -m "feat: derive_local_engagements() with countdown-clock-aware first-shooter heuristic"
```

---

### Task 7: Real Border fixture + fixture-based tests

**Files:**
- Create: `tests/fixtures/_rec_parser_response.json`
- Test: `tests/data/test_replay_ingest.py`

**Interfaces:**
- Consumes: `parse_match_local` (Task 2), the real local Border sample.
- Produces: a committed fixture exercising `derive_local_round_stats`/`derive_local_engagements`
  against real (not hand-built) r6-rec-parser output, catching schema-shape mistakes the
  hand-built dicts in Tasks 4-6 can't.

- [ ] **Step 1: Generate the fixture**

Run (from the Siege Coach repo root):

```
venv\Scripts\python -c "
import json
from siege_coach_backend.clients.rec_parser_client import parse_match_local
from pathlib import Path
d = parse_match_local(Path(r'Saved Border Match\Match-2026-07-11_19-40-20-14148'))
d['rounds'] = d['rounds'][:1]
Path('tests/fixtures/_rec_parser_response.json').write_text(json.dumps(d, indent=2))
"
```

Expected: creates `tests/fixtures/_rec_parser_response.json` containing 1 round's worth of real
parsed data (matches the existing `_replay_response.json` fixture's precedent of containing real
usernames — same repo convention, already accepted).

- [ ] **Step 2: Write the fixture-based tests**

Add to `tests/data/test_replay_ingest.py`:

```python
REC_PARSER_FIXTURE_PATH = os.path.join(
    os.path.dirname(__file__), "..", "fixtures", "_rec_parser_response.json"
)


def _load_local_round0():
    raw = json.loads(open(REC_PARSER_FIXTURE_PATH).read())
    return raw["rounds"][0]


@pytest.mark.skipif(
    not os.path.exists(REC_PARSER_FIXTURE_PATH), reason="_rec_parser_response.json not generated"
)
def test_derive_local_round_stats_against_real_fixture():
    round0 = _load_local_round0()
    rows = replay_ingest.derive_local_round_stats(round0)
    # Every real player has a row; every row's fields are the right types (not asserting
    # specific values -- the fixture may be regenerated as r6-rec-parser improves, and the
    # hand-built tests in Task 4/5 already pin exact expected values).
    assert len(rows) == len(round0["players"])
    for row in rows:
        assert isinstance(row["username"], str) and row["username"]
        assert isinstance(row["kills"], int)
        assert isinstance(row["deaths"], int)
        assert isinstance(row["is_clutch"], bool)
        assert row["side"] in ("Attacker", "Defender", None)


@pytest.mark.skipif(
    not os.path.exists(REC_PARSER_FIXTURE_PATH), reason="_rec_parser_response.json not generated"
)
def test_derive_local_engagements_against_real_fixture():
    round0 = _load_local_round0()
    engs = replay_ingest.derive_local_engagements(round0)
    real_kills = sum(1 for u in round0["matchFeedback"] if u["type"]["name"] == "Kill"
                      and u.get("username") and u.get("target"))
    assert len(engs) == real_kills
    for e in engs:
        assert isinstance(e["player_a"], str)
        assert isinstance(e["player_b"], str)
        assert e["kill_sequence"] >= 0
```

- [ ] **Step 3: Run tests to verify they pass**

Run: `venv\Scripts\python -m pytest tests/data/test_replay_ingest.py -k real_fixture -v`
Expected: PASS (2 passed)

- [ ] **Step 4: Commit**

```bash
git add tests/fixtures/_rec_parser_response.json tests/data/test_replay_ingest.py
git commit -m "test: real r6-rec-parser fixture for derive_local_* end-to-end validation"
```

---

### Task 8: `_insert_derived_rows_local()`

**Files:**
- Modify: `siege_coach_backend/data/replay_ingest.py`
- Test: `tests/data/test_replay_ingest.py`

**Interfaces:**
- Consumes: `derive_local_round_stats`, `derive_local_engagements` (Tasks 4-6),
  `current_parser_version` (Task 2).
- Produces: `_insert_derived_rows_local(cur, match_id: str, match_json: dict) -> int`
  (row-count return, same contract as the existing `_insert_derived_rows`).

- [ ] **Step 1: Write the failing test**

Add to `tests/data/test_replay_ingest.py`. This needs a real DB connection (matches the
existing pattern for DB-touching tests in this file — check the top of the file for a
`@pytest.mark.db` marker or similar and follow it; if none exists, use `get_conn()` directly
inside a transaction that's rolled back at the end):

```python
def test_insert_derived_rows_local_writes_round_stats_and_engagements():
    from siege_coach_backend.data.connection import get_conn
    conn = get_conn()
    try:
        cur = conn.cursor()
        match_id = "test-match-insert-local-rows"
        cur.execute(
            "INSERT INTO replay_matches (match_id, source) VALUES (%s, 'rec-parser') "
            "ON CONFLICT (match_id) DO NOTHING",
            (match_id,),
        )
        match_json = {"rounds": [LOCAL_ROUND_BASIC]}
        inserted = replay_ingest._insert_derived_rows_local(cur, match_id, match_json)
        assert inserted == len(LOCAL_ROUND_BASIC["players"])

        cur.execute(
            "SELECT username, kills FROM replay_operator_round_stats WHERE match_id = %s",
            (match_id,),
        )
        rows = {r[0]: r[1] for r in cur.fetchall()}
        assert rows["alice"] == 1

        cur.execute(
            "SELECT player_a, player_b, kill_sequence FROM replay_engagements WHERE match_id = %s",
            (match_id,),
        )
        eng_rows = cur.fetchall()
        assert eng_rows == [("alice", "bob", 0)]
    finally:
        conn.rollback()
        conn.close()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `venv\Scripts\python -m pytest tests/data/test_replay_ingest.py -k insert_derived_rows_local -v`
Expected: FAIL with `AttributeError: ... has no attribute '_insert_derived_rows_local'`

- [ ] **Step 3: Write the implementation**

Add to `siege_coach_backend/data/replay_ingest.py`, after the existing `_insert_derived_rows`:

```python
def _insert_derived_rows_local(cur, match_id: str, match_json: dict) -> int:
    """r6-rec-parser equivalent of _insert_derived_rows(): derives and inserts round stats +
    engagements for every round in match_json (r6-rec-parser's parse_match_local() output),
    using derive_local_round_stats()/derive_local_engagements() instead of the r6data-sourced
    functions. Same transaction/return contract -- runs inside the caller's transaction,
    raises on failure, returns the number of replay_operator_round_stats rows inserted."""
    inserted = 0
    for round_number, round_data in enumerate(match_json["rounds"]):
        for row in derive_local_round_stats(round_data):
            cur.execute(
                """
                INSERT INTO replay_operator_round_stats
                    (match_id, round_number, username, operator, side, shots_fired,
                     shots_hit, shot_accuracy_pct, kills, deaths, headshots, headshot_pct,
                     primary_weapon, secondary_weapon, is_clutch)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (match_id, round_number, row["username"], row["operator"], row["side"],
                 row["shots_fired"], row["shots_hit"], row["shot_accuracy_pct"],
                 row["kills"], row["deaths"], row["headshots"], row["headshot_pct"],
                 row["primary_weapon"], row["secondary_weapon"], row["is_clutch"]),
            )
            inserted += 1
        for eng in derive_local_engagements(round_data):
            cur.execute(
                """
                INSERT INTO replay_engagements
                    (match_id, round_number, player_a, player_b, first_shooter, winner,
                     outcome, headshot, is_trade, time_in_seconds, kill_sequence)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (match_id, round_number, eng["player_a"], eng["player_b"],
                 eng["first_shooter"], eng["winner"], eng["outcome"], eng["headshot"],
                 eng["is_trade"], eng["time_in_seconds"], eng["kill_sequence"]),
            )
    return inserted
```

- [ ] **Step 4: Run test to verify it passes**

Run: `venv\Scripts\python -m pytest tests/data/test_replay_ingest.py -k insert_derived_rows_local -v`
Expected: PASS (1 passed)

- [ ] **Step 5: Commit**

```bash
git add siege_coach_backend/data/replay_ingest.py tests/data/test_replay_ingest.py
git commit -m "feat: _insert_derived_rows_local() writes r6-rec-parser derived rows"
```

---

### Task 9: Replace `_ingest_one_folder`'s data source with local parsing

**Files:**
- Modify: `siege_coach_backend/data/replay_ingest.py:318-391` (the existing
  `_ingest_one_folder` function)
- Modify: `tests/data/test_replay_ingest.py` (existing `_ingest_one_folder` tests — these
  currently monkeypatch `live_client.upload_replay`; they get rewritten to monkeypatch
  `rec_parser_client.parse_match_local` instead)

**Interfaces:**
- Consumes: `rec_parser_client.parse_match_local` (Task 2), `_insert_derived_rows_local`
  (Task 8), `current_parser_version` (Task 2).
- Produces: `_ingest_one_folder(conn, folder: Path) -> int` — same signature and return
  contract as before, new implementation.

- [ ] **Step 1: Find and read the existing tests to replace**

Run: `venv\Scripts\python -c "
import re
text = open('tests/data/test_replay_ingest.py').read()
for m in re.finditer(r'def (test_\w*ingest_one_folder\w*)', text):
    print(m.group(1))
"`

This lists every test function targeting `_ingest_one_folder`'s current (r6data-upload)
behavior. Read each one in `tests/data/test_replay_ingest.py` (they'll be near the
`monkeypatch.setattr(replay_ingest.live_client, "upload_replay", ...)` call sites found
earlier).

- [ ] **Step 2: Write the new failing tests**

Replace those existing `test_*ingest_one_folder*` functions with local-parser equivalents,
following the exact same shape (same assertions on `ingested_replays`/`replay_matches` rows,
same rollback-on-failure checks) but monkeypatching `rec_parser_client.parse_match_local`
instead of `live_client.upload_replay`, and using r6-rec-parser's response shape instead of
r6data's. Example (adapt the rest of the existing tests the same way — match count and
scenarios 1:1 with what Step 1 found, e.g. success case, empty-folder case, DB-error-rollback
case, real-Border-folder case if one exists):

```python
def test_ingest_one_folder_local_success(tmp_path):
    folder = tmp_path / "Match-2026-01-01_00-00-00-00000"
    folder.mkdir()
    (folder / "Match-...-R01.rec").write_bytes(b"fake")  # scan_match_folders only checks *.rec exists

    fake_match = {
        "parserVersion": "0.2.0",
        "matchID": "test-match-ingest-local",
        "rounds": [LOCAL_ROUND_BASIC],
    }
    from siege_coach_backend.data.connection import get_conn
    conn = get_conn()
    try:
        with patch(
            "siege_coach_backend.data.replay_ingest.rec_parser_client.parse_match_local",
            return_value=fake_match,
        ):
            inserted = replay_ingest._ingest_one_folder(conn, folder)
        assert inserted == len(LOCAL_ROUND_BASIC["players"])

        cur = conn.cursor()
        cur.execute("SELECT status, match_id FROM ingested_replays WHERE folder_name = %s",
                    (folder.name,))
        status, match_id = cur.fetchone()
        assert status == "success"
        assert match_id == "test-match-ingest-local"

        cur.execute("SELECT source, parser_version FROM replay_matches WHERE match_id = %s",
                    (match_id,))
        source, parser_version = cur.fetchone()
        assert source == "rec-parser"
        assert parser_version == "0.2.0"
    finally:
        conn.rollback()
        conn.close()


def test_ingest_one_folder_local_empty_folder_records_failed(tmp_path):
    folder = tmp_path / "Match-empty"
    folder.mkdir()
    from siege_coach_backend.data.connection import get_conn
    conn = get_conn()
    try:
        inserted = replay_ingest._ingest_one_folder(conn, folder)
        assert inserted == 0
        cur = conn.cursor()
        cur.execute("SELECT status FROM ingested_replays WHERE folder_name = %s", (folder.name,))
        assert cur.fetchone()[0] == "failed"
    finally:
        conn.rollback()
        conn.close()


def test_ingest_one_folder_local_parse_error_rolls_back_and_records_failed(tmp_path):
    folder = tmp_path / "Match-2026-01-01_00-00-00-00001"
    folder.mkdir()
    (folder / "Match-...-R01.rec").write_bytes(b"fake")
    from siege_coach_backend.data.connection import get_conn
    from siege_coach_backend.clients.rec_parser_client import RecParserError
    conn = get_conn()
    try:
        with patch(
            "siege_coach_backend.data.replay_ingest.rec_parser_client.parse_match_local",
            side_effect=RecParserError("boom"),
        ):
            inserted = replay_ingest._ingest_one_folder(conn, folder)
        assert inserted == 0
        cur = conn.cursor()
        cur.execute("SELECT status FROM ingested_replays WHERE folder_name = %s", (folder.name,))
        assert cur.fetchone()[0] == "failed"
    finally:
        conn.rollback()
        conn.close()
```

Add `from unittest.mock import patch` to the top of `tests/data/test_replay_ingest.py` if not
already imported.

- [ ] **Step 3: Run tests to verify they fail**

Run: `venv\Scripts\python -m pytest tests/data/test_replay_ingest.py -k ingest_one_folder_local -v`
Expected: FAIL (patch target doesn't exist yet — `rec_parser_client` isn't imported in
`replay_ingest.py` yet)

- [ ] **Step 4: Write the implementation**

In `siege_coach_backend/data/replay_ingest.py`, add the import near the top (with the other
`import siege_coach_backend...` line):

```python
import siege_coach_backend.clients.rec_parser_client as rec_parser_client
```

Replace the entire body of `_ingest_one_folder` (lines 318-391) with:

```python
def _ingest_one_folder(conn, folder: Path) -> int:
    """
    Parses one match folder locally with r6-rec-parser, derives, and persists it. Issue #66:
    replaces the previous r6data-upload-based implementation entirely (full replacement, not
    hybrid -- see the design spec). The entire body after the empty-folder check is wrapped
    in one try/except -- not just the parse call -- so a malformed match dict or a DB error
    partway through inserting rows also gets caught, rolled back, and recorded as 'failed' (so
    it's retried next launch), rather than propagating out and silently aborting every other
    folder still queued in this run.
    Returns the number of replay_operator_round_stats rows inserted (0 on the empty-folder
    and exception paths), so callers can report cumulative "rounds ingested" progress.
    """
    cur = conn.cursor()
    round_files = sorted(folder.glob("*.rec"))
    if not round_files:
        cur.execute(
            """
            INSERT INTO ingested_replays (folder_name, status)
            VALUES (%s, 'failed')
            ON CONFLICT (folder_name) DO UPDATE
                SET status = EXCLUDED.status, match_id = NULL, processed_at = now()
            """,
            (folder.name,),
        )
        conn.commit()
        return 0

    inserted = 0
    match_id = None
    try:
        match_json = rec_parser_client.parse_match_local(folder)

        match_id = match_json["matchID"]
        rounds = match_json["rounds"]
        first_round = rounds[0] if rounds else {}
        cur.execute(
            """
            INSERT INTO replay_matches
                (match_id, played_at, map, mode, rounds_count, raw_response, parser_version,
                 source)
            VALUES (%s, %s, %s, %s, %s, %s, %s, 'rec-parser')
            ON CONFLICT (match_id) DO UPDATE SET
                map = EXCLUDED.map, mode = EXCLUDED.mode, rounds_count = EXCLUDED.rounds_count,
                raw_response = EXCLUDED.raw_response, parser_version = EXCLUDED.parser_version,
                source = EXCLUDED.source
            """,
            (match_id, first_round.get("timestamp") or None,
             first_round.get("map", {}).get("name"), first_round.get("gamemode", {}).get("name"),
             len(rounds), psycopg2.extras.Json(match_json), match_json.get("parserVersion")),
        )

        cur.execute("DELETE FROM replay_operator_round_stats WHERE match_id = %s", (match_id,))
        cur.execute("DELETE FROM replay_engagements WHERE match_id = %s", (match_id,))
        inserted = _insert_derived_rows_local(cur, match_id, match_json)

        cur.execute(
            """
            INSERT INTO ingested_replays (folder_name, status, match_id)
            VALUES (%s, 'success', %s)
            ON CONFLICT (folder_name) DO UPDATE
                SET status = EXCLUDED.status, match_id = EXCLUDED.match_id, processed_at = now()
            """,
            (folder.name, match_id),
        )
        conn.commit()
        return inserted
    except Exception:
        logger.exception("_ingest_one_folder failed for folder=%s match_id=%s",
                          folder.name, match_id)
        conn.rollback()
        cur.execute(
            """
            INSERT INTO ingested_replays (folder_name, status)
            VALUES (%s, 'failed')
            ON CONFLICT (folder_name) DO UPDATE
                SET status = EXCLUDED.status, match_id = NULL, processed_at = now()
            """,
            (folder.name,),
        )
        conn.commit()
        return 0
```

Note: `blue_score`/`orange_score` are deliberately omitted from the INSERT (stay whatever
they already were on conflict, or NULL for a genuinely new match — r6-rec-parser can't
determine them; see the design spec's "Backfill UPDATE semantics"). The explicit column list
in `ON CONFLICT ... DO UPDATE SET` never touches `blue_score`/`orange_score`, which is what
makes this preservation automatic.

- [ ] **Step 5: Run tests to verify they pass**

Run: `venv\Scripts\python -m pytest tests/data/test_replay_ingest.py -v`
Expected: all `ingest_one_folder_local` tests pass, and every other test in the file (the
ones from Tasks 4-8, plus any pre-existing tests unrelated to `_ingest_one_folder`) still
passes. The old `upload_replay`-based `_ingest_one_folder` tests you replaced in Step 2 should
no longer appear in the file at all.

- [ ] **Step 6: Commit**

```bash
git add siege_coach_backend/data/replay_ingest.py tests/data/test_replay_ingest.py
git commit -m "feat: _ingest_one_folder() sources from r6-rec-parser instead of r6data upload"
```

---

### Task 10: Reingest-trigger rule (`plan_ingestion` rewrite)

**Files:**
- Modify: `siege_coach_backend/data/replay_ingest.py` (`plan_ingestion`,
  `sync_replays_with_progress`)
- Test: `tests/data/test_replay_ingest.py` (existing `plan_ingestion`/`sync_replays_with_progress`
  tests — find and adapt, same as Task 9's approach)

**Interfaces:**
- Produces: `plan_ingestion(folders: List[Path], stored_versions: Dict[str, Optional[str]],
  current_version: str) -> List[dict]` (new signature — drops `already_seen`/`is_first_run`,
  adds `stored_versions`/`current_version`). Every plan entry now has `action == "ingest"` (no
  more `"skip_backlog"`).

- [ ] **Step 1: Find the existing tests to replace**

Run: `venv\Scripts\python -c "
import re
text = open('tests/data/test_replay_ingest.py').read()
for m in re.finditer(r'def (test_\w*plan_ingestion\w*)', text):
    print(m.group(1))
"`

Read each one — they currently test the `already_seen`/`is_first_run`/`skip_backlog` model.

- [ ] **Step 2: Write the new failing tests**

Replace those tests with:

```python
def test_plan_ingestion_never_ingested_folder_needs_ingest(tmp_path):
    folder = tmp_path / "Match-new"
    folder.mkdir()
    plan = replay_ingest.plan_ingestion([folder], stored_versions={}, current_version="0.2.0")
    assert plan == [{"folder": folder, "action": "ingest"}]


def test_plan_ingestion_up_to_date_folder_is_skipped(tmp_path):
    folder = tmp_path / "Match-current"
    folder.mkdir()
    plan = replay_ingest.plan_ingestion(
        [folder], stored_versions={"Match-current": "0.2.0"}, current_version="0.2.0",
    )
    assert plan == []


def test_plan_ingestion_stale_version_needs_reingest(tmp_path):
    folder = tmp_path / "Match-stale"
    folder.mkdir()
    plan = replay_ingest.plan_ingestion(
        [folder], stored_versions={"Match-stale": "0.1.0"}, current_version="0.2.0",
    )
    assert plan == [{"folder": folder, "action": "ingest"}]


def test_plan_ingestion_r6data_sourced_row_needs_reingest(tmp_path):
    # A row with parser_version None (never derived with a trackable version -- either a
    # pre-#58-fix legacy r6data row, or an old 'skipped_backlog' row) always mismatches, so
    # it's always eligible.
    folder = tmp_path / "Match-legacy"
    folder.mkdir()
    plan = replay_ingest.plan_ingestion(
        [folder], stored_versions={"Match-legacy": None}, current_version="0.2.0",
    )
    assert plan == [{"folder": folder, "action": "ingest"}]
```

- [ ] **Step 3: Run tests to verify they fail**

Run: `venv\Scripts\python -m pytest tests/data/test_replay_ingest.py -k plan_ingestion -v`
Expected: FAIL (`plan_ingestion` doesn't accept `stored_versions`/`current_version` yet)

- [ ] **Step 4: Write the implementation**

Replace the existing `plan_ingestion` function with:

```python
def plan_ingestion(
    folders: List[Path], stored_versions: Dict[str, Optional[str]], current_version: str,
) -> List[dict]:
    """
    Issue #66: pure decision logic, no DB/API/filesystem access. Given the folders found and a
    map of {folder_name: stored r6-rec-parser parser_version or None}, returns one
    {"folder": Path, "action": "ingest"} entry per folder that needs (re-)ingestion -- any
    folder whose stored version doesn't exactly match current_version. This single rule covers
    never-ingested folders, r6data-sourced/legacy rows (stored_versions maps them to None),
    and future r6-rec-parser version bumps automatically -- a permanent fix for staleness, not
    a one-time backfill. Replaces the old is_first_run/skip_backlog model entirely: since
    ingestion no longer spends any quota (full replacement of r6data's replay-upload), there's
    no reason to skip anything on a first run.
    """
    plan = []
    for folder in folders:
        if stored_versions.get(folder.name) != current_version:
            plan.append({"folder": folder, "action": "ingest"})
    return plan
```

Update `sync_replays_with_progress`'s body: replace

```python
            cur = conn.cursor()
            cur.execute("SELECT COUNT(*) FROM ingested_replays")
            is_first_run = cur.fetchone()[0] == 0

            # Deliberately excludes status='failed' -- a failed folder must be retried on a
            # future launch (network blip, transient error), not permanently skipped the way
            # a successful or backlog-skipped one is.
            cur.execute("SELECT folder_name FROM ingested_replays WHERE status != 'failed'")
            already_seen = {row[0] for row in cur.fetchall()}

            plan = plan_ingestion(folders, already_seen, is_first_run)
            total = sum(1 for item in plan if item["action"] == "ingest")
            done = 0
            rounds = 0
            _report(done, total, rounds)

            for item in plan:
                if item["action"] == "skip_backlog":
                    cur.execute(
                        "INSERT INTO ingested_replays (folder_name, status) VALUES (%s, 'skipped_backlog')",
                        (item["folder"].name,),
                    )
                    conn.commit()
                else:
                    rounds += _ingest_one_folder(conn, item["folder"])
                    done += 1
                    _report(done, total, rounds)
```

with:

```python
            cur = conn.cursor()
            # Deliberately excludes status='failed' -- a failed folder must be retried on a
            # future launch (network blip, transient error), not treated as "has a version".
            cur.execute(
                """
                SELECT ir.folder_name, rm.parser_version
                FROM ingested_replays ir
                LEFT JOIN replay_matches rm ON rm.match_id = ir.match_id
                WHERE ir.status != 'failed'
                """
            )
            stored_versions = {row[0]: row[1] for row in cur.fetchall()}

            plan = plan_ingestion(
                folders, stored_versions, rec_parser_client.current_parser_version(),
            )
            total = len(plan)
            done = 0
            rounds = 0
            _report(done, total, rounds)

            for item in plan:
                rounds += _ingest_one_folder(conn, item["folder"])
                done += 1
                _report(done, total, rounds)
```

Also update `sync_replays_with_progress`'s docstring: replace the sentence "matches_total
counts only 'ingest' actions -- first-run backlog skips are invisible to progress (they're
instant bookkeeping, not work)." with "matches_total counts every folder needing (re-)ingestion
-- there is no more backlog-skip concept now that ingestion has no quota cost (issue #66)."

- [ ] **Step 5: Run tests to verify they pass**

Run: `venv\Scripts\python -m pytest tests/data/test_replay_ingest.py -v`
Expected: all tests pass, including any pre-existing `sync_replays_with_progress` tests
(re-check those too — they likely also monkeypatch/assert against the old
`already_seen`/`is_first_run` query shape and need the same kind of adaptation as Task 9's
`_ingest_one_folder` tests: same scenarios, updated to the new query/signature).

- [ ] **Step 6: Commit**

```bash
git add siege_coach_backend/data/replay_ingest.py tests/data/test_replay_ingest.py
git commit -m "feat: parser-version-mismatch reingest trigger replaces backlog/upload model"
```

---

### Task 11: Backfill existing matches

**Files:**
- Modify: `siege_coach_backend/data/replay_ingest.py` (add `reingest_local_matches`)
- Create: `scripts/reingest_local.py`
- Test: `tests/data/test_replay_ingest.py`

**Interfaces:**
- Consumes: `scan_match_folders`, `plan_ingestion`, `_ingest_one_folder` (all already updated
  by prior tasks).
- Produces: `reingest_local_matches(replay_dir_str: str) -> dict` (returns
  `{"ingested": int, "failed": int}`), thin script entrypoint.

This is a thin wrapper, NOT a duplicate mechanism: `sync_replays_with_progress` (Task 10)
already does exactly this reingest-trigger logic on every launch. This task exists only to give
the backfill a **standalone, one-shot, scriptable entrypoint** (mirroring `rederive_stored_matches()`
+ `scripts/rederive_replays.py`'s precedent) for running it explicitly once, without needing the
full FastAPI server up.

- [ ] **Step 1: Write the failing test**

Add to `tests/data/test_replay_ingest.py`:

```python
def test_reingest_local_matches_ingests_stale_and_new_folders(tmp_path):
    replay_dir = tmp_path / "replays"
    replay_dir.mkdir()
    folder = replay_dir / "Match-2026-01-01_00-00-00-00002"
    folder.mkdir()
    (folder / "Match-...-R01.rec").write_bytes(b"fake")

    fake_match = {
        "parserVersion": "0.2.0",
        "matchID": "test-match-reingest-local",
        "rounds": [LOCAL_ROUND_BASIC],
    }
    with patch(
        "siege_coach_backend.data.replay_ingest.rec_parser_client.parse_match_local",
        return_value=fake_match,
    ):
        summary = replay_ingest.reingest_local_matches(str(replay_dir))
    assert summary == {"ingested": 1, "failed": 0}
```

- [ ] **Step 2: Run test to verify it fails**

Run: `venv\Scripts\python -m pytest tests/data/test_replay_ingest.py -k reingest_local_matches -v`
Expected: FAIL with `AttributeError: ... has no attribute 'reingest_local_matches'`

- [ ] **Step 3: Write the implementation**

Add to `siege_coach_backend/data/replay_ingest.py`, after `sync_replays`:

```python
def reingest_local_matches(replay_dir_str: str) -> dict:
    """
    Issue #66: standalone, one-shot entrypoint for the same reingest-trigger logic
    sync_replays_with_progress() already runs on every launch -- exists only to make backfill
    scriptable without a running server (mirrors rederive_stored_matches() +
    scripts/rederive_replays.py's precedent). Never raises past a connection failure; folder
    failures are folded into the "failed" count via _ingest_one_folder()'s own never-raise
    contract. Returns {"ingested": int, "failed": int}.
    """
    summary = {"ingested": 0, "failed": 0}
    conn = get_conn()
    try:
        folders = scan_match_folders(Path(replay_dir_str))
        cur = conn.cursor()
        cur.execute(
            """
            SELECT ir.folder_name, rm.parser_version
            FROM ingested_replays ir
            LEFT JOIN replay_matches rm ON rm.match_id = ir.match_id
            WHERE ir.status != 'failed'
            """
        )
        stored_versions = {row[0]: row[1] for row in cur.fetchall()}
        plan = plan_ingestion(folders, stored_versions, rec_parser_client.current_parser_version())

        for item in plan:
            inserted_or_zero = _ingest_one_folder(conn, item["folder"])
            cur.execute(
                "SELECT status FROM ingested_replays WHERE folder_name = %s",
                (item["folder"].name,),
            )
            status = cur.fetchone()[0]
            if status == "success":
                summary["ingested"] += 1
                logger.info("reingested %s", item["folder"].name)
            else:
                summary["failed"] += 1
                logger.warning("reingest failed for %s", item["folder"].name)
        return summary
    finally:
        conn.close()
```

Create `scripts/reingest_local.py` (check `scripts/rederive_replays.py` first and match its
exact structure/style):

```python
"""Issue #66: one-shot backfill of every match folder needing (re-)ingestion from
r6-rec-parser -- covers never-ingested folders, r6data-sourced legacy matches, and any
future r6-rec-parser version bump. Run with: venv\\Scripts\\python scripts\\reingest_local.py
[replay_dir]"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from siege_coach_backend.data.replay_ingest import reingest_local_matches

if __name__ == "__main__":
    replay_dir = sys.argv[1] if len(sys.argv) > 1 else os.getenv("REPLAY_DIR")
    if not replay_dir:
        print("usage: reingest_local.py <replay_dir> (or set REPLAY_DIR)")
        sys.exit(1)
    summary = reingest_local_matches(replay_dir)
    print(f"ingested={summary['ingested']} failed={summary['failed']}")
```

- [ ] **Step 4: Run test to verify it passes**

Run: `venv\Scripts\python -m pytest tests/data/test_replay_ingest.py -k reingest_local_matches -v`
Expected: PASS (1 passed)

- [ ] **Step 5: Run the real backfill**

Run: `venv\Scripts\python scripts\reingest_local.py "C:\Program Files (x86)\Steam\steamapps\common\Tom Clancy's Rainbow Six Siege\MatchReplay"`
(or whatever path is configured as `replay_dir` for this environment)
Expected: prints `ingested=N failed=M` — verify `failed` is 0 or explainable (e.g. a genuinely
corrupt file), and spot-check a few `replay_matches` rows now have `source='rec-parser'`.

- [ ] **Step 6: Commit**

```bash
git add siege_coach_backend/data/replay_ingest.py scripts/reingest_local.py tests/data/test_replay_ingest.py
git commit -m "feat: reingest_local_matches() backfill + scripts/reingest_local.py"
```

---

### Task 12: Weapon-name casing test + documentation updates (both repos)

**Files:**
- Test: `tests/data/test_replay_ingest.py`
- Modify (Siege Coach): `CHANGELOG.md`, `CLAUDE.md`
- Modify (r6-rec-parser, separate repo at `C:\Users\mnm04\Desktop\r6-rec-parser`): `CLAUDE.md`,
  `CHANGELOG.md`

**Interfaces:** None (documentation + one regression test).

- [ ] **Step 1: Write the weapon-name casing test**

Add to `tests/data/test_replay_ingest.py`:

```python
def test_derive_local_round_stats_passes_weapon_names_through_unnormalized():
    # Documents the known casing gap (design spec): r6-rec-parser's weapon names don't all
    # exactly match Siege Coach's weapons.csv encyclopedia (e.g. "1911 TACOPS" vs
    # "1911 Tacops"). primary_weapon/secondary_weapon are plain TEXT with no FK, so this is a
    # documented, non-blocking gap -- a future enrichment feature joining against `weapons`
    # needs case-insensitive matching, not a fix here.
    round_json = {
        **LOCAL_ROUND_BASIC,
        "loadouts": [{"username": "alice", "operator": {"name": "Ash", "id": 1},
                       "primaryWeapon": "1911 TACOPS", "secondaryWeapon": None, "gadgets": []}],
    }
    rows = replay_ingest.derive_local_round_stats(round_json)
    alice = {r["username"]: r for r in rows}["alice"]
    assert alice["primary_weapon"] == "1911 TACOPS"  # passed through as-is, not normalized
```

- [ ] **Step 2: Run test to verify it passes**

Run: `venv\Scripts\python -m pytest tests/data/test_replay_ingest.py -k weapon_names_through -v`
Expected: PASS (1 passed) — this documents current behavior, doesn't change any code.

- [ ] **Step 3: Run the full test suite**

Run: `venv\Scripts\python -m pytest tests/ -v`
Expected: all tests pass. Fix any failures before proceeding.

- [ ] **Step 4: Run both eval suites**

Run: `venv\Scripts\python eval\run_eval.py`
Run: `venv\Scripts\python eval\run_live_smoke.py`
Expected: both stay at their pre-existing scores (49/49, 33/33) — this work doesn't touch the
historical or live-player-stats paths, only match-replay ingestion, so neither eval should
move. If either score changed, investigate before proceeding (a regression, not a fix to note).

- [ ] **Step 5: Update Siege Coach's CHANGELOG.md**

Add a new entry at the top of `CHANGELOG.md` (check the most recent entry's format — `v3.30`
above it — and increment to the next version number):

```markdown
## v3.31 — Local Match-Replay Ingestion via r6-rec-parser (Issue #66, Phase 4)
**[fill in eval scores after Step 4]**

### What shipped
Match-replay ingestion (`replay_matches`/`replay_operator_round_stats`/`replay_engagements`)
now sources from **r6-rec-parser** (`github.com/milanmalhotra/r6-rec-parser`, a from-scratch,
quota-free `.rec` parser) instead of r6data's replay-upload endpoint, which had a ~50-upload
lifetime cap. Full replacement, not hybrid: r6data's replay-upload is no longer called for new
matches; r6data's separate live-player-stats API (`fetch_stats`, etc.) is untouched.

- New `rec_parser_client.py` (single-door wrapper, in-process import — both repos run
  Python 3.14, so no subprocess needed).
- `derive_local_round_stats()`/`derive_local_engagements()`: same output shape as the
  r6data-sourced functions, sourced from r6-rec-parser's `matchFeedback` (100%-eval-parity
  kill feed — never `hits[]`/`shots[]`, which carry known per-hit shooter-attribution gaps).
- **Permanent staleness fix**: ingestion now triggers on `parser_version` mismatch, not a
  one-time backfill — covers never-ingested folders, r6data-sourced legacy rows, and future
  r6-rec-parser upgrades automatically. Replaces the old first-run-backlog/upload-retry model
  entirely (no longer needed once ingestion has no quota cost).
- New capability from any source for the first time: per-round loadout weapons
  (`primary_weapon`/`secondary_weapon`), real per-shot timing (unblocking `first_shooter`/
  `outcome` for local data).
- Schema: `replay_matches.source`, `replay_engagements.time_in_seconds`/`kill_sequence`.
- Backfill: `scripts/reingest_local.py` (one-shot standalone entrypoint for the same
  reingest-trigger logic `sync_replays_with_progress()` runs on every launch).

### Known limitations (documented, not blocking)
- Per-hit/per-shot shooter attribution can be unknown (no kill anchor that match) or, rarely,
  wrong in cross-firefight edge cases (r6-rec-parser issues #4/#6) — never affects the kill
  feed itself.
- `blue_score`/`orange_score` stay NULL for rec-parser-only matches (no blue/orange mapping
  available); preserved from prior r6data ingestion when backfilling an existing match.
- 22 of 97 r6-rec-parser weapon names don't exactly match `weapons.csv`'s casing — documented,
  non-blocking (plain TEXT columns, no FK).
- Positions data (also decoded by r6-rec-parser) is NOT ingested by this work — feeds a
  separate future spec for issue #55's engagement map.

### Eval scores
[fill in after Step 4 — expected unchanged: 49/49 historical, 33/33 live smoke, 7/7 API]
```

- [ ] **Step 6: Update Siege Coach's CLAUDE.md**

In `CLAUDE.md`, update the "Approved but not yet built" pointer (currently references
`hybrid-replay-ingestion`) to:

```markdown
**Just shipped:** local match-replay ingestion via r6-rec-parser (v3.31, issue #66) — see
CHANGELOG.md. Replaces r6data's replay-upload entirely; superseded the `hybrid-replay-ingestion`
design (`docs/superpowers/specs/2026-07-04-hybrid-replay-ingestion-design.md`, status:
Superseded).
```

Remove or update the "Current phase" section's version pointer to reference v3.31 instead of
v3.20 if that section still says v3.20 (check its current content first — it may have already
been updated by the v3.30 work; if so, just bump to v3.31 following the same pattern).

- [ ] **Step 7: Annotate the superseded spec (issue #66's outstanding housekeeping item)**

Edit `docs/superpowers/specs/2026-07-04-hybrid-replay-ingestion-design.md`, change the header:

```markdown
**Date:** 2026-07-04
**Status:** Superseded by `docs/superpowers/specs/2026-07-20-rec-parser-ingestion-design.md`
(issue #66) — r6-rec-parser covers everything this design's local-parse half would have, plus
shots/hits/weapons/positions this design explicitly scoped out.
```

- [ ] **Step 8: Update r6-rec-parser's CLAUDE.md (separate repo)**

In `C:\Users\mnm04\Desktop\r6-rec-parser\CLAUDE.md`, update the roadmap table's Phase 4 row:

```markdown
| 4 | Siege Coach integration (tracked in Siege-Coach issue #66) | done — match/round/kill/weapon ingestion shipped 2026-07-20 (Siege Coach v3.31); positions integration (issue #55) not yet started |
```

- [ ] **Step 9: Update r6-rec-parser's CHANGELOG.md (separate repo)**

Add an entry to `C:\Users\mnm04\Desktop\r6-rec-parser\CHANGELOG.md`'s Unreleased section (or
promote to a version section, matching that file's existing convention — check its current top
section before choosing):

```markdown
### Siege Coach integration: match-replay ingestion (2026-07-20)

- r6-rec-parser is now consumed by Siege Coach (`github.com/milanmalhotra/Siege-Coach`) as an
  in-process editable dependency, replacing r6data's replay-upload endpoint for match/round/
  kill/weapon/engagement ingestion. Design: Siege Coach's
  `docs/superpowers/specs/2026-07-20-rec-parser-ingestion-design.md`. Positions integration
  (feeding Siege-Coach issue #55) is a separate, not-yet-started follow-up.
```

- [ ] **Step 10: Commit both repos**

In Siege Coach:
```bash
git add tests/data/test_replay_ingest.py CHANGELOG.md CLAUDE.md docs/superpowers/specs/2026-07-04-hybrid-replay-ingestion-design.md
git commit -m "docs: v3.31 changelog, CLAUDE.md pointers, supersede hybrid-replay-ingestion spec"
```

In r6-rec-parser (separate repo — `cd` there first, and per that repo's own CLAUDE.md rule,
create a branch off master first rather than committing directly):
```bash
cd "C:\Users\mnm04\Desktop\r6-rec-parser"
git checkout master && git pull
git checkout -b siege-coach-integration-docs
git add CLAUDE.md CHANGELOG.md
git commit -m "docs: note Siege Coach v3.31 consumes this parser (issue #66)"
```

- [ ] **Step 11: Update GitHub issue #66**

Add a closing-progress comment to Siege-Coach issue #66 (via the GitHub MCP tool) noting v3.31
shipped, with the commit range, and check off the "Update CLAUDE.md" and "Annotate ... as
Superseded" housekeeping checklist items (leave the issue open if positions/#55 work is still
pending — only close it once that follow-up is scoped or explicitly deferred).

---

## Self-Review Notes

**Spec coverage check:**
- Architecture (in-process import, single-door client) → Task 2. ✓
- `derive_local_round_stats`/`derive_local_engagements` → Tasks 4-6. ✓
- Ingestion model (parser-version-mismatch trigger) → Task 10. ✓
- Backfill everything → Task 11. ✓
- Schema changes (source, time_in_seconds, kill_sequence) → Task 3. ✓
- Known caveats (weapon casing, blue/orange, #4/#6) → documented in Tasks 3/9/12, tested in
  Task 12. ✓
- Error handling (RecParserError, lenient mode, backfill UPDATE semantics) → Tasks 2, 9. ✓
- Testing (hand-built dicts, real fixture, integration test, plan_ingestion tests, casing
  test) → Tasks 4-7, 10, 12. ✓
- Documentation in both repos → Task 12. ✓

**Deviation from spec, noted explicitly:** the spec's Testing section listed the real-fixture
item and the hand-built-dict item as parallel bullets without specifying they'd be separate
tasks; this plan splits them (Tasks 4-6 hand-built, Task 7 real fixture) for cleaner TDD
granularity — same coverage, no scope change.

**Type/signature consistency check:** `derive_local_round_stats(round_json: dict) -> List[dict]`
used identically in Tasks 4, 5, 7, 8. `derive_local_engagements(round_json, window_secs=...)`
used identically in Tasks 6, 7, 8. `plan_ingestion`'s new signature
`(folders, stored_versions, current_version)` used identically in Tasks 10 and 11. No drift
found.
