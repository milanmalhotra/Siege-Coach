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
    assert [r[3] for r in captured[0]] == ["Y1S1"]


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
