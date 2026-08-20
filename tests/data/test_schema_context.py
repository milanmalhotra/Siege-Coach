"""get_schema_context()'s RAG retrieval + static fallback (issue #80: the RAG path had no
error handling, so a Voyage outage or missing VOYAGE_API_KEY took down the historical
text-to-SQL path entirely)."""
from unittest.mock import MagicMock, patch

import siege_coach_backend.data.schema_context as schema_context
from siege_coach_backend.data.schema_chunks import CHUNKS


def test_static_fallback_contains_every_chunk_verbatim():
    # Issue #124: the fallback used to be a hand-maintained parallel copy of the embedded
    # chunks, and it drifted -- a Voyage outage silently regressed the SQL path to error
    # classes the chunks had been specifically amended to fix ('Machine Pustol', the
    # underscore-plural weapon types, gamemode enum values). The fallback is now DERIVED
    # from CHUNKS, so every chunk's content must appear in it verbatim.
    for chunk in CHUNKS:
        assert chunk["content"] in schema_context.STATIC_SCHEMA_FALLBACK, (
            f"chunk {chunk['id']!r} missing from STATIC_SCHEMA_FALLBACK -- "
            "fallback has drifted from CHUNKS"
        )


def _fake_conn(rows):
    cursor = MagicMock()
    cursor.fetchall.return_value = rows
    conn = MagicMock()
    conn.cursor.return_value = cursor
    return conn


def test_get_schema_context_returns_joined_chunks_ranked_by_similarity():
    # Ranking happens in-process (ADR-0017), so rows come back in table order and the nearest
    # chunk must be sorted to the front: the query vector points along the second axis, so
    # table_maps (aligned with it) beats table_operators (orthogonal).
    fake_voyage = MagicMock()
    fake_voyage.embed.return_value = MagicMock(embeddings=[[0.0, 1.0]])
    conn = _fake_conn([
        ("table_operators", "chunk one", [1.0, 0.0]),
        ("table_maps", "chunk two", [0.0, 1.0]),
    ])

    with patch.object(schema_context, "_get_voyage", return_value=fake_voyage), \
         patch.object(schema_context, "get_conn", return_value=conn):
        result = schema_context.get_schema_context("How many maps are there?")

    assert result == "chunk two\n\nchunk one"


def test_get_schema_context_truncates_to_top_k():
    fake_voyage = MagicMock()
    fake_voyage.embed.return_value = MagicMock(embeddings=[[1.0, 0.0]])
    conn = _fake_conn([
        ("a", "far", [0.0, 1.0]),
        ("b", "near", [1.0, 0.0]),
        ("c", "middling", [1.0, 1.0]),
    ])

    with patch.object(schema_context, "_get_voyage", return_value=fake_voyage), \
         patch.object(schema_context, "get_conn", return_value=conn):
        result = schema_context.get_schema_context("q", top_k=2)

    assert result == "near\n\nmiddling"


def test_get_schema_context_falls_back_to_static_schema_on_empty_retrieval():
    # Issue #118: schema_embeddings existing but EMPTY (schema.sql run, embed_schema.py
    # skipped or failed midway) is not an exception -- the SELECT succeeds with zero
    # rows. Returning "" here means the SQL model generates against no schema at all, and the
    # retry loop feeds it Postgres errors that never mention the real cause. Empty retrieval
    # must degrade to the static fallback exactly like a failed retrieval.
    fake_voyage = MagicMock()
    fake_voyage.embed.return_value = MagicMock(embeddings=[[0.1, 0.2]])
    conn = _fake_conn([])

    with patch.object(schema_context, "_get_voyage", return_value=fake_voyage), \
         patch.object(schema_context, "get_conn", return_value=conn):
        result = schema_context.get_schema_context("How many operators are attackers?")

    assert result == schema_context.STATIC_SCHEMA_FALLBACK


def test_get_schema_context_falls_back_to_static_schema_on_embed_failure():
    with patch.object(schema_context, "_get_voyage", side_effect=RuntimeError("Voyage is down")):
        result = schema_context.get_schema_context("How many operators are attackers?")

    assert result == schema_context.STATIC_SCHEMA_FALLBACK


def test_get_schema_context_falls_back_to_static_schema_on_db_failure():
    fake_voyage = MagicMock()
    fake_voyage.embed.return_value = MagicMock(embeddings=[[0.1, 0.2]])

    with patch.object(schema_context, "_get_voyage", return_value=fake_voyage), \
         patch.object(schema_context, "get_conn", side_effect=RuntimeError("DB is down")):
        result = schema_context.get_schema_context("How many operators are attackers?")

    assert result == schema_context.STATIC_SCHEMA_FALLBACK


def test_retrieve_chunk_ids_returns_ranked_ids_not_content():
    # Issue #17: the retrieval eval needs a primitive that exposes WHICH chunks were
    # retrieved, ranked, so a case can assert "chunk X is in/out of the top-k" directly --
    # get_schema_context alone only returns joined content, with no way to tell which chunk
    # a paragraph came from or where it ranked.
    fake_voyage = MagicMock()
    fake_voyage.embed.return_value = MagicMock(embeddings=[[0.1, 0.2]])
    conn = _fake_conn([
        ("game_notes", "content b", [0.2, 0.1]),
        ("table_round_performance", "content a", [0.1, 0.2]),
    ])

    with patch.object(schema_context, "_get_voyage", return_value=fake_voyage), \
         patch.object(schema_context, "get_conn", return_value=conn):
        result = schema_context.retrieve_chunk_ids("Who's the strongest operator?")

    assert result == ["table_round_performance", "game_notes"]


def test_retrieve_chunk_ids_propagates_failure_instead_of_falling_back():
    # Unlike get_schema_context, this is the low-level primitive the retrieval eval calls
    # directly -- a retrieval eval case needs to see a real failure, not a silently
    # substituted static fallback that would make every case vacuously unscoreable.
    with patch.object(schema_context, "_get_voyage", side_effect=RuntimeError("Voyage is down")):
        try:
            schema_context.retrieve_chunk_ids("How many operators are attackers?")
            assert False, "expected RuntimeError to propagate"
        except RuntimeError:
            pass
