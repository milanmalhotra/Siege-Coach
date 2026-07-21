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
