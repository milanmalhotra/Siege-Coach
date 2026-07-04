# Season History Playlist Split Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Label every live `season_history` row with its playlist and deterministically filter to one playlist (default `ranked`) in the answer path, so season answers stop blending ranked/quick-match/event numbers.

**Architecture:** Three small changes along the existing live pipeline, in data-flow order: `normalize_live_rows()` stamps a `playlist` field on each season row (label only — the normalizer stays a pure payload-shape function); `classify_intent()` extracts a `playlist` from the question when one is named; `answer_live()` filters season-history rows to the requested/default playlist and returns an honest error when the filter leaves nothing. Spec: `docs/superpowers/specs/2026-07-04-season-playlist-split-design.md`.

**Tech Stack:** Python, pytest, `unittest.mock.patch` (no new dependencies).

## Global Constraints

- Playlist values are exactly the API's `sessionType` spellings: `ranked`, `quick-match`, `standard`, `event`, `arcade`, `dual-front` (legacy `quickplay` exists in payloads but is never router-addressable).
- Loose phrasings all map to `quick-match`: "quick match", "quick play", "casual".
- Default playlist when the question names none: `ranked`.
- The live path never raises — all failure modes fold into `{"error": ...}` (house contract).
- Never fall back to mixed-playlist rows; zero rows after filtering is an error, not a degraded answer.
- All LLM calls go through `ask_model()`; tests mock it — no test may hit the Anthropic API or the r6data API.
- Run all commands from the repo root: `C:\Users\mnm04\Desktop\Siege Coach`.
- Current suite is 80 passing tests; nothing existing may break except the one exact-dict router fallback test, which Task 2 updates deliberately.

---

### Task 1: Normalizer stamps `playlist` on season rows

**Files:**
- Modify: `agent/live_stats.py:140-164` (the `season_history` branch of `normalize_live_rows`)
- Test: `tests/test_live_stats.py`

**Interfaces:**
- Consumes: the raw `seasonsStats` payload shape (`data.segments[].attributes.sessionType`), already fetched/cached by existing code.
- Produces: every row returned by `normalize_live_rows("season_history", raw)` gains one key: `"playlist": str | None`. Task 3 filters on this exact key name. No rows are added or removed (the existing season-`None` exclusion is unchanged — the fixture still yields 53 rows).

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_live_stats.py` (the file already defines `SEASON_HISTORY_FIXTURE_PATH` at line 36):

```python
def test_season_history_rows_carry_playlist_label():
    # The real fixture's 53 kept segments split as: ranked x17, quick-match x18,
    # standard x8, event x7, arcade x2, dual-front x1. Without this label the answer
    # path can't tell four same-season segments apart (the v3.16 known-open item (2)).
    raw = json.loads(open(SEASON_HISTORY_FIXTURE_PATH).read())
    rows = live_stats.normalize_live_rows("season_history", raw)
    assert len(rows) == 53  # labeling must not add/remove rows
    assert all("playlist" in r for r in rows)
    assert sum(1 for r in rows if r["playlist"] == "ranked") == 17
    assert sum(1 for r in rows if r["playlist"] == "quick-match") == 18


def test_season_history_missing_session_type_labels_none():
    # A segment with a valid season but no sessionType must be labeled None (so the
    # downstream default-ranked filter excludes it) rather than crashing or blending.
    raw = {"data": {"segments": [{
        "attributes": {"season": 42},
        "metadata": {"seasonName": "Y9S2"},
        "stats": {"kdRatio": {"value": 1.0}},
    }]}}
    rows = live_stats.normalize_live_rows("season_history", raw)
    assert len(rows) == 1
    assert rows[0]["playlist"] is None
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_live_stats.py -v`
Expected: the two new tests FAIL with `KeyError: 'playlist'` / `AssertionError` (missing key); the three existing tests still PASS.

- [ ] **Step 3: Add the label to the normalizer**

In `agent/live_stats.py`, in the `if stat_type == "season_history":` branch, the row dict currently reads (lines 154–163):

```python
            rows.append({
                "season": season,
                "season_name": meta.get("seasonName"),
                "matches_played": stats.get("matchesPlayed", {}).get("value"),
                "matches_won": stats.get("matchesWon", {}).get("value"),
                "matches_lost": stats.get("matchesLost", {}).get("value"),
                "kd_ratio": stats.get("kdRatio", {}).get("value"),
                "rank_points": stats.get("rankPoints", {}).get("value"),
                "max_rank_points": stats.get("maxRankPoints", {}).get("value"),
            })
```

Change it to (one new line, after `"season_name"`):

```python
            rows.append({
                "season": season,
                "season_name": meta.get("seasonName"),
                # sessionType is the API's playlist label (ranked / quick-match / standard /
                # event / arcade / dual-front) -- without it, same-season segments from
                # different playlists are indistinguishable downstream.
                "playlist": attrs.get("sessionType"),
                "matches_played": stats.get("matchesPlayed", {}).get("value"),
                "matches_won": stats.get("matchesWon", {}).get("value"),
                "matches_lost": stats.get("matchesLost", {}).get("value"),
                "kd_ratio": stats.get("kdRatio", {}).get("value"),
                "rank_points": stats.get("rankPoints", {}).get("value"),
                "max_rank_points": stats.get("maxRankPoints", {}).get("value"),
            })
```

(`attrs` is already in scope — it's read for the season exclusion a few lines up.)

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_live_stats.py -v`
Expected: all 5 tests PASS.

- [ ] **Step 5: Commit**

```bash
git add agent/live_stats.py tests/test_live_stats.py
git commit -m "feat: label season_history rows with their playlist (sessionType)"
```

---

### Task 2: Router extracts `playlist` from the question

**Files:**
- Modify: `agent/router.py` (prompt lines 20–24 and 45, `classify_intent` lines 76–102)
- Test: `tests/test_router.py`

**Interfaces:**
- Consumes: nothing from Task 1 (independent).
- Produces: `classify_intent(question)` returns a dict that always contains `"playlist": str | None` — including the JSON-parse-failure fallback dict. Task 3 reads `classification.get("playlist")`.

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_router.py`:

```python
def test_classify_intent_passes_through_playlist():
    mocked_response = json.dumps({
        "intent": "live_player",
        "usernames": ["GreasyJam"],
        "platform": "uplay",
        "stat_type": "season_history",
        "operator": None,
        "playlist": "quick-match",
    })
    with patch.object(router, "ask_model", return_value=mocked_response):
        result = router.classify_intent("How's GreasyJam's quick match record across seasons?")

    assert result["playlist"] == "quick-match"


def test_classify_intent_playlist_missing_defaults_to_none():
    mocked_response = json.dumps({
        "intent": "live_player",
        "usernames": ["GreasyJam"],
        "platform": "uplay",
        "stat_type": "season_history",
        "operator": None,
        # no "playlist" key at all -- simulates a question naming no playlist
    })
    with patch.object(router, "ask_model", return_value=mocked_response):
        result = router.classify_intent("Is GreasyJam improving?")

    assert result["playlist"] is None
```

Also update the existing exact-dict fallback test (`test_classify_intent_parse_failure_falls_back_with_operator_none`, currently lines 44–54) — its expected dict gains the new key:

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
    }
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_router.py -v`
Expected: the two new tests FAIL with `KeyError: 'playlist'`, and the updated fallback test FAILS (dict mismatch — no `playlist` key yet). The other two existing tests PASS.

- [ ] **Step 3: Implement the router changes**

Three edits in `agent/router.py`.

**(a)** In `CLASSIFY_SYSTEM_PROMPT`, the JSON shape block currently ends (lines 20–24):

```
{"intent": "historical" or "live_player" or "out_of_scope",
 "usernames": [string, ...] or [],
 "platform": "uplay" or "psn" or "xbl" or "steam" or null,
 "stat_type": "account_info" or "stats" or "operator_stats" or "evaluation" or "ban_status" or "season_history" or "playtime" or null,
 "operator": string or null}
```

Change the last line and add one:

```
 "operator": string or null,
 "playlist": "ranked" or "quick-match" or "standard" or "event" or "arcade" or "dual-front" or null}
```

**(b)** In the prompt's `Rules:` list, insert a new bullet directly after the platform-default rule (`- If platform isn't stated in the question, set it to null (a default will be applied later).`, line 45):

```
- Set "playlist" only when the question explicitly names a playlist/mode, normalized to these
  exact spellings: "ranked"; "quick-match" (for "quick match", "quick play", or "casual");
  "standard"; "event"; "arcade"; "dual-front". Set it to null when no playlist is named (a
  default will be applied later) or when intent is "historical" or "out_of_scope".
```

**(c)** In `classify_intent()`: update the docstring's returned-shape line to include `"playlist": str|None`, add `"playlist": None` to the parse-failure fallback dict (line 87), and add `"playlist": result.get("playlist"),` to the returned dict (lines 96–102):

```python
    except (json.JSONDecodeError, ValueError):
        return {"intent": "historical", "usernames": [], "platform": None, "stat_type": None,
                "operator": None, "playlist": None}
```

```python
    return {
        "intent": result.get("intent"),
        "usernames": usernames,
        "platform": result.get("platform"),
        "stat_type": result.get("stat_type"),
        "operator": result.get("operator"),
        "playlist": result.get("playlist"),
    }
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_router.py -v`
Expected: all 5 tests PASS.

- [ ] **Step 5: Commit**

```bash
git add agent/router.py tests/test_router.py
git commit -m "feat: extract playlist from live-player questions in the router"
```

---

### Task 3: `answer_live()` filters season-history rows by playlist

**Files:**
- Modify: `agent/agent.py:59` (new constant) and `agent/agent.py:433-489` (`answer_live`)
- Create: `tests/test_agent_season_playlist.py`

**Interfaces:**
- Consumes: `"playlist"` key on season rows (Task 1) and `classification.get("playlist")` (Task 2 — read via `.get()`, so this task works even against an older classification dict).
- Produces: for `stat_type == "season_history"`, `answer_live()` returns only rows of one playlist; zero-after-filter returns `rows: []` with error `"No {playlist} season data for {usernames}."`. Module constant `DEFAULT_SEASON_PLAYLIST = "ranked"`.

- [ ] **Step 1: Write the failing tests**

Create `tests/test_agent_season_playlist.py`:

```python
from unittest.mock import patch

import agent

SEASON_ROWS = [
    {"season": 42, "season_name": "Y9S2", "playlist": "ranked", "kd_ratio": 1.1},
    {"season": 42, "season_name": "Y9S2", "playlist": "quick-match", "kd_ratio": 0.9},
    {"season": 41, "season_name": "Y9S1", "playlist": "ranked", "kd_ratio": 1.0},
    {"season": 41, "season_name": "Y9S1", "playlist": "event", "kd_ratio": 2.5},
]


def _fake_fetch(rows):
    return {"rows": rows, "cache_hit": True, "stale": False,
            "fetched_at": "2026-07-04T00:00:00", "error": None}


def _classification(stat_type="season_history", playlist=None):
    return {"intent": "live_player", "usernames": ["greasyjam"], "platform": "uplay",
            "stat_type": stat_type, "operator": None, "playlist": playlist}


def _run(classification, rows=SEASON_ROWS):
    # shape_live_rows is an LLM row-selection step -- identity-stub it so these tests
    # assert on the deterministic filter alone, with zero API calls.
    with patch.object(agent, "get_live_stats", return_value=_fake_fetch(rows)), \
         patch.object(agent, "shape_live_rows", side_effect=lambda q, r: r):
        return agent.answer_live("test question", classification)


def test_season_history_defaults_to_ranked():
    result = _run(_classification(playlist=None))
    assert result["error"] is None
    assert len(result["rows"]) == 2
    assert all(r["playlist"] == "ranked" for r in result["rows"])


def test_season_history_honors_named_playlist():
    result = _run(_classification(playlist="event"))
    assert result["error"] is None
    assert len(result["rows"]) == 1
    assert result["rows"][0]["playlist"] == "event"


def test_season_history_no_matching_playlist_is_an_error_not_mixed_rows():
    result = _run(_classification(playlist="dual-front"))
    assert result["rows"] == []
    assert result["error"] == "No dual-front season data for greasyjam."


def test_non_season_stat_types_are_not_filtered():
    plain_rows = [{"rank": "Gold", "kills": 100}]  # no "playlist" key at all
    result = _run(_classification(stat_type="stats"), rows=plain_rows)
    assert result["error"] is None
    assert len(result["rows"]) == 1
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python -m pytest tests/test_agent_season_playlist.py -v`
Expected: `test_season_history_defaults_to_ranked`, `test_season_history_honors_named_playlist`, and `test_season_history_no_matching_playlist_is_an_error_not_mixed_rows` FAIL (unfiltered rows come back / no error); `test_non_season_stat_types_are_not_filtered` PASSES (it pins current behavior so the filter can't overreach).

- [ ] **Step 3: Implement the filter**

**(a)** In `agent/agent.py`, directly under `DEFAULT_LIVE_PLATFORM = "uplay"` (line 59), add:

```python
DEFAULT_SEASON_PLAYLIST = "ranked"  # "am I improving" in Siege almost always means ranked
```

**(b)** In `answer_live()`, insert the filter after the existing `if not combined_rows:` early-return block (ends line 475) and before `rows = shape_live_rows(question, combined_rows)` (line 477) — this ordering keeps fetch failures on their existing error message and reserves the new error for "fetch worked, playlist absent":

```python
    if stat_type == "season_history":
        playlist = classification.get("playlist") or DEFAULT_SEASON_PLAYLIST
        filtered = [r for r in combined_rows if r.get("playlist") == playlist]
        if not filtered:
            return {
                "sql": None, "rows": [], "retries": 0, "source": "live",
                "error": f"No {playlist} season data for {', '.join(usernames)}.",
                "live_meta": {
                    "usernames": usernames, "platform": platform, "stat_type": stat_type,
                    "cache_hit": any(r["cache_hit"] for r in per_user.values()),
                    "stale": any(r["stale"] for r in per_user.values()),
                    "fetched_at": next((r["fetched_at"] for r in per_user.values() if r["fetched_at"]), None),
                    "platform_assumed": platform_assumed,
                },
            }
        combined_rows = filtered
```

Note the filter uses `r.get("playlist")`, so rows labeled `playlist: None` (season present, `sessionType` absent) can never match and are excluded by any filter — per the spec's error-handling table.

**(c)** Update `answer_live()`'s docstring (lines 434–441) to mention the behavior, e.g. append: `For stat_type "season_history", rows are filtered to one playlist (the classification's "playlist" or DEFAULT_SEASON_PLAYLIST); zero matching rows is an error, never a mixed-playlist fallback.`

- [ ] **Step 4: Run tests to verify they pass**

Run: `python -m pytest tests/test_agent_season_playlist.py -v`
Expected: all 4 tests PASS.

- [ ] **Step 5: Commit**

```bash
git add agent/agent.py tests/test_agent_season_playlist.py
git commit -m "feat: filter season_history answers to one playlist, default ranked"
```

---

### Task 4: Whole-suite verification, live smoke eval, CHANGELOG

**Files:**
- Modify: `CHANGELOG.md` (new version section at top)
- No production code changes expected — this task verifies and records.

**Interfaces:**
- Consumes: everything from Tasks 1–3.
- Produces: green full suite, green snapshot smoke eval, a CHANGELOG entry.

- [ ] **Step 1: Run the full test suite**

Run: `python -m pytest tests/ -v`
Expected: 88 passed (80 existing + 2 from Task 1 + 2 from Task 2 [its third test is an update to an existing one, not an addition] + 4 from Task 3), 0 failed. If anything outside the three touched test files fails, stop and report — do not patch unrelated tests to green.

- [ ] **Step 2: Run the live smoke eval in snapshot mode (no API calls)**

Run: `python eval/run_live_smoke.py`
Expected: all cases pass, including `live_season_history_greasyjam` and `live_season_improving_named`. These check structurally (`required_fields` presence/type on every row), so ranked-only filtering must not break them — every surviving ranked row still carries `season`, `kd_ratio`, `rank_points`. The spec's "score may shift" warning turned out not to apply: no season case pins exact mixed-row values (their notes cite the playlist mess as exactly why they stayed structural). If a season case DOES fail, read its failure detail and report it — that means a ranked row is missing a required field, which is a real finding, not a flake to suppress.

- [ ] **Step 3: Add the CHANGELOG entry**

Add at the top of `CHANGELOG.md`, following the house format (version header, bold test-count line, What changed / Why / Status), with the version number after v3.16. Content to cover: playlist label in the normalizer, router `playlist` extraction, deterministic ranked-default filter in `answer_live()` with the honest zero-match error, closes known-open item (2) from v3.16, spec path, test count before/after, smoke eval outcome, and the stated out-of-scope items (the `stats` board cousin problem; "last N matches" routing is item (1), separate spec).

- [ ] **Step 4: Commit**

```bash
git add CHANGELOG.md
git commit -m "docs: changelog entry for season playlist split"
```
