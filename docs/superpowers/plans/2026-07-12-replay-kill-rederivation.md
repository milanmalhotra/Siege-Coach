# Replay Kill Re-Derivation (Issue #58) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Fix the replay-kill undercount (issue #58) by re-deriving kills/deaths/engagements from the complete `gameEvents`/`deathTimings` arrays instead of the incomplete `analysis.hits`, then backfill every stored match.

**Architecture:** Two pure derivation functions in `siege_coach_backend/data/replay_ingest.py` change their kill/death sources; a shared insert helper keeps ingestion and a new re-derivation backfill on identical SQL; `db/schema.sql` gains three additive changes in its re-runnable idiom. Spec: `docs/superpowers/specs/2026-07-12-replay-kill-rederivation-design.md`.

**Tech Stack:** Python 3 (venv), psycopg2, PostgreSQL, pytest.

## Global Constraints

- Branch: `replay-kill-rederivation` (already exists, tracks `origin/master`). Commit after every task; do NOT push or merge — the finishing flow handles that.
- Run Python via `venv/Scripts/python` from the repo root (system python is a broken 3.8). Run pytest via `venv/Scripts/python -m pytest`.
- DB-backed tests hit the REAL local Postgres (existing convention in `tests/data/test_replay_ingest.py`) using `.env`'s `DATABASE_URL`; each test cleans up its own rows in `finally`/fixture teardown.
- `db/schema.sql` is designed to be safely re-run in full — every new statement must be idempotent (`ADD COLUMN IF NOT EXISTS`, `ALTER COLUMN ... DROP NOT NULL`). No migration framework.
- Live-data functions never raise: fold failures into empty results/logs (existing contract).
- The three `outcome` values (`shooter_won_no_return_fire`, `shooter_won_after_return_fire`, `shooter_won_despite_taking_first_shot`) keep their exact existing semantics — no relabeling.
- NULL means "unknown/undefined", 0 means "genuinely zero" — this schema's existing convention, now extended to shot telemetry.

### Fixture ground truth (verified 2026-07-12 with diagnostic scripts against `tests/fixtures/_replay_response.json`)

Round 0 (`raw["rounds"][0]`), per the NEW rules — kills from `gameEvents`, deaths from `deathTimings`:

- Kills: GreasyJam 3, Alpha11719 1, Xquiset 1 (total 5; hits-based counting only found the 3 GreasyJam kills).
- Deaths (5): chibbing.npc, mona.lyssa, YunFox7, Brother_Clutch, Maximusbman1 — 1 each.
- Guard-flagged (≥1 kill but zero `analysis.shots` rows): **Alpha11719** only.
- Engagements (5, in `timeSecs` order):

| player_a | player_b | headshot | first_shooter | outcome |
|---|---|---|---|---|
| GreasyJam | chibbing.npc | True | GreasyJam | shooter_won_no_return_fire |
| GreasyJam | mona.lyssa | True | mona.lyssa | shooter_won_despite_taking_first_shot |
| GreasyJam | YunFox7 | True | YunFox7 | shooter_won_despite_taking_first_shot |
| Alpha11719 | Brother_Clutch | False | None | None |
| Xquiset | Maximusbman1 | True | Xquiset | shooter_won_no_return_fire |

- Every round dict carries a top-level `parserVersion` key = `"r6-parser-1.0.0"`.
- GreasyJam round-0 accuracy stats are unchanged (not guard-flagged): shots_fired 109, shots_hit 3, accuracy 2.75, headshots 3, headshot_pct 100.0.

---

### Task 1: Schema additions

**Files:**
- Modify: `db/schema.sql` (append after the existing `replay_engagements` ALTER at line ~229, before the `replay_match_player_summary` view)

**Interfaces:**
- Produces: `replay_matches.parser_version TEXT NULL`; `replay_operator_round_stats.shots_fired/shots_hit/headshots` now nullable; `replay_engagements.headshot BOOLEAN NULL`. Tasks 2–5 write these.

- [ ] **Step 1: Append the new statements to `db/schema.sql`**

```sql
-- Issue #58 (kill re-derivation): which upstream parser produced the stored raw_response and
-- the derived rows. Stamped by ingestion and by scripts/rederive_replays.py; NULL for matches
-- never re-derived (each round in raw_response carries a top-level "parserVersion").
ALTER TABLE replay_matches ADD COLUMN IF NOT EXISTS parser_version TEXT;

-- Issue #58: parser-v1.0.0 shots/hits telemetry is provably missing for some player-rounds
-- (a player with a recorded kill but zero shots rows). For those rows the whole accuracy
-- family is NULL ("telemetry missing"), distinct from 0 ("genuinely fired nothing").
-- ALTER COLUMN ... DROP NOT NULL is idempotent, matching this file's re-runnable convention.
ALTER TABLE replay_operator_round_stats ALTER COLUMN shots_fired DROP NOT NULL;
ALTER TABLE replay_operator_round_stats ALTER COLUMN shots_hit DROP NOT NULL;
ALTER TABLE replay_operator_round_stats ALTER COLUMN headshots DROP NOT NULL;

-- Issue #58: whether the killing blow was a headshot, straight off the gameEvents kill flag.
-- NULL for legacy rows never re-derived (pre-v3.18 matches with no stored raw_response).
ALTER TABLE replay_engagements ADD COLUMN IF NOT EXISTS headshot BOOLEAN;
```

- [ ] **Step 2: Apply the schema to the local DB**

Run from the repo root:
```powershell
venv/Scripts/python -c "from siege_coach_backend.data.connection import get_conn; c = get_conn(); c.cursor().execute(open('db/schema.sql', encoding='utf-8').read()); c.commit(); c.close(); print('schema applied')"
```
Expected: `schema applied` (no exception).

- [ ] **Step 3: Verify the columns exist and are nullable**

```powershell
venv/Scripts/python -c "from siege_coach_backend.data.connection import get_conn; c = get_conn(); cur = c.cursor(); cur.execute(\"SELECT column_name, is_nullable FROM information_schema.columns WHERE table_name IN ('replay_matches','replay_operator_round_stats','replay_engagements') AND column_name IN ('parser_version','shots_fired','shots_hit','headshots','headshot')\"); print(sorted(cur.fetchall())); c.close()"
```
Expected output contains: `('headshot', 'YES')`, `('headshots', 'YES')`, `('parser_version', 'YES')`, `('shots_fired', 'YES')`, `('shots_hit', 'YES')`.

- [ ] **Step 4: Run the existing test suite to confirm nothing broke**

Run: `venv/Scripts/python -m pytest tests/ -q`
Expected: all pass (schema changes are purely additive/loosening).

- [ ] **Step 5: Commit**

```bash
git add db/schema.sql
git commit -m "feat(schema): parser_version, nullable shot telemetry, engagement headshot (#58)"
```

---

### Task 2: `derive_operator_round_stats()` — kills from gameEvents, deaths from deathTimings, telemetry guard

**Files:**
- Modify: `siege_coach_backend/data/replay_ingest.py` (`derive_operator_round_stats`, lines ~73-139; add module-level helper `_parse_kill_events`)
- Test: `tests/data/test_replay_ingest.py`

**Interfaces:**
- Produces: `_parse_kill_events(analysis: dict) -> List[dict]` returning `[{"killer": str, "victim": str, "time_secs": float, "headshot": bool}, ...]` — Task 3 reuses it. `derive_operator_round_stats()` keeps its exact signature and row keys; `shots_fired`/`shots_hit`/`headshots` values may now be `None`.

- [ ] **Step 1: Update/add the failing tests**

In `tests/data/test_replay_ingest.py`:

**(a)** Add after `test_derive_operator_round_stats_computes_accuracy_and_kills` (which stays unchanged — GreasyJam's round-0 numbers are the same under the new rules):

```python
def test_derive_operator_round_stats_counts_all_gameevents_kills():
    # Issue #58: analysis.hits misses kills entirely (only 3 of round 0's 5 kills have isKill
    # hit rows). gameEvents is the complete record, corroborated by deathTimings (5 == 5).
    round0 = _load_round0()
    rows = replay_ingest.derive_operator_round_stats(round0)
    by_username = {r["username"]: r for r in rows}
    assert sum(r["kills"] for r in rows) == 5
    assert sum(r["deaths"] for r in rows) == 5
    assert by_username["Alpha11719"]["kills"] == 1  # invisible to hits-based counting
    assert by_username["Xquiset"]["kills"] == 1     # invisible to hits-based counting


def test_derive_operator_round_stats_nulls_accuracy_family_when_telemetry_missing():
    # Alpha11719 has a confirmed kill (gameEvents) but ZERO rows in analysis.shots -- shot
    # telemetry is provably missing for him, so the whole accuracy family must be None
    # ("unknown"), never a false "0 shots fired" sitting next to a real kill.
    round0 = _load_round0()
    rows = replay_ingest.derive_operator_round_stats(round0)
    alpha = {r["username"]: r for r in rows}["Alpha11719"]
    assert alpha["kills"] == 1
    assert alpha["shots_fired"] is None
    assert alpha["shots_hit"] is None
    assert alpha["shot_accuracy_pct"] is None
    assert alpha["headshots"] is None
    assert alpha["headshot_pct"] is None
```

**(b)** Replace `test_derive_operator_round_stats_handles_zero_shots_fired` (Alpha11719 is now the guard case, so the genuine-zero-shots case needs a synthetic round; place the constant just above the test):

```python
# Hand-built round: one player genuinely fires nothing and gets no kill. The telemetry guard
# must NOT fire -- 0 keeps meaning "fired nothing", None keeps meaning "telemetry missing".
ZERO_SHOTS_ROUND = {
    "header": {"players": [
        {"username": "Quiet", "loadout": {}},
        {"username": "Busy", "loadout": {}},
    ]},
    "analysis": {
        "players": [
            {"playerIndex": 0, "username": "Quiet", "operator": "Rook", "isAttacker": False, "teamIndex": 0},
            {"playerIndex": 1, "username": "Busy", "operator": "Ash", "isAttacker": True, "teamIndex": 1},
        ],
        "shots": [{"playerIndex": 1, "timeInSeconds": 1.0}],
        "hits": [],
        "gameEvents": [],
        "deathTimings": [],
        "outcome": {"winningTeam": 1},
    },
}


def test_derive_operator_round_stats_zero_shots_without_kills_stays_zero():
    rows = replay_ingest.derive_operator_round_stats(ZERO_SHOTS_ROUND)
    quiet = {r["username"]: r for r in rows}["Quiet"]
    assert quiet["shots_fired"] == 0
    assert quiet["shots_hit"] == 0
    assert quiet["shot_accuracy_pct"] is None
    assert quiet["headshots"] == 0
    assert quiet["headshot_pct"] is None
```

**(c)** Add killer-less-death and unparseable-event tests (constants above the tests):

```python
# Hand-built round: a death with no kill event (bleed-out/suicide). deathTimings must count
# it; nobody gets kill credit.
KILLERLESS_DEATH_ROUND = {
    "header": {"players": [
        {"username": "Faller", "loadout": {}},
        {"username": "Other", "loadout": {}},
    ]},
    "analysis": {
        "players": [
            {"playerIndex": 0, "username": "Faller", "operator": "Ash", "isAttacker": True, "teamIndex": 0},
            {"playerIndex": 1, "username": "Other", "operator": "Rook", "isAttacker": False, "teamIndex": 1},
        ],
        "shots": [],
        "hits": [],
        "gameEvents": [],
        "deathTimings": [{"username": "Faller", "timeSecs": 30.0}],
        "outcome": {"winningTeam": 1},
    },
}


def test_derive_operator_round_stats_counts_killerless_death():
    rows = replay_ingest.derive_operator_round_stats(KILLERLESS_DEATH_ROUND)
    by_username = {r["username"]: r for r in rows}
    assert by_username["Faller"]["deaths"] == 1
    assert sum(r["kills"] for r in rows) == 0


# Hand-built round: kill events that don't parse to two known usernames must be skipped and
# logged -- never raise, never guess (spec rule). The structured death still counts.
MALFORMED_KILL_EVENTS_ROUND = {
    "header": {"players": [
        {"username": "A", "loadout": {}},
        {"username": "B", "loadout": {}},
    ]},
    "analysis": {
        "players": [
            {"playerIndex": 0, "username": "A", "operator": "Ash", "isAttacker": True, "teamIndex": 0},
            {"playerIndex": 1, "username": "B", "operator": "Rook", "isAttacker": False, "teamIndex": 1},
        ],
        "shots": [],
        "hits": [],
        "gameEvents": [
            {"type": "kill", "timeSecs": 5.0, "text": "A eliminated B", "headshot": False},
            {"type": "kill", "timeSecs": 6.0, "text": "Stranger killed B", "headshot": False},
            {"type": "kill", "timeSecs": 7.0},
        ],
        "deathTimings": [{"username": "B", "timeSecs": 6.0}],
        "outcome": {"winningTeam": 0},
    },
}


def test_derive_operator_round_stats_skips_unparseable_kill_events():
    rows = replay_ingest.derive_operator_round_stats(MALFORMED_KILL_EVENTS_ROUND)
    by_username = {r["username"]: r for r in rows}
    assert sum(r["kills"] for r in rows) == 0
    assert by_username["B"]["deaths"] == 1
```

**(d)** `test_derive_operator_round_stats_deduplicates_dbno_and_kill_hit_entries` keeps its assertion (`chibbing.npc` deaths == 1) but its comment is now about deathTimings; update the comment to:

```python
def test_derive_operator_round_stats_deduplicates_dbno_and_kill_hit_entries():
    # chibbing.npc died exactly once. Deaths now count from deathTimings (one entry per death,
    # can't double-count); this stays as a regression guard on the old hits-based bug where a
    # single bullet's DBNO + kill-confirmation duplicate entries could count twice.
    round0 = _load_round0()
    rows = replay_ingest.derive_operator_round_stats(round0)
    by_username = {r["username"]: r for r in rows}
    assert by_username["chibbing.npc"]["deaths"] == 1
```

- [ ] **Step 2: Run the new/updated tests to verify they fail**

Run: `venv/Scripts/python -m pytest tests/data/test_replay_ingest.py -q -k "derive_operator_round_stats"`
Expected: FAIL — `counts_all_gameevents_kills` (sum is 3, not 5), `nulls_accuracy_family` (0 is not None), `counts_killerless_death` (KeyError or 0 deaths), `skips_unparseable_kill_events` (KeyError on missing keys or wrong counts). `zero_shots_without_kills_stays_zero` may error on the synthetic dict (old code requires `hits` keys it has — it should pass or fail harmlessly; note the result).

- [ ] **Step 3: Implement**

In `siege_coach_backend/data/replay_ingest.py`, add `_parse_kill_events` above `derive_operator_round_stats`:

```python
def _parse_kill_events(analysis: dict) -> List[dict]:
    """
    Parses analysis.gameEvents kill entries into structured rows:
    [{"killer", "victim", "time_secs", "headshot"}, ...]. gameEvents is the COMPLETE kill
    record in stored replay responses -- analysis.hits is not (issue #58: hits found only 10
    of 22 kills in the verified fixture, while gameEvents kill counts match deathTimings
    exactly in every round). killer/victim come from the event's "X killed Y" text, validated
    against the round's known usernames; an event that doesn't parse to two known usernames
    is logged and skipped -- never raise, never guess.
    """
    known = {p["username"] for p in analysis["players"]}
    events = []
    for event in analysis.get("gameEvents", []):
        if event.get("type") != "kill":
            continue
        text = event.get("text") or ""
        if " killed " not in text:
            logger.warning("skipping unparseable kill event text=%r", text)
            continue
        killer, victim = text.split(" killed ", 1)
        if killer not in known or victim not in known:
            logger.warning("skipping kill event with unknown players text=%r", text)
            continue
        events.append({
            "killer": killer,
            "victim": victim,
            "time_secs": event.get("timeSecs"),
            "headshot": bool(event.get("headshot", False)),
        })
    return events
```

Replace `derive_operator_round_stats` entirely with:

```python
def derive_operator_round_stats(round_data: dict) -> List[dict]:
    """
    Given one round's raw dict (round_data["analysis"] must contain "players", "shots",
    "hits", "gameEvents", "deathTimings"; round_data["header"]["players"] must contain
    "username"/"loadout"), returns one row per player: {"username", "operator", "side",
    "shots_fired", "shots_hit", "shot_accuracy_pct", "kills", "deaths", "headshots",
    "headshot_pct", "primary_weapon", "secondary_weapon", "is_clutch"}.

    Kills count from gameEvents kill events and deaths from deathTimings -- the two COMPLETE
    arrays in stored responses. analysis.hits/analysis.shots are incomplete telemetry (issue
    #58): they miss whole kills and sometimes a player's entire shot record. Shots/accuracy
    stats stay hits/shots-based (best available data), with a telemetry guard: a player with
    >=1 kill but zero shots rows provably has missing telemetry, so their whole accuracy
    family (shots_fired, shots_hit, shot_accuracy_pct, headshots, headshot_pct) is None
    ("unknown") rather than a false zero. 0 keeps meaning "genuinely fired nothing".
    primary_weapon/secondary_weapon come from header.players[].loadout joined by username;
    is_clutch comes from derive_clutches() (see that docstring).
    A single bullet can appear twice in "hits" (DBNO + kill-confirmation, identical
    shooterIndex/victimIndex/shotTimeSecs) -- deduplicated before counting shots_hit.
    """
    analysis = round_data["analysis"]
    players = analysis["players"]
    shots_fired = Counter(s["playerIndex"] for s in analysis["shots"])
    header_loadouts = {p["username"]: p.get("loadout", {}) for p in round_data["header"]["players"]}
    clutches = derive_clutches(round_data)

    kills_by_name = Counter(e["killer"] for e in _parse_kill_events(analysis))
    deaths_by_name = Counter(d["username"] for d in analysis.get("deathTimings", []))

    distinct_hits = {
        (h["shooterIndex"], h["victimIndex"], h["shotTimeSecs"]) for h in analysis["hits"]
    }
    shots_hit = Counter(shooter for shooter, _, _ in distinct_hits)

    # A shot's DBNO and kill-confirmation duplicate entries always agree on "headshot"
    # (confirmed against the real fixture), so keying on the deduped shot identity is safe.
    headshot_by_hit = {
        (h["shooterIndex"], h["victimIndex"], h["shotTimeSecs"]): h["headshot"]
        for h in analysis["hits"]
    }
    headshots = Counter(
        shooter for (shooter, _, _), is_hs in headshot_by_hit.items() if is_hs
    )

    rows = []
    for p in players:
        idx = p["playerIndex"]
        name = p["username"]
        fired = shots_fired.get(idx, 0)
        hit = shots_hit.get(idx, 0)
        hs = headshots.get(idx, 0)
        kills = kills_by_name.get(name, 0)
        loadout = header_loadouts.get(name, {})
        # >=1 kill but zero shots rows: this player's shot telemetry is provably missing
        # (issue #58) -- the whole accuracy family is unknown, not zero.
        telemetry_missing = kills > 0 and fired == 0
        rows.append({
            "username": name,
            "operator": p["operator"],
            "side": "Attacker" if p["isAttacker"] else "Defender",
            "shots_fired": None if telemetry_missing else fired,
            "shots_hit": None if telemetry_missing else hit,
            "shot_accuracy_pct": (None if telemetry_missing or fired == 0
                                   else round(hit / fired * 100, 2)),
            "kills": kills,
            "deaths": deaths_by_name.get(name, 0),
            "headshots": None if telemetry_missing else hs,
            "headshot_pct": (None if telemetry_missing or hit == 0
                              else round(hs / hit * 100, 2)),
            "primary_weapon": loadout.get("primaryWeapon"),
            "secondary_weapon": loadout.get("secondaryWeapon"),
            "is_clutch": clutches.get(name, False),
        })
    return rows
```

- [ ] **Step 4: Run the round-stats tests to verify they pass**

Run: `venv/Scripts/python -m pytest tests/data/test_replay_ingest.py -q -k "derive_operator_round_stats or derive_clutches"`
Expected: PASS (all).

Note: `derive_engagements` tests will now FAIL if run (its synthetic `RETURN_FIRE_ROUND` and counts change in Task 3) — that's expected; do not run the full file yet.

- [ ] **Step 5: Commit**

```bash
git add siege_coach_backend/data/replay_ingest.py tests/data/test_replay_ingest.py
git commit -m "fix(replay): count kills from gameEvents, deaths from deathTimings (#58)"
```

---

### Task 3: `derive_engagements()` — enumerate from gameEvents, heuristic honesty guard, headshot flag

**Files:**
- Modify: `siege_coach_backend/data/replay_ingest.py` (`derive_engagements`, lines ~142-197)
- Test: `tests/data/test_replay_ingest.py`

**Interfaces:**
- Consumes: `_parse_kill_events()` from Task 2.
- Produces: `derive_engagements(round_data, window_secs=ENGAGEMENT_WINDOW_SECS) -> List[dict]` — same signature; each row gains a `"headshot": bool` key, and `"first_shooter"`/`"outcome"` may now be `None`. Task 4's INSERT depends on the `headshot` key.

- [ ] **Step 1: Update/add the failing tests**

In `tests/data/test_replay_ingest.py`:

**(a)** Replace the `RETURN_FIRE_ROUND` constant (kills now enumerate from `gameEvents`; `hits` is no longer read by `derive_engagements`):

```python
# Hand-built round data for the one outcome branch the real fixture doesn't contain: the
# eventual winner fires first, the victim gets a shot back before dying, and the winner still
# wins. Same hand-built pattern as CLUTCH_ROUND below.
RETURN_FIRE_ROUND = {
    "analysis": {
        "players": [
            {"playerIndex": 0, "username": "Shooter"},
            {"playerIndex": 1, "username": "Victim"},
        ],
        "shots": [
            {"playerIndex": 0, "timeInSeconds": 1.0},
            {"playerIndex": 1, "timeInSeconds": 2.0},
            {"playerIndex": 0, "timeInSeconds": 3.0},
        ],
        "gameEvents": [
            {"type": "kill", "timeSecs": 3.0, "text": "Shooter killed Victim", "headshot": False},
        ],
    }
}
```

**(b)** Update the two count assertions:

- In `test_derive_engagements_returns_one_row_per_kill`: `assert len(engagements) == 5` (was 3), with comment `# 5 kills in round 0 per gameEvents/deathTimings; hits-based counting only ever saw 3 (#58).`
- In `test_derive_engagements_is_trade_always_false_this_pass`: `assert len(engagements) == 5` (was 3).

**(c)** Add new tests after `test_derive_engagements_outcome_when_shooter_shoots_first_and_takes_return_fire`:

```python
def test_derive_engagements_covers_kills_invisible_to_hits():
    # Xquiset's kill has no isKill hits row at all -- it exists only in gameEvents (#58).
    round0 = _load_round0()
    engagements = replay_ingest.derive_engagements(round0)
    match = next(e for e in engagements if e["player_a"] == "Xquiset")
    assert match["player_b"] == "Maximusbman1"
    assert match["winner"] == "Xquiset"
    assert match["first_shooter"] == "Xquiset"
    assert match["outcome"] == "shooter_won_no_return_fire"
    assert match["headshot"] is True


def test_derive_engagements_nulls_heuristic_when_shooter_telemetry_missing():
    # Alpha11719 got a kill but has zero shots rows: the first-shooter heuristic would emit a
    # false "shooter_won_no_return_fire", so both heuristic fields are None instead. The kill
    # itself is still fully credited.
    round0 = _load_round0()
    engagements = replay_ingest.derive_engagements(round0)
    match = next(e for e in engagements if e["player_a"] == "Alpha11719")
    assert match["player_b"] == "Brother_Clutch"
    assert match["winner"] == "Alpha11719"
    assert match["first_shooter"] is None
    assert match["outcome"] is None
    assert match["headshot"] is False


def test_derive_engagements_headshot_flag_from_game_events():
    round0 = _load_round0()
    engagements = replay_ingest.derive_engagements(round0)
    match = next(e for e in engagements if e["player_b"] == "chibbing.npc")
    assert match["headshot"] is True


def test_derive_engagements_skips_unparseable_kill_events():
    # Reuses MALFORMED_KILL_EVENTS_ROUND from the round-stats tests above.
    assert replay_ingest.derive_engagements(MALFORMED_KILL_EVENTS_ROUND) == []
```

**(d)** In the DB-backed `test_ingest_one_folder_persists_derived_rows_for_real`, the engagement-count assertion changes with this task (the derivation now emits 5 rows; the old INSERT persists them unchanged):

```python
        cur.execute(
            "SELECT count(*) FROM replay_engagements WHERE match_id = %s", (TEST_MATCH_ID,)
        )
        assert cur.fetchone()[0] == 5  # was 3: gameEvents sees all round-0 kills (#58)
```

(The two existing outcome tests — `no_return_fire` on chibbing.npc and `victim_shoots_first` on mona.lyssa — keep passing unchanged; verified against ground truth.)

- [ ] **Step 2: Run the engagement tests to verify failures**

Run: `venv/Scripts/python -m pytest tests/data/test_replay_ingest.py -q -k "derive_engagements"`
Expected: FAIL — counts are 3 not 5, `KeyError: 'headshot'`, no Xquiset/Alpha11719 rows.

- [ ] **Step 3: Implement**

Replace `derive_engagements` entirely with:

```python
def derive_engagements(round_data: dict, window_secs: float = ENGAGEMENT_WINDOW_SECS) -> List[dict]:
    """
    Given one round's raw dict, returns one row per kill: {"player_a" (shooter), "player_b"
    (victim), "first_shooter", "winner", "outcome", "headshot", "is_trade"}. Kills enumerate
    from analysis.gameEvents -- the complete kill record (issue #58) -- not analysis.hits.
    "headshot" comes straight off the kill event's flag. "is_trade" is always False this
    pass -- see GitHub issue #23.
    "first_shooter" is a DERIVED HEURISTIC, not a value r6data provides directly: it compares
    both players' shot timestamps in the window_secs before the kill event's timeSecs and
    picks whichever fired first. Honesty guard: a shooter with a kill but ZERO shots rows in
    the round provably has missing shot telemetry (issue #58) -- the heuristic would emit a
    false "shooter_won_no_return_fire", so first_shooter and outcome are None for those kills
    instead. (A victim's missing telemetry is not detectable the same way; the heuristic
    stays approximate, as it always was.)
    "outcome" always describes the winner's (player_a's) side of the engagement, and is one of:
    "shooter_won_no_return_fire" (victim never fired), "shooter_won_after_return_fire" (shooter
    fired first, victim got a shot back before dying), or "shooter_won_despite_taking_first_shot"
    (victim fired first / got the drop, shooter still won the trade).
    """
    analysis = round_data["analysis"]
    idx_to_name = {p["playerIndex"]: p["username"] for p in analysis["players"]}

    shots_by_name = {}
    for s in analysis["shots"]:
        shots_by_name.setdefault(idx_to_name[s["playerIndex"]], []).append(s["timeInSeconds"])

    engagements = []
    for event in _parse_kill_events(analysis):
        killer, victim, kill_time = event["killer"], event["victim"], event["time_secs"]

        if not shots_by_name.get(killer):
            first_shooter = None
            outcome = None
        else:
            window_start = kill_time - window_secs
            killer_shots = [t for t in shots_by_name[killer] if window_start <= t <= kill_time]
            victim_shots = [t for t in shots_by_name.get(victim, []) if window_start <= t <= kill_time]

            killer_first_shot = min(killer_shots) if killer_shots else kill_time
            victim_first_shot = min(victim_shots) if victim_shots else None

            if victim_first_shot is not None:
                if victim_first_shot < killer_first_shot:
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
            "headshot": event["headshot"],
            "is_trade": False,
        })
    return engagements
```

Note: `analysis["shots"]` stays a hard key (both real responses and all synthetic test rounds have it); `derive_engagements` no longer reads `analysis["hits"]` at all.

- [ ] **Step 4: Run the whole test file**

Run: `venv/Scripts/python -m pytest tests/data/test_replay_ingest.py -q`
Expected: PASS (all — including the updated DB-backed engagement count).

- [ ] **Step 5: Commit**

```bash
git add siege_coach_backend/data/replay_ingest.py tests/data/test_replay_ingest.py
git commit -m "fix(replay): engagements enumerate from gameEvents with honesty-guarded heuristic (#58)"
```

---

### Task 4: Ingestion wiring — shared insert helper, parser_version stamp, headshot column

**Files:**
- Modify: `siege_coach_backend/data/replay_ingest.py` (`_ingest_one_folder`, lines ~225-324; add `_insert_derived_rows` and `_extract_parser_version` helpers above it)
- Test: `tests/data/test_replay_ingest.py`

**Interfaces:**
- Consumes: `derive_operator_round_stats()` / `derive_engagements()` from Tasks 2-3.
- Produces: `_insert_derived_rows(cur, match_id: str, response: dict) -> int` (returns round-stat rows inserted; raises on failure — caller owns commit/rollback) and `_extract_parser_version(response: dict) -> Optional[str]`. Task 5's backfill reuses both.

- [ ] **Step 1: Write the failing test**

Add a new DB-backed test after `test_ingest_one_folder_persists_new_columns_for_real` (the engagement-count update to `persists_derived_rows_for_real` already happened in Task 3):

```python
def test_ingest_one_folder_persists_parser_version_headshot_and_guard_nulls(tmp_path, monkeypatch, db_conn):
    folder = tmp_path / "Match-test-fixture-58"
    folder.mkdir()
    (folder / "Match-test-fixture-58-R01.rec").write_bytes(b"fake")

    round0 = _load_round0()
    fake_response = {
        "matchID": TEST_MATCH_ID,
        "match": {"started_at_utc": "2026-01-01T00:00:00.000Z", "map": "Theme Park",
                   "mode": "QuickMatchBomb", "rounds_count": 1},
        "rounds": [round0],
    }
    monkeypatch.setattr(replay_ingest.live_client, "upload_replay", lambda paths: fake_response)

    _cleanup_test_rows(db_conn, folder.name)
    try:
        replay_ingest._ingest_one_folder(db_conn, folder)

        cur = db_conn.cursor()
        cur.execute("SELECT parser_version FROM replay_matches WHERE match_id = %s", (TEST_MATCH_ID,))
        assert cur.fetchone()[0] == "r6-parser-1.0.0"

        cur.execute(
            "SELECT headshot FROM replay_engagements WHERE match_id = %s AND player_b = %s",
            (TEST_MATCH_ID, "chibbing.npc"),
        )
        assert cur.fetchone()[0] is True

        # Alpha11719: 1 kill, provably-missing shot telemetry -> guard NULLs round-trip the DB.
        cur.execute(
            "SELECT shots_fired, shots_hit, kills FROM replay_operator_round_stats "
            "WHERE match_id = %s AND username = %s",
            (TEST_MATCH_ID, "Alpha11719"),
        )
        assert cur.fetchone() == (None, None, 1)
    finally:
        _cleanup_test_rows(db_conn, folder.name)
```

- [ ] **Step 2: Run to verify failures**

Run: `venv/Scripts/python -m pytest tests/data/test_replay_ingest.py -q -k "ingest_one_folder"`
Expected: the new `persists_parser_version_headshot_and_guard_nulls` test FAILS (`parser_version` comes back NULL, and the `headshot` SELECT returns NULL since the INSERT doesn't write it yet). `persists_derived_rows_for_real` already passes — Task 3 made the derivation emit 5 engagements; this task only wires the new columns into the INSERTs.

- [ ] **Step 3: Implement**

Add above `_ingest_one_folder`:

```python
def _extract_parser_version(response: dict) -> Optional[str]:
    """Each round in a replay response carries a top-level "parserVersion" (e.g.
    "r6-parser-1.0.0"). Returns the first non-empty one, logging a warning if rounds within
    one match ever disagree (never seen in practice, but worth knowing if it starts)."""
    versions = [r.get("parserVersion") for r in response.get("rounds", [])]
    distinct = {v for v in versions if v}
    if len(distinct) > 1:
        logger.warning("mixed parserVersions within one match: %s", sorted(distinct))
    return next((v for v in versions if v), None)


def _insert_derived_rows(cur, match_id: str, response: dict) -> int:
    """Derives and inserts round stats + engagements for every round in response. Returns the
    number of replay_operator_round_stats rows inserted. Runs inside the caller's transaction
    and raises on failure -- callers own commit/rollback. Shared by _ingest_one_folder() and
    rederive_stored_matches() so ingestion and re-derivation can never drift apart."""
    inserted = 0
    for round_number, round_data in enumerate(response["rounds"]):
        for row in derive_operator_round_stats(round_data):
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
        for eng in derive_engagements(round_data):
            cur.execute(
                """
                INSERT INTO replay_engagements
                    (match_id, round_number, player_a, player_b, first_shooter, winner,
                     outcome, headshot, is_trade)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (match_id, round_number, eng["player_a"], eng["player_b"],
                 eng["first_shooter"], eng["winner"], eng["outcome"], eng["headshot"],
                 eng["is_trade"]),
            )
    return inserted
```

In `_ingest_one_folder`, change the `replay_matches` INSERT to include `parser_version`:

```python
        cur.execute(
            """
            INSERT INTO replay_matches
                (match_id, played_at, map, mode, rounds_count, blue_score, orange_score,
                 raw_response, parser_version)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (match_id) DO NOTHING
            """,
            (match_id, match_meta.get("started_at_utc"), match_meta.get("map"),
             match_meta.get("mode"), match_meta.get("rounds_count"),
             match_meta.get("blue_score"), match_meta.get("orange_score"),
             psycopg2.extras.Json(response), _extract_parser_version(response)),
        )
```

and replace the whole `for round_number, round_data in enumerate(response["rounds"]): ...` double loop with:

```python
        inserted = _insert_derived_rows(cur, match_id, response)
```

(The `inserted = 0` initialization before the `try` stays — the exception path still returns 0.)

- [ ] **Step 4: Run all ingest + derive tests**

Run: `venv/Scripts/python -m pytest tests/data/test_replay_ingest.py -q`
Expected: PASS (all).

- [ ] **Step 5: Commit**

```bash
git add siege_coach_backend/data/replay_ingest.py tests/data/test_replay_ingest.py
git commit -m "feat(replay): stamp parser_version + engagement headshot at ingestion (#58)"
```

---

### Task 5: `rederive_stored_matches()` + `scripts/rederive_replays.py`

**Files:**
- Modify: `siege_coach_backend/data/replay_ingest.py` (add `rederive_stored_matches` after `sync_replays_with_progress`)
- Create: `scripts/rederive_replays.py`
- Test: `tests/data/test_replay_ingest.py`

**Interfaces:**
- Consumes: `_insert_derived_rows()`, `_extract_parser_version()` from Task 4; `get_conn()`.
- Produces: `rederive_stored_matches(match_ids: Optional[List[str]] = None) -> dict` returning `{"rederived": int, "skipped_no_raw": int, "failed": int}`. `match_ids=None` means every stored match (the script's mode); a list restricts to those matches (tests, and future targeted re-derives).

- [ ] **Step 1: Write the failing tests**

Append to `tests/data/test_replay_ingest.py`:

```python
# The tests below exercise rederive_stored_matches() (issue #58 backfill) against the REAL
# local Postgres, reusing the db_conn fixture. Own match IDs; always restricted via the
# match_ids parameter so the tests never touch real ingested matches.

REDERIVE_ID = "test-rederive-1"
REDERIVE_NORAW_ID = "test-rederive-noraw"
REDERIVE_BAD_ID = "test-rederive-bad"


def _cleanup_rederive_rows(conn, match_ids):
    cur = conn.cursor()
    cur.execute("DELETE FROM replay_engagements WHERE match_id = ANY(%s)", (match_ids,))
    cur.execute("DELETE FROM replay_operator_round_stats WHERE match_id = ANY(%s)", (match_ids,))
    cur.execute("DELETE FROM replay_matches WHERE match_id = ANY(%s)", (match_ids,))
    conn.commit()


def _insert_match_with_raw(conn, match_id, raw_response):
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO replay_matches (match_id, played_at, map, mode, rounds_count, raw_response)
        VALUES (%s, '2026-01-01T00:00:00Z', 'Theme Park', 'QuickMatchBomb', 1, %s)
        """,
        (match_id, psycopg2.extras.Json(raw_response) if raw_response is not None else None),
    )
    # A deliberately-stale derived row, as written by the old hits-based derivation.
    cur.execute(
        """
        INSERT INTO replay_operator_round_stats
            (match_id, round_number, username, operator, side, shots_fired, shots_hit, kills, deaths)
        VALUES (%s, 0, 'GreasyJam', 'Osa', 'Attacker', 109, 3, 1, 0)
        """,
        (match_id,),
    )
    conn.commit()


def test_rederive_stored_matches_replaces_stale_rows(db_conn):
    _cleanup_rederive_rows(db_conn, [REDERIVE_ID])
    round0 = _load_round0()
    _insert_match_with_raw(db_conn, REDERIVE_ID, {"matchID": REDERIVE_ID, "rounds": [round0]})
    try:
        summary = replay_ingest.rederive_stored_matches(match_ids=[REDERIVE_ID])

        assert summary == {"rederived": 1, "skipped_no_raw": 0, "failed": 0}

        cur = db_conn.cursor()
        cur.execute(
            "SELECT kills FROM replay_operator_round_stats WHERE match_id = %s AND username = %s",
            (REDERIVE_ID, "GreasyJam"),
        )
        assert cur.fetchone() == (3,)  # stale row (kills=1) fully replaced

        cur.execute(
            "SELECT shots_fired, kills FROM replay_operator_round_stats "
            "WHERE match_id = %s AND username = %s",
            (REDERIVE_ID, "Alpha11719"),
        )
        assert cur.fetchone() == (None, 1)  # gameEvents kill + telemetry-guard NULL

        cur.execute("SELECT count(*) FROM replay_engagements WHERE match_id = %s", (REDERIVE_ID,))
        assert cur.fetchone()[0] == 5

        cur.execute("SELECT parser_version FROM replay_matches WHERE match_id = %s", (REDERIVE_ID,))
        assert cur.fetchone() == ("r6-parser-1.0.0",)
    finally:
        _cleanup_rederive_rows(db_conn, [REDERIVE_ID])


def test_rederive_stored_matches_skips_null_raw_response(db_conn):
    _cleanup_rederive_rows(db_conn, [REDERIVE_NORAW_ID])
    _insert_match_with_raw(db_conn, REDERIVE_NORAW_ID, None)
    try:
        summary = replay_ingest.rederive_stored_matches(match_ids=[REDERIVE_NORAW_ID])

        assert summary == {"rederived": 0, "skipped_no_raw": 1, "failed": 0}

        cur = db_conn.cursor()
        cur.execute(
            "SELECT kills FROM replay_operator_round_stats WHERE match_id = %s AND username = %s",
            (REDERIVE_NORAW_ID, "GreasyJam"),
        )
        assert cur.fetchone() == (1,)  # untouched: nothing to re-derive from
    finally:
        _cleanup_rederive_rows(db_conn, [REDERIVE_NORAW_ID])


def test_rederive_stored_matches_isolates_per_match_failures(db_conn):
    ids = [REDERIVE_BAD_ID, REDERIVE_ID]
    _cleanup_rederive_rows(db_conn, ids)
    round0 = _load_round0()
    # "rounds" entries missing "analysis" -> derivation raises for this match only.
    _insert_match_with_raw(db_conn, REDERIVE_BAD_ID, {"matchID": REDERIVE_BAD_ID, "rounds": [{}]})
    _insert_match_with_raw(db_conn, REDERIVE_ID, {"matchID": REDERIVE_ID, "rounds": [round0]})
    try:
        summary = replay_ingest.rederive_stored_matches(match_ids=ids)

        assert summary == {"rederived": 1, "skipped_no_raw": 0, "failed": 1}

        cur = db_conn.cursor()
        # The bad match rolled back atomically: its stale row survives.
        cur.execute(
            "SELECT kills FROM replay_operator_round_stats WHERE match_id = %s AND username = %s",
            (REDERIVE_BAD_ID, "GreasyJam"),
        )
        assert cur.fetchone() == (1,)
        # The good match was still corrected.
        cur.execute("SELECT count(*) FROM replay_engagements WHERE match_id = %s", (REDERIVE_ID,))
        assert cur.fetchone()[0] == 5
    finally:
        _cleanup_rederive_rows(db_conn, ids)
```

- [ ] **Step 2: Run to verify failures**

Run: `venv/Scripts/python -m pytest tests/data/test_replay_ingest.py -q -k "rederive"`
Expected: FAIL with `AttributeError: module ... has no attribute 'rederive_stored_matches'`.

- [ ] **Step 3: Implement the function**

Add to `siege_coach_backend/data/replay_ingest.py` (after `sync_replays_with_progress`):

```python
def rederive_stored_matches(match_ids: Optional[List[str]] = None) -> dict:
    """
    Issue #58 backfill -- one-time in intent, safely re-runnable in practice: for every
    replay_matches row with a stored raw_response (optionally restricted to match_ids),
    deletes that match's replay_operator_round_stats and replay_engagements rows, re-derives
    both from the stored JSON with the CURRENT derivation functions, and stamps
    parser_version. One transaction per match: a failing match rolls back atomically, is
    logged, and never blocks the rest. Matches with NULL raw_response (pre-v3.18 ingestions)
    cannot be re-derived locally and are only counted.
    Returns {"rederived": int, "skipped_no_raw": int, "failed": int}. Never raises past a
    connection failure; per-match errors are folded into the "failed" count.
    """
    summary = {"rederived": 0, "skipped_no_raw": 0, "failed": 0}
    conn = get_conn()
    try:
        cur = conn.cursor()
        id_filter = " AND match_id = ANY(%s)" if match_ids is not None else ""
        params = (match_ids,) if match_ids is not None else ()

        cur.execute(
            "SELECT count(*) FROM replay_matches WHERE raw_response IS NULL" + id_filter, params
        )
        summary["skipped_no_raw"] = cur.fetchone()[0]

        cur.execute(
            "SELECT match_id FROM replay_matches WHERE raw_response IS NOT NULL" + id_filter
            + " ORDER BY match_id",
            params,
        )
        todo = [r[0] for r in cur.fetchall()]

        for match_id in todo:
            try:
                cur.execute(
                    "SELECT raw_response FROM replay_matches WHERE match_id = %s", (match_id,)
                )
                raw_response = cur.fetchone()[0]
                cur.execute(
                    "DELETE FROM replay_operator_round_stats WHERE match_id = %s", (match_id,)
                )
                cur.execute("DELETE FROM replay_engagements WHERE match_id = %s", (match_id,))
                _insert_derived_rows(cur, match_id, raw_response)
                cur.execute(
                    "UPDATE replay_matches SET parser_version = %s WHERE match_id = %s",
                    (_extract_parser_version(raw_response), match_id),
                )
                conn.commit()
                summary["rederived"] += 1
                logger.info("re-derived match %s", match_id)
            except Exception:
                logger.exception("re-derivation failed for match_id=%s -- rolled back", match_id)
                conn.rollback()
                summary["failed"] += 1
        return summary
    finally:
        conn.close()
```

- [ ] **Step 4: Run the rederive tests**

Run: `venv/Scripts/python -m pytest tests/data/test_replay_ingest.py -q -k "rederive"`
Expected: PASS (3 tests).

- [ ] **Step 5: Create `scripts/rederive_replays.py`**

```python
"""
Issue #58 backfill: re-derives every stored match's round stats and engagements from
replay_matches.raw_response using the current derivation functions (kills from gameEvents,
deaths from deathTimings), and stamps parser_version. Safely re-runnable at any time -- e.g.
after a future derivation fix, or after hybrid re-ingestion refreshes old raw_responses.
Matches without a stored raw_response (pre-v3.18) cannot be re-derived locally; they are
skipped and counted.

Usage: venv/Scripts/python scripts/rederive_replays.py
"""

from dotenv import load_dotenv

from siege_coach_backend.config.logging_config import configure_logging
from siege_coach_backend.data.replay_ingest import rederive_stored_matches

load_dotenv()
configure_logging()

summary = rederive_stored_matches()
print(f"re-derived: {summary['rederived']} matches")
print(f"skipped (no stored raw_response): {summary['skipped_no_raw']}")
print(f"failed: {summary['failed']}")
```

- [ ] **Step 6: Run the whole test suite**

Run: `venv/Scripts/python -m pytest tests/ -q`
Expected: all PASS.

- [ ] **Step 7: Commit**

```bash
git add siege_coach_backend/data/replay_ingest.py scripts/rederive_replays.py tests/data/test_replay_ingest.py
git commit -m "feat(replay): rederive_stored_matches() backfill + script (#58)"
```

---

### Task 6: Run the backfill for real, re-seed evals, verify live, CHANGELOG

**Files:**
- Modify: `eval/live_cases.json` (via `--seed`, then reviewed by hand), `CHANGELOG.md`

**Interfaces:**
- Consumes: `scripts/rederive_replays.py` from Task 5.

- [ ] **Step 1: Snapshot pre-backfill numbers (for the CHANGELOG narrative)**

```powershell
venv/Scripts/python -c "from siege_coach_backend.data.connection import get_conn; c = get_conn(); cur = c.cursor(); cur.execute('SELECT COALESCE(SUM(kills),0), COALESCE(SUM(deaths),0), count(*) FROM replay_operator_round_stats'); print('kills, deaths, rows before:', cur.fetchone()); cur.execute('SELECT count(*) FROM replay_engagements'); print('engagements before:', cur.fetchone()); c.close()"
```
Record the output.

- [ ] **Step 2: Run the backfill**

Run: `venv/Scripts/python scripts/rederive_replays.py`
Expected: `re-derived: <N> matches` (N = number of matches with stored raw_response), `failed: 0`. If any match fails, read the logged exception before proceeding — do not shrug it off.

- [ ] **Step 3: Snapshot post-backfill numbers**

Re-run the Step 1 command. Expected: kills and deaths totals INCREASE (the fixture alone suggests roughly double), kills total == deaths total is NOT expected globally (killer-less deaths exist), engagement count increases.

- [ ] **Step 4: Re-run the eval suites**

```powershell
venv/Scripts/python eval/run_eval.py
venv/Scripts/python eval/run_live_smoke.py
venv/Scripts/python eval/run_api_eval.py
```
Expected: `run_eval.py` 49/49 and `run_api_eval.py` 7/7 (untouched paths). `run_live_smoke.py`: the `local_db` match-history cases FAIL — their expected kills/deaths were seeded from the pre-fix DB. Any live-smoke failure OUTSIDE the match-history/match-detail cases is a regression: stop and investigate before re-seeding.

- [ ] **Step 5: Re-seed and re-verify**

```powershell
venv/Scripts/python eval/run_live_smoke.py --seed
venv/Scripts/python eval/run_live_smoke.py
```
Expected: 33/33.

Then review what changed before trusting it:
```powershell
git diff eval/live_cases.json
```
Expected: only kills/deaths/accuracy values inside `expected_answer` blocks changed; kills values only increase or stay equal; accuracy values may become null. Anything else (row counts, maps, ordering) changing is a red flag — investigate.

- [ ] **Step 6: Live verification of the #58 repro**

Backend + frontend not required — use the CLI:
```powershell
venv/Scripts/python -m siege_coach_backend.cli "How did I perform in my last match?"
```
Expected: GreasyJam's most recent ingested match (Border, `a3e58861-...`) now reports 2 kills in the Osa round and 1 kill in the Lesion round (matching r6data's own analyzer per #58), and no "no shots fired" claim appears next to a round with a kill.

- [ ] **Step 7: CHANGELOG entry**

Add a new version section at the top of `CHANGELOG.md` (check the previous entry's version number and continue the sequence — v3.29 was the viz redesign). Cover: the root cause (hits-based counting missed ~half of kills; 10/22 in the verified fixture), the fix (gameEvents + deathTimings, telemetry-guard NULLs, engagement headshot flag, parser_version), the backfill (matches re-derived, pre/post kill totals from Steps 1/3, pre-v3.18 matches skipped), and the eval scores (49/49, 33/33 after re-seed with the diff reviewed, 7/7).

- [ ] **Step 8: Commit**

```bash
git add eval/live_cases.json CHANGELOG.md
git commit -m "chore: re-seed live eval after #58 backfill + CHANGELOG"
```

---

## Post-plan (not tasks — handled by the finishing flow)

- Whole-branch review, PR to master, merge (superpowers:finishing-a-development-branch).
- Close #58 with a comment naming the version/commit; un-pause #60 (comment that the killfeed's data prerequisites now hold).
- `.vscode/launch.json` has an unrelated pre-existing local modification — do NOT commit it with this branch.
