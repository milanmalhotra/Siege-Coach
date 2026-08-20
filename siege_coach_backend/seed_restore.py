"""
Restores the first-run seed (db/build_seed_dump.py's tar) into the embedded Postgres, and
publishes progress the same way ingestion does so the frontend can show a first-run screen.

Runs once per fresh database: desktop.py starts it in a background thread right after the
embedded server is up, and the API serves /api/bootstrap-status meanwhile.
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

_LOCK = threading.Lock()
_STATE = {"state": "idle", "table": None, "tables_done": 0, "tables_total": 0,
          "bytes_done": 0, "bytes_total": 0, "error": None}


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
            tables = manifest["tables"]
            _set(state="restoring", table=None, tables_done=0, tables_total=len(tables),
                 bytes_done=0, bytes_total=sum(t["compressed_bytes"] for t in tables), error=None)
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
                    cur.copy_expert(f'COPY "{name}" FROM STDIN', _ZstdReader(member, on_bytes))
                    _set(tables_done=i + 1)
                _reset_sequences(cur)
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
         bytes_done=0, bytes_total=0, error=None)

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
