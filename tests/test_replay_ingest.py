import json
import os
from pathlib import Path

import pytest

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


# The tests below exercise _ingest_one_folder() against the REAL local Postgres database (the
# one thing this module's ingestion path had never actually run before) using a mocked
# live_client.upload_replay() response -- no real r6data API call, no quota spent, but a real
# SQL/schema round-trip against the same tables the live feature writes to.

TEST_MATCH_ID = "test-fixture-match-do-not-use-elsewhere"


@pytest.fixture
def db_conn():
    conn = replay_ingest.get_conn()
    yield conn
    conn.close()


def _cleanup_test_rows(conn, folder_name):
    cur = conn.cursor()
    cur.execute("DELETE FROM replay_engagements WHERE match_id = %s", (TEST_MATCH_ID,))
    cur.execute("DELETE FROM replay_operator_round_stats WHERE match_id = %s", (TEST_MATCH_ID,))
    cur.execute("DELETE FROM replay_matches WHERE match_id = %s", (TEST_MATCH_ID,))
    cur.execute("DELETE FROM ingested_replays WHERE folder_name = %s", (folder_name,))
    conn.commit()


def test_ingest_one_folder_persists_derived_rows_for_real(tmp_path, monkeypatch, db_conn):
    folder = tmp_path / "Match-test-fixture"
    folder.mkdir()
    (folder / "Match-test-fixture-R01.rec").write_bytes(b"fake")

    round0 = _load_round0()
    fake_response = {
        "matchID": TEST_MATCH_ID,
        "match": {"started_at_utc": "2026-01-01T00:00:00.000Z", "map": "Theme Park",
                   "mode": "QuickMatchBomb", "rounds_count": 1},
        "rounds": [round0],
    }
    monkeypatch.setattr(replay_ingest.live_client, "upload_replay", lambda paths: fake_response)

    _cleanup_test_rows(db_conn, folder.name)
    try:
        replay_ingest._ingest_one_folder(db_conn, folder)

        cur = db_conn.cursor()
        cur.execute(
            "SELECT status, match_id FROM ingested_replays WHERE folder_name = %s", (folder.name,)
        )
        assert cur.fetchone() == ("success", TEST_MATCH_ID)

        cur.execute(
            "SELECT map, mode, rounds_count FROM replay_matches WHERE match_id = %s", (TEST_MATCH_ID,)
        )
        assert cur.fetchone() == ("Theme Park", "QuickMatchBomb", 1)

        cur.execute(
            "SELECT shots_fired, shots_hit, shot_accuracy_pct, kills, deaths "
            "FROM replay_operator_round_stats WHERE match_id = %s AND username = %s",
            (TEST_MATCH_ID, "GreasyJam"),
        )
        assert cur.fetchone() == (109, 3, 2.75, 3, 0)

        cur.execute(
            "SELECT count(*) FROM replay_engagements WHERE match_id = %s", (TEST_MATCH_ID,)
        )
        assert cur.fetchone()[0] == 3
    finally:
        _cleanup_test_rows(db_conn, folder.name)


def test_ingest_one_folder_records_failed_on_malformed_response(tmp_path, monkeypatch, db_conn):
    folder = tmp_path / "Match-test-fixture-bad"
    folder.mkdir()
    (folder / "Match-test-fixture-bad-R01.rec").write_bytes(b"fake")

    # Missing "matchID" -- triggers a KeyError deep inside _ingest_one_folder, after the upload
    # call itself succeeds. Proves the wide try/except (covering the whole function body, not
    # just the upload_replay() call) catches it, rolls back, and records 'failed' instead of
    # propagating and silently aborting every other folder queued in the same sync_replays() run.
    monkeypatch.setattr(
        replay_ingest.live_client, "upload_replay", lambda paths: {"match": {}, "rounds": []}
    )

    _cleanup_test_rows(db_conn, folder.name)
    try:
        replay_ingest._ingest_one_folder(db_conn, folder)  # must not raise

        cur = db_conn.cursor()
        cur.execute(
            "SELECT status, match_id FROM ingested_replays WHERE folder_name = %s", (folder.name,)
        )
        assert cur.fetchone() == ("failed", None)
    finally:
        _cleanup_test_rows(db_conn, folder.name)


def test_ingest_one_folder_retries_from_failed_to_success(tmp_path, monkeypatch, db_conn):
    # sync_replays() deliberately retries a 'failed' folder on a later launch (that's the whole
    # point of excluding status='failed' from already_seen) -- but a plain INSERT on a second
    # call would collide with the row the first, failed attempt already wrote, since
    # folder_name is the PRIMARY KEY. This proves the ON CONFLICT ... DO UPDATE fix actually
    # lets a folder transition from 'failed' to 'success' instead of raising UniqueViolation.
    folder = tmp_path / "Match-test-fixture-retry"
    folder.mkdir()
    (folder / "Match-test-fixture-retry-R01.rec").write_bytes(b"fake")

    round0 = _load_round0()
    real_response = {
        "matchID": TEST_MATCH_ID,
        "match": {"started_at_utc": "2026-01-01T00:00:00.000Z", "map": "Theme Park",
                   "mode": "QuickMatchBomb", "rounds_count": 1},
        "rounds": [round0],
    }

    _cleanup_test_rows(db_conn, folder.name)
    try:
        # First attempt: malformed response -> recorded 'failed'.
        monkeypatch.setattr(
            replay_ingest.live_client, "upload_replay", lambda paths: {"match": {}, "rounds": []}
        )
        replay_ingest._ingest_one_folder(db_conn, folder)

        cur = db_conn.cursor()
        cur.execute(
            "SELECT status, match_id FROM ingested_replays WHERE folder_name = %s", (folder.name,)
        )
        assert cur.fetchone() == ("failed", None)

        # Second attempt (the retry): a real response this time -> must transition to 'success',
        # not raise a duplicate-key error.
        monkeypatch.setattr(
            replay_ingest.live_client, "upload_replay", lambda paths: real_response
        )
        replay_ingest._ingest_one_folder(db_conn, folder)  # must not raise

        cur.execute(
            "SELECT status, match_id FROM ingested_replays WHERE folder_name = %s", (folder.name,)
        )
        assert cur.fetchone() == ("success", TEST_MATCH_ID)

        cur.execute(
            "SELECT count(*) FROM replay_matches WHERE match_id = %s", (TEST_MATCH_ID,)
        )
        assert cur.fetchone()[0] == 1
    finally:
        _cleanup_test_rows(db_conn, folder.name)


def test_ingest_one_folder_retries_from_failed_to_failed_again(tmp_path, monkeypatch, db_conn):
    # A folder that fails twice in a row must not raise a duplicate-key error on the second
    # attempt either -- it should just stay 'failed' (with an updated timestamp).
    folder = tmp_path / "Match-test-fixture-retry-fail"
    folder.mkdir()
    (folder / "Match-test-fixture-retry-fail-R01.rec").write_bytes(b"fake")

    monkeypatch.setattr(
        replay_ingest.live_client, "upload_replay", lambda paths: {"match": {}, "rounds": []}
    )

    _cleanup_test_rows(db_conn, folder.name)
    try:
        replay_ingest._ingest_one_folder(db_conn, folder)
        replay_ingest._ingest_one_folder(db_conn, folder)  # must not raise on the second failure

        cur = db_conn.cursor()
        cur.execute(
            "SELECT status, match_id FROM ingested_replays WHERE folder_name = %s", (folder.name,)
        )
        assert cur.fetchone() == ("failed", None)
    finally:
        _cleanup_test_rows(db_conn, folder.name)
