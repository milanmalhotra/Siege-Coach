from datetime import datetime, timezone

import pytest

import siege_coach_backend.data.rank_enrichment as rank_enrichment
from siege_coach_backend.data.connection import get_conn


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


def _seed_match(conn, played_at="2026-08-01T00:00:00Z", usernames=("alice", "bob")):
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


def test_find_unresolved_candidates_excludes_matches_outside_the_window(db_conn):
    _cleanup(db_conn)
    _seed_match(db_conn, played_at="2020-01-01T00:00:00Z")
    try:
        cur = db_conn.cursor()
        candidates = rank_enrichment.find_unresolved_candidates(cur, match_ids=[TEST_MATCH_ID])
        assert candidates == []
    finally:
        _cleanup(db_conn)
