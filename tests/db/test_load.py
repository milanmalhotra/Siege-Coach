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
