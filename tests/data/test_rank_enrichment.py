from datetime import datetime, timedelta, timezone

import pytest

import siege_coach_backend.data.rank_enrichment as rank_enrichment
from siege_coach_backend.data.connection import get_conn


# find_unresolved_candidates() bounds its query to a rolling RANK_HISTORY_WINDOW_DAYS, so any
# absolute seed date silently ages out of the window and these tests begin failing on
# wall-clock time alone. Every database-backed date below is an offset from one recent anchor,
# chosen so the ordering each test depends on is preserved. Tests of the pure
# resolve_rank_at_match() pass played_at directly and are unaffected, so they keep literals.
_ANCHOR = datetime.now(timezone.utc) - timedelta(days=5)


def _ts(days=0, hours=0):
    return (_ANCHOR + timedelta(days=days, hours=hours)).isoformat()


def _row(ts, rank_points, rank_name="Gold II", rank_color="#abc"):
    return {"timestamp": ts, "rank_points": rank_points, "rank_name": rank_name,
            "rank_color": rank_color}


def test_resolve_rank_at_match_picks_earliest_entry_at_or_after_played_at():
    history = [
        _row("2026-08-01T00:00:00+00:00", 3000),
        _row("2026-08-03T00:00:00+00:00", 3100),
        _row("2026-08-05T00:00:00+00:00", 3200),
    ]
    played_at = datetime(2026, 8, 2, tzinfo=timezone.utc)
    entry = rank_enrichment.resolve_rank_at_match(history, played_at)
    assert entry["rank_points"] == 3100


def test_resolve_rank_at_match_returns_none_when_every_entry_predates_played_at():
    history = [_row("2026-08-01T00:00:00+00:00", 3000)]
    played_at = datetime(2026, 8, 5, tzinfo=timezone.utc)
    assert rank_enrichment.resolve_rank_at_match(history, played_at) is None


def test_resolve_rank_at_match_handles_exact_timestamp_match():
    history = [_row("2026-08-02T00:00:00+00:00", 3050)]
    played_at = datetime(2026, 8, 2, tzinfo=timezone.utc)
    entry = rank_enrichment.resolve_rank_at_match(history, played_at)
    assert entry["rank_points"] == 3050


def test_resolve_rank_at_match_returns_none_for_empty_history():
    assert rank_enrichment.resolve_rank_at_match([], datetime.now(timezone.utc)) is None


def test_resolve_rank_at_match_skips_entries_missing_rank_points():
    history = [
        {"timestamp": "2026-08-01T00:00:00+00:00", "rank_points": None,
         "rank_name": None, "rank_color": None},
        _row("2026-08-03T00:00:00+00:00", 3100),
    ]
    played_at = datetime(2026, 7, 30, tzinfo=timezone.utc)
    entry = rank_enrichment.resolve_rank_at_match(history, played_at)
    assert entry["rank_points"] == 3100


def test_resolve_rank_at_match_handles_naive_played_at():
    """played_at from Postgres may come back tz-naive (UTC implied) -- must not crash comparing
    against the tz-aware history timestamps."""
    history = [_row("2026-08-03T00:00:00+00:00", 3100)]
    played_at = datetime(2026, 8, 2)  # no tzinfo
    entry = rank_enrichment.resolve_rank_at_match(history, played_at)
    assert entry["rank_points"] == 3100


def test_resolve_rank_at_match_skips_naive_history_timestamp_without_crashing():
    """Finding 1, crash mode 1: an offset-less timestamp string in r6data's history parses to a
    naive datetime, which raises TypeError when compared against played_at (always tz-aware).
    That one row must be skipped, not fatal -- the valid row alongside it still resolves."""
    history = [
        _row("2026-08-02T00:00:00", 9999),  # naive -- no +00:00 offset
        _row("2026-08-03T00:00:00+00:00", 3100),
    ]
    played_at = datetime(2026, 8, 1, tzinfo=timezone.utc)
    entry = rank_enrichment.resolve_rank_at_match(history, played_at)
    assert entry["rank_points"] == 3100


def test_resolve_rank_at_match_skips_malformed_timestamp_string_without_crashing():
    """Finding 1, crash mode 2: a malformed timestamp string raises ValueError from
    datetime.fromisoformat. Must be skipped, not fatal."""
    history = [
        _row("not-a-real-timestamp", 9999),
        _row("2026-08-03T00:00:00+00:00", 3100),
    ]
    played_at = datetime(2026, 8, 1, tzinfo=timezone.utc)
    entry = rank_enrichment.resolve_rank_at_match(history, played_at)
    assert entry["rank_points"] == 3100


def test_resolve_rank_at_match_skips_non_string_timestamp_without_crashing():
    """Finding 1, crash mode 3: a non-string timestamp value (e.g. an int) raises AttributeError
    from .replace(). Must be skipped, not fatal."""
    history = [
        _row(1754000000, 9999),  # int, not str
        _row("2026-08-03T00:00:00+00:00", 3100),
    ]
    played_at = datetime(2026, 8, 1, tzinfo=timezone.utc)
    entry = rank_enrichment.resolve_rank_at_match(history, played_at)
    assert entry["rank_points"] == 3100


def test_resolve_rank_at_match_skips_non_numeric_rank_points():
    """Finding 2: a non-numeric rank_points (or a bool, since bool is an int subclass in Python
    but JSON true/false is not a valid rank_points) would otherwise reach _upsert_rank's SQL and
    abort the transaction. Must be skipped at the call site instead."""
    history = [
        _row("2026-08-02T00:00:00+00:00", "not-a-number"),
        _row("2026-08-02T12:00:00+00:00", True),
        _row("2026-08-03T00:00:00+00:00", 3100),
    ]
    played_at = datetime(2026, 8, 1, tzinfo=timezone.utc)
    entry = rank_enrichment.resolve_rank_at_match(history, played_at)
    assert entry["rank_points"] == 3100


TEST_MATCH_ID = "test-fixture-rank-enrichment-do-not-use-elsewhere"


@pytest.fixture
def db_conn():
    conn = get_conn()
    yield conn
    conn.close()


def _cleanup(conn):
    cur = conn.cursor()
    cur.execute("DELETE FROM replay_player_ranks WHERE match_id = %s", (TEST_MATCH_ID,))
    cur.execute("DELETE FROM replay_operator_round_stats WHERE match_id = %s", (TEST_MATCH_ID,))
    cur.execute("DELETE FROM replay_matches WHERE match_id = %s", (TEST_MATCH_ID,))
    conn.commit()


def _seed_match(conn, played_at=None, usernames=("alice", "bob")):
    played_at = played_at or _ts()
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO replay_matches (match_id, played_at, map, mode, rounds_count, source) "
        "VALUES (%s, %s, 'Border', 'Bomb', 1, 'rec-parser')",
        (TEST_MATCH_ID, played_at),
    )
    for username in usernames:
        cur.execute(
            "INSERT INTO replay_operator_round_stats "
            "(match_id, round_number, username, kills, deaths) VALUES (%s, 1, %s, 0, 0)",
            (TEST_MATCH_ID, username),
        )
    conn.commit()


def test_find_unresolved_candidates_returns_every_match_player_pair(db_conn):
    _cleanup(db_conn)
    _seed_match(db_conn)
    try:
        cur = db_conn.cursor()
        candidates = rank_enrichment.find_unresolved_candidates(cur, match_ids=[TEST_MATCH_ID])
        assert sorted(c["username"] for c in candidates) == ["alice", "bob"]
        assert all(c["match_id"] == TEST_MATCH_ID for c in candidates)
    finally:
        _cleanup(db_conn)


def test_find_unresolved_candidates_excludes_already_resolved_rows(db_conn):
    _cleanup(db_conn)
    _seed_match(db_conn)
    cur = db_conn.cursor()
    cur.execute(
        "INSERT INTO replay_player_ranks (match_id, username, rank_points_at_match, "
        "rank_resolved_at) VALUES (%s, 'alice', 3000, now())",
        (TEST_MATCH_ID,),
    )
    db_conn.commit()
    try:
        candidates = rank_enrichment.find_unresolved_candidates(cur, match_ids=[TEST_MATCH_ID])
        assert sorted(c["username"] for c in candidates) == ["bob"]
    finally:
        _cleanup(db_conn)


def test_find_unresolved_candidates_includes_a_prior_null_attempt(db_conn):
    """A NULL row from a failed attempt must still show up next sweep -- it is not treated the
    same as a resolved row."""
    _cleanup(db_conn)
    _seed_match(db_conn, usernames=("alice",))
    cur = db_conn.cursor()
    cur.execute(
        "INSERT INTO replay_player_ranks (match_id, username, rank_resolved_at) "
        "VALUES (%s, 'alice', NULL)",
        (TEST_MATCH_ID,),
    )
    db_conn.commit()
    try:
        candidates = rank_enrichment.find_unresolved_candidates(cur, match_ids=[TEST_MATCH_ID])
        assert [c["username"] for c in candidates] == ["alice"]
    finally:
        _cleanup(db_conn)


def test_find_unresolved_candidates_deduplicates_multiple_rounds_per_player(db_conn):
    """Finding 4: a real match has 5-9 rounds per player, so replay_operator_round_stats has
    multiple rows per (match, username) in production -- exactly why the query uses SELECT
    DISTINCT. Every existing fixture seeds only one round; this proves a regression that dropped
    DISTINCT (duplicate candidates, inflated resolved/unresolved counts) would be caught."""
    _cleanup(db_conn)
    _seed_match(db_conn, usernames=("alice",))
    cur = db_conn.cursor()
    # _seed_match already inserted round_number=1 for alice; add rounds 2 and 3 for the same
    # match_id/username to simulate a real multi-round match.
    for round_number in (2, 3):
        cur.execute(
            "INSERT INTO replay_operator_round_stats "
            "(match_id, round_number, username, kills, deaths) VALUES (%s, %s, 'alice', 0, 0)",
            (TEST_MATCH_ID, round_number),
        )
    db_conn.commit()
    try:
        candidates = rank_enrichment.find_unresolved_candidates(cur, match_ids=[TEST_MATCH_ID])
        assert len(candidates) == 1
        assert candidates[0]["username"] == "alice"
        assert candidates[0]["match_id"] == TEST_MATCH_ID
    finally:
        _cleanup(db_conn)


def test_find_unresolved_candidates_excludes_empty_username_rows(db_conn):
    """A pre-existing replay-ingestion data-quality gap can leave an empty-string username in
    replay_operator_round_stats (a player wasn't captured for that match). r6data rejects an
    empty nameOnPlatform with a guaranteed 400, so without this guard that pair would burn a
    real API call every day forever."""
    _cleanup(db_conn)
    _seed_match(db_conn, usernames=("alice", ""))
    try:
        cur = db_conn.cursor()
        candidates = rank_enrichment.find_unresolved_candidates(cur, match_ids=[TEST_MATCH_ID])
        assert [c["username"] for c in candidates] == ["alice"]
    finally:
        _cleanup(db_conn)


def test_find_unresolved_candidates_excludes_matches_outside_the_window(db_conn):
    _cleanup(db_conn)
    _seed_match(db_conn, played_at="2020-01-01T00:00:00Z")
    try:
        cur = db_conn.cursor()
        candidates = rank_enrichment.find_unresolved_candidates(cur, match_ids=[TEST_MATCH_ID])
        assert candidates == []
    finally:
        _cleanup(db_conn)


def test_enrich_ranks_resolves_and_persists(db_conn, monkeypatch):
    _cleanup(db_conn)
    _seed_match(db_conn, played_at=_ts(), usernames=("alice",))

    def fake_get_live_stats(username, platform, stat_type):
        assert stat_type == "rank_history"
        assert platform == "uplay"
        return {"rows": [{"timestamp": _ts(hours=6), "rank_points": 3100,
                           "rank_name": "Gold II", "rank_color": "#abc"}],
                "cache_hit": False, "error": None, "warning": None}

    monkeypatch.setattr(rank_enrichment.live_stats, "get_live_stats", fake_get_live_stats)
    try:
        summary = rank_enrichment.enrich_ranks(match_ids=[TEST_MATCH_ID])
        assert summary == {"resolved": 1, "unresolved": 0}

        cur = db_conn.cursor()
        cur.execute(
            "SELECT rank_points_at_match, rank_name_at_match, rank_resolved_at "
            "FROM replay_player_ranks WHERE match_id = %s AND username = 'alice'",
            (TEST_MATCH_ID,),
        )
        points, name, resolved_at = cur.fetchone()
        assert points == 3100
        assert name == "Gold II"
        assert resolved_at is not None
    finally:
        _cleanup(db_conn)


def test_enrich_ranks_leaves_null_when_no_snapshot_after_match(db_conn, monkeypatch):
    _cleanup(db_conn)
    _seed_match(db_conn, played_at=_ts(days=4), usernames=("alice",))

    def fake_get_live_stats(username, platform, stat_type):
        return {"rows": [{"timestamp": _ts(), "rank_points": 3000,
                           "rank_name": "Gold III", "rank_color": "#abc"}],
                "cache_hit": False, "error": None, "warning": None}

    monkeypatch.setattr(rank_enrichment.live_stats, "get_live_stats", fake_get_live_stats)
    try:
        summary = rank_enrichment.enrich_ranks(match_ids=[TEST_MATCH_ID])
        assert summary == {"resolved": 0, "unresolved": 1}

        cur = db_conn.cursor()
        cur.execute(
            "SELECT rank_points_at_match, rank_resolved_at FROM replay_player_ranks "
            "WHERE match_id = %s AND username = 'alice'",
            (TEST_MATCH_ID,),
        )
        points, resolved_at = cur.fetchone()
        assert points is None
        assert resolved_at is None
    finally:
        _cleanup(db_conn)


def test_enrich_ranks_never_overwrites_a_resolved_row(db_conn, monkeypatch):
    _cleanup(db_conn)
    _seed_match(db_conn, usernames=("alice",))
    cur = db_conn.cursor()
    cur.execute(
        "INSERT INTO replay_player_ranks (match_id, username, rank_points_at_match, "
        "rank_resolved_at) VALUES (%s, 'alice', 9999, now())",
        (TEST_MATCH_ID,),
    )
    db_conn.commit()

    def fail_if_called(*a, **kw):
        raise AssertionError("get_live_stats should not be called -- alice already resolved")

    monkeypatch.setattr(rank_enrichment.live_stats, "get_live_stats", fail_if_called)
    try:
        summary = rank_enrichment.enrich_ranks(match_ids=[TEST_MATCH_ID])
        assert summary == {"resolved": 0, "unresolved": 0}
        cur.execute(
            "SELECT rank_points_at_match FROM replay_player_ranks "
            "WHERE match_id = %s AND username = 'alice'", (TEST_MATCH_ID,),
        )
        assert cur.fetchone()[0] == 9999
    finally:
        _cleanup(db_conn)


def test_enrich_ranks_fetches_each_unique_player_once_across_matches(db_conn, monkeypatch):
    """Batching requirement: two matches, same player -- one get_live_stats call, not two."""
    _cleanup(db_conn)
    _seed_match(db_conn, played_at=_ts(), usernames=("alice",))
    second_match_id = TEST_MATCH_ID + "-2"
    cur = db_conn.cursor()
    cur.execute(
        "INSERT INTO replay_matches (match_id, played_at, map, mode, rounds_count, source) "
        "VALUES (%s, %s, 'Border', 'Bomb', 1, 'rec-parser')",
        (second_match_id, _ts(days=1)),
    )
    cur.execute(
        "INSERT INTO replay_operator_round_stats "
        "(match_id, round_number, username, kills, deaths) VALUES (%s, 1, 'alice', 0, 0)",
        (second_match_id,),
    )
    db_conn.commit()

    calls = []

    def fake_get_live_stats(username, platform, stat_type):
        calls.append(username)
        return {"rows": [{"timestamp": _ts(days=4), "rank_points": 3200,
                           "rank_name": "Gold I", "rank_color": "#abc"}],
                "cache_hit": False, "error": None, "warning": None}

    monkeypatch.setattr(rank_enrichment.live_stats, "get_live_stats", fake_get_live_stats)
    try:
        summary = rank_enrichment.enrich_ranks(match_ids=[TEST_MATCH_ID, second_match_id])
        assert summary == {"resolved": 2, "unresolved": 0}
        assert calls == ["alice"]
    finally:
        _cleanup(db_conn)
        cur.execute("DELETE FROM replay_player_ranks WHERE match_id = %s", (second_match_id,))
        cur.execute("DELETE FROM replay_operator_round_stats WHERE match_id = %s", (second_match_id,))
        cur.execute("DELETE FROM replay_matches WHERE match_id = %s", (second_match_id,))
        db_conn.commit()


def test_enrich_ranks_returns_zero_zero_when_nothing_to_do(db_conn):
    _cleanup(db_conn)
    try:
        summary = rank_enrichment.enrich_ranks(match_ids=["no-such-match"])
        assert summary == {"resolved": 0, "unresolved": 0}
    finally:
        _cleanup(db_conn)


# --- rank enrichment quota hardening (issues #185, #186) -----------------------------------------

def _cleanup_failures(conn, usernames):
    cur = conn.cursor()
    cur.execute("DELETE FROM rank_lookup_failures WHERE username = ANY(%s)", (list(usernames),))
    conn.commit()


def test_recent_failure_usernames_excludes_players_within_backoff_window(db_conn):
    _cleanup_failures(db_conn, ["alice"])
    cur = db_conn.cursor()
    cur.execute(
        "INSERT INTO rank_lookup_failures (username, failed_at) VALUES ('alice', now())"
    )
    db_conn.commit()
    try:
        recent = rank_enrichment._recent_failure_usernames(cur, ["alice", "bob"])
        assert recent == {"alice"}
    finally:
        _cleanup_failures(db_conn, ["alice"])


def test_recent_failure_usernames_excludes_players_past_backoff_window(db_conn):
    _cleanup_failures(db_conn, ["alice"])
    cur = db_conn.cursor()
    cur.execute(
        "INSERT INTO rank_lookup_failures (username, failed_at) "
        "VALUES ('alice', now() - interval '48 hours')"
    )
    db_conn.commit()
    try:
        recent = rank_enrichment._recent_failure_usernames(cur, ["alice"])
        assert recent == set()
    finally:
        _cleanup_failures(db_conn, ["alice"])


def test_recent_failure_usernames_handles_empty_input(db_conn):
    cur = db_conn.cursor()
    assert rank_enrichment._recent_failure_usernames(cur, []) == set()


def test_enrich_ranks_skips_fetch_for_recently_failed_player(db_conn, monkeypatch):
    _cleanup(db_conn)
    _cleanup_failures(db_conn, ["alice"])
    _seed_match(db_conn, usernames=("alice",))
    cur = db_conn.cursor()
    cur.execute(
        "INSERT INTO rank_lookup_failures (username, failed_at) VALUES ('alice', now())"
    )
    db_conn.commit()

    def fail_if_called(*a, **kw):
        raise AssertionError("get_live_stats should not be called -- alice failed recently")

    monkeypatch.setattr(rank_enrichment.live_stats, "get_live_stats", fail_if_called)
    try:
        summary = rank_enrichment.enrich_ranks(match_ids=[TEST_MATCH_ID])
        assert summary == {"resolved": 0, "unresolved": 1}
    finally:
        _cleanup(db_conn)
        _cleanup_failures(db_conn, ["alice"])


def test_enrich_ranks_records_failure_on_empty_rows(db_conn, monkeypatch):
    _cleanup(db_conn)
    _cleanup_failures(db_conn, ["alice"])
    _seed_match(db_conn, usernames=("alice",))

    monkeypatch.setattr(
        rank_enrichment.live_stats, "get_live_stats",
        lambda u, p, s: {"rows": [], "cache_hit": False, "error": None, "warning": None},
    )
    try:
        rank_enrichment.enrich_ranks(match_ids=[TEST_MATCH_ID])
        cur = db_conn.cursor()
        cur.execute("SELECT failed_at FROM rank_lookup_failures WHERE username = 'alice'")
        assert cur.fetchone() is not None
    finally:
        _cleanup(db_conn)
        _cleanup_failures(db_conn, ["alice"])


def test_enrich_ranks_records_failure_on_error(db_conn, monkeypatch):
    _cleanup(db_conn)
    _cleanup_failures(db_conn, ["alice"])
    _seed_match(db_conn, usernames=("alice",))

    monkeypatch.setattr(
        rank_enrichment.live_stats, "get_live_stats",
        lambda u, p, s: {"rows": [], "cache_hit": False, "error": "player not found",
                           "warning": None},
    )
    try:
        rank_enrichment.enrich_ranks(match_ids=[TEST_MATCH_ID])
        cur = db_conn.cursor()
        cur.execute("SELECT failed_at FROM rank_lookup_failures WHERE username = 'alice'")
        assert cur.fetchone() is not None
    finally:
        _cleanup(db_conn)
        _cleanup_failures(db_conn, ["alice"])


def test_enrich_ranks_clears_failure_on_success(db_conn, monkeypatch):
    _cleanup(db_conn)
    _cleanup_failures(db_conn, ["alice"])
    _seed_match(db_conn, played_at=_ts(), usernames=("alice",))
    cur = db_conn.cursor()
    cur.execute(
        "INSERT INTO rank_lookup_failures (username, failed_at) "
        "VALUES ('alice', now() - interval '48 hours')"
    )
    db_conn.commit()

    monkeypatch.setattr(
        rank_enrichment.live_stats, "get_live_stats",
        lambda u, p, s: {"rows": [{"timestamp": _ts(hours=6),
                                    "rank_points": 3100, "rank_name": "Gold II",
                                    "rank_color": "#abc"}], "cache_hit": False,
                          "error": None, "warning": None},
    )
    try:
        rank_enrichment.enrich_ranks(match_ids=[TEST_MATCH_ID])
        cur.execute("SELECT failed_at FROM rank_lookup_failures WHERE username = 'alice'")
        assert cur.fetchone() is None
    finally:
        _cleanup(db_conn)
        _cleanup_failures(db_conn, ["alice"])


def test_enrich_ranks_respects_max_calls_per_sweep(db_conn, monkeypatch):
    _cleanup(db_conn)
    second_match_id = TEST_MATCH_ID + "-cap"
    _cleanup_failures(db_conn, ["alice", "bob"])
    cur = db_conn.cursor()
    cur.execute(
        "INSERT INTO replay_matches (match_id, played_at, map, mode, rounds_count, source) "
        "VALUES (%s, %s, 'Border', 'Bomb', 1, 'rec-parser')",
        (second_match_id, _ts()),
    )
    cur.execute(
        "INSERT INTO replay_operator_round_stats "
        "(match_id, round_number, username, kills, deaths) VALUES (%s, 1, 'alice', 0, 0)",
        (second_match_id,),
    )
    cur.execute(
        "INSERT INTO replay_operator_round_stats "
        "(match_id, round_number, username, kills, deaths) VALUES (%s, 1, 'bob', 0, 0)",
        (second_match_id,),
    )
    db_conn.commit()

    monkeypatch.setattr(rank_enrichment, "MAX_CALLS_PER_SWEEP", 1)
    calls = []

    def fake_get_live_stats(username, platform, stat_type):
        calls.append(username)
        return {"rows": [], "cache_hit": False, "error": None, "warning": None}

    monkeypatch.setattr(rank_enrichment.live_stats, "get_live_stats", fake_get_live_stats)
    try:
        summary = rank_enrichment.enrich_ranks(match_ids=[second_match_id])
        assert len(calls) == 1
        assert summary == {"resolved": 0, "unresolved": 2}
    finally:
        cur.execute("DELETE FROM replay_player_ranks WHERE match_id = %s", (second_match_id,))
        cur.execute("DELETE FROM replay_operator_round_stats WHERE match_id = %s", (second_match_id,))
        cur.execute("DELETE FROM replay_matches WHERE match_id = %s", (second_match_id,))
        db_conn.commit()
        _cleanup_failures(db_conn, ["alice", "bob"])


def test_enrich_ranks_does_not_count_cache_hits_against_the_call_cap(db_conn, monkeypatch):
    """Finding 1 (post-merge review): a cache hit makes zero real r6data calls, so it must not
    consume a MAX_CALLS_PER_SWEEP slot. With the cap set to 1, alice (cache_hit=True, sorted
    first) must not starve bob (cache_hit=False) of the one real fetch the cap allows."""
    _cleanup(db_conn)
    second_match_id = TEST_MATCH_ID + "-cachehit"
    _cleanup_failures(db_conn, ["alice", "bob"])
    cur = db_conn.cursor()
    cur.execute(
        "INSERT INTO replay_matches (match_id, played_at, map, mode, rounds_count, source) "
        "VALUES (%s, %s, 'Border', 'Bomb', 1, 'rec-parser')",
        (second_match_id, _ts()),
    )
    cur.execute(
        "INSERT INTO replay_operator_round_stats "
        "(match_id, round_number, username, kills, deaths) VALUES (%s, 1, 'alice', 0, 0)",
        (second_match_id,),
    )
    cur.execute(
        "INSERT INTO replay_operator_round_stats "
        "(match_id, round_number, username, kills, deaths) VALUES (%s, 1, 'bob', 0, 0)",
        (second_match_id,),
    )
    db_conn.commit()

    monkeypatch.setattr(rank_enrichment, "MAX_CALLS_PER_SWEEP", 1)
    calls = []

    def fake_get_live_stats(username, platform, stat_type):
        calls.append(username)
        if username == "alice":
            return {"rows": [], "cache_hit": True, "stale": False, "fetched_at": None,
                     "error": None, "warning": None}
        return {"rows": [], "cache_hit": False, "stale": False, "fetched_at": None,
                 "error": None, "warning": None}

    monkeypatch.setattr(rank_enrichment.live_stats, "get_live_stats", fake_get_live_stats)
    try:
        rank_enrichment.enrich_ranks(match_ids=[second_match_id])
        assert calls == ["alice", "bob"]
    finally:
        cur.execute("DELETE FROM replay_player_ranks WHERE match_id = %s", (second_match_id,))
        cur.execute("DELETE FROM replay_operator_round_stats WHERE match_id = %s", (second_match_id,))
        cur.execute("DELETE FROM replay_matches WHERE match_id = %s", (second_match_id,))
        db_conn.commit()
        _cleanup_failures(db_conn, ["alice", "bob"])
