"""
Restores the first-run seed (db/build_seed_dump.py's tar) into the embedded Postgres, and
publishes progress the same way ingestion does so the frontend can show a first-run screen.

desktop.py starts it in a background thread right after the embedded server is up, and the API
serves /api/bootstrap-status meanwhile. needs_restore() decides: a fresh database, one holding a
different build of the seed, or one holding no stamp at all (seeded before stamping existed).
"""

import io
import json
import logging
import os
import tarfile
import threading
from pathlib import Path
from typing import Callable, Optional

import psycopg2
from compression import zstd

logger = logging.getLogger(__name__)

# Bumped to 2 when the manifest gained per-table column lists. Format 1 seeds carry no column
# list and can only be loaded positionally, which silently shifts data whenever the building
# database's column order differs from the restoring one's -- exactly what shipped in v3.65.
# They are refused rather than guessed at. build_seed_dump.py imports this constant so the
# writer and the reader can never disagree about it.
SEED_FORMAT = 2

_LOCK = threading.Lock()
_STATE = {"state": "idle", "table": None, "tables_done": 0, "tables_total": 0,
          "bytes_done": 0, "bytes_total": 0, "error": None, "replaced": False,
          "phase": "loading"}


def status() -> dict:
    with _LOCK:
        return dict(_STATE)


def _set(**fields) -> None:
    with _LOCK:
        _STATE.update(fields)


def default_seed_path() -> Optional[Path]:
    configured = os.getenv("SIEGE_COACH_SEED")
    candidate = Path(configured) if configured else \
        Path(__file__).resolve().parents[1] / "siege_coach_desktop" / "resources" / "seed" / "siege-coach-seed.tar"
    return candidate if candidate.is_file() else None


def database_is_empty(admin_url: str) -> bool:
    """A fresh schema has zero operators; anything seeded or loaded has 80-odd."""
    conn = psycopg2.connect(admin_url)
    try:
        cur = conn.cursor()
        cur.execute("SELECT count(*) FROM operators")
        return cur.fetchone()[0] == 0
    finally:
        conn.close()


def seed_created_at(seed_path: Path) -> Optional[str]:
    """The manifest's created_at, which identifies a build of the seed, or None if the tar
    can't be read. Only the manifest member is touched, so this stays cheap enough to run on
    every startup."""
    try:
        with tarfile.open(seed_path, "r") as tar:
            return json.loads(tar.extractfile("manifest.json").read().decode("utf-8")).get("created_at")
    except Exception:
        logger.exception("seed_restore: unreadable seed %s", seed_path)
        return None


def stamp(admin_url: str) -> Optional[str]:
    """The seed_created_at this database was last restored from, or None if it has never been
    stamped -- which is both a blank database and one seeded before stamping existed."""
    conn = psycopg2.connect(admin_url)
    try:
        cur = conn.cursor()
        cur.execute("SELECT seed_created_at FROM seed_state")
        row = cur.fetchone()
        return row[0] if row else None
    finally:
        conn.close()


def needs_restore(seed_path: Path, admin_url: str) -> bool:
    """Whether this database should load seed_path. True when it has never been seeded, when it
    holds a different build of the seed, and when it holds no stamp at all -- an unstamped but
    populated database was seeded by a release from before stamping, which is every install
    carrying the v3.65 seed that loaded two tables into shifted columns. An unreadable seed
    restores nothing rather than wiping what is already there."""
    bundled = seed_created_at(seed_path)
    if bundled is None:
        return False
    if database_is_empty(admin_url):
        return True
    return stamp(admin_url) != bundled


class _ZstdReader(io.RawIOBase):
    """File-like over one tar member, decompressing on the fly, counting compressed bytes
    consumed so progress can be reported against the manifest's totals."""

    def __init__(self, member, on_bytes: Callable[[int], None]):
        self.member = member
        self.dec = zstd.ZstdDecompressor()
        self.on_bytes = on_bytes
        self.buffer = b""
        self.eof = False

    def readable(self):
        return True

    def read(self, size=-1):
        while (size < 0 or len(self.buffer) < size) and not self.eof:
            chunk = self.member.read(1 << 20)
            if not chunk:
                self.eof = True
                break
            self.on_bytes(len(chunk))
            self.buffer += self.dec.decompress(chunk)
        if size < 0:
            out, self.buffer = self.buffer, b""
        else:
            out, self.buffer = self.buffer[:size], self.buffer[size:]
        return out


def restore(seed_path: Path, admin_url: str) -> dict:
    """Loads every table in the seed. Foreign-key checks are suspended for the session (the
    data is a consistent snapshot) so table order does not matter, and serial sequences are
    advanced past the loaded ids afterwards. Sets the module status as it goes; raises on
    failure after recording it."""
    try:
        with tarfile.open(seed_path, "r") as tar:
            manifest = json.loads(tar.extractfile("manifest.json").read().decode("utf-8"))
            if manifest.get("format") != SEED_FORMAT:
                raise ValueError(
                    f"seed format {manifest.get('format')!r} is not {SEED_FORMAT}; rebuild it "
                    "with db/build_seed_dump.py"
                )
            tables = manifest["tables"]
            _set(state="restoring", table=None, tables_done=0, tables_total=len(tables),
                 bytes_done=0, bytes_total=sum(t["compressed_bytes"] for t in tables), error=None,
                 replaced=not database_is_empty(admin_url), phase="loading")
            conn = psycopg2.connect(admin_url)
            try:
                conn.autocommit = False
                cur = conn.cursor()
                cur.execute("SET session_replication_role = replica")
                done = {"bytes": 0}

                def on_bytes(n):
                    done["bytes"] += n
                    _set(bytes_done=done["bytes"])

                # One TRUNCATE for the whole set: per-table truncation trips the FKs between
                # them, and a partial earlier restore may have left rows behind.
                cur.execute("TRUNCATE " + ", ".join(f'"{t["name"]}"' for t in tables) + " CASCADE")
                for i, t in enumerate(tables):
                    name = t["name"]
                    _set(table=name)
                    member = tar.extractfile(f"{name}.copy.zst")
                    # Named columns, never positional: the building database's column order is
                    # its own ALTER TABLE history and need not match this freshly-created
                    # schema's.
                    columns = ", ".join(f'"{c}"' for c in t["columns"])
                    cur.copy_expert(f'COPY "{name}" ({columns}) FROM STDIN',
                                    _ZstdReader(member, on_bytes))
                    _set(tables_done=i + 1)
                # Still inside the load's transaction, so a failure here rolls the whole
                # thing back and leaves an empty database rather than a populated one that
                # answers questions wrongly.
                _set(phase="verifying", table=None)
                problems = (_row_count_violations(cur, tables)
                            + fk_violations(cur, [t["name"] for t in tables]))
                if problems:
                    raise ValueError("seed failed verification: " + "; ".join(problems[:10]))

                _reset_sequences(cur)
                # Same transaction as the load: a restore that fails leaves no stamp, so the
                # next startup sees an unstamped database and tries again.
                cur.execute("DELETE FROM seed_state")
                cur.execute("INSERT INTO seed_state (seed_created_at) VALUES (%s)",
                            (manifest.get("created_at"),))
                conn.commit()
            finally:
                conn.close()
        _set(state="done", table=None)
        logger.info("seed_restore: restored %d tables from %s", len(tables), seed_path)
        return manifest
    except Exception as e:
        logger.exception("seed_restore: failed")
        _set(state="error", error=str(e))
        raise


_FK_QUERY = """
    SELECT c.relname,
           (SELECT array_agg(a.attname ORDER BY k.ord)
              FROM unnest(con.conkey) WITH ORDINALITY AS k(attnum, ord)
              JOIN pg_attribute a ON a.attrelid = con.conrelid AND a.attnum = k.attnum),
           p.relname,
           (SELECT array_agg(a.attname ORDER BY k.ord)
              FROM unnest(con.confkey) WITH ORDINALITY AS k(attnum, ord)
              JOIN pg_attribute a ON a.attrelid = con.confrelid AND a.attnum = k.attnum)
    FROM pg_constraint con
    JOIN pg_class c ON c.oid = con.conrelid
    JOIN pg_class p ON p.oid = con.confrelid
    WHERE con.contype = 'f' AND c.relname = ANY(%s)
    ORDER BY c.relname, con.conname
"""


def fk_violations(cur, table_names: list) -> list:
    """One message per foreign key on table_names that has rows with no matching parent, or an
    empty list. The load suspends FK triggers, so this is the only thing standing between a
    broken snapshot and a database that answers questions with rows joined to the wrong
    lookups. Measured at about 6 seconds across all 31 keys of a 4M-row dataset.
    NULL columns are skipped: a nullable FK holding NULL references nothing, which is legal
    (MATCH SIMPLE, so a composite key is enforced only when every column is non-NULL)."""
    cur.execute(_FK_QUERY, (list(table_names),))
    problems = []
    for child, columns, parent, parent_columns in cur.fetchall():
        joined = " AND ".join(f'p."{pc}" = c."{cc}"' for cc, pc in zip(columns, parent_columns))
        present = " AND ".join(f'c."{cc}" IS NOT NULL' for cc in columns)
        cur.execute(f'SELECT count(*) FROM "{child}" c LEFT JOIN "{parent}" p ON {joined}'
                    f' WHERE {present} AND p."{parent_columns[0]}" IS NULL')
        orphans = cur.fetchone()[0]
        if orphans:
            problems.append(f'{child}.{",".join(columns)}: {orphans} row(s) with no matching {parent}')
    return problems


def _row_count_violations(cur, tables: list) -> list:
    """One message per table that did not load the number of rows the manifest recorded --
    a truncated or half-consumed stream, which no foreign key would notice."""
    problems = []
    for t in tables:
        cur.execute(f'SELECT count(*) FROM "{t["name"]}"')
        loaded = cur.fetchone()[0]
        if loaded != t["rows"]:
            problems.append(f'{t["name"]}: loaded {loaded} row(s), manifest recorded {t["rows"]}')
    return problems


def _reset_sequences(cur) -> None:
    cur.execute("""
        SELECT table_name, column_name
        FROM information_schema.columns
        WHERE table_schema = 'public' AND column_default LIKE 'nextval(%'
    """)
    for table, column in cur.fetchall():
        cur.execute(
            f"SELECT setval(pg_get_serial_sequence(%s, %s), COALESCE((SELECT max(\"{column}\") FROM \"{table}\"), 0) + 1, false)",
            (table, column),
        )


def start_in_background(seed_path: Path, admin_url: str) -> threading.Thread:
    """Marks the state 'restoring' before the thread exists, so a status poll can never
    observe 'idle' in the gap between the caller's empty-database check and the thread
    opening the tar -- the frontend holds its first-run gate on exactly this signal."""
    _set(state="restoring", table=None, tables_done=0, tables_total=0,
         bytes_done=0, bytes_total=0, error=None, replaced=False, phase="loading")

    def target():
        try:
            restore(seed_path, admin_url)
        except Exception:
            # restore() already recorded state='error' and logged; the raise is for its
            # direct callers, not for a daemon thread whose stderr goes nowhere frozen.
            pass

    thread = threading.Thread(target=target, daemon=True, name="seed-restore")
    thread.start()
    return thread
