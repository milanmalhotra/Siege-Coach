import json
import os
from pathlib import Path

import replay_ingest

FIXTURE_PATH = os.path.join(os.path.dirname(__file__), "..", "_replay_response.json")


def _load_round0():
    raw = json.loads(open(FIXTURE_PATH).read())
    return raw["rounds"][0]


def test_derive_operator_round_stats_computes_accuracy_and_kills():
    round0 = _load_round0()
    rows = replay_ingest.derive_operator_round_stats(round0)
    by_username = {r["username"]: r for r in rows}

    greasyjam = by_username["GreasyJam"]
    assert greasyjam["operator"] == "Osa"
    assert greasyjam["side"] == "Attacker"
    assert greasyjam["shots_fired"] == 109
    assert greasyjam["shots_hit"] == 3
    assert greasyjam["shot_accuracy_pct"] == 2.75
    assert greasyjam["kills"] == 3
    assert greasyjam["deaths"] == 0


def test_derive_operator_round_stats_handles_zero_shots_fired():
    round0 = _load_round0()
    rows = replay_ingest.derive_operator_round_stats(round0)
    by_username = {r["username"]: r for r in rows}

    alpha = by_username["Alpha11719"]
    assert alpha["shots_fired"] == 0
    assert alpha["shots_hit"] == 0
    assert alpha["shot_accuracy_pct"] is None


def test_derive_operator_round_stats_deduplicates_dbno_and_kill_hit_entries():
    # chibbing.npc (Jager) died to a single bullet from GreasyJam, but the raw "hits" list
    # logs it twice (once as a DBNO event, once as the kill confirmation, identical
    # shotTimeSecs) -- this must count as exactly one death, not two.
    round0 = _load_round0()
    rows = replay_ingest.derive_operator_round_stats(round0)
    by_username = {r["username"]: r for r in rows}
    assert by_username["chibbing.npc"]["deaths"] == 1


def test_derive_engagements_no_return_fire():
    round0 = _load_round0()
    engagements = replay_ingest.derive_engagements(round0)
    match = next(e for e in engagements if e["player_b"] == "chibbing.npc")
    assert match["player_a"] == "GreasyJam"
    assert match["first_shooter"] == "GreasyJam"
    assert match["winner"] == "GreasyJam"
    assert match["outcome"] == "shooter_won_no_return_fire"


def test_derive_engagements_returns_one_row_per_kill():
    round0 = _load_round0()
    engagements = replay_ingest.derive_engagements(round0)
    assert len(engagements) == 3


def test_scan_match_folders_finds_match_directories_only(tmp_path):
    (tmp_path / "Match-2026-07-01_21-43-55-32520").mkdir()
    (tmp_path / "Match-2026-07-02_15-00-39-13688").mkdir()
    (tmp_path / "not_a_match_folder").mkdir()
    (tmp_path / "some_file.txt").write_text("not a folder")

    folders = replay_ingest.scan_match_folders(tmp_path)

    assert [f.name for f in folders] == [
        "Match-2026-07-01_21-43-55-32520",
        "Match-2026-07-02_15-00-39-13688",
    ]


def test_scan_match_folders_missing_directory_returns_empty():
    assert replay_ingest.scan_match_folders(Path("/nonexistent/path")) == []


def test_plan_ingestion_first_run_skips_all_as_backlog():
    folders = [Path("Match-A"), Path("Match-B")]
    plan = replay_ingest.plan_ingestion(folders, already_seen=set(), is_first_run=True)
    assert [item["action"] for item in plan] == ["skip_backlog", "skip_backlog"]
    assert [item["folder"] for item in plan] == folders


def test_plan_ingestion_normal_run_ingests_only_new_folders():
    folders = [Path("Match-A"), Path("Match-B")]
    plan = replay_ingest.plan_ingestion(folders, already_seen={"Match-A"}, is_first_run=False)
    assert len(plan) == 1
    assert plan[0]["folder"] == Path("Match-B")
    assert plan[0]["action"] == "ingest"


def test_plan_ingestion_normal_run_with_no_new_folders_is_empty():
    folders = [Path("Match-A")]
    plan = replay_ingest.plan_ingestion(folders, already_seen={"Match-A"}, is_first_run=False)
    assert plan == []
