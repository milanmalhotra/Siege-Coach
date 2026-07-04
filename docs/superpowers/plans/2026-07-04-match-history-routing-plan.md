# Match History Routing Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Route "last N matches" style questions to the locally ingested replay data (via a new
`match_history` stat_type and a deterministic SQL view + query function) instead of misfiring
into the live `season_history` API path, which has no concept of an individual match.

**Architecture:** Four layers, built bottom-up: (1) a Postgres view joining `replay_matches`/
`replay_operator_round_stats` into a per-match-per-player summary, plus two new columns on
`replay_matches` for match-level score; (2) a deterministic, parameterized Python query function
against that view — no LLM anywhere near SQL generation; (3) a router extension so
`classify_intent()` recognizes match-level questions and extracts a count/mode; (4) a new
`answer_match_history()` dispatched from `answer()`, parallel to `answer_live()`/
`answer_evaluation()`, that never touches the external r6data API. Spec:
`docs/superpowers/specs/2026-07-04-match-history-routing-design.md`.

**Tech Stack:** Python, psycopg2 (parameterized SQL, no ORM), pytest, PostgreSQL views.

## Global Constraints

- No `psql` CLI is available in this environment — apply `db/schema.sql` changes via psycopg2
  directly, using `DATABASE_URL` from `.env` (loaded via `python-dotenv`). The file is designed
  to be safely re-run in full (`CREATE TABLE IF NOT EXISTS`, `CREATE OR REPLACE VIEW`,
  `ADD COLUMN IF NOT EXISTS`), so re-running the whole file is the correct way to apply new
  additions — never hand-run just the new lines.
- `blue_score`/`orange_score` are populated for **future ingestions only**. The 10 existing
  matches are not backfilled — this is explicitly out of scope.
- Match-history questions work for **any named player** found in `replay_operator_round_stats`
  — no "local user" special-casing.
- Default match count when unqualified: **all ingested matches for that player** (no numeric
  default).
- Default mode filter when unqualified: **no filter at all** — do not default to `"ranked"`
  (unlike `season_history`'s `DEFAULT_SEASON_PLAYLIST`), since 100% of currently-ingested replays
  are `QuickMatchBomb` and a ranked default would zero-match every real question today.
  Filtering applies only when the question names a mode. An unrecognized mode value is treated
  as no filter, never as a zero-result query.
- Single-player only: if the router ever returns anything other than exactly one username for a
  `match_history` question, return a clear error rather than guessing (mirrors `evaluation`'s
  existing single-player-only scoping).
- Every live-data function in this codebase never raises — all failure modes fold into an empty
  result or an `{"error": ...}` dict. `get_match_history()` and `answer_match_history()` must
  follow this.
- No test may call the real Anthropic API or the real r6data API. DB-writing tests use the real
  local Postgres database (matching the existing pattern in `tests/test_replay_ingest.py`), not
  mocks — write with a unique test-only `match_id`/username, clean up in `try`/`finally`.

---

### Task 1: Schema — `blue_score`/`orange_score` columns + `replay_match_player_summary` view

**Files:**
- Modify: `db/schema.sql` (append after the `replay_matches` table at line 158; append the view
  at the end of the file, after line 193)
- Modify: `agent/replay_ingest.py:180-188` (`_ingest_one_folder`'s `INSERT INTO replay_matches`)
- Test: `tests/test_replay_ingest.py`

**Interfaces:**
- Produces: two new nullable `INTEGER` columns on `replay_matches` — `blue_score`,
  `orange_score`. A new view, `replay_match_player_summary`, with columns `match_id`,
  `played_at`, `map`, `mode`, `blue_score`, `orange_score`, `username`, `rounds_played`, `kills`,
  `deaths`, `shots_fired`, `shots_hit`, `shot_accuracy_pct` — one row per `(match_id, username)`.
  Task 2's `get_match_history()` queries this view by exact column name.

- [ ] **Step 1: Write the failing test**

Append to `tests/test_replay_ingest.py` (the file already defines `TEST_MATCH_ID`, the `db_conn`
fixture, and `_cleanup_test_rows` — reuse them as-is):

```python
def test_ingest_one_folder_persists_blue_orange_score(tmp_path, monkeypatch, db_conn):
    folder = tmp_path / "Match-test-fixture-score"
    folder.mkdir()
    (folder / "Match-test-fixture-score-R01.rec").write_bytes(b"fake")

    round0 = _load_round0()
    fake_response = {
        "matchID": TEST_MATCH_ID,
        "match": {"started_at_utc": "2026-01-01T00:00:00.000Z", "map": "Theme Park",
                   "mode": "QuickMatchBomb", "rounds_count": 1,
                   "blue_score": 7, "orange_score": 3},
        "rounds": [round0],
    }
    monkeypatch.setattr(replay_ingest.live_client, "upload_replay", lambda paths: fake_response)

    _cleanup_test_rows(db_conn, folder.name)
    try:
        replay_ingest._ingest_one_folder(db_conn, folder)

        cur = db_conn.cursor()
        cur.execute(
            "SELECT blue_score, orange_score FROM replay_matches WHERE match_id = %s",
            (TEST_MATCH_ID,),
        )
        assert cur.fetchone() == (7, 3)
    finally:
        _cleanup_test_rows(db_conn, folder.name)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `./venv/Scripts/python.exe -m pytest tests/test_replay_ingest.py::test_ingest_one_folder_persists_blue_orange_score -v`
Expected: FAIL — either `psycopg2.errors.UndefinedColumn: column "blue_score" does not exist`
(the ALTER hasn't been applied yet) or, if you already applied the schema change before writing
code, `assert (None, None) == (7, 3)` (the columns exist but `_ingest_one_folder` doesn't
populate them yet). Either failure is expected at this point.

- [ ] **Step 3: Add the schema changes**

In `db/schema.sql`, immediately after the `replay_matches` table definition (ends at line 158
with `);`, right before the comment `-- One row per player per round...` on line 160), insert:

```sql
-- v3.18: match history routing. blue_score/orange_score are the match's final team scores --
-- present in the raw r6data replay response but never persisted until now. Populated for
-- future ingestions only; existing matches are not backfilled.
ALTER TABLE replay_matches ADD COLUMN IF NOT EXISTS blue_score INTEGER;
ALTER TABLE replay_matches ADD COLUMN IF NOT EXISTS orange_score INTEGER;
```

At the very end of the file (after line 193's `CREATE INDEX IF NOT EXISTS idx_re_match_id ...`),
append:

```sql

-- One row per (match_id, username): a per-player summary of one ingested match, joining match
-- metadata with an aggregate over that player's rounds. Backs get_match_history() in
-- agent/replay_ingest.py -- the view does the join/aggregation once; only that function
-- queries it (never exposed to LLM-generated SQL).
CREATE OR REPLACE VIEW replay_match_player_summary AS
SELECT
    m.match_id,
    m.played_at,
    m.map,
    m.mode,
    m.blue_score,
    m.orange_score,
    r.username,
    COUNT(*) AS rounds_played,
    SUM(r.kills) AS kills,
    SUM(r.deaths) AS deaths,
    SUM(r.shots_fired) AS shots_fired,
    SUM(r.shots_hit) AS shots_hit,
    CASE WHEN SUM(r.shots_fired) > 0
         THEN ROUND(SUM(r.shots_hit)::numeric / SUM(r.shots_fired) * 100, 2)
         ELSE NULL END AS shot_accuracy_pct
FROM replay_matches m
JOIN replay_operator_round_stats r ON r.match_id = m.match_id
GROUP BY m.match_id, m.played_at, m.map, m.mode, m.blue_score, m.orange_score, r.username;
```

Apply the change to the real local database (no `psql` CLI available — this project's schema is
designed to be safely re-run in full):

```bash
./venv/Scripts/python.exe -c "
import os
from dotenv import load_dotenv
load_dotenv()
import psycopg2
conn = psycopg2.connect(os.environ['DATABASE_URL'])
cur = conn.cursor()
with open('db/schema.sql') as f:
    cur.execute(f.read())
conn.commit()
print('schema applied')
"
```

Expected output: `schema applied`, no errors. Then smoke-check the view exists and is queryable:

```bash
./venv/Scripts/python.exe -c "
import os
from dotenv import load_dotenv
load_dotenv()
import psycopg2
conn = psycopg2.connect(os.environ['DATABASE_URL'])
cur = conn.cursor()
cur.execute('SELECT * FROM replay_match_player_summary LIMIT 1')
print(cur.fetchone())
"
```

Expected: prints one real row (e.g. GreasyJam's most recent ingested match) or `None` if the
view runs but happens to return nothing — either is fine, an exception is not.

- [ ] **Step 4: Update `_ingest_one_folder` to persist the new fields**

In `agent/replay_ingest.py`, the `INSERT INTO replay_matches` call (lines 180-188) currently
reads:

```python
        cur.execute(
            """
            INSERT INTO replay_matches (match_id, played_at, map, mode, rounds_count)
            VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (match_id) DO NOTHING
            """,
            (match_id, match_meta.get("started_at_utc"), match_meta.get("map"),
             match_meta.get("mode"), match_meta.get("rounds_count")),
        )
```

Change it to:

```python
        cur.execute(
            """
            INSERT INTO replay_matches
                (match_id, played_at, map, mode, rounds_count, blue_score, orange_score)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (match_id) DO NOTHING
            """,
            (match_id, match_meta.get("started_at_utc"), match_meta.get("map"),
             match_meta.get("mode"), match_meta.get("rounds_count"),
             match_meta.get("blue_score"), match_meta.get("orange_score")),
        )
```

- [ ] **Step 5: Run test to verify it passes**

Run: `./venv/Scripts/python.exe -m pytest tests/test_replay_ingest.py -v`
Expected: all tests in the file PASS, including the new one (should be 27/27 — 26 existing + 1
new; if the existing count differs, that's fine as long as exactly one new test appears and
none regress).

- [ ] **Step 6: Commit**

```bash
git add db/schema.sql agent/replay_ingest.py tests/test_replay_ingest.py
git commit -m "feat: add blue_score/orange_score and a per-match player summary view"
```

---

### Task 2: `get_match_history()` query function

**Files:**
- Modify: `agent/replay_ingest.py` (add near `get_coaching_signals`, after its closing lines —
  read the file first to find the exact end of that function since Task 1 didn't move it)
- Test: `tests/test_replay_ingest.py`

**Interfaces:**
- Consumes: `replay_match_player_summary` view and `blue_score`/`orange_score` columns from
  Task 1.
- Produces: `get_match_history(username: str, n: Optional[int], mode: Optional[str]) -> List[dict]`.
  Each dict: `{"match_id": str, "played_at": datetime|None, "map": str|None, "mode": str|None,
  "blue_score": int|None, "orange_score": int|None, "rounds_played": int, "kills": int,
  "deaths": int, "shots_fired": int, "shots_hit": int, "shot_accuracy_pct": float|None}`.
  Ordered most-recent-first. Never raises — returns `[]` on no matches or any DB error. Task 4's
  `answer_match_history()` calls this by exact name and signature.

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_replay_ingest.py`:

```python
# The tests below exercise get_match_history() (match history routing), reusing the module-level
# db_conn fixture. Uses its own test username/match IDs, distinct from COACH_USERNAME's fixtures
# above, so the two test groups never interfere.

MATCH_HISTORY_USERNAME = "TestPlayer99"
MATCH_HISTORY_IDS = ["test-mh-1", "test-mh-2", "test-mh-3"]


def _insert_match_history_fixture(conn, match_id, played_at, map_name, mode, blue_score,
                                   orange_score, kills, deaths, shots_fired, shots_hit):
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO replay_matches
            (match_id, played_at, map, mode, rounds_count, blue_score, orange_score)
        VALUES (%s, %s, %s, %s, 1, %s, %s)
        ON CONFLICT (match_id) DO NOTHING
        """,
        (match_id, played_at, map_name, mode, blue_score, orange_score),
    )
    accuracy = round(shots_hit / shots_fired * 100, 2) if shots_fired else None
    cur.execute(
        """
        INSERT INTO replay_operator_round_stats
            (match_id, round_number, username, operator, side, shots_fired, shots_hit,
             shot_accuracy_pct, kills, deaths)
        VALUES (%s, 0, %s, 'Ash', 'Attacker', %s, %s, %s, %s, %s)
        """,
        (match_id, MATCH_HISTORY_USERNAME, shots_fired, shots_hit, accuracy, kills, deaths),
    )
    conn.commit()


def _cleanup_match_history_rows(conn, match_ids):
    cur = conn.cursor()
    cur.execute("DELETE FROM replay_operator_round_stats WHERE match_id = ANY(%s)", (match_ids,))
    cur.execute("DELETE FROM replay_matches WHERE match_id = ANY(%s)", (match_ids,))
    conn.commit()


@pytest.fixture
def match_history_fixture(db_conn):
    _cleanup_match_history_rows(db_conn, MATCH_HISTORY_IDS)
    _insert_match_history_fixture(
        db_conn, "test-mh-1", "2026-01-01T00:00:00Z", "Oregon", "QuickMatchBomb",
        4, 3, kills=3, deaths=1, shots_fired=50, shots_hit=25,
    )
    _insert_match_history_fixture(
        db_conn, "test-mh-2", "2026-01-02T00:00:00Z", "Chalet", "RankedBomb",
        5, 2, kills=5, deaths=2, shots_fired=80, shots_hit=40,
    )
    _insert_match_history_fixture(
        db_conn, "test-mh-3", "2026-01-03T00:00:00Z", "Bank", "QuickMatchBomb",
        2, 6, kills=1, deaths=4, shots_fired=30, shots_hit=9,
    )
    yield db_conn
    _cleanup_match_history_rows(db_conn, MATCH_HISTORY_IDS)


def test_get_match_history_defaults_to_all_matches_desc_by_played_at(match_history_fixture):
    rows = replay_ingest.get_match_history(MATCH_HISTORY_USERNAME, None, None)
    assert [r["match_id"] for r in rows] == ["test-mh-3", "test-mh-2", "test-mh-1"]
    assert rows[0]["blue_score"] == 2
    assert rows[0]["orange_score"] == 6
    assert rows[0]["kills"] == 1
    assert rows[0]["deaths"] == 4
    assert rows[0]["shot_accuracy_pct"] == 30.0
    assert isinstance(rows[0]["shot_accuracy_pct"], float)


def test_get_match_history_limits_to_n(match_history_fixture):
    rows = replay_ingest.get_match_history(MATCH_HISTORY_USERNAME, 2, None)
    assert [r["match_id"] for r in rows] == ["test-mh-3", "test-mh-2"]


def test_get_match_history_filters_by_known_mode(match_history_fixture):
    rows = replay_ingest.get_match_history(MATCH_HISTORY_USERNAME, None, "ranked")
    assert [r["match_id"] for r in rows] == ["test-mh-2"]


def test_get_match_history_unrecognized_mode_applies_no_filter(match_history_fixture):
    rows = replay_ingest.get_match_history(MATCH_HISTORY_USERNAME, None, "banana")
    assert len(rows) == 3


def test_get_match_history_no_matches_for_unknown_player(match_history_fixture):
    rows = replay_ingest.get_match_history("NobodyEverPlayedThis", None, None)
    assert rows == []


def test_get_match_history_username_case_insensitive(match_history_fixture):
    rows = replay_ingest.get_match_history(MATCH_HISTORY_USERNAME.lower(), None, None)
    assert len(rows) == 3
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `./venv/Scripts/python.exe -m pytest tests/test_replay_ingest.py -k match_history -v`
Expected: all 6 new tests FAIL with `AttributeError: module 'replay_ingest' has no attribute
'get_match_history'`.

- [ ] **Step 3: Implement `get_match_history()`**

Add to `agent/replay_ingest.py`, after `get_coaching_signals()`'s closing lines:

```python
MODE_PATTERNS = {
    "ranked": "%ranked%",
    "quick-match": "%quick%",
    "standard": "%standard%",
    "event": "%event%",
    "arcade": "%arcade%",
    "dual-front": "%dual%",
}


def get_match_history(username: str, n: Optional[int], mode: Optional[str]) -> List[dict]:
    """
    Returns one row per ingested match involving `username` (case-insensitive), most recent
    first: {"match_id", "played_at", "map", "mode", "blue_score", "orange_score",
    "rounds_played", "kills", "deaths", "shots_fired", "shots_hit", "shot_accuracy_pct"}.
    `n` limits to the most recent N matches when a positive int, otherwise returns all ingested
    matches for this player. `mode` filters via MODE_PATTERNS when it's a recognized key; an
    unrecognized or None mode applies no filter at all -- a typo or an unmapped mode string
    should never silently zero-out the answer. Never raises: returns [] on no matches or any DB
    error, matching every other live-data function's contract in this codebase.
    """
    try:
        conn = get_conn()
        try:
            cur = conn.cursor()
            query = """
                SELECT match_id, played_at, map, mode, blue_score, orange_score,
                       rounds_played, kills, deaths, shots_fired, shots_hit, shot_accuracy_pct
                FROM replay_match_player_summary
                WHERE LOWER(username) = LOWER(%s)
            """
            params = [username]

            pattern = MODE_PATTERNS.get(mode) if mode else None
            if pattern:
                query += " AND mode ILIKE %s"
                params.append(pattern)

            query += " ORDER BY played_at DESC"

            if isinstance(n, int) and n > 0:
                query += " LIMIT %s"
                params.append(n)

            cur.execute(query, params)
            columns = ["match_id", "played_at", "map", "mode", "blue_score", "orange_score",
                       "rounds_played", "kills", "deaths", "shots_fired", "shots_hit",
                       "shot_accuracy_pct"]
            rows = []
            for row in cur.fetchall():
                d = dict(zip(columns, row))
                if d["shot_accuracy_pct"] is not None:
                    d["shot_accuracy_pct"] = float(d["shot_accuracy_pct"])
                rows.append(d)
            return rows
        finally:
            conn.close()
    except Exception:
        return []
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `./venv/Scripts/python.exe -m pytest tests/test_replay_ingest.py -v`
Expected: all tests PASS (previous count + 6 new).

- [ ] **Step 5: Commit**

```bash
git add agent/replay_ingest.py tests/test_replay_ingest.py
git commit -m "feat: add get_match_history() query function for replay data"
```

---

### Task 3: Router — `match_history` stat_type, `match_count`, `mode`

**Files:**
- Modify: `agent/router.py`
- Test: `tests/test_router.py`

**Interfaces:**
- Consumes: nothing from Tasks 1/2 (router.py has no DB access).
- Produces: `classify_intent(question)` returns a dict that always contains `"match_count":
  int|None` and, reusing the existing key name pattern, a new `"mode": str|None` key — both
  present in the success dict and the JSON-parse-failure fallback dict. Task 4 reads
  `classification.get("match_count")` and `classification.get("mode")`.

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_router.py`:

```python
def test_classify_intent_passes_through_match_history_fields():
    mocked_response = json.dumps({
        "intent": "live_player",
        "usernames": ["GreasyJam"],
        "platform": None,
        "stat_type": "match_history",
        "operator": None,
        "playlist": None,
        "match_count": 3,
        "mode": "ranked",
    })
    with patch.object(router, "ask_model", return_value=mocked_response):
        result = router.classify_intent("How did GreasyJam do in his last 3 ranked matches?")

    assert result["stat_type"] == "match_history"
    assert result["match_count"] == 3
    assert result["mode"] == "ranked"


def test_classify_intent_match_history_fields_missing_default_to_none():
    mocked_response = json.dumps({
        "intent": "live_player",
        "usernames": ["GreasyJam"],
        "platform": None,
        "stat_type": "match_history",
        "operator": None,
        "playlist": None,
        # no "match_count" or "mode" keys at all -- simulates an unqualified question
    })
    with patch.object(router, "ask_model", return_value=mocked_response):
        result = router.classify_intent("How's GreasyJam been doing in his recent matches?")

    assert result["match_count"] is None
    assert result["mode"] is None
```

Update the existing exact-dict fallback test
(`test_classify_intent_parse_failure_falls_back_with_operator_none`) — its expected dict gains
the two new keys:

```python
def test_classify_intent_parse_failure_falls_back_with_operator_none():
    with patch.object(router, "ask_model", return_value="not json"):
        result = router.classify_intent("some question")

    assert result == {
        "intent": "historical",
        "usernames": [],
        "platform": None,
        "stat_type": None,
        "operator": None,
        "playlist": None,
        "match_count": None,
        "mode": None,
    }
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `./venv/Scripts/python.exe -m pytest tests/test_router.py -v`
Expected: the two new tests FAIL with `KeyError: 'match_count'`, and the updated fallback test
FAILS (dict mismatch — no `match_count`/`mode` keys yet). All other existing tests PASS.

- [ ] **Step 3: Implement the router changes**

Three edits in `agent/router.py`.

**(a)** In `CLASSIFY_SYSTEM_PROMPT`'s JSON shape block, change the intents list from three to
four (add `match_history`) and add two new fields. Current:

```
{"intent": "historical" or "live_player" or "out_of_scope",
 "usernames": [string, ...] or [],
 "platform": "uplay" or "psn" or "xbl" or "steam" or null,
 "stat_type": "account_info" or "stats" or "operator_stats" or "evaluation" or "ban_status" or "season_history" or "playtime" or null,
 "operator": string or null,
 "playlist": "ranked" or "quick-match" or "standard" or "event" or "arcade" or "dual-front" or null}
```

Change to:

```
{"intent": "historical" or "live_player" or "out_of_scope",
 "usernames": [string, ...] or [],
 "platform": "uplay" or "psn" or "xbl" or "steam" or null,
 "stat_type": "account_info" or "stats" or "operator_stats" or "evaluation" or "ban_status" or "season_history" or "playtime" or "match_history" or null,
 "operator": string or null,
 "playlist": "ranked" or "quick-match" or "standard" or "event" or "arcade" or "dual-front" or null,
 "match_count": integer or null,
 "mode": "ranked" or "quick-match" or "standard" or "event" or "arcade" or "dual-front" or null}
```

**(b)** In the `Rules:` list, add a new stat_type bullet in the `stat_type` choices block,
immediately after the existing `"season_history"` bullet:

```
  - "match_history" for questions about specific recent games/matches/sessions -- "how did I do
    in my last N matches", "recent games", "how'd I do last night/this week/yesterday" -- as
    opposed to "season_history", which is for season-level or long-run trend questions ("this
    season", "over the seasons", "am I improving"). If the question is ambiguous between the
    two, prefer "season_history" only when it explicitly says "season" or names a season;
    otherwise prefer "match_history" for anything framed around a count of games or a recent
    time window.
```

Then add two new top-level rules, after the existing `"playlist"` rule:

```
- Set "match_count" only when the question names a specific number of matches (e.g. "last 3
  matches" -> 3). Set it to null when no number is named (the caller returns all ingested
  matches for that player) or when stat_type is not "match_history".
- Set "mode" only when the question explicitly names a mode/playlist for a match_history
  question, using the same normalized spellings as "playlist" above. Set it to null when no mode
  is named (the caller applies no filter) or when stat_type is not "match_history".
```

**(c)** In `classify_intent()`: update the docstring's returned-shape line to mention
`"match_count": int|None, "mode": str|None`, add both keys (as `None`) to the parse-failure
fallback dict, and add both to the returned dict:

```python
    except (json.JSONDecodeError, ValueError):
        return {"intent": "historical", "usernames": [], "platform": None, "stat_type": None,
                "operator": None, "playlist": None, "match_count": None, "mode": None}
```

```python
    return {
        "intent": result.get("intent"),
        "usernames": usernames,
        "platform": result.get("platform"),
        "stat_type": result.get("stat_type"),
        "operator": result.get("operator"),
        "playlist": result.get("playlist"),
        "match_count": result.get("match_count"),
        "mode": result.get("mode"),
    }
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `./venv/Scripts/python.exe -m pytest tests/test_router.py -v`
Expected: all tests PASS.

- [ ] **Step 5: Commit**

```bash
git add agent/router.py tests/test_router.py
git commit -m "feat: add match_history stat_type and match_count/mode extraction to the router"
```

---

### Task 4: `answer_match_history()` and dispatch wiring

**Files:**
- Modify: `agent/agent.py` (imports at the top; `_attach_narration`; `answer()`'s dispatch block;
  add `answer_match_history()`)
- Test: `tests/test_agent_match_history.py` (new file)

**Interfaces:**
- Consumes: `get_match_history(username, n, mode)` from Task 2; `classification["stat_type"] ==
  "match_history"`, `classification.get("match_count")`, `classification.get("mode")` from
  Task 3.
- Produces: `answer_match_history(question: str, classification: dict) -> dict` returning
  `{"sql": None, "rows": [...], "error": str|None, "retries": 0, "source":
  "replay_match_history"}`. `answer()` dispatches to it when `stat_type == "match_history"`.
  `_attach_narration()` treats `"replay_match_history"` as narration-eligible, same as `"sql"`/
  `"live"`.

- [ ] **Step 1: Write the failing tests**

Create `tests/test_agent_match_history.py`:

```python
from unittest.mock import patch

import agent

MATCH_ROWS = [
    {"match_id": "m3", "played_at": "2026-01-03T00:00:00Z", "map": "Bank", "mode": "QuickMatchBomb",
     "blue_score": 2, "orange_score": 6, "rounds_played": 1, "kills": 1, "deaths": 4,
     "shots_fired": 30, "shots_hit": 9, "shot_accuracy_pct": 30.0},
    {"match_id": "m2", "played_at": "2026-01-02T00:00:00Z", "map": "Chalet", "mode": "RankedBomb",
     "blue_score": 5, "orange_score": 2, "rounds_played": 1, "kills": 5, "deaths": 2,
     "shots_fired": 80, "shots_hit": 40, "shot_accuracy_pct": 50.0},
]


def _classification(usernames=("GreasyJam",), match_count=None, mode=None):
    return {"intent": "live_player", "usernames": list(usernames), "platform": None,
            "stat_type": "match_history", "operator": None, "playlist": None,
            "match_count": match_count, "mode": mode}


def test_answer_match_history_happy_path():
    with patch.object(agent, "get_match_history", return_value=MATCH_ROWS) as mock_fn:
        result = agent.answer_match_history("How did GreasyJam do in his last matches?",
                                             _classification())

    assert result["error"] is None
    assert result["source"] == "replay_match_history"
    assert result["rows"] == MATCH_ROWS
    mock_fn.assert_called_once_with("GreasyJam", None, None)


def test_answer_match_history_passes_through_count_and_mode():
    with patch.object(agent, "get_match_history", return_value=MATCH_ROWS) as mock_fn:
        agent.answer_match_history("How did GreasyJam do in his last 2 ranked matches?",
                                    _classification(match_count=2, mode="ranked"))

    mock_fn.assert_called_once_with("GreasyJam", 2, "ranked")


def test_answer_match_history_rejects_multiple_usernames():
    with patch.object(agent, "get_match_history") as mock_fn:
        result = agent.answer_match_history(
            "How did GreasyJam and Xquiset do in their last matches?",
            _classification(usernames=("GreasyJam", "Xquiset")),
        )

    assert result["rows"] == []
    assert result["error"] == "Match history is only supported for one player at a time."
    mock_fn.assert_not_called()


def test_answer_match_history_zero_matches_is_an_error_not_empty_success():
    with patch.object(agent, "get_match_history", return_value=[]):
        result = agent.answer_match_history("How did NobodyReal do in his last matches?",
                                             _classification(usernames=("NobodyReal",)))

    assert result["rows"] == []
    assert result["error"] is not None
    assert "NobodyReal" in result["error"]


def test_answer_dispatches_match_history_stat_type_to_answer_match_history():
    classification = _classification(match_count=5)
    with patch.object(agent, "classify_intent", return_value=classification), \
         patch.object(agent, "answer_match_history",
                      return_value={"sql": None, "rows": MATCH_ROWS, "error": None,
                                    "retries": 0, "source": "replay_match_history"}) as mock_fn, \
         patch.object(agent, "narrate_rows", return_value="Some prose."):
        result = agent.answer("How did GreasyJam do in his last 5 matches?", narrate=True)

    mock_fn.assert_called_once()
    assert result["source"] == "replay_match_history"
    assert result["narration"] == "Some prose."
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `./venv/Scripts/python.exe -m pytest tests/test_agent_match_history.py -v`
Expected: all 5 tests FAIL — `AttributeError: module 'agent' has no attribute
'answer_match_history'` (or `get_match_history`, for the tests that patch it).

- [ ] **Step 3: Implement the wiring**

**(a)** In `agent/agent.py`, the import block (lines 16-22) currently reads:

```python
from model import ask_model
from schema_context import get_schema_context
from router import classify_intent
from live_stats import get_live_stats
from replay_ingest import get_coaching_signals
import evaluation
import replay_ingest
```

Change the `replay_ingest` import line to:

```python
from replay_ingest import get_coaching_signals, get_match_history
```

**(b)** Add `answer_match_history()` directly after `answer_live()`'s closing lines (right
before `_attach_narration()`, which currently starts at line 513):

```python
def answer_match_history(question: str, classification: dict) -> dict:
    """
    Returns {"sql": None, "rows": [...], "error": str|None, "retries": 0,
             "source": "replay_match_history"}.
    Answers "last N matches" style questions from locally ingested replay data -- 100% local
    Postgres, never calls the external r6data API. Single-player only: if classification
    contains anything other than exactly one username, returns an error rather than guessing
    which player to answer for (mirrors answer_evaluation()'s single-player-only scoping).
    Never raises -- matches every other live-data function's contract in this codebase.
    """
    usernames = classification.get("usernames") or []

    if len(usernames) != 1:
        return {
            "sql": None, "rows": [], "retries": 0, "source": "replay_match_history",
            "error": "Match history is only supported for one player at a time.",
        }

    username = usernames[0]
    match_count = classification.get("match_count")
    n = match_count if isinstance(match_count, int) and match_count > 0 else None
    mode = classification.get("mode")

    rows = get_match_history(username, n, mode)

    if not rows:
        mode_note = f" in {mode}" if mode else ""
        return {
            "sql": None, "rows": [], "retries": 0, "source": "replay_match_history",
            "error": f"No ingested match history found for {username}{mode_note}.",
        }

    return {"sql": None, "rows": rows, "error": None, "retries": 0,
            "source": "replay_match_history"}
```

**(c)** `_attach_narration()`'s eligibility check currently reads (around line 517-522):

```python
    if (
        result.get("source") in ("sql", "live")
        and "scores" not in result
        and result.get("rows")
        and result.get("error") is None
    ):
```

Change the tuple to:

```python
    if (
        result.get("source") in ("sql", "live", "replay_match_history")
        and "scores" not in result
        and result.get("rows")
        and result.get("error") is None
    ):
```

**(d)** In `answer()`'s dispatch block (currently):

```python
    if classification["intent"] == "live_player":
        if verbose:
            print(f"\n[routed to LIVE player lookup] {classification}\n")
        if classification.get("stat_type") == "evaluation":
            return answer_evaluation(question, classification)
        live_result = answer_live(question, classification)
        return _attach_narration(question, live_result) if narrate else live_result
```

Change to:

```python
    if classification["intent"] == "live_player":
        if verbose:
            print(f"\n[routed to LIVE player lookup] {classification}\n")
        if classification.get("stat_type") == "evaluation":
            return answer_evaluation(question, classification)
        if classification.get("stat_type") == "match_history":
            match_result = answer_match_history(question, classification)
            return _attach_narration(question, match_result) if narrate else match_result
        live_result = answer_live(question, classification)
        return _attach_narration(question, live_result) if narrate else live_result
```

**(e)** Update `answer()`'s docstring line `source is "sql" (default, historical dataset),
"live" (a specific player's live stats), or "out_of_scope".` to:
`source is "sql" (default, historical dataset), "live" (a specific player's live stats),
"replay_match_history" (locally ingested replay data), or "out_of_scope".`

- [ ] **Step 4: Run tests to verify they pass**

Run: `./venv/Scripts/python.exe -m pytest tests/test_agent_match_history.py -v`
Expected: all 5 tests PASS.

- [ ] **Step 5: Commit**

```bash
git add agent/agent.py tests/test_agent_match_history.py
git commit -m "feat: wire match_history stat_type to answer_match_history()"
```

---

### Task 5: Whole-suite verification and CHANGELOG

**Files:**
- Modify: `CHANGELOG.md` (new version section at top)
- No production code changes expected — this task verifies and records.

**Interfaces:**
- Consumes: everything from Tasks 1-4.
- Produces: a green full suite and a CHANGELOG entry.

- [ ] **Step 1: Run the full test suite**

Run: `./venv/Scripts/python.exe -m pytest tests/ -q`
Expected: 0 failed. Confirm the total passed count equals the pre-Task-1 baseline plus 14 new
tests: 1 from Task 1, 6 from Task 2, 2 net-new from Task 3 (a third Task 3 test updates an
existing test rather than adding one), 5 from Task 4. Report the actual before/after numbers in
the CHANGELOG entry.

- [ ] **Step 2: Run the historical eval and live smoke eval (regression check only)**

Run: `./venv/Scripts/python.exe eval/run_eval.py` and
`./venv/Scripts/python.exe eval/run_live_smoke.py`
Expected: both stay at whatever their current passing score already is (this feature adds a new
stat_type; it does not touch any existing routing path, and per the spec, no new eval cases are
required to close this work — that's a natural follow-up, not a blocker). If either score drops
from its pre-existing value, stop and report — that means something in this branch regressed an
unrelated path, which the spec did not anticipate.

- [ ] **Step 3: Add the CHANGELOG entry**

Add at the top of `CHANGELOG.md` (after whatever the current top entry is), following the house
format (version header, bold test-count line, What changed / Why / Status). Content to cover:
the new `match_history` stat_type and its `match_count`/`mode` fields; the `blue_score`/
`orange_score` columns (future-ingestions-only, no backfill) and the `replay_match_player_summary`
view; `get_match_history()` and `answer_match_history()`; the deliberate no-default-mode-filter
choice and why (100% of current data is `QuickMatchBomb`); closes known-open item (1) from the
v3.16 changelog entry (item (2) closed in v3.17); explicit out-of-scope items from the spec
(per-player win/loss, backfill, two-player match-history comparisons, round-by-round detail
within a match); and a note that new eval cases for `match_history` are a natural follow-up, not
included here.

- [ ] **Step 4: Commit**

```bash
git add CHANGELOG.md
git commit -m "docs: changelog entry for match history routing"
```
