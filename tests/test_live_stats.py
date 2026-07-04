import json
import os

import live_stats

FIXTURE_PATH = os.path.join(
    os.path.dirname(__file__), "..", "eval", "live_fixtures", "greasyjam_uplay_operator_stats.json"
)


def _load_ace_row():
    raw = json.loads(open(FIXTURE_PATH).read())
    rows = live_stats.normalize_live_rows("operator_stats", raw)
    return next(r for r in rows if r["operator"] == "Ace")


def test_operator_stats_includes_evaluation_fields():
    row = _load_ace_row()
    assert row["first_bloods"] == 29
    assert row["first_deaths"] == 16
    assert row["clutches"] == 6
    assert row["clutches_lost"] == 25
    assert row["match_win_percent"] == 53.43


def test_operator_stats_existing_fields_unchanged():
    row = _load_ace_row()
    assert row["operator"] == "Ace"
    assert row["side"] == "Attacker"
    assert row["kd"] == 1.15
    assert row["win_percent"] == 49
    assert row["headshot_percent"] == 57.05
    assert row["rounds_played"] == 849


SEASON_HISTORY_FIXTURE_PATH = os.path.join(
    os.path.dirname(__file__), "..", "eval", "live_fixtures", "greasyjam_uplay_season_history.json"
)


def test_season_history_excludes_null_season_segments():
    # Real fixture has 59 total segments, 6 of them with season=None (non-season-scoped
    # rollups, e.g. an all-time "ranked" aggregate with no per-season attribution) -- these
    # can never validly answer a "how have my seasons changed" question, and leaving them in
    # made the eval case that asks this flaky (the LLM selection step sometimes included one).
    raw = json.loads(open(SEASON_HISTORY_FIXTURE_PATH).read())
    rows = live_stats.normalize_live_rows("season_history", raw)
    assert len(rows) == 53
    assert all(r["season"] is not None for r in rows)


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
