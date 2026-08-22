import json
import os
from datetime import datetime, timezone
from unittest.mock import patch

import siege_coach_backend.clients.r6data_client as live_client
import siege_coach_backend.data.live_stats as live_stats

FIXTURE_PATH = os.path.join(
    os.path.dirname(__file__), "..", "..", "eval", "live_fixtures", "greasyjam_uplay_operator_stats.json"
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
    assert row["round_win_percent"] == 49
    assert row["headshot_percent"] == 57.05
    assert row["rounds_played"] == 849


def test_operator_stats_win_rates_name_their_own_denominator():
    # Both win rates ride the same row, so a field called plain "win_percent" left the
    # narration model and the panel free to call two different numbers "win rate".
    row = _load_ace_row()
    assert "win_percent" not in row
    assert row["round_win_percent"] == 49
    assert row["match_win_percent"] == 53.43


SEASON_HISTORY_FIXTURE_PATH = os.path.join(
    os.path.dirname(__file__), "..", "..", "eval", "live_fixtures", "greasyjam_uplay_season_history.json"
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


def test_season_history_falls_back_to_mmr_when_rank_points_absent():
    raw = {"data": {"segments": [{
        "attributes": {"season": 6, "sessionType": "ranked"},
        "metadata": {"seasonName": "Y1S1"},
        "stats": {
            "mmr": {"value": 2489},
            "maxMmr": {"value": 2600},
            "kdRatio": {"value": 1.0},
        },
    }]}}
    rows = live_stats.normalize_live_rows("season_history", raw)
    assert rows[0]["rank_points"] == 2489
    assert rows[0]["max_rank_points"] == 2600


def test_season_history_prefers_rank_points_over_mmr_when_both_present():
    raw = {"data": {"segments": [{
        "attributes": {"season": 42, "sessionType": "ranked"},
        "metadata": {"seasonName": "Y9S2"},
        "stats": {
            "rankPoints": {"value": 3117},
            "maxRankPoints": {"value": 3175},
            "mmr": {"value": 9999},  # must NOT be used when rankPoints is present
            "maxMmr": {"value": 9999},
        },
    }]}}
    rows = live_stats.normalize_live_rows("season_history", raw)
    assert rows[0]["rank_points"] == 3117
    assert rows[0]["max_rank_points"] == 3175


def test_season_history_real_fixture_no_ranked_row_has_null_rank_points():
    # This is the regression this fix closes: previously 10 of 17 ranked segments in the real
    # fixture had rank_points=None (older seasons use "mmr" instead of "rankPoints"), which the
    # season-playlist-split branch's ranked-only default filter exposed as a live smoke eval
    # failure (field 'rank_points' = None is not a valid 'number').
    raw = json.loads(open(SEASON_HISTORY_FIXTURE_PATH).read())
    rows = live_stats.normalize_live_rows("season_history", raw)
    ranked_rows = [r for r in rows if r["playlist"] == "ranked"]
    assert len(ranked_rows) == 17
    assert all(r["rank_points"] is not None for r in ranked_rows)


def test_career_stats_extracts_only_null_season_segments():
    # Issue #154: these are the exact 6 segments season_history discards (season is None --
    # they can never answer a season-trend question), but they ARE the all-time/career rollup
    # a no-season "stats" question needs. Same fixture, same 59-6=53/6 split as the
    # season_history exclusion tests above.
    raw = json.loads(open(SEASON_HISTORY_FIXTURE_PATH).read())
    rows = live_stats.normalize_live_rows("career_stats", raw)
    assert len(rows) == 6


def test_career_stats_uses_stats_field_vocabulary():
    # career_stats is an alternate DATA SOURCE for the same "stats" stat_type semantic
    # (account-level kills/deaths/wins/losses), not a variant of season_history -- so it must
    # reuse "stats"'s field names (wins/losses), not season_history's (matches_won/matches_lost),
    # or a required_fields check like live_phrasing_casual_record's ("wins", "losses") would
    # silently stop matching once career rows entered the candidate set.
    raw = json.loads(open(SEASON_HISTORY_FIXTURE_PATH).read())
    rows = live_stats.normalize_live_rows("career_stats", raw)
    ranked_row = next(r for r in rows if r["playlist"] == "ranked")
    assert ranked_row["kills"] == 4028
    assert ranked_row["deaths"] == 3632
    assert ranked_row["wins"] == 471
    assert ranked_row["losses"] == 268
    assert ranked_row["kd_ratio"] == 1.11
    assert ranked_row["matches_played"] == 912


def test_career_stats_normalizes_quickplay_playlist_label():
    # The all-time rollup's own sessionType spelling is "quickplay" (no hyphen) -- a real
    # inconsistency in this fixture, different from every per-season segment's "quick-match".
    # Left unnormalized it would silently fail to match the rest of the codebase's playlist
    # vocabulary (_PLAYLIST_PATTERNS, season_history rows, DEFAULT_SEASON_PLAYLIST).
    raw = json.loads(open(SEASON_HISTORY_FIXTURE_PATH).read())
    rows = live_stats.normalize_live_rows("career_stats", raw)
    assert any(r["playlist"] == "quick-match" for r in rows)
    assert not any(r["playlist"] == "quickplay" for r in rows)


def test_career_stats_overview_segment_labeled_overall():
    # The one segment with no sessionType at all is the TRUE grand total across every
    # playlist -- distinct from "missing/unknown", so it gets its own sentinel rather than
    # None (which season_history uses for genuinely unlabeled data).
    raw = json.loads(open(SEASON_HISTORY_FIXTURE_PATH).read())
    rows = live_stats.normalize_live_rows("career_stats", raw)
    overall = [r for r in rows if r["playlist"] == "overall"]
    assert len(overall) == 1
    assert overall[0]["kills"] == 13146


def test_career_stats_rows_tagged_scope_career():
    raw = json.loads(open(SEASON_HISTORY_FIXTURE_PATH).read())
    rows = live_stats.normalize_live_rows("career_stats", raw)
    assert all(r["scope"] == "career" for r in rows)


def test_career_stats_rows_have_no_rank_fields():
    # Rank/MMR has no all-time equivalent in Siege -- it's inherently a per-season concept.
    # A career row must not claim to have one.
    raw = json.loads(open(SEASON_HISTORY_FIXTURE_PATH).read())
    rows = live_stats.normalize_live_rows("career_stats", raw)
    assert all("rank" not in r and "rank_points" not in r for r in rows)


def test_stats_rows_tagged_scope_current_season():
    raw = {"platform_families_full_profiles": [{"board_ids_full_profiles": [{
        "board_id": "ranked", "full_profiles": [{
            "season_id": 42,
            "profile": {"rank": "Diamond", "rank_points": 3117, "max_rank_points": 3175,
                        "kills": 100, "deaths": 80, "wins": 20, "losses": 15},
        }],
    }]}]}
    rows = live_stats.normalize_live_rows("stats", raw)
    assert rows[0]["scope"] == "current_season"


def _cached_row():
    return {
        "raw_json": {"level": 50, "xp": 100, "profiles": []},
        "fetched_at": datetime.now(timezone.utc),
    }


def test_get_live_stats_returns_warning_not_error_when_serving_stale_cache_over_budget(monkeypatch):
    monkeypatch.setattr(live_stats, "_get_cached", lambda u, p, s: _cached_row())
    monkeypatch.setattr(live_stats, "_is_stale", lambda fetched_at: True)
    monkeypatch.setattr(live_stats.live_budget, "try_reserve_call", lambda now=None: False)

    result = live_stats.get_live_stats("SomePlayer", "uplay", "account_info")

    assert result["error"] is None
    assert result["stale"] is True
    assert result["rows"]
    assert "Rate-limit budget exhausted" in result["warning"]


def test_get_live_stats_returns_warning_not_error_when_serving_stale_cache_on_api_error(monkeypatch):
    monkeypatch.setattr(live_stats, "_get_cached", lambda u, p, s: _cached_row())
    monkeypatch.setattr(live_stats, "_is_stale", lambda fetched_at: True)
    monkeypatch.setattr(live_stats.live_budget, "try_reserve_call", lambda now=None: True)

    def raise_api_error(u, p):
        raise live_client.R6DataAPIError(500, "server error")
    monkeypatch.setitem(live_stats.FETCHERS, "account_info", raise_api_error)

    result = live_stats.get_live_stats("SomePlayer", "uplay", "account_info")

    assert result["error"] is None
    assert result["stale"] is True
    assert result["rows"]
    assert "showing last cached result" in result["warning"]


def test_get_live_stats_still_errors_with_no_cache_and_budget_exhausted(monkeypatch):
    monkeypatch.setattr(live_stats, "_get_cached", lambda u, p, s: None)
    monkeypatch.setattr(live_stats.live_budget, "try_reserve_call", lambda now=None: False)

    result = live_stats.get_live_stats("SomePlayer", "uplay", "account_info")

    assert result["rows"] == []
    assert result["error"] == "Rate-limit budget exhausted and no cached data for this player."
    assert result.get("warning") is None


def test_get_live_stats_releases_the_reservation_on_a_network_level_api_error(monkeypatch):
    # status_code == 0 means the request never reached r6data's gateway -- the reservation
    # must be released, mirroring the original record_calls()-skip semantics (issue #127).
    monkeypatch.setattr(live_stats, "_get_cached", lambda u, p, s: None)
    monkeypatch.setattr(live_stats.live_budget, "try_reserve_call", lambda now=None: True)
    released = {"called": False}
    monkeypatch.setattr(live_stats.live_budget, "release_call",
                         lambda now=None: released.update(called=True))

    def raise_network_error(u, p):
        raise live_client.R6DataAPIError(0, "connection refused")
    monkeypatch.setitem(live_stats.FETCHERS, "account_info", raise_network_error)

    live_stats.get_live_stats("SomePlayer", "uplay", "account_info")

    assert released["called"] is True


def test_get_live_stats_releases_the_reservation_on_an_auth_error(monkeypatch):
    monkeypatch.setattr(live_stats, "_get_cached", lambda u, p, s: None)
    monkeypatch.setattr(live_stats.live_budget, "try_reserve_call", lambda now=None: True)
    released = {"called": False}
    monkeypatch.setattr(live_stats.live_budget, "release_call",
                         lambda now=None: released.update(called=True))

    def raise_auth_error(u, p):
        raise live_client.R6DataAuthError("bad key")
    monkeypatch.setitem(live_stats.FETCHERS, "account_info", raise_auth_error)

    live_stats.get_live_stats("SomePlayer", "uplay", "account_info")

    assert released["called"] is True


def test_get_live_stats_reserve_and_release_use_the_same_timestamp_on_network_error(monkeypatch):
    # issue: try_reserve_call() and release_call() were each called with an implicit
    # datetime.now(), so a request spanning a minute boundary could reserve in one bucket
    # and release from another, silently over-crediting a concurrent caller's budget in the
    # release-time bucket. Both calls must share one captured timestamp.
    monkeypatch.setattr(live_stats, "_get_cached", lambda u, p, s: None)
    captured = {}

    def fake_reserve(now=None):
        captured["reserved_now"] = now
        return True

    def fake_release(now=None):
        captured["released_now"] = now

    monkeypatch.setattr(live_stats.live_budget, "try_reserve_call", fake_reserve)
    monkeypatch.setattr(live_stats.live_budget, "release_call", fake_release)

    def raise_network_error(u, p):
        raise live_client.R6DataAPIError(0, "connection refused")
    monkeypatch.setitem(live_stats.FETCHERS, "account_info", raise_network_error)

    live_stats.get_live_stats("SomePlayer", "uplay", "account_info")

    assert captured["reserved_now"] is not None
    assert captured["reserved_now"] == captured["released_now"]


def test_get_live_stats_reserve_and_release_use_the_same_timestamp_on_auth_error(monkeypatch):
    monkeypatch.setattr(live_stats, "_get_cached", lambda u, p, s: None)
    captured = {}

    def fake_reserve(now=None):
        captured["reserved_now"] = now
        return True

    def fake_release(now=None):
        captured["released_now"] = now

    monkeypatch.setattr(live_stats.live_budget, "try_reserve_call", fake_reserve)
    monkeypatch.setattr(live_stats.live_budget, "release_call", fake_release)

    def raise_auth_error(u, p):
        raise live_client.R6DataAuthError("bad key")
    monkeypatch.setitem(live_stats.FETCHERS, "account_info", raise_auth_error)

    live_stats.get_live_stats("SomePlayer", "uplay", "account_info")

    assert captured["reserved_now"] is not None
    assert captured["reserved_now"] == captured["released_now"]


def test_get_live_stats_does_not_release_the_reservation_on_a_real_api_error_response(monkeypatch):
    # status_code != 0 means r6data's gateway actually received and processed the request --
    # it counted against quota, so the reservation must stay (issue #127).
    monkeypatch.setattr(live_stats, "_get_cached", lambda u, p, s: None)
    monkeypatch.setattr(live_stats.live_budget, "try_reserve_call", lambda now=None: True)
    released = {"called": False}
    monkeypatch.setattr(live_stats.live_budget, "release_call",
                         lambda now=None: released.update(called=True))

    def raise_api_error(u, p):
        raise live_client.R6DataAPIError(500, "server error")
    monkeypatch.setitem(live_stats.FETCHERS, "account_info", raise_api_error)

    live_stats.get_live_stats("SomePlayer", "uplay", "account_info")

    assert released["called"] is False


def test_get_live_stats_does_not_release_the_reservation_on_player_not_found(monkeypatch):
    monkeypatch.setattr(live_stats, "_get_cached", lambda u, p, s: None)
    monkeypatch.setattr(live_stats.live_budget, "try_reserve_call", lambda now=None: True)
    released = {"called": False}
    monkeypatch.setattr(live_stats.live_budget, "release_call",
                         lambda now=None: released.update(called=True))

    def raise_not_found(u, p):
        raise live_client.PlayerNotFoundError("SomePlayer", "uplay")
    monkeypatch.setitem(live_stats.FETCHERS, "account_info", raise_not_found)

    live_stats.get_live_stats("SomePlayer", "uplay", "account_info")

    assert released["called"] is False


from unittest.mock import MagicMock


def _seasons_rows():
    # A slice of the real local `seasons` table's shape (name, code) -- includes "Y11S1" (a
    # 2-digit year) to exercise the code-based sort: plain lexicographic string sorting would
    # place "Y11S1" before "Y1S1" ("Y11S1" < "Y1S1" as strings), so this row would land in the
    # wrong chronological slot if the sort ever regressed to a naive string comparison.
    return [
        ("Default", "Y0S0"), ("Black Ice", "Y1S1"), ("Velvet Shell", "Y2S1"),
        ("Health", "Y2S2"), ("Chimera", "Y3S1"), ("Para Bellum", "Y3S2"),
        ("Silent Hunt", "Y11S1"),
    ]


def test_resolve_season_name_matches_the_verified_chronological_mapping():
    cur = MagicMock()
    cur.fetchall.return_value = _seasons_rows()
    with patch.object(live_stats, "get_conn", return_value=MagicMock(cursor=lambda: cur, close=lambda: None)):
        assert live_stats.resolve_season_name(0) == "Default"
        assert live_stats.resolve_season_name(1) == "Black Ice"


def test_resolve_season_name_returns_none_for_unknown_season_id():
    cur = MagicMock()
    cur.fetchall.return_value = _seasons_rows()
    with patch.object(live_stats, "get_conn", return_value=MagicMock(cursor=lambda: cur, close=lambda: None)):
        assert live_stats.resolve_season_name(9999) is None


def test_resolve_season_name_returns_none_for_none_season_id():
    assert live_stats.resolve_season_name(None) is None


def test_normalize_and_enrich_attaches_season_name_only_for_stats(monkeypatch):
    monkeypatch.setattr(live_stats, "resolve_season_name", lambda sid: "Silent Hunt" if sid == 41 else None)
    raw = {"platform_families_full_profiles": [{"board_ids_full_profiles": [{"board_id": "ranked",
        "full_profiles": [{"profile": {"rank": 1, "rank_points": 100}, "season_id": 41}]}]}]}
    rows = live_stats._normalize_and_enrich("stats", raw)
    assert rows[0]["season_name"] == "Silent Hunt"


def test_normalize_and_enrich_does_not_touch_other_stat_types():
    raw = {"level": 50, "xp": 100, "profiles": []}
    rows = live_stats._normalize_and_enrich("account_info", raw)
    assert "season_name" not in rows[0]


def test_normalize_live_rows_rank_history_parses_snapshot_tuples():
    raw_json = {
        "data": {
            "history": {
                "data": [
                    ["2026-08-01T00:00:00.000+00:00",
                     {"value": 3000, "metadata": {"rank": "GOLD III", "color": "#c9a227"}}],
                    ["2026-08-03T00:00:00.000+00:00",
                     {"value": 3150, "metadata": {"rank": "GOLD II", "color": "#c9a227"}}],
                ]
            }
        }
    }
    rows = live_stats.normalize_live_rows("rank_history", raw_json)
    assert rows == [
        {"timestamp": "2026-08-01T00:00:00.000+00:00", "rank_points": 3000,
         "rank_name": "GOLD III", "rank_color": "#c9a227"},
        {"timestamp": "2026-08-03T00:00:00.000+00:00", "rank_points": 3150,
         "rank_name": "GOLD II", "rank_color": "#c9a227"},
    ]


def test_normalize_live_rows_rank_history_handles_missing_history():
    assert live_stats.normalize_live_rows("rank_history", {"data": {}}) == []


def test_normalize_live_rows_rank_history_skips_non_list_entry():
    """Finding 3: a bare string in the entries list (instead of a [timestamp, payload] pair)
    must be skipped, not raise, and must not block valid entries alongside it."""
    raw_json = {
        "data": {
            "history": {
                "data": [
                    "not-a-list-entry",
                    ["2026-08-03T00:00:00.000+00:00",
                     {"value": 3150, "metadata": {"rank": "GOLD II", "color": "#c9a227"}}],
                ]
            }
        }
    }
    rows = live_stats.normalize_live_rows("rank_history", raw_json)
    assert rows == [
        {"timestamp": "2026-08-03T00:00:00.000+00:00", "rank_points": 3150,
         "rank_name": "GOLD II", "rank_color": "#c9a227"},
    ]


def test_normalize_live_rows_rank_history_skips_wrong_length_entry():
    """Finding 3: an entry with the wrong number of elements (e.g. 3 instead of the expected
    [timestamp, payload] pair) must be skipped, not raise or misparse."""
    raw_json = {
        "data": {
            "history": {
                "data": [
                    ["2026-08-01T00:00:00.000+00:00", {"value": 3000}, "extra-element"],
                    ["2026-08-03T00:00:00.000+00:00",
                     {"value": 3150, "metadata": {"rank": "GOLD II", "color": "#c9a227"}}],
                ]
            }
        }
    }
    rows = live_stats.normalize_live_rows("rank_history", raw_json)
    assert rows == [
        {"timestamp": "2026-08-03T00:00:00.000+00:00", "rank_points": 3150,
         "rank_name": "GOLD II", "rank_color": "#c9a227"},
    ]


def test_normalize_live_rows_rank_history_skips_non_dict_payload():
    """Finding 3: an entry whose second element is not a dict (e.g. a bare number) must not
    raise when the code calls .get() on it -- rank_points/rank_name/rank_color fall back to
    None/missing rather than crashing."""
    raw_json = {
        "data": {
            "history": {
                "data": [
                    ["2026-08-01T00:00:00.000+00:00", 12345],
                    ["2026-08-03T00:00:00.000+00:00",
                     {"value": 3150, "metadata": {"rank": "GOLD II", "color": "#c9a227"}}],
                ]
            }
        }
    }
    rows = live_stats.normalize_live_rows("rank_history", raw_json)
    assert rows == [
        {"timestamp": "2026-08-01T00:00:00.000+00:00", "rank_points": None,
         "rank_name": None, "rank_color": None},
        {"timestamp": "2026-08-03T00:00:00.000+00:00", "rank_points": 3150,
         "rank_name": "GOLD II", "rank_color": "#c9a227"},
    ]


def test_fetchers_has_rank_history_entry(monkeypatch):
    calls = []
    monkeypatch.setattr(live_stats.live_client, "fetch_rank_points_history",
                         lambda u, p: calls.append((u, p)) or {"data": {}})
    live_stats.FETCHERS["rank_history"]("Xquiset", "uplay")
    assert calls == [("Xquiset", "uplay")]


# --- upstream strings arrive padded (issue #285) ---

def test_clean_trims_padded_upstream_strings():
    assert live_stats._clean("Azami ") == "Azami"
    assert live_stats._clean(" Attacker") == "Attacker"


def test_clean_passes_non_strings_through_untouched():
    assert live_stats._clean(None) is None
    assert live_stats._clean(57.4) == 57.4
