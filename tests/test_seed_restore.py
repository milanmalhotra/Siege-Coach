"""First-run seed: db/build_seed_dump.py writes per-table zstd COPY streams plus a manifest;
seed_restore loads them and publishes progress. Round-trips through the real embedded Postgres
when the binaries are present (skipped otherwise); the status/helper tests always run."""
import io
import json
import sys
import tarfile
from pathlib import Path

import pytest

import siege_coach_backend.embedded_pg as embedded_pg
import siege_coach_backend.seed_restore as seed_restore
from siege_coach_backend.desktop import pick_free_port

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "db"))
import build_seed_dump  # noqa: E402


def test_status_starts_idle():
    st = seed_restore.status()
    assert st["state"] in ("idle", "done", "restoring", "error")
    assert set(st) == {"state", "table", "tables_done", "tables_total", "bytes_done", "bytes_total", "error"}


def test_default_seed_path_env_and_missing(tmp_path, monkeypatch):
    monkeypatch.setenv("SIEGE_COACH_SEED", str(tmp_path / "nope.tar"))
    assert seed_restore.default_seed_path() is None
    seed = tmp_path / "seed.tar"
    seed.write_bytes(b"")
    monkeypatch.setenv("SIEGE_COACH_SEED", str(seed))
    assert seed_restore.default_seed_path() == seed


def test_excluded_tables_are_runtime_state():
    assert build_seed_dump.EXCLUDED_TABLES == {"live_stats_cache", "live_api_usage", "rank_lookup_failures"}


@pytest.mark.skipif(embedded_pg.default_bin_dir() is None, reason="run scripts/fetch_postgres_binaries.py to enable")
def test_seed_round_trip_through_embedded_postgres(tmp_path):
    """Seed a fresh embedded server with a few rows, dump it with build_seed_dump, restore into
    a second fresh server, and compare. Exercises FK-suspended load, TRUNCATE-all, sequence
    reset and the progress state."""
    import psycopg2

    def fresh(name):
        pg = embedded_pg.EmbeddedPostgres(embedded_pg.default_bin_dir(), tmp_path / name / "pgdata",
                                          pick_free_port(), log_dir=tmp_path / name / "logs")
        pg.bring_up()
        return pg

    src = fresh("src")
    try:
        conn = psycopg2.connect(src.admin_url)
        cur = conn.cursor()
        cur.execute("INSERT INTO maps (name, safename) VALUES ('Bank', 'bank'), ('Chalet', 'chalet')")
        cur.execute("INSERT INTO operators (name, safename, side) VALUES ('Ash', 'ash', 'attacker')")
        conn.commit()
        conn.close()
        out = tmp_path / "seed.tar"
        manifest = build_seed_dump.build(out, src.admin_url)
    finally:
        src.stop()

    names = {t["name"] for t in manifest["tables"]}
    assert {"maps", "operators", "round_performance_data"} <= names
    assert "live_stats_cache" not in names
    with tarfile.open(out) as tar:
        written = json.loads(tar.extractfile("manifest.json").read())
    assert written["format"] == seed_restore.SEED_FORMAT
    assert [t["name"] for t in written["tables"] if t["name"] == "maps"] == ["maps"]
    maps_columns = next(t["columns"] for t in written["tables"] if t["name"] == "maps")
    assert maps_columns[:2] == ["id", "name"]

    dst = fresh("dst")
    try:
        assert seed_restore.database_is_empty(dst.admin_url) is True
        seed_restore.restore(out, dst.admin_url)
        st = seed_restore.status()
        assert st["state"] == "done" and st["tables_done"] == st["tables_total"] == len(names)
        assert st["bytes_done"] == st["bytes_total"] > 0
        assert seed_restore.database_is_empty(dst.admin_url) is False
        conn = psycopg2.connect(dst.admin_url)
        cur = conn.cursor()
        cur.execute("SELECT name FROM maps ORDER BY name")
        assert [r[0] for r in cur.fetchall()] == ["Bank", "Chalet"]
        # Sequence advanced past the restored ids: a new insert must not collide.
        cur.execute("INSERT INTO maps (name, safename) VALUES ('Oregon', 'oregon') RETURNING id")
        assert cur.fetchone()[0] == 3
        conn.rollback()
        conn.close()
    finally:
        dst.stop()


@pytest.mark.skipif(embedded_pg.default_bin_dir() is None, reason="run scripts/fetch_postgres_binaries.py to enable")
def test_seed_survives_a_source_whose_column_order_differs_from_schema_sql(tmp_path):
    """A long-lived database's physical column order is its historical ALTER TABLE ADD COLUMN
    order, which drifts from the order a fresh schema.sql produces. Positional COPY loads
    across that drift silently -- the shipped v3.65 seed put parser versions in match_type and
    playlists in source, so every "in ranked" question answered "no match history found".
    Simulated here by re-adding a column on the source, which moves it last."""
    import psycopg2

    def fresh(name):
        pg = embedded_pg.EmbeddedPostgres(embedded_pg.default_bin_dir(), tmp_path / name / "pgdata",
                                          pick_free_port(), log_dir=tmp_path / name / "logs")
        pg.bring_up()
        return pg

    src = fresh("src")
    try:
        conn = psycopg2.connect(src.admin_url)
        cur = conn.cursor()
        # Reproduces the dev database's real order: match_type was added before
        # parser_version/source in schema.sql but after them in the database that has been
        # running since before either existed. map_id stays last on both sides, so only the
        # three TEXT columns rotate among themselves and COPY never hits a type error --
        # which is exactly why the shift went unnoticed.
        cur.execute("DROP VIEW replay_match_player_summary")
        cur.execute("ALTER TABLE replay_matches DROP COLUMN match_type, DROP COLUMN map_id")
        cur.execute("ALTER TABLE replay_matches ADD COLUMN match_type TEXT")
        cur.execute("ALTER TABLE replay_matches ADD COLUMN map_id INTEGER REFERENCES maps(id)")
        cur.execute(
            "INSERT INTO replay_matches (match_id, map, mode, match_type, parser_version, source)"
            " VALUES ('m1', 'Bank', 'Bomb', 'Ranked', '0.2.7', 'rec-parser')"
        )
        conn.commit()
        conn.close()
        out = tmp_path / "seed.tar"
        build_seed_dump.build(out, src.admin_url)
    finally:
        src.stop()

    dst = fresh("dst")
    try:
        seed_restore.restore(out, dst.admin_url)
        conn = psycopg2.connect(dst.admin_url)
        cur = conn.cursor()
        cur.execute("SELECT match_type, parser_version, source FROM replay_matches WHERE match_id = 'm1'")
        assert cur.fetchone() == ("Ranked", "0.2.7", "rec-parser")
        conn.close()
    finally:
        dst.stop()


def test_restore_refuses_a_seed_from_an_older_format(tmp_path):
    """A format-1 seed carries no column lists, so loading it could only fall back to the
    positional COPY that shifted v3.65's data. Refused outright rather than guessed at."""
    seed = tmp_path / "old.tar"
    with tarfile.open(seed, "w") as tar:
        payload = json.dumps({"format": 1, "tables": []}).encode("utf-8")
        info = tarfile.TarInfo("manifest.json")
        info.size = len(payload)
        tar.addfile(info, io.BytesIO(payload))

    with pytest.raises(ValueError, match="rebuild it"):
        seed_restore.restore(seed, "postgresql://unused")
    assert seed_restore.status()["state"] == "error"
