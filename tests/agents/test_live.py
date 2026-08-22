from unittest.mock import patch

import siege_coach_backend.agents.live as live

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


def _fake_fetch(rows, warning=None, error=None):
    return {"rows": rows, "cache_hit": True, "stale": False,
            "fetched_at": "2026-07-04T00:00:00", "error": error, "warning": warning}


def _classification(stat_type="season_history", playlist=None, season_named=True):
    # season_named defaults True so existing generic tests (predating issue #154) keep
    # exercising the single-fetch path they were written for; tests of the career-stats
    # dual-fetch feature itself pass season_named=False explicitly.
    return {"intent": "live_player", "usernames": ["greasyjam"], "platform": "uplay",
            "stat_type": stat_type, "operator": None, "playlist": playlist,
            "season_named": season_named}


def _run(classification, rows=SEASON_ROWS):
    # shape_live_rows is an LLM row-selection step -- identity-stub it so these tests
    # assert on the deterministic filter alone, with zero API calls.
    with patch.object(live, "get_live_stats", return_value=_fake_fetch(rows)), \
         patch.object(live, "shape_live_rows", side_effect=lambda q, r: r):
        return live.answer_live("test question", classification)


def _run_tracking_shape_calls(classification, rows):
    """Same as _run, but returns (result, shape_live_rows_mock) so a test can assert on
    whether/how the LLM row-selection step was invoked."""
    with patch.object(live, "get_live_stats", return_value=_fake_fetch(rows)), \
         patch.object(live, "shape_live_rows", side_effect=lambda q, r: r) as shape_mock:
        result = live.answer_live("test question", classification)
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
    assert len(result["rows"]) == live.SEASON_HISTORY_MAX_SEASONS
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

    with patch.object(live, "get_live_stats", side_effect=fake_get_live_stats), \
         patch.object(live, "shape_live_rows", side_effect=lambda q, r: r):
        result = live.answer_live("who's improved more?", classification)

    assert result["error"] is None
    greasy_out = [r for r in result["rows"] if r["player"] == "greasyjam"]
    xquiset_out = [r for r in result["rows"] if r["player"] == "xquiset"]
    assert len(greasy_out) == live.SEASON_HISTORY_MAX_SEASONS  # capped from 7
    assert len(xquiset_out) == 2  # unaffected -- fewer than the cap
    assert [r["season"] for r in greasy_out] == [45, 44, 43, 42, 41]


def test_stale_cache_warning_surfaces_alongside_rows():
    classification = _classification(stat_type="stats")
    rows = [{"rank": "Gold", "kills": 100}]
    with patch.object(
        live, "get_live_stats",
        return_value=_fake_fetch(rows, warning="Rate-limit budget exhausted; showing last cached result."),
    ), patch.object(live, "shape_live_rows", side_effect=lambda q, r: r):
        result = live.answer_live("how am I doing", classification)

    assert result["error"] is None
    # answer_live() tags every row with a "player" field (pre-existing, unrelated to this fix --
    # see the function's docstring), so compare against the tagged shape rather than the raw fixture.
    assert result["rows"] == [{**r, "player": "greasyjam"} for r in rows]
    assert "Rate-limit budget exhausted" in result["warning"]


def _stat_type_aware_fetch(stats_rows=None, career_rows=None, stats_error=None, career_error=None):
    def fake_get_live_stats(username, platform, stat_type):
        if stat_type == "career_stats":
            return _fake_fetch(career_rows or [], error=career_error)
        return _fake_fetch(stats_rows or [], error=stats_error)
    return fake_get_live_stats


def test_stats_no_season_named_merges_career_rows_into_candidate_set():
    # Issue #154: with no season named, both the current-season snapshot AND the career
    # rollup must reach shape_live_rows -- rank/MMR questions still need the current-season
    # row, general "who's better" questions need the career row, and only shape_live_rows
    # (not a fixed rule here) decides which answers a given question.
    fetch = _stat_type_aware_fetch(
        stats_rows=[{"rank_points": 3117, "scope": "current_season"}],
        career_rows=[{"kills": 4028, "wins": 471, "scope": "career"}],
    )
    with patch.object(live, "get_live_stats", side_effect=fetch), \
         patch.object(live, "shape_live_rows", side_effect=lambda q, r: r):
        result = live.answer_live("who's better", _classification(stat_type="stats", season_named=False))

    scopes = {r["scope"] for r in result["rows"]}
    assert scopes == {"current_season", "career"}


def test_stats_season_named_true_does_not_fetch_career_stats():
    fetch = _stat_type_aware_fetch(stats_rows=[{"rank_points": 3117, "scope": "current_season"}])
    with patch.object(live, "get_live_stats", side_effect=fetch) as get_mock, \
         patch.object(live, "shape_live_rows", side_effect=lambda q, r: r):
        live.answer_live("what's my rank this season", _classification(stat_type="stats", season_named=True))

    called_stat_types = {call.args[2] for call in get_mock.call_args_list}
    assert called_stat_types == {"stats"}


def test_non_stats_stat_type_never_fetches_career_stats():
    # The dual-fetch is scoped to stat_type "stats" only -- season_history already has its
    # own (correct) season-scoped filtering, and other stat_types have no season concept.
    fetch = _stat_type_aware_fetch(stats_rows=[{"season": 42, "playlist": "ranked", "kd_ratio": 1.0}])
    with patch.object(live, "get_live_stats", side_effect=fetch) as get_mock, \
         patch.object(live, "shape_live_rows", side_effect=lambda q, r: r):
        live.answer_live("how have my seasons gone", _classification(
            stat_type="season_history", playlist="ranked", season_named=False))

    called_stat_types = {call.args[2] for call in get_mock.call_args_list}
    assert called_stat_types == {"season_history"}


def test_career_stats_fetch_failure_is_a_warning_not_fatal_when_stats_succeeds():
    fetch = _stat_type_aware_fetch(
        stats_rows=[{"rank_points": 3117, "scope": "current_season"}],
        career_error="r6data API error",
    )
    with patch.object(live, "get_live_stats", side_effect=fetch), \
         patch.object(live, "shape_live_rows", side_effect=lambda q, r: r):
        result = live.answer_live("who's better", _classification(stat_type="stats", season_named=False))

    assert result["error"] is None
    assert len(result["rows"]) == 1
    assert "career stats unavailable" in result["warning"]


def test_partial_comparison_failure_surfaces_as_warning_with_data():
    classification = {
        "intent": "live_player", "usernames": ["greasyjam", "ghost"], "platform": "uplay",
        "stat_type": "stats", "operator": None, "playlist": None, "season_named": True,
    }

    def fake_get_live_stats(username, platform, stat_type):
        if username == "greasyjam":
            return _fake_fetch([{"rank": "Gold", "kills": 100}])
        return {"rows": [], "cache_hit": False, "stale": False, "fetched_at": None,
                "error": "player not found", "warning": None}

    with patch.object(live, "get_live_stats", side_effect=fake_get_live_stats), \
         patch.object(live, "shape_live_rows", side_effect=lambda q, r: r):
        result = live.answer_live("compare us", classification)

    assert result["error"] is None
    assert len(result["rows"]) == 1
    assert result["rows"][0]["player"] == "greasyjam"
    assert "ghost" in result["warning"]
    assert "player not found" in result["warning"]


OPERATOR_ROWS = [
    {"operator": "Ash", "side": "Attacker", "kd": 1.37, "round_win_percent": 50.0,
     "match_win_percent": 44.07, "rounds_played": 70, "matches_played": 59},
    {"operator": "Jäger", "side": "Defender", "kd": 0.4, "round_win_percent": 42.86,
     "match_win_percent": 66.67, "rounds_played": 7, "matches_played": 6},
]


def test_operator_stats_rows_carry_a_win_rate_disambiguation_note():
    # The rows carry two win rates and two play counts, so without this the narration was
    # free to call whichever one it picked "win rate" while the panel showed the other.
    result = _run(_classification(stat_type="operator_stats"), rows=OPERATOR_ROWS)
    note = result["narration_context_note"]
    assert "round_win_percent" in note
    assert "match_win_percent" in note
    assert "rounds_played" in note
    assert "matches_played" in note


def test_non_operator_stat_types_get_no_win_rate_note():
    result = _run(_classification(stat_type="season_history"))
    assert result.get("narration_context_note") is None
