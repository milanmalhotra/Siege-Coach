"""Schema smoke tests: columns this codebase depends on actually exist after db/schema.sql
runs. Connects to the real test DB (DATABASE_URL) -- run db/schema.sql against it first if
these fail with "column does not exist"."""
from siege_coach_backend.data.connection import get_conn


def _column_exists(table: str, column: str) -> bool:
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT 1 FROM information_schema.columns WHERE table_name = %s AND column_name = %s",
            (table, column),
        )
        return cur.fetchone() is not None
    finally:
        conn.close()


def test_replay_matches_has_source_column():
    assert _column_exists("replay_matches", "source")


def test_replay_engagements_has_time_in_seconds_column():
    assert _column_exists("replay_engagements", "time_in_seconds")


def test_replay_engagements_has_kill_sequence_column():
    assert _column_exists("replay_engagements", "kill_sequence")


def _scalar(sql, params=()):
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute(sql, params)
        row = cur.fetchone()
        return row[0] if row else None
    finally:
        conn.close()


# --- issue #169 -------------------------------------------------------------------------------

def test_replay_matches_has_map_id_column():
    assert _column_exists("replay_matches", "map_id")


def test_ranks_has_tier_id_column():
    assert _column_exists("ranks", "tier_id")


def test_rank_tiers_name_is_unique():
    """The skillrank FK references this natural key, so the UNIQUE constraint is load-bearing."""
    assert _scalar(
        """
        SELECT 1 FROM pg_constraint c
        JOIN pg_class t ON t.oid = c.conrelid
        WHERE t.relname = 'rank_tiers' AND c.contype = 'u'
        """
    ) == 1


def test_skillrank_foreign_key_is_attached():
    assert _scalar("SELECT 1 FROM pg_constraint WHERE conname = 'fk_rp_skillrank'") == 1


def test_every_skillrank_value_resolves_to_a_tier():
    """The regression this fixes: 3.34M of 4M rows could not join ranks.name at all."""
    assert _scalar(
        """
        SELECT COUNT(*) FROM round_performance rp
        LEFT JOIN rank_tiers rt ON rt.name = rp.skillrank
        WHERE rp.skillrank IS NOT NULL AND rt.name IS NULL
        """
    ) == 0


def test_tier_join_does_not_fan_out():
    """ranks.name fanned out 6x for 'Unranked' and 4x for 'Diamond'. rank_tiers must be 1:1."""
    total = _scalar("SELECT COUNT(*) FROM round_performance WHERE skillrank IS NOT NULL")
    joined = _scalar(
        "SELECT COUNT(*) FROM round_performance rp "
        "JOIN rank_tiers rt ON rt.name = rp.skillrank"
    )
    assert joined == total


def test_every_rank_division_points_at_a_tier():
    assert _scalar("SELECT COUNT(*) FROM ranks WHERE tier_id IS NULL") == 0


def test_replay_matches_hold_no_parser_map_codes():
    """No row may store 'BorderY10' or 'Map(419965653950)' -- weakest_map reads this column."""
    assert _scalar(
        # %% -- psycopg2 interpolates even with an empty param tuple
        "SELECT COUNT(*) FROM replay_matches "
        "WHERE map LIKE 'Map(%%' OR map ~ 'Y[0-9]+$'"
    ) == 0


def test_replay_matches_map_agrees_with_its_fk():
    assert _scalar(
        "SELECT COUNT(*) FROM replay_matches rm JOIN maps m ON m.id = rm.map_id "
        "WHERE m.name IS DISTINCT FROM rm.map"
    ) == 0
