import load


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
