"""
Downloads the portable Windows Postgres build the desktop app embeds and unpacks it into
siege_coach_desktop/resources/postgres/ (gitignored). Source: zonky.io's
embedded-postgres-binaries, the trimmed EDB build every embedded-Postgres library uses,
published on Maven Central as a jar wrapping one .txz.

Usage: venv/Scripts/python scripts/fetch_postgres_binaries.py [--version 17.10.0] [--force]
"""

import argparse
import hashlib
import io
import shutil
import sys
import tarfile
import urllib.request
import zipfile
from pathlib import Path

DEFAULT_VERSION = "17.10.0"
MAVEN = ("https://repo1.maven.org/maven2/io/zonky/test/postgres/"
         "embedded-postgres-binaries-windows-amd64/{v}/embedded-postgres-binaries-windows-amd64-{v}.jar")
DEST = Path(__file__).resolve().parents[1] / "siege_coach_desktop" / "resources" / "postgres"
# zonky ships only the server side (no psql, pg_dump or pg_restore); seeding goes through psycopg2.
REQUIRED = ("bin/postgres.exe", "bin/initdb.exe", "bin/pg_ctl.exe")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--version", default=DEFAULT_VERSION)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args(argv)

    if DEST.exists() and not args.force:
        missing = [r for r in REQUIRED if not (DEST / r).is_file()]
        if not missing:
            print(f"already present: {DEST}")
            return 0
        print(f"incomplete install ({missing}); re-fetching")
        shutil.rmtree(DEST)

    url = MAVEN.format(v=args.version)
    print(f"downloading {url}")
    with urllib.request.urlopen(url, timeout=120) as r:
        jar = r.read()
    print(f"  {len(jar) / 1e6:.1f} MB, sha256 {hashlib.sha256(jar).hexdigest()[:16]}...")

    with zipfile.ZipFile(io.BytesIO(jar)) as z:
        txz_names = [n for n in z.namelist() if n.endswith(".txz")]
        if len(txz_names) != 1:
            sys.exit(f"expected one .txz in the jar, found {txz_names}")
        txz = z.read(txz_names[0])

    DEST.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(txz), mode="r:xz") as t:
        t.extractall(DEST, filter="data")

    missing = [r for r in REQUIRED if not (DEST / r).is_file()]
    if missing:
        sys.exit(f"extracted but missing {missing}")
    (DEST / "VERSION").write_text(args.version + "\n", encoding="utf-8")
    print(f"unpacked to {DEST}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
