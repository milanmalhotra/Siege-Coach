"""get_schema_context()'s RAG retrieval + static fallback (issue #80: the RAG path had no
error handling, so a Voyage outage or missing VOYAGE_API_KEY took down the historical
text-to-SQL path entirely)."""
from unittest.mock import MagicMock, patch

import siege_coach_backend.data.schema_context as schema_context


def _fake_conn(rows):
    cursor = MagicMock()
    cursor.fetchall.return_value = rows
    conn = MagicMock()
    conn.cursor.return_value = cursor
    return conn


def test_get_schema_context_returns_joined_chunks_on_success():
    fake_voyage = MagicMock()
    fake_voyage.embed.return_value = MagicMock(embeddings=[[0.1, 0.2]])
    conn = _fake_conn([("chunk one",), ("chunk two",)])

    with patch.object(schema_context, "_get_voyage", return_value=fake_voyage), \
         patch.object(schema_context, "get_conn", return_value=conn):
        result = schema_context.get_schema_context("How many operators are attackers?")

    assert result == "chunk one\n\nchunk two"


def test_get_schema_context_falls_back_to_static_schema_on_empty_retrieval():
    # Issue #118: schema_embeddings existing but EMPTY (schema.sql run, embed_schema.py
    # skipped or failed midway) is not an exception -- the pgvector query succeeds with zero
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
