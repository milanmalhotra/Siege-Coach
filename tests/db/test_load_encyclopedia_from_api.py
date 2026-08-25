from unittest.mock import MagicMock, patch

import load_encyclopedia_from_api as enc_loader


def test_r6_get_returns_json_on_success(monkeypatch):
    monkeypatch.setenv("R6DATA_API_KEY", "test-key")
    fake_response = MagicMock()
    fake_response.status_code = 200
    fake_response.json.return_value = [{"name": "Ash"}]

    with patch("load_encyclopedia_from_api.requests.get", return_value=fake_response) as mock_get:
        result = enc_loader._r6_get("operators")

    assert result == [{"name": "Ash"}]
    assert mock_get.call_args.kwargs["headers"] == {"api-key": "test-key"}
    assert mock_get.call_args.kwargs["params"] == {}


def test_r6_get_raises_on_error_status(monkeypatch):
    monkeypatch.setenv("R6DATA_API_KEY", "test-key")
    fake_response = MagicMock()
    fake_response.status_code = 500
    fake_response.text = "internal error"

    with patch("load_encyclopedia_from_api.requests.get", return_value=fake_response):
        try:
            enc_loader._r6_get("operators")
            assert False, "expected R6DataCatalogError"
        except enc_loader.R6DataCatalogError as e:
            assert e.status_code == 500
            assert "internal error" in e.body


def test_r6_get_raises_without_api_key(monkeypatch):
    monkeypatch.delenv("R6DATA_API_KEY", raising=False)
    try:
        enc_loader._r6_get("operators")
        assert False, "expected RuntimeError"
    except RuntimeError as e:
        assert "R6DATA_API_KEY" in str(e)


def test_map_operator_row():
    api_row = {
        "name": "Ash",
        "safename": "ash",
        "realname": "Eliza Cohen",
        "birthplace": "Jerusalem, Israel",
        "age": "33",
        "date_of_birth": "December 24th",
        "season_introduced": "Y0S0",
        "health": 1,
        "speed": "3",
        "unit": "SWAT",
        "country_code": "US",
        "roles": ["Disable", "Flank", "Front Line", "Soft Breach"],
        "side": "attacker",
        "icon_url": "https://r6data.eu/assets/img/operators/ash.png",
    }
    row = enc_loader._map_operator_row(api_row)
    assert row == (
        "Ash", "ash", "Eliza Cohen", "Jerusalem, Israel", 33, "December 24th", "Y0S0",
        1, 3, "SWAT", "US", ["Disable", "Flank", "Front Line", "Soft Breach"], "attacker",
    )


def test_map_weapon_row():
    api_row = {
        "name": "AK-12",
        "type": "Assault Rifle",
        "stats_damage": 40,
        "stats_firerate": 850,
        "stats_ammo": 30,
        "stats_maxammo": 181,
        "stats_difficulty": 3,
        "scopes": "Magnified A; Magnified B; Iron Sight",
        "barrels": "Flash Hider; Compensator; Muzzle Brake; Suppressor",
        "grips": "Vertical Grip; Angled Grip; Horizontal Grip",
        "operators": "Fuze; Ace",
    }
    row = enc_loader._map_weapon_row(api_row)
    assert row == (
        "AK-12", "Assault Rifle", 40, 850, 30, 181, 3,
        "Magnified A; Magnified B; Iron Sight",
        "Flash Hider; Compensator; Muzzle Brake; Suppressor",
        "Vertical Grip; Angled Grip; Horizontal Grip",
    )


def test_map_map_row():
    api_row = {
        "name": "Favela",
        "location": "Rio de Janeiro, Brazil",
        "releaseDate": "2016-05-24",
        "playlists": "Quick Match, Standard, Ranked",
        "mapReworked": "June 2021",
    }
    row = enc_loader._map_map_row(api_row)
    assert row == (
        "Favela", "favela", "Rio de Janeiro, Brazil", "2016-05-24",
        "Quick Match, Standard, Ranked", "June 2021",
    )


def test_bartlett_university_override_row():
    row = enc_loader.BARTLETT_UNIVERSITY_ROW
    assert row[0] == "Bartlett University"
    assert row[1] == "bartlettuniversity"


def test_recruit_override_rows():
    """Issue #112: two side-split legacy-Recruit rows, matching the operators-insert column
    order, distinct from the catalog's Striker/Sentry (Y9S2) and bare Recruit rows."""
    rows = enc_loader.RECRUIT_ROWS
    assert len(rows) == 2
    by_safename = {r[1]: r for r in rows}
    assert set(by_safename) == {"recruitattacker", "recruitdefender"}
    assert by_safename["recruitattacker"][0] == "Recruit (Attacker)"
    assert by_safename["recruitattacker"][-1] == "attacker"
    assert by_safename["recruitdefender"][0] == "Recruit (Defender)"
    assert by_safename["recruitdefender"][-1] == "defender"
    for row in rows:
        assert len(row) == 13  # must match load_operators' insert column list
        assert row[1] not in ("striker", "sentry", "recruit")


def test_pending_operator_override_rows():
    """Noor ships in Y11S3 but r6data's catalog does not carry him, so a static row stands in
    until it does. Same column order as load_operators' insert."""
    rows = enc_loader.PENDING_OPERATOR_ROWS
    by_safename = {r[1]: r for r in rows}
    assert "noor" in by_safename
    noor = by_safename["noor"]
    assert len(noor) == 13  # must match load_operators' insert column list
    assert noor[0] == "Noor"
    assert noor[6] == "Y11S3"
    assert (noor[7], noor[8]) == (2, 2)
    assert noor[-1] == "defender"


def test_pending_operator_weapons_cover_the_audited_gaps():
    """The junction is built from each weapon's `operators` field, so a gun the catalog has never
    heard of contributes nothing and a stale `operators` field drops a real pairing. Each pair
    here was confirmed against that operator's own ubisoft.com loadout."""
    pairs = enc_loader.PENDING_OPERATOR_WEAPONS
    assert len(pairs) == len(set(pairs))
    # r6data lists Solid Snake on no weapon at all, and two of his three guns are PENDING_WEAPON_ROWS.
    assert {w for op, w in pairs if op == "solid snake"} == {"F2", "PMR90A2", "TACIT .45"}
    assert {op for op, w in pairs if w == "PMR90A2"} == {
        "solid snake", "capitao", "hibana", "nokk", "thatcher",
    }
    assert ("dokkaebi", "XK23") in pairs
    assert ("noor", "Commando 9") in pairs


def test_pending_weapon_rows_match_the_weapons_insert():
    rows = enc_loader.PENDING_WEAPON_ROWS
    by_name = {r[0]: r for r in rows}
    assert set(by_name) == {"PMR90A2", "XK23", "TACIT .45"}
    for row in rows:
        assert len(row) == 10  # must match load_weapons_and_junction's insert column list
    assert by_name["PMR90A2"][1] == "Marksman Rifle"
    # Every gun named by a pending pair must either exist upstream or be defined here.
    pending_weapon_names = {w for _op, w in enc_loader.PENDING_OPERATOR_WEAPONS}
    assert {"PMR90A2", "XK23", "TACIT .45"} <= pending_weapon_names


def test_weapon_name_correction_applies_to_row_and_junction():
    """r6data misspells Caveira's Luison. The correction has to reach the junction too, which
    resolves pairs by the catalog's own weapon name -- correcting only the weapons row would
    rename the gun and drop Caveira's link to it."""
    assert enc_loader.WEAPON_NAME_CORRECTIONS["Lusion"] == "Luison"
    row = enc_loader._map_weapon_row({"name": "Lusion", "type": "Handgun"})
    assert row[0] == "Luison"
    assert enc_loader._corrected_weapon_name(" Lusion ") == "Luison"
    assert enc_loader._corrected_weapon_name(" F2 ") == "F2"


class _FakeCursor:
    """Returns the weapons SELECT then the operators SELECT, in the order the loader asks."""

    def __init__(self, weapons, operators):
        self._queued = [weapons, operators]
        self._last = None
        self.rowcount = 0
        self.executed = []

    def execute(self, sql, params=None):
        self.executed.append((sql, params))
        if "FROM weapons" in sql:
            self._last = self._queued[0]
        elif "FROM operators" in sql:
            self._last = self._queued[1]
        else:
            self._last = []

    def fetchall(self):
        return self._last


def test_junction_warns_when_an_override_pair_resolves_to_nothing(monkeypatch, capsys):
    """Catalog pairs that fail to resolve are upstream noise, but an override naming a gun or
    operator that doesn't exist is a typo here -- and dropping it silently is exactly the
    missing-link bug the overrides were added to fix."""
    monkeypatch.setattr(enc_loader, "_r6_get", lambda path, params=None: [])
    monkeypatch.setattr(
        enc_loader.psycopg2.extras, "execute_values", lambda cur, sql, rows, **k: None
    )
    monkeypatch.setattr(enc_loader, "PENDING_WEAPON_ROWS", [])
    monkeypatch.setattr(
        enc_loader,
        "PENDING_OPERATOR_WEAPONS",
        [("thatcher", "PMR90A2"), ("thatcher", "No Such Gun"), ("nobody", "PMR90A2")],
    )

    cur = _FakeCursor(weapons=[(1, "PMR90A2")], operators=[(7, "Thatcher", "thatcher")])
    enc_loader.load_weapons_and_junction(cur)

    out = capsys.readouterr().out
    assert "PENDING_OPERATOR_WEAPONS pairs that resolved to nothing" in out
    assert "No Such Gun" in out and "nobody" in out
    assert "('thatcher', 'PMR90A2')" not in out  # the one that DID resolve


def test_pending_rows_drop_out_once_the_catalog_carries_them():
    """Overrides and catalog rows share one INSERT ... ON CONFLICT DO UPDATE, which Postgres
    rejects if two values conflict on the same key -- so the day r6data publishes Noor, keeping
    the override would break the load rather than merely duplicate it."""
    api_rows = [{"safename": "Noor"}, {"safename": "denari"}]
    overrides = enc_loader.PENDING_OPERATOR_ROWS
    assert enc_loader._pending_rows_still_missing(api_rows, overrides, "safename", 1) == []
    assert enc_loader._pending_rows_still_missing([], overrides, "safename", 1) == overrides


def test_map_rank_row():
    api_row = {"name": "Copper 5", "min_mmr": 1000, "max_mmr": 1099}
    row = enc_loader._map_rank_row(api_row, "v6")
    assert row == ("Copper 5", 1000, 1099, "v6")


def test_load_ranks_fetches_all_six_versions(monkeypatch):
    monkeypatch.setenv("R6DATA_API_KEY", "test-key")
    calls = []

    def fake_r6_get(path, params=None):
        calls.append((path, params))
        return [{"name": "Unranked", "min_mmr": 0, "max_mmr": 999}]

    monkeypatch.setattr(enc_loader, "_r6_get", fake_r6_get)

    class FakeCursor:
        def execute(self, *a, **k):
            pass

        def fetchone(self):
            # load_ranks() chains into load_rank_tiers(), which counts the seeded tiers (#169)
            return (9,)

    fake_execute_values_calls = []
    monkeypatch.setattr(
        enc_loader.psycopg2.extras,
        "execute_values",
        lambda cur, sql, rows, **k: fake_execute_values_calls.append(rows),
    )

    enc_loader.load_ranks(FakeCursor())

    assert [c[1]["version"] for c in calls] == ["v1", "v2", "v3", "v4", "v5", "v6"]
    assert len(fake_execute_values_calls[0]) == 6  # one row per version from the fake


def test_map_rank_row_preserves_zero_min_mmr():
    # Issue #21: Unranked's real min_mmr is 0, and _safe_int's truthiness guard nulled it --
    # the live ranks table held ('Unranked', NULL, 999, 'v6'). 0 is a legitimate MMR floor.
    row = enc_loader._map_rank_row({"name": "Unranked", "min_mmr": 0, "max_mmr": 999}, "v6")
    assert row == ("Unranked", 0, 999, "v6")


def test_load_seasons_skips_rows_with_no_code(monkeypatch):
    # Issue #20: seasons.code is TEXT UNIQUE and Postgres treats NULL != NULL, so a code-less
    # season never trips ON CONFLICT (code) and inserts a fresh duplicate row on every re-run,
    # silently inflating season counts. A code-less season can't be meaningfully upserted, so
    # it is skipped before the insert.
    monkeypatch.setattr(
        enc_loader,
        "_r6_get",
        lambda path, params=None: [
            {"name": "Black Ice", "code": "Y1S1", "start_date": "2016-02-02"},
            {"name": "Empty Code", "code": "", "start_date": None},
            {"name": "Null Code", "code": None, "start_date": None},
            {"name": "Missing Code Key", "start_date": None},
        ],
    )
    captured = []
    monkeypatch.setattr(
        enc_loader.psycopg2.extras,
        "execute_values",
        lambda cur, sql, rows, **k: captured.append(rows),
    )

    enc_loader.load_seasons(MagicMock())

    assert len(captured) == 1
    expected = ["Y1S1"] + [r[3] for r in enc_loader.PENDING_SEASON_ROWS]
    assert [r[3] for r in captured[0]] == expected


def test_map_season_row():
    # r6data's start_date is already ISO (YYYY-MM-DD) -- unlike the old CSV's "%Y-%d-%m"
    # format, this needs no reformatting. Confirmed live: Black Ice's "2016-02-02" matches
    # its real-world Feb 2, 2016 release with no transformation.
    api_row = {
        "name": "Black Ice",
        "map": "Yacht",
        "operators": "Frost and Buck",
        "weapons": ["C8-SFW", "CAMRS"],
        "description": "Operation Black Ice...",
        "code": "Y1S1",
        "start_date": "2016-02-02",
    }
    row = enc_loader._map_season_row(api_row)
    assert row == ("Black Ice", "Yacht", "Operation Black Ice...", "Y1S1", "2016-02-02")


def test_map_season_row_handles_none_start_date():
    api_row = {"name": "Default", "map": "None", "description": "None", "code": "Y0S0", "start_date": "None"}
    row = enc_loader._map_season_row(api_row)
    assert row[4] is None


def test_map_season_row_nulls_invalid_start_date(capsys):
    # Live r6data bug observed 2026-07-05: Y8S2's start_date came back as "2023-30-05" --
    # month 30 doesn't exist, likely an upstream day/month transposition. This must not raise
    # or reach Postgres as-is (it previously crashed the whole main() transaction with
    # psycopg2.errors.DatetimeFieldOverflow) -- it should be nulled out with a warning printed.
    api_row = {
        "name": "Operation Solar Raid",
        "map": None,
        "description": "New game modes like Headshots and Golden Gun!",
        "code": "Y8S2",
        "start_date": "2023-30-05",
    }
    row = enc_loader._map_season_row(api_row)
    assert row == ("Operation Solar Raid", None, "New game modes like Headshots and Golden Gun!", "Y8S2", None)
    captured = capsys.readouterr()
    assert "Y8S2" in captured.out
    assert "2023-30-05" in captured.out
