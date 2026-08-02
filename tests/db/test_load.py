import load


def test_parse_season_start_date_leaves_real_ymd_dates_unswapped():
    # Y1S2's real release date is 2016-05-10 (May 10). day=10 <= 12, so the old
    # unconditional %Y-%d-%m parse silently swapped it to 2016-10-05 (issue #110).
    assert load._parse_season_start_date("2016-05-10") == "2016-05-10"


def test_parse_season_start_date_leaves_unambiguous_ymd_dates_unswapped():
    # Y1S4's real release date is 2016-11-17; day=17 > 12 so %Y-%d-%m would raise
    # and the old code fell through unchanged too -- pin the behavior either way.
    assert load._parse_season_start_date("2016-11-17") == "2016-11-17"


def test_parse_season_start_date_fixes_known_corrupt_rows():
    # Y8S2/Y8S3 are the two genuinely-corrupt upstream rows this format was written for:
    # month=30 and month=28 are impossible in %Y-%m-%d, so falling back to %Y-%d-%m is correct.
    assert load._parse_season_start_date("2023-30-05") == "2023-05-30"
    assert load._parse_season_start_date("2023-28-09") == "2023-09-28"


def test_parse_season_start_date_returns_input_unchanged_if_unparseable():
    assert load._parse_season_start_date("not-a-date") == "not-a-date"


def test_safe_int_preserves_legitimate_zero():
    # Issue #21: the old `if not v` guard treated a legitimate integer 0 as missing. Confirmed
    # live, not hypothetical -- r6data returns min_mmr=0 for Unranked, and the ranks table held
    # ('Unranked', NULL, 999, 'v6') where min_mmr should have been 0.
    assert load._safe_int(0) == 0
    assert load._safe_int("0") == 0


def test_safe_int_still_nulls_missing_and_placeholder_values():
    assert load._safe_int(None) is None
    assert load._safe_int("") is None
    assert load._safe_int("null") is None
    assert load._safe_int("None") is None


def test_safe_int_returns_none_for_unparseable_values():
    assert load._safe_int("abc") is None
    assert load._safe_int([]) is None


def test_resolve_map_handles_known_aliases():
    map_by_safe = {"favela": 1, "presidentialplane": 2, "bartlettuniversity": 3, "clubhouse": 4}
    assert load.resolve_map("FAVELAS", map_by_safe) == 1
    assert load.resolve_map("PLANE", map_by_safe) == 2
    assert load.resolve_map("BARTLETT_U.", map_by_safe) == 3


def test_resolve_map_unaliased_codes_still_normalize():
    map_by_safe = {"clubhouse": 4}
    assert load.resolve_map("CLUB_HOUSE", map_by_safe) == 4


def test_resolve_map_returns_none_for_unknown_code():
    assert load.resolve_map("SOME_UNKNOWN_MAP", {}) is None


def test_resolve_map_returns_none_for_empty_raw():
    assert load.resolve_map("", {"clubhouse": 4}) is None


# Recruit (*-RESERVE) resolution -- issue #112. The five '<UNIT>-RESERVE' values are the
# pre-Y9S2 generic Recruit, side-split into two synthetic operator rows by the row's own role.
OP_BY_SAFE = {
    "castle": 10,
    "recruitattacker": 90,
    "recruitdefender": 91,
    # Present so the tests prove *-RESERVE never resolves to these (issue #112's constraint:
    # the Y9S2 Recruit replacements and the catalog's own bare Recruit row are different things).
    "striker": 75,
    "sentry": 9,
    "recruit": 74,
}


def test_resolve_operator_normal_path_unchanged():
    assert load.resolve_operator("SWAT-CASTLE", OP_BY_SAFE, role="Attacker") == 10


def test_resolve_operator_reserve_resolves_by_role():
    assert load.resolve_operator("GSG9-RESERVE", OP_BY_SAFE, role="Attacker") == 90
    assert load.resolve_operator("GSG9-RESERVE", OP_BY_SAFE, role="Defender") == 91


def test_resolve_operator_all_five_reserve_units_resolve_identically():
    for unit in ("GSG9", "SAS", "SWAT", "GIGN", "SPETSNAZ"):
        assert load.resolve_operator(f"{unit}-RESERVE", OP_BY_SAFE, role="Defender") == 91


def test_resolve_operator_reserve_never_resolves_to_striker_sentry_or_bare_recruit():
    for role in ("Attacker", "Defender"):
        resolved = load.resolve_operator("SAS-RESERVE", OP_BY_SAFE, role=role)
        assert resolved not in (75, 9, 74)


def test_resolve_operator_reserve_with_unknown_role_returns_none():
    assert load.resolve_operator("SAS-RESERVE", OP_BY_SAFE, role=None) is None
    assert load.resolve_operator("SAS-RESERVE", OP_BY_SAFE, role="garbage") is None


def test_resolve_operator_reserve_role_is_case_insensitive():
    assert load.resolve_operator("SAS-RESERVE", OP_BY_SAFE, role="attacker") == 90


from pathlib import Path


def test_select_pending_ranked_files_skips_already_loaded():
    files = [Path("datadump_s5-000.csv"), Path("datadump_s5-001.csv"), Path("datadump_s5-002.csv")]
    loaded = {"datadump_s5-000.csv"}

    pending = load.select_pending_ranked_files(files, loaded, n_requested=1, load_all=False)

    assert [p.name for p in pending] == ["datadump_s5-001.csv"]


def test_select_pending_ranked_files_ranked_files_bump_only_adds_new_files():
    # Regression for issue #111 trigger 2: bumping --ranked-files after file 0 is already
    # loaded must pick up files 1-2, not re-slice pending[:n] from the wrong starting point.
    files = [Path("datadump_s5-000.csv"), Path("datadump_s5-001.csv"), Path("datadump_s5-002.csv")]
    loaded = {"datadump_s5-000.csv"}

    pending = load.select_pending_ranked_files(files, loaded, n_requested=3, load_all=False)

    assert [p.name for p in pending] == ["datadump_s5-001.csv", "datadump_s5-002.csv"]


def test_select_pending_ranked_files_all_flag_ignores_n_requested():
    files = [Path("datadump_s5-000.csv"), Path("datadump_s5-001.csv")]
    pending = load.select_pending_ranked_files(files, set(), n_requested=1, load_all=True)
    assert [p.name for p in pending] == ["datadump_s5-000.csv", "datadump_s5-001.csv"]


def test_select_pending_ranked_files_returns_empty_when_all_already_loaded():
    files = [Path("datadump_s5-000.csv")]
    pending = load.select_pending_ranked_files(files, {"datadump_s5-000.csv"}, n_requested=1, load_all=False)
    assert pending == []


def test_get_loaded_ranked_files_returns_filenames_as_a_set():
    from unittest.mock import MagicMock
    cur = MagicMock()
    cur.fetchall.return_value = [("datadump_s5-000.csv",), ("datadump_s5-001.csv",)]

    result = load.get_loaded_ranked_files(cur)

    cur.execute.assert_called_once_with("SELECT filename FROM loaded_ranked_files")
    assert result == {"datadump_s5-000.csv", "datadump_s5-001.csv"}


def test_mark_ranked_file_loaded_inserts_with_conflict_guard():
    from unittest.mock import MagicMock
    cur = MagicMock()

    load.mark_ranked_file_loaded(cur, "datadump_s5-002.csv", 4_000_000)

    cur.execute.assert_called_once()
    sql, params = cur.execute.call_args[0]
    assert "ON CONFLICT (filename) DO NOTHING" in sql
    assert params == ("datadump_s5-002.csv", 4_000_000)


# --- issue #170: loader writes ids to round_performance_data, not TEXT to the view -------------

def test_load_ranked_file_inserts_into_the_normalized_table(tmp_path):
    """round_performance is a view after #170 and a 19-join view is not auto-updatable, so the
    loader must target round_performance_data with resolved SMALLINT ids. Runs a real one-row CSV
    against the real database and reads it back through the view."""
    import os

    import psycopg2
    from dotenv import load_dotenv

    load_dotenv()
    csv_path = tmp_path / "datadump_test170.csv"
    csv_path.write_text(
        "dateid,platform,gamemode,mapname,matchid,roundnumber,objectivelocation,winrole,"
        "endroundreason,roundduration,clearancelevel,skillrank,role,team,haswon,operator,"
        "nbkills,isdead,primaryweapon,primaryweapontype,primarysight,primarygrip,"
        "primaryunderbarrel,primarybarrel,secondaryweapon,secondaryweapontype,secondarysight,"
        "secondarygrip,secondaryunderbarrel,secondarybarrel,secondarygadget\n"
        "20170228,PC,BOMB,CLUB_HOUSE,999000170,1,1F BAR,Attacker,AttackersEliminated,120,50,"
        "Gold,Attacker,1,true,SWAT-ASH,2,false,R4-C,Assault Rifle,Red Dot A,Vertical Grip,"
        "None,Suppressor,5.7 USG,Handgun,None,None,None,None,Breach Charge\n",
        encoding="utf-8",
    )

    conn = psycopg2.connect(os.environ["DATABASE_URL"])
    try:
        cur = conn.cursor()
        op_by_safe, map_by_safe = load.build_lookup_dicts(cur)
        inserted = load.load_ranked_file(cur, csv_path, op_by_safe, map_by_safe)
        assert inserted == 1

        # read it back through the VIEW -- the ids must resolve to the original strings
        cur.execute(
            "SELECT skillrank, gamemode, endroundreason, primaryweapon, secondarygadget, winrole "
            "FROM round_performance WHERE matchid = 999000170"
        )
        assert cur.fetchone() == (
            "Gold", "BOMB", "AttackersEliminated", "R4-C", "Breach Charge", "Attacker",
        )
    finally:
        conn.rollback()   # never persist the probe row
        conn.close()
