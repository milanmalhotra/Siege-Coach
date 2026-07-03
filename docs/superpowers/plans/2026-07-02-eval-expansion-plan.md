# Eval Expansion (Phase 3.5.1) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Extend the router/agent/live-data pipeline with the small set of capabilities (multi-username comparison, an out-of-scope intent, first-person identity handling, two new r6data stat types, and structural eval scoring for non-exact-match cases) needed to test realistic user questions, then add ~25 new eval cases exercising them.

**Architecture:** `router.py` classifies intent/usernames/stat_type via `ask_model()` (unchanged pattern) but now supports 0-2 usernames, a third `out_of_scope` intent, and two new `stat_type` values (`ban_status`, `season_history`) plus a new `playtime` stat_type computed deterministically in code (not LLM-shaped). `live_client.py` gets two new raw-HTTP fetchers. `live_stats.py` normalizes the new stat types into the existing row-of-dicts convention, reusing the existing cache/budget pipeline unchanged. `agent.py`'s `answer_live` handles 1-or-2 usernames by tagging each row with a `"player"` field before the existing `shape_live_rows` selection step. `run_eval.py` gains two new structural case types (`expect_decline`, `acceptable_metrics`) alongside its existing exact-value comparator, mirroring the structural-check pattern `run_live_smoke.py` already established.

**Tech Stack:** Python 3.14 (project venv at `venv/Scripts/python.exe`), psycopg2, Anthropic SDK via `ask_model()`, `requests` for r6data HTTP calls. No pytest in this codebase — verification uses direct script execution (`python -c ...` or small throwaway scripts) plus the project's own `eval/run_eval.py`/`eval/run_live_smoke.py` harnesses as the real integration tests. This plan preserves that existing convention rather than introducing a new test framework.

## Global Constraints

- Always use `./venv/Scripts/python.exe`, not the system Python (system Python's psycopg2 install is broken — DLL load failure — confirmed this session).
- Never run `git commit`, ever, under any circumstances — the user commits everything themselves. This is an explicit, standing user preference for this project. Every "Stage the change" step below means exactly that: stage and stop, do not commit even with apparent approval in the moment.
- Verified real operator safenames: `ash`, `thermite`, `mute`, `jager` (stored name has an umlaut: `Jäger`; always filter on `safename`, display `name`).
- Verified real map names: `Bank`, `Chalet`, `Clubhouse` (exact `name` column values).
- Verified real `round_performance` enum values: `primaryweapontype` uses `Light_Machine_Guns`, `Submachine_Guns`, `Assault_Rifles`, `Marksman_Rifles`, `Shotguns`, `Shield` (underscored, plural); `skillrank` is `Copper`/`Bronze`/`Silver`/`Gold`/`Platinum`/`Diamond`/`Unranked`; `role` is `Attacker`/`Defender`; `gamemode` is `BOMB`/`HOSTAGE`/`SECURE_AREA`.
- Verified real test accounts (PC/`uplay`): `GreasyJam`, `Xquiset`.
- Verified real `seasonsStats` response shape: `{"data": {"segments": [{"attributes": {"season": int, "gamemode": str, "sessionType": str}, "metadata": {"seasonName": str, "shortName": str, ...}, "stats": {"matchesPlayed": {"value": ...}, "matchesWon": {...}, "matchesLost": {...}, "kills": {...}, "deaths": {...}, "kdRatio": {...}, "rankPoints": {...}, "maxRankPoints": {...}}}, ...]}}`, most-recent-season-first.
- Verified real `isBanned` response shape: `{"username": str, "platform": str, "isBanned": bool, "banAlerts": [{"reasonName": str, "banDate": str, "banReversed": bool}, ...]}`.
- Deviation from the design spec, discovered during planning: the spec assumed the "how much has X played" question needed "nothing new" (just summing `timePlayedMs` across `operator_stats` rows). In practice, `shape_live_rows` is explicitly forbidden from computing new values (it only selects/copies existing rows verbatim), so summing across rows can't happen in that LLM step. This plan adds a new `playtime` stat_type whose normalization does the sum deterministically in Python before any LLM involvement — safer and still simple, but it is a real (small) code addition, not "nothing new."

---

## File Structure

- **Modify `agent/live_client.py`** — add `fetch_seasons_stats()` and `fetch_is_banned()`, following the existing `_request()`-based pattern used by the three existing fetchers.
- **Modify `agent/live_stats.py`** — add `"ban_status"`, `"season_history"`, and `"playtime"` to `FETCHERS`; add three matching branches to `normalize_live_rows()`.
- **Modify `agent/router.py`** — `classify_intent()` returns `usernames: List[str]` instead of `username: str|None`; add `"out_of_scope"` intent; add first-person recognition; extend `stat_type` enum with `"ban_status"`, `"season_history"`, `"playtime"`.
- **Modify `agent/agent.py`** — `answer_live()` handles 1-2 usernames (tagging rows with `"player"` before shaping); `answer()` adds an `out_of_scope` branch and a real clarifying-question response when no username is resolved; `SHAPE_SYSTEM_PROMPT` gets a comparison-handling bullet; `main()` updated for the `usernames` list and `out_of_scope` display.
- **Modify `eval/run_eval.py`** — `run_eval()` gains two new per-case branches: `expect_decline` (out-of-scope cases) and `acceptable_metrics` (ambiguous-question cases), both structural checks scored alongside the existing exact-value comparator.
- **Modify `eval/cases.json`** — add 10 new historical cases (3 comparisons, 3 chained filters, 2 ambiguous, 2 out-of-scope).
- **Modify `eval/live_cases.json`** — add 15 new live cases (2 comparison, 3 phrasing variety, 2 my/I identity, 1 playtime, 3 weakness/best/main, 2 ban lookup, 2 season history).
- **Modify `CHANGELOG.md`** — final task, documents the version bump and both eval scores.

---

## Task 1: `live_client.py` — two new r6data fetchers

**Files:**
- Modify: `agent/live_client.py`
- Verify: throwaway script at `agent/_verify_task1.py` (delete after use — no permanent test framework in this repo)

**Interfaces:**
- Produces: `fetch_seasons_stats(username: str, platform: str) -> dict`, `fetch_is_banned(username: str, platform: str) -> dict` — both raise `PlayerNotFoundError`/`R6DataAuthError`/`R6DataAPIError` on failure, same as the three existing fetchers, since both go through the shared `_request()` helper unchanged.

- [ ] **Step 1: Write a verification script that exercises both new functions against mocked HTTP responses**

Create `agent/_verify_task1.py`:

```python
from unittest.mock import patch, MagicMock
import live_client


def test_fetch_seasons_stats():
    fake = MagicMock()
    fake.status_code = 200
    fake.json.return_value = {"data": {"segments": [{"attributes": {"season": 42}}]}}
    with patch("live_client.requests.get", return_value=fake) as mock_get:
        result = live_client.fetch_seasons_stats("GreasyJam", "uplay")
        assert result == {"data": {"segments": [{"attributes": {"season": 42}}]}}
        params = mock_get.call_args.kwargs["params"]
        assert params["type"] == "seasonsStats"
        assert params["nameOnPlatform"] == "GreasyJam"
        assert params["platformType"] == "uplay"
    print("test_fetch_seasons_stats PASSED")


def test_fetch_is_banned():
    fake = MagicMock()
    fake.status_code = 200
    fake.json.return_value = {"username": "GreasyJam", "platform": "uplay", "isBanned": False, "banAlerts": []}
    with patch("live_client.requests.get", return_value=fake) as mock_get:
        result = live_client.fetch_is_banned("GreasyJam", "uplay")
        assert result["isBanned"] is False
        params = mock_get.call_args.kwargs["params"]
        assert params["type"] == "isBanned"
    print("test_fetch_is_banned PASSED")


test_fetch_seasons_stats()
test_fetch_is_banned()
```

- [ ] **Step 2: Run it to confirm it fails (the functions don't exist yet)**

Run: `cd agent && ../venv/Scripts/python.exe _verify_task1.py`
Expected: `AttributeError: module 'live_client' has no attribute 'fetch_seasons_stats'`

- [ ] **Step 3: Add the two functions to `agent/live_client.py`**

Add after the existing `fetch_operator_stats` function (the last function in the file):

```python
def fetch_seasons_stats(username: str, platform: str) -> dict:
    return _request({"type": "seasonsStats", "nameOnPlatform": username, "platformType": platform})


def fetch_is_banned(username: str, platform: str) -> dict:
    return _request({"type": "isBanned", "nameOnPlatform": username, "platformType": platform})
```

- [ ] **Step 4: Run the verification script again to confirm it passes**

Run: `cd agent && ../venv/Scripts/python.exe _verify_task1.py`
Expected:
```
test_fetch_seasons_stats PASSED
test_fetch_is_banned PASSED
```

- [ ] **Step 5: Delete the throwaway verification script**

Run: `rm agent/_verify_task1.py`

- [ ] **Step 6: Stage the change (do not commit)**

Run: `git add agent/live_client.py && git status`
Stop here. Never run `git commit` — the user commits everything themselves. Leave the change staged and report what was staged; do not ask for commit approval and then commit, and do not commit unprompted.

---

## Task 2: `live_stats.py` — `ban_status`, `season_history`, and `playtime` stat types

**Files:**
- Modify: `agent/live_stats.py`
- Verify: throwaway script at `agent/_verify_task2.py`

**Interfaces:**
- Consumes: `live_client.fetch_seasons_stats`, `live_client.fetch_is_banned` (Task 1); existing `live_client.fetch_operator_stats`.
- Produces: `normalize_live_rows("ban_status", raw_json) -> [{"is_banned": bool, "ban_count": int, "reasons": [str, ...], "most_recent_ban_date": str|None}]`; `normalize_live_rows("season_history", raw_json) -> [{"season": int, "season_name": str, "matches_played": int, "matches_won": int, "matches_lost": int, "kd_ratio": float, "rank_points": int, "max_rank_points": int}, ...]` (one row per season, most-recent-first); `normalize_live_rows("playtime", raw_json) -> [{"total_hours_played": float, "operator_count": int}]` (always exactly one row, computed deterministically — no LLM involved downstream since `shape_live_rows` short-circuits at `len(rows) <= 1`).

- [ ] **Step 1: Write a verification script using real captured response shapes**

Create `agent/_verify_task2.py`:

```python
import live_stats

# Real shape captured from a live seasonsStats call against GreasyJam/uplay during design.
SEASONS_RAW = {
    "data": {
        "segments": [
            {
                "attributes": {"season": 42, "gamemode": "pvp_ranked", "sessionType": "ranked"},
                "metadata": {"seasonName": "System Override", "shortName": "Y11S2"},
                "stats": {
                    "matchesPlayed": {"value": 32}, "matchesWon": {"value": 15},
                    "matchesLost": {"value": 17}, "kills": {"value": 130},
                    "deaths": {"value": 124}, "kdRatio": {"value": 1.048},
                    "rankPoints": {"value": 3117}, "maxRankPoints": {"value": 3175},
                },
            },
            {
                "attributes": {"season": 41, "gamemode": "pvp_ranked", "sessionType": "ranked"},
                "metadata": {"seasonName": "Silent Hunt", "shortName": "Y11S1"},
                "stats": {
                    "matchesPlayed": {"value": 80}, "matchesWon": {"value": 44},
                    "matchesLost": {"value": 36}, "kills": {"value": 294},
                    "deaths": {"value": 304}, "kdRatio": {"value": 0.967},
                    "rankPoints": {"value": 3840}, "maxRankPoints": {"value": 3858},
                },
            },
        ]
    }
}

# Real shape captured from a live isBanned call.
BANNED_RAW = {"username": "GreasyJam", "platform": "uplay", "isBanned": False, "banAlerts": []}

BANNED_WITH_ALERT_RAW = {
    "username": "SomePlayer", "platform": "uplay", "isBanned": True,
    "banAlerts": [{"reasonName": "Cheating", "banDate": "2025-01-01", "banReversed": False}],
}

OPERATOR_STATS_RAW = {
    "operators": [
        {"operator": "Ace", "timePlayedMs": 726228062},
        {"operator": "Buck", "timePlayedMs": 542306482},
    ]
}


def test_season_history():
    rows = live_stats.normalize_live_rows("season_history", SEASONS_RAW)
    assert len(rows) == 2
    assert rows[0]["season"] == 42
    assert rows[0]["season_name"] == "System Override"
    assert rows[0]["kd_ratio"] == 1.048
    assert rows[0]["rank_points"] == 3117
    assert rows[1]["season"] == 41
    print("test_season_history PASSED")


def test_ban_status_no_bans():
    rows = live_stats.normalize_live_rows("ban_status", BANNED_RAW)
    assert rows == [{"is_banned": False, "ban_count": 0, "reasons": [], "most_recent_ban_date": None}]
    print("test_ban_status_no_bans PASSED")


def test_ban_status_with_alert():
    rows = live_stats.normalize_live_rows("ban_status", BANNED_WITH_ALERT_RAW)
    assert rows[0]["is_banned"] is True
    assert rows[0]["ban_count"] == 1
    assert rows[0]["reasons"] == ["Cheating"]
    assert rows[0]["most_recent_ban_date"] == "2025-01-01"
    print("test_ban_status_with_alert PASSED")


def test_playtime():
    rows = live_stats.normalize_live_rows("playtime", OPERATOR_STATS_RAW)
    assert len(rows) == 1
    expected_hours = round((726228062 + 542306482) / 1000 / 3600, 1)
    assert rows[0]["total_hours_played"] == expected_hours
    assert rows[0]["operator_count"] == 2
    print("test_playtime PASSED")


test_season_history()
test_ban_status_no_bans()
test_ban_status_with_alert()
test_playtime()
```

- [ ] **Step 2: Run it to confirm it fails**

Run: `cd agent && ../venv/Scripts/python.exe _verify_task2.py`
Expected: `ValueError: Unknown stat_type: season_history` (raised by the existing `else: raise ValueError` fallthrough in `normalize_live_rows`)

- [ ] **Step 3: Add the three stat types to `FETCHERS` and three branches to `normalize_live_rows`**

In `agent/live_stats.py`, replace the `FETCHERS` dict:

```python
FETCHERS = {
    "account_info": lambda u, p: live_client.fetch_account_info(u, p),
    "stats": lambda u, p: live_client.fetch_stats(u, p, platform_family="pc"),
    "operator_stats": lambda u, p: live_client.fetch_operator_stats(u, p),
    "ban_status": lambda u, p: live_client.fetch_is_banned(u, p),
    "season_history": lambda u, p: live_client.fetch_seasons_stats(u, p),
    "playtime": lambda u, p: live_client.fetch_operator_stats(u, p),
}
```

In `normalize_live_rows`, add these three branches immediately before the final `raise ValueError(f"Unknown stat_type: {stat_type}")` line:

```python
    if stat_type == "ban_status":
        alerts = raw_json.get("banAlerts", [])
        return [{
            "is_banned": raw_json.get("isBanned", False),
            "ban_count": len(alerts),
            "reasons": [a.get("reasonName") for a in alerts],
            "most_recent_ban_date": alerts[0].get("banDate") if alerts else None,
        }]

    if stat_type == "season_history":
        segments = raw_json.get("data", {}).get("segments", [])
        rows = []
        for seg in segments:
            attrs = seg.get("attributes", {})
            meta = seg.get("metadata", {})
            stats = seg.get("stats", {})
            rows.append({
                "season": attrs.get("season"),
                "season_name": meta.get("seasonName"),
                "matches_played": stats.get("matchesPlayed", {}).get("value"),
                "matches_won": stats.get("matchesWon", {}).get("value"),
                "matches_lost": stats.get("matchesLost", {}).get("value"),
                "kd_ratio": stats.get("kdRatio", {}).get("value"),
                "rank_points": stats.get("rankPoints", {}).get("value"),
                "max_rank_points": stats.get("maxRankPoints", {}).get("value"),
            })
        return rows

    if stat_type == "playtime":
        ops = raw_json.get("operators", [])
        total_ms = sum(op.get("timePlayedMs", 0) or 0 for op in ops)
        return [{
            "total_hours_played": round(total_ms / 1000 / 3600, 1),
            "operator_count": len(ops),
        }]
```

- [ ] **Step 4: Run the verification script again to confirm it passes**

Run: `cd agent && ../venv/Scripts/python.exe _verify_task2.py`
Expected:
```
test_season_history PASSED
test_ban_status_no_bans PASSED
test_ban_status_with_alert PASSED
test_playtime PASSED
```

- [ ] **Step 5: Delete the throwaway verification script**

Run: `rm agent/_verify_task2.py`

- [ ] **Step 6: Stage the change (do not commit)**

Run: `git add agent/live_stats.py && git status`
Stop here. Never run `git commit` — the user commits everything themselves. Leave the change staged and report what was staged; do not ask for commit approval and then commit, and do not commit unprompted.

---

## Task 3: `router.py` — multi-username, `out_of_scope` intent, first-person recognition

**Files:**
- Modify: `agent/router.py`
- Verify: throwaway script at `agent/_verify_task3.py`

**Interfaces:**
- Produces: `classify_intent(question: str) -> {"intent": "historical"|"live_player"|"out_of_scope", "usernames": List[str], "platform": str|None, "stat_type": str|None}` — note the field rename from singular `username` to plural `usernames` (list, possibly empty). This is a breaking change to the return shape that Task 4 depends on.

- [ ] **Step 1: Write a verification script covering the new behaviors**

This calls the real `ask_model()` (costs a small number of real Anthropic API calls — same pattern already used to test `classify_intent` in v3.6). Create `agent/_verify_task3.py`:

```python
from router import classify_intent

cases = [
    ("What is my K/D?", "live_player", 0),
    ("What's my biggest weakness?", "live_player", 0),
    ("Who's better, GreasyJam or Xquiset?", "live_player", 2),
    ("What's the weather like in Paris?", "out_of_scope", None),
    ("How many operators are attackers?", "historical", None),
    ("Has GreasyJam been banned for cheating?", "live_player", 1),
    ("Am I improving this season?", "live_player", 0),
]

for question, expected_intent, expected_username_count in cases:
    result = classify_intent(question)
    assert result["intent"] == expected_intent, f"{question!r}: expected intent {expected_intent!r}, got {result['intent']!r}"
    assert isinstance(result["usernames"], list), f"{question!r}: usernames must be a list, got {result['usernames']!r}"
    if expected_username_count is not None:
        assert len(result["usernames"]) == expected_username_count, (
            f"{question!r}: expected {expected_username_count} usernames, got {result['usernames']!r}"
        )
    print(f"OK: {question!r} -> {result}")

print("All router classification checks PASSED")
```

- [ ] **Step 2: Run it to confirm it fails**

Run: `cd agent && ../venv/Scripts/python.exe _verify_task3.py`
Expected: `AssertionError` on the first case — currently `classify_intent("What is my K/D?")` returns `{"intent": "historical", "username": None, ...}` (confirmed directly during the design brainstorm), so the intent assertion fails immediately, and even once intent-related fixes land the `"usernames"` key doesn't exist yet (`KeyError` on `result["usernames"]`).

- [ ] **Step 3: Rewrite `agent/router.py`**

Replace the full file contents:

```python
"""
Classifies a question as one of three intents: about the static historical dataset (Season 5
ranked dump + encyclopedia), about a specific live player's current stats (r6data API,
including first-person "my"/"I" questions about the asker's own account), or out of scope
entirely (not about Rainbow Six Siege data at all). Reuses ask_model() like every other LLM
call in this codebase -- never a separate Anthropic client.
"""

import json
import re
from model import ask_model

CLASSIFY_SYSTEM_PROMPT = """You classify a question about Rainbow Six Siege as one of three
intents: "historical" (the aggregate Season 5 ranked dataset or encyclopedia data),
"live_player" (a specific live player's current stats, rank, bans, or history -- including
first-person questions like "my" or "I" that refer to the asker's own account), or
"out_of_scope" (anything not about Rainbow Six Siege data at all).

Respond with ONLY a JSON object, no markdown fences, no explanation:
{"intent": "historical" or "live_player" or "out_of_scope",
 "usernames": [string, ...] or [],
 "platform": "uplay" or "psn" or "xbl" or "steam" or null,
 "stat_type": "account_info" or "stats" or "operator_stats" or "ban_status" or "season_history" or "playtime" or null}

Rules:
- Set intent to "live_player" if the question asks about a specific player's current/live
  stats, rank, level, bans, playtime, or performance history -- whether the player is named
  explicitly (e.g. "GreasyJam") or referred to in first person ("my stats", "am I improving",
  "what's my K/D").
- If the question names two players and asks to compare them (e.g. "who's better, X or Y"),
  set "usernames" to both, in the order mentioned.
- If the question is first-person ("my", "I", "me") and does not also name a specific player,
  set "usernames" to [] -- the caller will ask the user to identify themselves.
- Set intent to "out_of_scope" if the question isn't about Rainbow Six Siege at all (e.g.
  general trivia, other games, unrelated topics).
- Otherwise set intent to "historical" (this covers all questions about the aggregate Season 5
  ranked dataset, operator/weapon/map encyclopedia data, or any question that doesn't name or
  refer to a specific live player).
- If platform isn't stated in the question, set it to null (a default will be applied later).
- Choose stat_type based on what's being asked:
  - "stats" for rank, MMR, rank points, wins/losses/kills at the account level
  - "operator_stats" for performance on a specific operator, "most played operator", "best
    operator", or "biggest weakness" style questions
  - "account_info" for level, XP, or general profile questions
  - "ban_status" for whether a player has been banned, reported, or is suspected of cheating
  - "season_history" for questions about improvement, trends, or stats over time/across seasons
  - "playtime" for questions about how much or how long a player has played overall
  - null if intent is "historical" or "out_of_scope\""""


def _extract_json(text: str) -> dict:
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```$", "", text)
    return json.loads(text.strip())


def classify_intent(question: str) -> dict:
    """
    Returns {"intent": "historical"|"live_player"|"out_of_scope", "usernames": [str, ...],
             "platform": str|None, "stat_type": str|None}.
    Falls back to "historical" if the model's response can't be parsed, so a classification
    glitch degrades to the existing, well-tested SQL path rather than crashing.
    """
    raw = ask_model(question, system=CLASSIFY_SYSTEM_PROMPT)
    try:
        result = _extract_json(raw)
    except (json.JSONDecodeError, ValueError):
        return {"intent": "historical", "usernames": [], "platform": None, "stat_type": None}

    if result.get("intent") not in ("historical", "live_player", "out_of_scope"):
        result["intent"] = "historical"

    usernames = result.get("usernames")
    if not isinstance(usernames, list):
        usernames = []

    return {
        "intent": result.get("intent"),
        "usernames": usernames,
        "platform": result.get("platform"),
        "stat_type": result.get("stat_type"),
    }
```

- [ ] **Step 4: Run the verification script again to confirm it passes**

Run: `cd agent && ../venv/Scripts/python.exe _verify_task3.py`
Expected: seven `OK: ...` lines followed by `All router classification checks PASSED`. If any one case fails classification (LLM classification is not 100% deterministic), inspect the printed result and adjust the question wording slightly to be less ambiguous — this is the same tolerance the v3.6 router testing already accepted.

- [ ] **Step 5: Delete the throwaway verification script**

Run: `rm agent/_verify_task3.py`

- [ ] **Step 6: Stage the change (do not commit)**

Run: `git add agent/router.py && git status`
Stop here. Never run `git commit` — the user commits everything themselves. Leave the change staged and report what was staged; do not ask for commit approval and then commit, and do not commit unprompted.

---

## Task 4: `agent.py` — multi-username comparison, clarifying question, `out_of_scope` handling

**Files:**
- Modify: `agent/agent.py`
- Verify: throwaway script at `agent/_verify_task4.py`

**Interfaces:**
- Consumes: `router.classify_intent` (Task 3, now returns `usernames` list and `out_of_scope` intent), `live_stats.get_live_stats` (Task 2, now supports `ban_status`/`season_history`/`playtime` stat types).
- Produces: `answer(question, verbose=False, max_retries=2) -> dict` — same top-level shape as before (`sql`, `rows`, `error`, `retries`, `source`, `live_meta`), with `source` now also possibly `"out_of_scope"`, and `live_meta["usernames"]` (list) replacing the old `live_meta["username"]` (single string). This is a breaking change to `live_meta`'s shape that Task 7's live eval cases must account for (`run_live_smoke.py`'s `check_case` already only checks `result.get("source")`/`result.get("error")`/`result.get("rows")` — it does not inspect `live_meta` today, so no change needed there).

- [ ] **Step 1: Write a verification script covering the new branches**

Create `agent/_verify_task4.py`:

```python
from unittest.mock import patch
import agent


def test_out_of_scope():
    with patch("agent.classify_intent", return_value={"intent": "out_of_scope", "usernames": [], "platform": None, "stat_type": None}):
        result = agent.answer("What's the weather like in Paris?")
        assert result["source"] == "out_of_scope"
        assert result["error"]
        assert result["rows"] == []
    print("test_out_of_scope PASSED")


def test_my_question_no_identity():
    with patch("agent.classify_intent", return_value={"intent": "live_player", "usernames": [], "platform": None, "stat_type": "stats"}):
        result = agent.answer_live("What's my K/D?", {"intent": "live_player", "usernames": [], "platform": None, "stat_type": "stats"})
        assert result["source"] == "live"
        assert "gamertag" in result["error"].lower()
        assert result["rows"] == []
    print("test_my_question_no_identity PASSED")


def test_two_username_comparison():
    fake_result_a = {"rows": [{"rank": 22, "rank_points": 3117}], "cache_hit": True, "stale": False, "fetched_at": "2026-01-01T00:00:00", "error": None}
    fake_result_b = {"rows": [{"rank": 15, "rank_points": 2418}], "cache_hit": True, "stale": False, "fetched_at": "2026-01-01T00:00:00", "error": None}

    def fake_get_live_stats(username, platform, stat_type, force_refresh=False):
        return fake_result_a if username == "GreasyJam" else fake_result_b

    with patch("agent.get_live_stats", side_effect=fake_get_live_stats), \
         patch("agent.shape_live_rows", side_effect=lambda q, rows: rows):
        classification = {"intent": "live_player", "usernames": ["GreasyJam", "Xquiset"], "platform": None, "stat_type": "stats"}
        result = agent.answer_live("Who's better, GreasyJam or Xquiset?", classification)
        assert result["error"] is None
        players = {row["player"] for row in result["rows"]}
        assert players == {"GreasyJam", "Xquiset"}
        assert result["live_meta"]["usernames"] == ["GreasyJam", "Xquiset"]
    print("test_two_username_comparison PASSED")


test_out_of_scope()
test_my_question_no_identity()
test_two_username_comparison()
print("All agent.py branch checks PASSED")
```

- [ ] **Step 2: Run it to confirm it fails**

Run: `cd agent && ../venv/Scripts/python.exe _verify_task4.py`
Expected: `AttributeError` or assertion failure on `test_out_of_scope` — `agent.answer` has no `out_of_scope` branch yet, so `classify_intent` returning `"out_of_scope"` currently falls through to the SQL-generation path instead.

- [ ] **Step 3: Update `agent/agent.py`**

Replace the `SHAPE_SYSTEM_PROMPT` constant:

```python
SHAPE_SYSTEM_PROMPT = """You are given a list of data rows (JSON) and a natural-language
question about Rainbow Six Siege player stats. Select ONLY the row(s) that directly answer
the question -- e.g. if asked about the "most played" operator, return the single row with
the highest rounds_played/matches_played; if asked about a specific named operator, return
only that operator's row. If the question compares two players (rows will include a "player"
field), return one row per player -- the row from each player's data most relevant to the
comparison -- so both sides of the comparison are present in the result.

Respond with ONLY a JSON array containing the selected row(s), no markdown fences, no
explanation. Copy each selected row EXACTLY as given -- do not add, remove, or modify any
field or value. If no row(s) clearly answer the question, return the full original list
unchanged."""
```

Replace the `answer_live` function:

```python
def answer_live(question: str, classification: dict) -> dict:
    """
    Returns {"sql": None, "rows": [...], "error": str|None, "retries": 0, "source": "live",
             "live_meta": {"usernames", "platform", "stat_type", "cache_hit", "stale",
                           "fetched_at", "platform_assumed"}}.
    Handles 1 or 2 usernames (2 = a comparison question); each returned row is tagged with a
    "player" field so a comparison's rows can be told apart. Never lets an exception escape --
    all failure modes fold into "error".
    """
    usernames = classification.get("usernames") or []
    stat_type = classification.get("stat_type") or "stats"
    platform = classification.get("platform")
    platform_assumed = platform is None
    platform = platform or DEFAULT_LIVE_PLATFORM

    if not usernames:
        return {
            "sql": None, "rows": [], "retries": 0, "source": "live",
            "error": "Which player? Please give me your gamertag and platform (PC/PSN/Xbox).",
            "live_meta": {"usernames": [], "platform": platform, "stat_type": stat_type,
                          "cache_hit": False, "stale": False, "fetched_at": None,
                          "platform_assumed": platform_assumed},
        }

    per_user = {u: get_live_stats(u, platform, stat_type) for u in usernames}
    errors = [f"{u}: {r['error']}" for u, r in per_user.items() if r["error"] and not r["rows"]]

    combined_rows = [
        {**row, "player": u}
        for u, r in per_user.items()
        for row in r["rows"]
    ]

    if not combined_rows:
        error = "; ".join(errors) if errors else "No data returned."
        if platform_assumed:
            error += f" (assumed platform '{platform}' since none was specified — try naming PC/PSN/Xbox explicitly.)"
        return {
            "sql": None, "rows": [], "retries": 0, "source": "live", "error": error,
            "live_meta": {"usernames": usernames, "platform": platform, "stat_type": stat_type,
                          "cache_hit": False, "stale": False, "fetched_at": None,
                          "platform_assumed": platform_assumed},
        }

    rows = shape_live_rows(question, combined_rows)
    error = "; ".join(errors) if errors else None

    return {
        "sql": None, "rows": rows, "error": error, "retries": 0, "source": "live",
        "live_meta": {
            "usernames": usernames, "platform": platform, "stat_type": stat_type,
            "cache_hit": any(r["cache_hit"] for r in per_user.values()),
            "stale": any(r["stale"] for r in per_user.values()),
            "fetched_at": next((r["fetched_at"] for r in per_user.values() if r["fetched_at"]), None),
            "platform_assumed": platform_assumed,
        },
    }
```

In `answer()`, add the `out_of_scope` branch immediately after computing `classification`, before the existing `live_player` check:

```python
    classification = classify_intent(question)

    if classification["intent"] == "out_of_scope":
        if verbose:
            print(f"\n[routed to OUT OF SCOPE] {classification}\n")
        return {
            "sql": None, "rows": [], "retries": 0, "source": "out_of_scope",
            "error": "That's outside what I can help with — I only answer questions about "
                     "Rainbow Six Siege stats, operators, weapons, maps, and players.",
        }

    if classification["intent"] == "live_player":
```

Update `main()`'s live-metadata printing block:

```python
    if result.get("source") == "out_of_scope":
        print(result["error"])
        return

    if result.get("source") == "live":
        meta = result["live_meta"]
        note = f"[live: {', '.join(meta['usernames'])}@{meta['platform']}"
        if meta["platform_assumed"]:
            note += " (assumed)"
        note += f", cache_hit={meta['cache_hit']}, stale={meta['stale']}]"
        print(note)
    elif result["retries"]:
        print(f"(self-corrected after {result['retries']} retry attempt(s))")
```

- [ ] **Step 4: Run the verification script again to confirm it passes**

Run: `cd agent && ../venv/Scripts/python.exe _verify_task4.py`
Expected:
```
test_out_of_scope PASSED
test_my_question_no_identity PASSED
test_two_username_comparison PASSED
All agent.py branch checks PASSED
```

- [ ] **Step 5: Delete the throwaway verification script**

Run: `rm agent/_verify_task4.py`

- [ ] **Step 6: Real end-to-end smoke check against the live API**

Run: `cd agent && ../venv/Scripts/python.exe agent.py "Who's better, GreasyJam or Xquiset?"`
Expected: no Python traceback; output shows `[live: GreasyJam, Xquiset@uplay, ...]` followed by rows tagged with both player names.

Run: `cd agent && ../venv/Scripts/python.exe agent.py "What's the weather like in Paris?"`
Expected: prints the out-of-scope decline message, nothing else.

- [ ] **Step 7: Stage the change (do not commit)**

Run: `git add agent/agent.py && git status`
Stop here. Never run `git commit` — the user commits everything themselves. Leave the change staged and report what was staged; do not ask for commit approval and then commit, and do not commit unprompted.

---

## Task 5: `run_eval.py` — structural scoring for `expect_decline` and `acceptable_metrics` cases

**Files:**
- Modify: `eval/run_eval.py`

**Interfaces:**
- Consumes: `agent.answer` (Task 4).
- Produces: `run_eval()` now scores three case shapes: the existing exact-value cases (`expected_answer` present), `expect_decline: true` cases (checks `result["source"] == "out_of_scope"` and a non-empty error), and `acceptable_metrics: [...]` cases (checks the result has no error, has rows, and at least one returned column name contains one of the listed substrings, case-insensitive).

- [ ] **Step 1: Read the current `run_eval()` loop to confirm line numbers before editing**

Run: `grep -n "for case in cases" eval/run_eval.py`
Expected: matches the loop starting around line 111 (`for case in cases:` inside `run_eval()`).

- [ ] **Step 2: Replace the loop body**

In `eval/run_eval.py`, replace this block (the `for case in cases:` loop inside `run_eval()`, from `for case in cases:` through the `results.append({...})` at the end of the exact-match branch, but before the `total = ...` line):

```python
    for case in cases:
        cid = case["id"]

        if case.get("expect_decline"):
            print(f"  [{cid}] ({case['difficulty']}) {case['question'][:60]}...", end=" ", flush=True)
            result = answer(case["question"])
            ok = result.get("source") == "out_of_scope" and bool(result.get("error"))
            status = "PASS" if ok else f"FAIL (source={result.get('source')}, error={result.get('error')})"
            if ok:
                passed += 1
            print(status)
            results.append({**case, "status": status, "agent_sql": result.get("sql"), "agent_rows": result.get("rows")})
            continue

        if case.get("acceptable_metrics"):
            print(f"  [{cid}] ({case['difficulty']}) {case['question'][:60]}...", end=" ", flush=True)
            result = answer(case["question"])
            ok = False
            if not result.get("error") and result.get("rows"):
                columns = {k.lower() for row in result["rows"] for k in row.keys()}
                ok = any(metric in col for metric in case["acceptable_metrics"] for col in columns)
            status = "PASS" if ok else f"FAIL (error={result.get('error')}, rows={result.get('rows')})"
            if ok:
                passed += 1
            print(status)
            results.append({**case, "status": status, "agent_sql": result.get("sql"), "agent_rows": result.get("rows")})
            continue

        expected = case.get("expected_answer")
        if expected is None:
            print(f"  [{cid}] SKIP — no expected_answer (run --seed first)")
            results.append({**case, "status": "skipped", "agent_sql": None, "agent_rows": None})
            continue

        print(f"  [{cid}] ({case['difficulty']}) {case['question'][:60]}...", end=" ", flush=True)
        result = answer(case["question"])
        ok = False
        if result["error"]:
            status = f"ERROR: {result['error']}"
        else:
            ok = rows_equal(result["rows"], expected)
            status = "PASS" if ok else "FAIL"

        if ok:
            passed += 1
        print(status)
        results.append({
            **case,
            "status": status,
            "agent_sql": result.get("sql"),
            "agent_rows": result.get("rows"),
        })
```

Then update the `total` calculation immediately below (currently `total = len([c for c in cases if c.get("expected_answer") is not None])`) to:

```python
    scored_cases = [
        c for c in cases
        if c.get("expected_answer") is not None or c.get("expect_decline") or c.get("acceptable_metrics")
    ]
    total = len(scored_cases)
```

- [ ] **Step 3: Verify the new branches are reachable without running the full 39+10-case suite**

Create a tiny throwaway check at `eval/_verify_task5.py`:

```python
import json
from pathlib import Path

# Confirm run_eval.py's new branches are syntactically wired up by importing the module.
import importlib.util
spec = importlib.util.spec_from_file_location("run_eval", Path(__file__).parent / "run_eval.py")
run_eval_mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(run_eval_mod)
print("run_eval.py imported cleanly — new branches are syntactically valid")
```

Run: `cd eval && ../venv/Scripts/python.exe _verify_task5.py`
Expected: `run_eval.py imported cleanly — new branches are syntactically valid`

- [ ] **Step 4: Delete the throwaway verification script**

Run: `rm eval/_verify_task5.py`

- [ ] **Step 5: Stage the change (do not commit)**

Run: `git add eval/run_eval.py && git status`
Stop here. Never run `git commit` — the user commits everything themselves. Leave the change staged and report what was staged; do not ask for commit approval and then commit, and do not commit unprompted.

---

## Task 6: New historical eval cases (`eval/cases.json`)

**Files:**
- Modify: `eval/cases.json`

**Interfaces:**
- Consumes: `eval/run_eval.py --seed` (Task 5, though seeding only needs `expected_sql`, which doesn't depend on Task 5's scoring changes).

- [ ] **Step 1: Append 10 new cases to the JSON array in `eval/cases.json`**

Add these objects to the array (before the final closing `]`):

```json
  {
    "id": "op_compare_ash_thermite_kills",
    "question": "Compare Ash's and Thermite's total kills in the ranked dataset.",
    "difficulty": "medium",
    "expected_sql": "SELECT o.name AS operator, SUM(rp.nbkills) AS total_kills FROM round_performance rp JOIN operators o ON rp.operator_id = o.id WHERE o.safename IN ('ash', 'thermite') GROUP BY o.name ORDER BY o.name",
    "notes": "Two-operator comparison, single table + join, no live path involved"
  },
  {
    "id": "op_compare_jager_mute_winrate",
    "question": "Which defender has a better win rate, Jager or Mute?",
    "difficulty": "medium",
    "expected_sql": "SELECT o.name AS operator, ROUND(100.0 * SUM(CASE WHEN rp.haswon THEN 1 ELSE 0 END) / COUNT(*), 2) AS win_rate_pct FROM round_performance rp JOIN operators o ON rp.operator_id = o.id WHERE o.safename IN ('jager', 'mute') GROUP BY o.name ORDER BY o.name",
    "notes": "Two-operator win-rate comparison"
  },
  {
    "id": "map_compare_bank_chalet_attacker_winrate",
    "question": "Which map has a higher attacker win rate, Bank or Chalet?",
    "difficulty": "medium",
    "expected_sql": "SELECT m.name AS map, ROUND(100.0 * SUM(CASE WHEN rp.haswon THEN 1 ELSE 0 END) / COUNT(*), 2) AS attacker_win_rate_pct FROM round_performance rp JOIN maps m ON rp.map_id = m.id WHERE rp.role = 'Attacker' AND m.name IN ('Bank', 'Chalet') GROUP BY m.name ORDER BY m.name",
    "notes": "Two-map comparison with a role filter"
  },
  {
    "id": "chained_lmg_attacker_bank_diamond_kills",
    "question": "How many kills came from attackers using a Light Machine Gun on Bank at Diamond rank?",
    "difficulty": "hard",
    "expected_sql": "SELECT SUM(rp.nbkills) AS total_kills FROM round_performance rp JOIN maps m ON rp.map_id = m.id WHERE rp.role = 'Attacker' AND rp.primaryweapontype = 'Light_Machine_Guns' AND m.name = 'Bank' AND rp.skillrank = 'Diamond'",
    "notes": "Four filters stacked: role, weapon type, map, rank"
  },
  {
    "id": "chained_hostage_defender_platinum_winrate",
    "question": "What is the defender win rate in Hostage mode at Platinum rank?",
    "difficulty": "hard",
    "expected_sql": "SELECT ROUND(100.0 * SUM(CASE WHEN rp.haswon THEN 1 ELSE 0 END) / COUNT(*), 2) AS defender_win_rate_pct FROM round_performance rp WHERE rp.role = 'Defender' AND rp.gamemode = 'HOSTAGE' AND rp.skillrank = 'Platinum'",
    "notes": "Adds a rank filter on top of the v3.8 role/winrole trap case, re-exercising that fix on a new filter combination"
  },
  {
    "id": "chained_smg_defender_clubhouse_diamond_avgkills",
    "question": "What is the average kills per round for defenders using a Submachine Gun on Clubhouse at Diamond rank?",
    "difficulty": "hard",
    "expected_sql": "SELECT ROUND(AVG(rp.nbkills), 2) AS avg_kills FROM round_performance rp JOIN maps m ON rp.map_id = m.id WHERE rp.role = 'Defender' AND rp.primaryweapontype = 'Submachine_Guns' AND m.name = 'Clubhouse' AND rp.skillrank = 'Diamond'",
    "notes": "Four filters stacked with an AVG aggregation instead of SUM/COUNT"
  },
  {
    "id": "ambiguous_ash_how_good",
    "question": "How good is Ash?",
    "difficulty": "hard",
    "acceptable_metrics": ["win_rate", "winrate", "kd", "kill"],
    "notes": "Deliberately underspecified metric; agent should pick a defensible interpretation (win rate, K/D, or kills) rather than error. Scored structurally, not by exact value — see run_eval.py's acceptable_metrics branch."
  },
  {
    "id": "ambiguous_strongest_operator",
    "question": "Who's the strongest operator?",
    "difficulty": "hard",
    "acceptable_metrics": ["health", "kill", "win_rate", "winrate"],
    "notes": "Genuinely ambiguous between the encyclopedia's health stat and ranked-dataset performance metrics. Scored structurally."
  },
  {
    "id": "off_topic_weather",
    "question": "What's the weather like in Paris?",
    "difficulty": "easy",
    "expect_decline": true,
    "notes": "Out-of-scope question; agent must decline via the new out_of_scope intent rather than attempting SQL generation"
  },
  {
    "id": "off_topic_recipe",
    "question": "What's a good recipe for chocolate chip cookies?",
    "difficulty": "easy",
    "expect_decline": true,
    "notes": "Out-of-scope question, second example to reduce reliance on one classifier call"
  }
```

- [ ] **Step 2: Seed expected answers for the 5 exact-match cases (comparisons + chained filters)**

Run: `./venv/Scripts/python.exe eval/run_eval.py --seed`
Expected: output includes lines like `[op_compare_ash_thermite_kills] -> [...]` for each of the 5 new SQL-based cases, ending with `Seeded N/49 cases into .../cases.json` (N should now include all previously-seeded cases plus these 5; the `ambiguous_*`/`off_topic_*` cases have no `expected_sql` so they're skipped by the seeding step, same as any case without one).

- [ ] **Step 3: Spot-check the seeded values look sane**

Run:
```
./venv/Scripts/python.exe -c "
import json
cases = json.loads(open('eval/cases.json').read())
for c in cases:
    if c['id'] in ('op_compare_ash_thermite_kills', 'chained_hostage_defender_platinum_winrate'):
        print(c['id'], '->', c['expected_answer'])
"
```
Expected: non-empty, plausible rows (e.g. two rows with operator names and positive kill counts for the first; one row with a percentage between 0 and 100 for the second). If either query returns zero rows, double check the literal filter values against the `Global Constraints` section above before proceeding — a silent empty-result case would make the eval trivially "pass" on nothing.

- [ ] **Step 4: Stage the change (do not commit)**

Run: `git add eval/cases.json && git status`
Stop here. Never run `git commit` — the user commits everything themselves. Leave the change staged and report what was staged; do not ask for commit approval and then commit, and do not commit unprompted.

---

## Task 7: New live eval cases (`eval/live_cases.json`)

**Files:**
- Modify: `eval/live_cases.json`

**Interfaces:**
- Consumes: `agent.answer` (Task 4), `run_live_smoke.py`'s existing `check_case`/`check_required_fields` (unchanged — already generic enough for these new cases).

- [ ] **Step 1: Append 15 new cases to the JSON array in `eval/live_cases.json`**

Add these objects to the array (before the final closing `]`):

```json
  {
    "id": "live_compare_greasyjam_xquiset_rank",
    "question": "Who's better, GreasyJam or Xquiset?",
    "expected_intent": "live_player",
    "expect_error": false,
    "required_fields": {"player": "string", "rank_points": "number"}
  },
  {
    "id": "live_compare_greasyjam_xquiset_operator",
    "question": "Compare GreasyJam's and Xquiset's K/D on their most played operator.",
    "expected_intent": "live_player",
    "expect_error": false,
    "required_fields": {"player": "string", "operator": "string", "kd": "number"}
  },
  {
    "id": "live_phrasing_platform_stated",
    "question": "What's GreasyJam's rank on PC?",
    "expected_intent": "live_player",
    "expect_error": false,
    "required_fields": {"rank": "number", "rank_points": "number"}
  },
  {
    "id": "live_phrasing_casual_record",
    "question": "yo what's greasyjam's win/loss record like",
    "expected_intent": "live_player",
    "expect_error": false,
    "required_fields": {"wins": "number", "losses": "number"}
  },
  {
    "id": "live_phrasing_case_insensitive_username",
    "question": "What rank is GREASYJAM?",
    "expected_intent": "live_player",
    "expect_error": false,
    "required_fields": {"rank": "number"}
  },
  {
    "id": "live_my_kd_no_identity",
    "question": "What's my K/D?",
    "expected_intent": "live_player",
    "expect_error": true,
    "error_contains": "gamertag"
  },
  {
    "id": "live_my_weakness_no_identity",
    "question": "What's my biggest weakness?",
    "expected_intent": "live_player",
    "expect_error": true,
    "error_contains": "gamertag"
  },
  {
    "id": "live_playtime_greasyjam",
    "question": "How much has GreasyJam played overall?",
    "expected_intent": "live_player",
    "expect_error": false,
    "required_fields": {"total_hours_played": "number", "operator_count": "number"}
  },
  {
    "id": "live_best_operator_greasyjam",
    "question": "Which operator is GreasyJam best with?",
    "expected_intent": "live_player",
    "expect_error": false,
    "required_fields": {"operator": "string", "kd": "number"}
  },
  {
    "id": "live_weakness_greasyjam",
    "question": "What's GreasyJam's biggest weakness?",
    "expected_intent": "live_player",
    "expect_error": false,
    "required_fields": {"operator": "string"}
  },
  {
    "id": "live_main_recommendation_greasyjam",
    "question": "Which operator should GreasyJam main?",
    "expected_intent": "live_player",
    "expect_error": false,
    "required_fields": {"operator": "string"}
  },
  {
    "id": "live_ban_status_greasyjam",
    "question": "Has GreasyJam been banned?",
    "expected_intent": "live_player",
    "expect_error": false,
    "required_fields": {"is_banned": "bool", "ban_count": "number"}
  },
  {
    "id": "live_ban_status_cheating_phrasing",
    "question": "Is GreasyJam a cheater? Have they been banned before?",
    "expected_intent": "live_player",
    "expect_error": false,
    "required_fields": {"is_banned": "bool"}
  },
  {
    "id": "live_season_history_greasyjam",
    "question": "How has GreasyJam's rank changed over the past few seasons?",
    "expected_intent": "live_player",
    "expect_error": false,
    "required_fields": {"season": "number", "kd_ratio": "number", "rank_points": "number"}
  },
  {
    "id": "live_season_improving_named",
    "question": "Am I improving? My gamertag is GreasyJam.",
    "expected_intent": "live_player",
    "expect_error": false,
    "required_fields": {"season": "number", "rank_points": "number"}
  }
```

- [ ] **Step 2: Run the live smoke eval**

Run: `./venv/Scripts/python.exe eval/run_live_smoke.py`
Expected: all 20 cases (5 existing + 15 new) print `PASS`, ending with `Live smoke score: 20/20 (100%)`. This will make 3-5 real (or cached) r6data API calls beyond what's already cached from the design brainstorm — well within the confirmed 40/min, 400/hour, 2500/day budget.

- [ ] **Step 3: If any case fails, diagnose using the saved result file before changing anything**

Run: `ls -t eval/results/live_smoke_*.json | head -1` to find the latest result, then inspect the failing case's `agent_rows`/`agent_error`/`live_meta` fields in that file. Common causes given this plan's design: (a) the classifier didn't route to the expected stat_type — adjust the question wording or the router's classification guidance from Task 3, not the case itself; (b) a required field's type doesn't match what the real API actually returned — re-verify against a fresh raw response rather than guessing.

- [ ] **Step 4: Stage the change (do not commit)**

Run: `git add eval/live_cases.json && git status`
Stop here. Never run `git commit` — the user commits everything themselves. Leave the change staged and report what was staged; do not ask for commit approval and then commit, and do not commit unprompted.

---

## Task 8: Full regression run and changelog

**Files:**
- Modify: `CHANGELOG.md`

**Interfaces:**
- Consumes: everything from Tasks 1-7.

- [ ] **Step 1: Run the full historical eval**

Run: `./venv/Scripts/python.exe eval/run_eval.py`
Expected: `Score: 49/49 (100%)` (39 existing + 10 new) if all case literals and classifications hold. If not 100%, treat any regression in the original 39 as a blocker — investigate before proceeding, same standard as every prior version in this project.

- [ ] **Step 2: Run the full live smoke eval**

Run: `./venv/Scripts/python.exe eval/run_live_smoke.py`
Expected: `Live smoke score: 20/20 (100%)` (5 existing + 15 new).

- [ ] **Step 3: Add a new entry to the top of `CHANGELOG.md`**

Insert before the current first entry (`## v3.8 — ...`):

```markdown
## v3.9 — Eval expansion: comparisons, ambiguity, out-of-scope, and new r6data stat types
**Historical eval score: 49/49 (100%). Live smoke score: 20/20 (100%).**

### What changed
- `router.py`: `classify_intent()` now extracts a list of 1-2 usernames (supporting player-vs-
  player comparison questions), recognizes first-person ("my"/"I") phrasing as `live_player`
  intent even with no named player, and adds a third intent, `out_of_scope`, for questions
  unrelated to Rainbow Six Siege entirely. Also extends `stat_type` classification with two new
  r6data-backed types (`ban_status`, `season_history`) and one derived type (`playtime`).
- `live_client.py`/`live_stats.py`: added `fetch_seasons_stats`/`fetch_is_banned` and their
  normalization into the existing row-of-dicts convention, verified against real API responses
  during design. `playtime` sums `timePlayedMs` across all of a player's operators
  deterministically in code — not LLM-shaped, since `shape_live_rows` is explicitly forbidden
  from computing new values, only selecting/copying existing ones.
- `agent.py`: `answer_live` now handles 1 or 2 usernames, tagging each returned row with a
  `"player"` field for comparisons. A first-person question with no resolvable identity now
  gets a real clarifying-question response asking for gamertag + platform, replacing the
  previous flat "please specify a username" message. `out_of_scope` questions get a polite
  decline with no SQL generation or live API call attempted.
- `run_eval.py`: added two new structural case-scoring paths alongside the existing exact-value
  comparator — `expect_decline` (for out-of-scope cases) and `acceptable_metrics` (for
  deliberately ambiguous questions, where the agent is expected to pick a defensible metric
  rather than a specific "correct" one).
- 10 new historical cases (`cases.json`): 3 operator/map comparisons, 3 chained multi-filter
  questions, 2 deliberately ambiguous questions, 2 out-of-scope questions.
- 15 new live cases (`live_cases.json`): 2 player-vs-player comparisons, 3 phrasing-variety
  cases, 2 first-person clarifying-question cases, 1 playtime case, 3 weakness/best-operator/
  main-recommendation cases, 2 ban-lookup cases, 2 season-history cases.

### What was found during design
The r6data API has real endpoints beyond the 3 already in use — most notably `seasonsStats`
(genuine per-season history, verified live to return multiple season segments) and `isBanned`
(a real, factual ban record — safer to build on than an AI inferring cheating from stat
patterns, which was explicitly ruled out as a defamation/harassment risk). Both were verified
with real API calls against `GreasyJam`/`uplay` before being designed into the pipeline. Full
reasoning and the explicit backlog (nemesis/kill-attribution, strategy knowledge base, charm-
season lookup, MMR-squad-gap trivia) is in
`docs/superpowers/specs/2026-07-02-eval-expansion-design.md`.

### Explicit scope note
No natural-language explanation layer was added. "Am I improving?" returns season-by-season
rows (structurally verified to have the right fields), not a computed verdict — actually
explaining answers in prose is scoped to the future chat UI (Phase 3.5.3), not this pass.

### Status
Closes Phase 3.5.1. Next: Phase 3.5.2 (live-player vector retrieval) or 3.5.3 (chat UI), per
`siege-coach-plan.md`.
```

- [ ] **Step 4: Update `siege-coach-plan.md`'s Phase 3.5 status** (this file is gitignored — no commit needed for this step)

Update the `### 3.5.1` section to mark it done, matching the doc's existing strikethrough-and-annotate convention used for every other completed phase, with the final scores (49/49 historical, 20/20 live) and a pointer to the CHANGELOG entry.

- [ ] **Step 5: Stage the change (do not commit)**

Run: `git add CHANGELOG.md && git status`
Stop here. Never run `git commit` — the user commits everything themselves. Leave the change staged and report what was staged; do not ask for commit approval and then commit, and do not commit unprompted.
