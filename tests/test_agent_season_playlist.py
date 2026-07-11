from unittest.mock import patch

import siege_coach_backend.agent as agent

SEASON_ROWS = [
    {"season": 42, "season_name": "Y9S2", "playlist": "ranked", "kd_ratio": 1.1},
    {"season": 42, "season_name": "Y9S2", "playlist": "quick-match", "kd_ratio": 0.9},
    {"season": 41, "season_name": "Y9S1", "playlist": "ranked", "kd_ratio": 1.0},
    {"season": 41, "season_name": "Y9S1", "playlist": "event", "kd_ratio": 2.5},
]

MANY_RANKED_SEASONS = [
    {"season": s, "season_name": f"S{s}", "playlist": "ranked", "kd_ratio": 1.0, "matches_played": 10}
    for s in [45, 44, 43, 42, 41, 40, 39]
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


def _run_tracking_shape_calls(classification, rows):
    """Same as _run, but returns (result, shape_live_rows_mock) so a test can assert on
    whether/how the LLM row-selection step was invoked."""
    with patch.object(agent, "get_live_stats", return_value=_fake_fetch(rows)), \
         patch.object(agent, "shape_live_rows", side_effect=lambda q, r: r) as shape_mock:
        result = agent.answer_live("test question", classification)
        return result, shape_mock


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


def test_season_history_caps_at_max_seasons_newest_first():
    result = _run(_classification(playlist="ranked"), rows=MANY_RANKED_SEASONS)
    assert result["error"] is None
    assert len(result["rows"]) == agent.SEASON_HISTORY_MAX_SEASONS
    seasons = [r["season"] for r in result["rows"]]
    assert seasons == sorted(seasons, reverse=True)
    assert seasons == [45, 44, 43, 42, 41]  # newest 5 of the 7 available


def test_season_history_keeps_matches_played_field():
    result = _run(_classification(playlist="ranked"), rows=MANY_RANKED_SEASONS)
    assert all("matches_played" in r for r in result["rows"])


def test_season_history_bypasses_shape_live_rows():
    result, shape_mock = _run_tracking_shape_calls(_classification(playlist="ranked"), MANY_RANKED_SEASONS)
    assert result["error"] is None
    shape_mock.assert_not_called()


def test_non_season_stat_type_still_calls_shape_live_rows():
    plain_rows = [{"rank": "Gold", "kills": 100}]
    result, shape_mock = _run_tracking_shape_calls(_classification(stat_type="stats"), plain_rows)
    assert result["error"] is None
    shape_mock.assert_called_once()


def test_season_history_caps_per_player_in_a_comparison():
    classification = {
        "intent": "live_player", "usernames": ["greasyjam", "xquiset"], "platform": "uplay",
        "stat_type": "season_history", "operator": None, "playlist": "ranked",
    }
    greasy_rows = [{**r, "player": "greasyjam"} for r in MANY_RANKED_SEASONS]  # 7 seasons
    xquiset_rows = [
        {"season": s, "season_name": f"S{s}", "playlist": "ranked", "kd_ratio": 0.8, "player": "xquiset"}
        for s in [42, 41]
    ]  # only 2 seasons

    def fake_get_live_stats(username, platform, stat_type):
        rows = greasy_rows if username == "greasyjam" else xquiset_rows
        return _fake_fetch(rows)

    with patch.object(agent, "get_live_stats", side_effect=fake_get_live_stats), \
         patch.object(agent, "shape_live_rows", side_effect=lambda q, r: r):
        result = agent.answer_live("who's improved more?", classification)

    assert result["error"] is None
    greasy_out = [r for r in result["rows"] if r["player"] == "greasyjam"]
    xquiset_out = [r for r in result["rows"] if r["player"] == "xquiset"]
    assert len(greasy_out) == agent.SEASON_HISTORY_MAX_SEASONS  # capped from 7
    assert len(xquiset_out) == 2  # unaffected -- fewer than the cap
    assert [r["season"] for r in greasy_out] == [45, 44, 43, 42, 41]
