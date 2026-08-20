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


def _fresh_pg(tmp_path, name):
    pg = embedded_pg.EmbeddedPostgres(embedded_pg.default_bin_dir(), tmp_path / name / "pgdata",
                                      pick_free_port(), log_dir=tmp_path / name / "logs")
    pg.bring_up()
    return pg


def test_status_starts_idle():
    st = seed_restore.status()
    assert st["state"] in ("idle", "done", "restoring", "error")
    assert set(st) == {"state", "table", "tables_done", "tables_total", "bytes_done",
                       "bytes_total", "error", "replaced", "phase"}


def test_default_seed_path_env_and_missing(tmp_path, monkeypatch):
    monkeypatch.setenv("SIEGE_COACH_SEED", str(tmp_path / "nope.tar"))
    assert seed_restore.default_seed_path() is None
    seed = tmp_path / "seed.tar"
    seed.write_bytes(b"")
    monkeypatch.setenv("SIEGE_COACH_SEED", str(seed))
    assert seed_restore.default_seed_path() == seed


def test_excluded_tables_are_runtime_state():
    """seed_state records which seed THIS machine restored, so shipping it would overwrite the
    value the restore just wrote with the building machine's."""
    assert build_seed_dump.EXCLUDED_TABLES == {"live_stats_cache", "live_api_usage",
                                               "rank_lookup_failures", "seed_state"}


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


@pytest.mark.skipif(embedded_pg.default_bin_dir() is None, reason="run scripts/fetch_postgres_binaries.py to enable")
def test_restore_stamps_the_seed_it_loaded(tmp_path):
    import psycopg2

    src = _fresh_pg(tmp_path, "src")
    try:
        out = tmp_path / "seed.tar"
        manifest = build_seed_dump.build(out, src.admin_url)
    finally:
        src.stop()

    dst = _fresh_pg(tmp_path, "dst")
    try:
        assert seed_restore.stamp(dst.admin_url) is None
        seed_restore.restore(out, dst.admin_url)
        assert seed_restore.stamp(dst.admin_url) == manifest["created_at"]
    finally:
        dst.stop()


@pytest.mark.skipif(embedded_pg.default_bin_dir() is None, reason="run scripts/fetch_postgres_binaries.py to enable")
def test_needs_restore_decides_from_the_stamp(tmp_path):
    """Walks the four states the decision has to tell apart: an untouched database, one holding
    the seed it was just given, one holding data from before stamping existed (every install
    carrying the v3.65 seed), and one holding an older seed than the bundled file."""
    import psycopg2

    src = _fresh_pg(tmp_path, "src")
    try:
        conn = psycopg2.connect(src.admin_url)
        cur = conn.cursor()
        cur.execute("INSERT INTO operators (name, safename, side) VALUES ('Ash', 'ash', 'attacker')")
        conn.commit()
        conn.close()
        seed = tmp_path / "seed.tar"
        build_seed_dump.build(seed, src.admin_url)
    finally:
        src.stop()

    dst = _fresh_pg(tmp_path, "dst")
    try:
        assert seed_restore.needs_restore(seed, dst.admin_url) is True   # never seeded
        seed_restore.restore(seed, dst.admin_url)
        assert seed_restore.needs_restore(seed, dst.admin_url) is False  # holds this seed

        conn = psycopg2.connect(dst.admin_url)
        cur = conn.cursor()
        cur.execute("DELETE FROM seed_state")
        conn.commit()
        assert seed_restore.needs_restore(seed, dst.admin_url) is True   # seeded before stamping

        cur.execute("INSERT INTO seed_state (seed_created_at) VALUES ('1999-01-01T00:00:00+00:00')")
        conn.commit()
        conn.close()
        assert seed_restore.needs_restore(seed, dst.admin_url) is True   # holds an older seed
    finally:
        dst.stop()


@pytest.mark.skipif(embedded_pg.default_bin_dir() is None, reason="run scripts/fetch_postgres_binaries.py to enable")
def test_restore_reports_whether_it_replaced_existing_data(tmp_path):
    """The first-run gate shows a restore over an empty database as setup; a restore over a
    populated one has just discarded whatever the tester had ingested, and the UI needs to know
    so it can start that ingestion again."""
    import psycopg2

    src = _fresh_pg(tmp_path, "src")
    try:
        conn = psycopg2.connect(src.admin_url)
        cur = conn.cursor()
        cur.execute("INSERT INTO operators (name, safename, side) VALUES ('Ash', 'ash', 'attacker')")
        conn.commit()
        conn.close()
        seed = tmp_path / "seed.tar"
        build_seed_dump.build(seed, src.admin_url)
    finally:
        src.stop()

    dst = _fresh_pg(tmp_path, "dst")
    try:
        seed_restore.restore(seed, dst.admin_url)
        assert seed_restore.status()["replaced"] is False
        seed_restore.restore(seed, dst.admin_url)
        assert seed_restore.status()["replaced"] is True
    finally:
        dst.stop()


@pytest.mark.skipif(embedded_pg.default_bin_dir() is None, reason="run scripts/fetch_postgres_binaries.py to enable")
def test_an_existing_database_gains_the_stamp_table_on_upgrade(tmp_path):
    """The rescue path for installs already carrying the shifted v3.65 seed: their pgdata
    predates seed_state, so needs_restore() would fail on a missing table if apply_schema()
    did not run on every startup. It does, and the table is IF NOT EXISTS."""
    import psycopg2

    pg = _fresh_pg(tmp_path, "existing")
    try:
        conn = psycopg2.connect(pg.admin_url)
        cur = conn.cursor()
        cur.execute("DROP TABLE seed_state")        # a database from before stamping
        cur.execute("INSERT INTO operators (name, safename, side) VALUES ('Ash', 'ash', 'attacker')")
        conn.commit()
        conn.close()

        pg.apply_schema()

        assert seed_restore.stamp(pg.admin_url) is None
        seed = tmp_path / "seed.tar"
        build_seed_dump.build(seed, pg.admin_url)
        assert seed_restore.needs_restore(seed, pg.admin_url) is True
    finally:
        pg.stop()


def _orphan_a_row(admin_url):
    """Writes a replay_matches row pointing at a maps id that does not exist. Needs the same
    FK suspension the restore uses -- the point is to produce the kind of row a shifted or
    truncated seed produces, which no ordinary insert could."""
    import psycopg2
    conn = psycopg2.connect(admin_url)
    cur = conn.cursor()
    cur.execute("SET session_replication_role = replica")
    cur.execute("INSERT INTO replay_matches (match_id, map_id) VALUES ('orphan', 999)")
    conn.commit()
    conn.close()


@pytest.mark.skipif(embedded_pg.default_bin_dir() is None, reason="run scripts/fetch_postgres_binaries.py to enable")
def test_restore_rejects_a_seed_whose_rows_point_at_missing_parents(tmp_path):
    """FK triggers are suspended for the load, so nothing rejects a broken snapshot on the way
    in. Checked before commit instead, and a failure must leave the database empty rather than
    populated with rows that answer questions wrongly."""
    src = _fresh_pg(tmp_path, "src")
    try:
        _orphan_a_row(src.admin_url)
        seed = tmp_path / "seed.tar"
        build_seed_dump.build(seed, src.admin_url)
    finally:
        src.stop()

    dst = _fresh_pg(tmp_path, "dst")
    try:
        with pytest.raises(ValueError, match="replay_matches"):
            seed_restore.restore(seed, dst.admin_url)
        assert seed_restore.status()["state"] == "error"
        assert seed_restore.database_is_empty(dst.admin_url) is True
    finally:
        dst.stop()


@pytest.mark.skipif(embedded_pg.default_bin_dir() is None, reason="run scripts/fetch_postgres_binaries.py to enable")
def test_restore_rejects_a_seed_that_loaded_fewer_rows_than_the_manifest_promised(tmp_path):
    """Catches a truncated or partially consumed stream, which no FK check would notice."""
    import psycopg2

    src = _fresh_pg(tmp_path, "src")
    try:
        conn = psycopg2.connect(src.admin_url)
        cur = conn.cursor()
        cur.execute("INSERT INTO maps (name, safename) VALUES ('Bank', 'bank')")
        conn.commit()
        conn.close()
        seed = tmp_path / "seed.tar"
        build_seed_dump.build(seed, src.admin_url)
    finally:
        src.stop()

    tampered = tmp_path / "tampered.tar"
    with tarfile.open(seed) as src_tar, tarfile.open(tampered, "w") as out:
        for member in src_tar.getmembers():
            data = src_tar.extractfile(member).read()
            if member.name == "manifest.json":
                manifest = json.loads(data.decode("utf-8"))
                for t in manifest["tables"]:
                    if t["name"] == "maps":
                        t["rows"] = 5
                data = json.dumps(manifest).encode("utf-8")
                member.size = len(data)
            out.addfile(member, io.BytesIO(data))

    dst = _fresh_pg(tmp_path, "dst")
    try:
        with pytest.raises(ValueError, match="maps"):
            seed_restore.restore(tampered, dst.admin_url)
    finally:
        dst.stop()


@pytest.mark.skipif(embedded_pg.default_bin_dir() is None, reason="run scripts/fetch_postgres_binaries.py to enable")
def test_fk_violations_names_the_table_and_column(tmp_path):
    """Shared by the restore and by build_seed_dump's CLI, which checks the source before
    writing so a broken seed never leaves the machine that built it."""
    import psycopg2

    pg = _fresh_pg(tmp_path, "src")
    try:
        _orphan_a_row(pg.admin_url)
        conn = psycopg2.connect(pg.admin_url)
        cur = conn.cursor()
        problems = seed_restore.fk_violations(cur, ["replay_matches", "maps"])
        conn.close()
        assert len(problems) == 1
        assert "replay_matches" in problems[0] and "map_id" in problems[0] and "1" in problems[0]
    finally:
        pg.stop()


@pytest.mark.skipif(embedded_pg.default_bin_dir() is None, reason="run scripts/fetch_postgres_binaries.py to enable")
def test_build_refuses_a_source_with_orphaned_rows(tmp_path, monkeypatch, capsys):
    """The restore checks too, but failing here means a broken seed never reaches an installer
    -- the build machine is the last place the problem is cheap to fix."""
    pg = _fresh_pg(tmp_path, "src")
    try:
        _orphan_a_row(pg.admin_url)
        monkeypatch.setenv("DATABASE_URL", pg.admin_url)
        out = tmp_path / "seed.tar"

        assert build_seed_dump.main(["--out", str(out)]) == 1

        assert not out.exists()
        assert "replay_matches" in capsys.readouterr().out
    finally:
        pg.stop()
