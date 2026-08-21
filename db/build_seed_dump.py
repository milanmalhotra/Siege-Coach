"""
Builds the first-run seed the desktop app restores into its embedded Postgres: every
reference table, the ranked sample (round_performance_data), the schema-chunk embeddings and
the replay tables (GreasyJam's matches, the Example Data). Output is one tar of per-table
zstd-compressed COPY text streams plus a manifest; siege_coach_backend/seed_restore.py reads it.

Per-table COPY rather than pg_dump because the bundled Postgres has no pg_dump/pg_restore, and
COPY text is version-independent. Excludes live_stats_cache, live_api_usage,
rank_lookup_failures and seed_state (per-machine runtime state).

Refuses to write anything if the source database is already violating its own foreign keys:
the restore suspends those checks to load in any order, so a break here would load silently on
a tester's machine.

Usage: venv/Scripts/python db/build_seed_dump.py [--out siege_coach_desktop/resources/seed/siege-coach-seed.tar]
"""

import argparse
import io
import json
import os
import tarfile
import time
from datetime import datetime, timezone
from pathlib import Path

import psycopg2
from compression import zstd
from dotenv import load_dotenv

from siege_coach_backend.seed_restore import SEED_FORMAT, fk_violations

load_dotenv()

DEFAULT_OUT = Path(__file__).resolve().parents[1] / "siege_coach_desktop" / "resources" / "seed" / "siege-coach-seed.tar"
EXCLUDED_TABLES = {"live_stats_cache", "live_api_usage", "rank_lookup_failures", "seed_state"}


class _ZstdSink(io.RawIOBase):
    """Accepts COPY output, compresses it, and records both byte counts."""

    def __init__(self, target: io.BufferedIOBase):
        self.target = target
        self.comp = zstd.ZstdCompressor(level=9)
        self.raw = 0
        self.compressed = 0

    def writable(self):
        return True

    def write(self, b):
        self.raw += len(b)
        out = self.comp.compress(b)
        self.compressed += len(out)
        self.target.write(out)
        return len(b)

    def finish(self):
        out = self.comp.flush()
        self.compressed += len(out)
        self.target.write(out)


def seed_tables(cur) -> list:
    cur.execute("""
        SELECT table_name FROM information_schema.tables
        WHERE table_schema = 'public' AND table_type = 'BASE TABLE'
        ORDER BY table_name
    """)
    return [r[0] for r in cur.fetchall() if r[0] not in EXCLUDED_TABLES]


def table_columns(cur, name: str) -> list:
    cur.execute("""
        SELECT column_name FROM information_schema.columns
        WHERE table_schema = 'public' AND table_name = %s
        ORDER BY ordinal_position
    """, (name,))
    return [r[0] for r in cur.fetchall()]


def build(out: Path, database_url: str) -> dict:
    conn = psycopg2.connect(database_url)
    cur = conn.cursor()
    tables = seed_tables(cur)
    out.parent.mkdir(parents=True, exist_ok=True)
    manifest = {"format": SEED_FORMAT, "created_at": datetime.now(timezone.utc).isoformat(), "tables": []}
    started = time.monotonic()
    with tarfile.open(out, "w") as tar:
        for name in tables:
            cur.execute(f'SELECT count(*) FROM "{name}"')
            rows = cur.fetchone()[0]
            # The column list travels with the data so the restore can name its columns
            # instead of trusting that this database's order matches the restoring one's.
            columns = table_columns(cur, name)
            column_list = ", ".join(f'"{c}"' for c in columns)
            buf = io.BytesIO()
            sink = _ZstdSink(buf)
            cur.copy_expert(f'COPY "{name}" ({column_list}) TO STDOUT', sink)
            sink.finish()
            info = tarfile.TarInfo(f"{name}.copy.zst")
            info.size = buf.tell()
            buf.seek(0)
            tar.addfile(info, buf)
            manifest["tables"].append({"name": name, "rows": rows, "columns": columns,
                                       "raw_bytes": sink.raw,
                                       "compressed_bytes": sink.compressed})
            print(f"  {name:<32} {rows:>9,} rows  {sink.raw / 1e6:8.1f} MB -> {sink.compressed / 1e6:6.1f} MB")
        payload = json.dumps(manifest, indent=1).encode("utf-8")
        info = tarfile.TarInfo("manifest.json")
        info.size = len(payload)
        tar.addfile(info, io.BytesIO(payload))
    conn.close()
    total = out.stat().st_size
    print(f"wrote {out} ({total / 1e6:.1f} MB, {len(tables)} tables, {time.monotonic() - started:.0f}s)")
    return manifest


def check_source(database_url: str) -> list:
    """Foreign keys the source database is already violating. The restore suspends FK checks to
    load in any order, so anything broken here loads without complaint on a tester's machine."""
    conn = psycopg2.connect(database_url)
    try:
        cur = conn.cursor()
        return fk_violations(cur, seed_tables(cur))
    finally:
        conn.close()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args(argv)
    database_url = os.getenv("DATABASE_URL", "postgresql://localhost/siege_coach")
    problems = check_source(database_url)
    if problems:
        print("refusing to build: the source database violates its own foreign keys")
        for problem in problems:
            print(f"  {problem}")
        return 1
    build(args.out, database_url)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
