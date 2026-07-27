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
