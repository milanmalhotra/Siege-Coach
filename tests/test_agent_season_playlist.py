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
