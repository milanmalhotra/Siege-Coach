"""Issue #31: drift tripwire between scripts/embed_schema.py's CHUNKS and the real DB
schema. CHUNKS hand-duplicates db/schema.sql prose -- nothing else fails when a column
is added to one and not the other. Runs against the live information_schema (no
mocking, unlike every other test in this suite) since that's the only way to catch
real drift; a missing/unreachable DB is treated as a hard failure, not a skip."""

import importlib.util
import re
from pathlib import Path

import pytest
from dotenv import load_dotenv

from siege_coach_backend.data.connection import get_conn

load_dotenv()

_PATH = Path(__file__).parent.parent.parent / "scripts" / "embed_schema.py"
_SPEC = importlib.util.spec_from_file_location("embed_schema", _PATH)
embed_schema = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(embed_schema)

TABLE_CHUNKS = [c for c in embed_schema.CHUNKS if c["id"].startswith("table_")]
ALL_CHUNK_TEXT = "\n".join(c["content"] for c in embed_schema.CHUNKS)


def test_embed_schema_chunks_are_the_shared_module_object():
    # Issue #124: CHUNKS lives in siege_coach_backend/data/schema_chunks.py (the one source of
    # truth STATIC_SCHEMA_FALLBACK is derived from); embed_schema.py must import that exact
    # object, not carry its own copy -- identity, not equality, so a re-declared parallel
    # list fails even if it starts out identical.
    from siege_coach_backend.data.schema_chunks import CHUNKS

    assert embed_schema.CHUNKS is CHUNKS


def _split_top_level(text: str):
    """Comma-split, but ignore commas nested inside parentheses (e.g. the inner
    comma in "skillrank (e.g. 'Gold', 'Platinum')" must not split that entry)."""
    parts = []
    depth = 0
    current = ""
    for ch in text:
        if ch == "(":
            depth += 1
            current += ch
        elif ch == ")":
            depth -= 1
            current += ch
        elif ch == "," and depth == 0:
            parts.append(current)
            current = ""
        else:
            current += ch
    parts.append(current)
    return parts


def _chunk_column_names(content: str):
    """Parse a chunk's 'Columns: ...' block into the identifiers it names, stripping
    any trailing type/example annotation (e.g. 'roles TEXT[]' -> 'roles',
    'operator_id -> operators.id' -> 'operator_id'). The block ends at the next
    line that starts a new sentence at column 0 (continuation lines are indented)."""
    match = re.search(r"Columns:(.*?)\n(?=[A-Z])", content, re.DOTALL)
    assert match, f"chunk has no 'Columns:' block to parse:\n{content}"
    block = match.group(1).replace("\n", " ")
    names = []
    for segment in _split_top_level(block):
        segment = segment.strip()
        if segment:
            names.append(segment.split()[0])
    return names


@pytest.fixture(scope="module")
def real_columns_by_table():
    conn = get_conn()
    try:
        cur = conn.cursor()
        cache = {}
        for chunk in TABLE_CHUNKS:
            table_name = chunk["id"][len("table_") :]
            cur.execute(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name = %s",
                (table_name,),
            )
            cache[table_name] = {row[0] for row in cur.fetchall()}
        return cache
    finally:
        conn.close()


@pytest.mark.parametrize("chunk", TABLE_CHUNKS, ids=[c["id"] for c in TABLE_CHUNKS])
def test_every_real_column_is_documented(real_columns_by_table, chunk):
    table_name = chunk["id"][len("table_") :]
    real_columns = real_columns_by_table[table_name]
    assert real_columns, (
        f"table {table_name!r} has no columns in information_schema -- "
        "was it renamed or dropped?"
    )
    undocumented = {
        col for col in real_columns if not re.search(rf"\b{re.escape(col)}\b", ALL_CHUNK_TEXT)
    }
    assert not undocumented, (
        f"{table_name}: columns {sorted(undocumented)} exist in the DB but are not "
        "mentioned in any embed_schema.CHUNKS text -- update the chunk."
    )


@pytest.mark.parametrize("chunk", TABLE_CHUNKS, ids=[c["id"] for c in TABLE_CHUNKS])
def test_every_documented_column_is_real(real_columns_by_table, chunk):
    table_name = chunk["id"][len("table_") :]
    real_columns = real_columns_by_table[table_name]
    documented = _chunk_column_names(chunk["content"])
    stale = [name for name in documented if name not in real_columns]
    assert not stale, (
        f"{table_name}: chunk {chunk['id']!r} names columns {stale} that no longer "
        "exist in the DB -- the chunk is stale, update or remove them."
    )
