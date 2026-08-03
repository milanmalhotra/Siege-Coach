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
    """#169 attached this to the TEXT column; #170's rebuild replaced it with a surrogate FK on
    round_performance_data.skillrank_id. Either satisfies the invariant that skillrank is a real,
    enforced reference to rank_tiers -- but exactly one of them should exist, not neither."""
    natural_key = _scalar("SELECT 1 FROM pg_constraint WHERE conname = 'fk_rp_skillrank'")
    surrogate = _scalar("SELECT 1 FROM pg_constraint WHERE conname = 'fk_rpd_skillrank'")
    assert (natural_key or surrogate) == 1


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


# --- issue #170: round_performance normalization -----------------------------------------------

RP_VIEW_COLUMNS = [
    "id", "dateid", "platform", "gamemode", "mapname_raw", "map_id", "matchid", "roundnumber",
    "objectivelocation", "winrole", "endroundreason", "roundduration", "clearancelevel",
    "skillrank", "role", "team", "haswon", "operator_raw", "operator_id", "nbkills", "isdead",
    "primaryweapon", "primaryweapontype", "primarysight", "primarygrip", "primaryunderbarrel",
    "primarybarrel", "secondaryweapon", "secondaryweapontype", "secondarysight", "secondarygrip",
    "secondaryunderbarrel", "secondarybarrel", "secondarygadget",
]


def test_round_performance_is_a_view_over_the_normalized_table():
    assert _scalar("SELECT relkind::text FROM pg_class WHERE relname = 'round_performance'") == "v"
    assert _scalar(
        "SELECT relkind::text FROM pg_class WHERE relname = 'round_performance_data'"
    ) == "r"


def test_view_preserves_every_original_column_name():
    """The whole point of the view: schema_chunks.py documents these names to the LLM and
    eval/cases.json queries them, so LLM-generated SQL must keep working verbatim."""
    for col in RP_VIEW_COLUMNS:
        assert _column_exists("round_performance", col), f"view lost column {col}"


def test_normalized_columns_are_gone_from_the_physical_table():
    """If a TEXT column survived the rebuild, the storage win didn't actually happen."""
    for col in ["skillrank", "gamemode", "endroundreason", "primaryweapon", "winrole"]:
        assert not _column_exists("round_performance_data", col), f"{col} still stored as TEXT"
        assert _column_exists("round_performance_data", f"{col}_id")


def test_unused_haswon_index_is_gone():
    """49/51 selectivity; the planner chose a Seq Scan over it for every query shape."""
    assert _scalar("SELECT 1 FROM pg_class WHERE relname = 'idx_rp_haswon'") is None
    assert _scalar("SELECT 1 FROM pg_class WHERE relname = 'idx_rpd_haswon'") is None


def test_no_row_lost_a_value_in_the_rebuild():
    """Coverage regression guard: a normalized column may only be NULL where it was NULL before.
    db/CLAUDE.md records an 18.8%-silently-NULL incident from this class of name matching."""
    assert _scalar(
        """
        SELECT COUNT(*) FROM round_performance_data
        WHERE skillrank_id IS NULL OR gamemode_id IS NULL OR endroundreason_id IS NULL
           OR winrole_id IS NULL OR role_id IS NULL OR platform_id IS NULL
        """
    ) == 0


def test_lookup_join_is_eliminated_when_unused():
    """The view carries 19 LEFT JOINs; queries that don't reference them must not pay for them."""
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute("EXPLAIN SELECT COUNT(*) FROM round_performance WHERE haswon")
        plan = "\n".join(r[0] for r in cur.fetchall())
        for lookup in ["rp_weapons", "rp_sights", "rp_barrels", "rp_end_round_reasons"]:
            assert lookup not in plan, f"{lookup} join was not eliminated"
    finally:
        conn.close()


def test_agent_role_can_read_the_view_but_not_the_physical_table():
    """The grant lived on the dropped table; setup_agent_role.py must be re-run after the rebuild.
    Keeping the _id table ungranted means LLM SQL cannot reach the surrogate keys."""
    import os

    import psycopg2

    conn = psycopg2.connect(os.environ["AGENT_DATABASE_URL"])
    try:
        cur = conn.cursor()
        cur.execute("SELECT skillrank FROM round_performance LIMIT 1")
        assert cur.fetchone() is not None
        try:
            cur.execute("SELECT 1 FROM round_performance_data LIMIT 1")
            assert False, "agent role should not be able to read round_performance_data"
        except psycopg2.errors.InsufficientPrivilege:
            conn.rollback()
    finally:
        conn.close()


# --- rank-at-match-time enrichment (ADR-0014) --------------------------------------------------

def test_replay_player_ranks_table_exists():
    assert _column_exists("replay_player_ranks", "rank_points_at_match")
    assert _column_exists("replay_player_ranks", "rank_resolved_at")


def test_replay_player_ranks_has_unique_match_username_constraint():
    assert _scalar(
        """
        SELECT 1 FROM pg_constraint c
        JOIN pg_class t ON t.oid = c.conrelid
        WHERE t.relname = 'replay_player_ranks' AND c.contype = 'u'
        """
    ) == 1


# --- rank enrichment quota hardening (issues #185, #186) ----------------------------------------

def test_rank_lookup_failures_table_exists():
    assert _column_exists("rank_lookup_failures", "failed_at")


def test_rank_lookup_failures_username_is_primary_key():
    """A plain column-exists check wouldn't catch username losing its PRIMARY KEY status --
    that's what makes _record_failure's ON CONFLICT (username) upsert work correctly."""
    assert _scalar(
        """
        SELECT 1 FROM pg_constraint c
        JOIN pg_class t ON t.oid = c.conrelid
        WHERE t.relname = 'rank_lookup_failures' AND c.contype = 'p'
        """
    ) == 1
