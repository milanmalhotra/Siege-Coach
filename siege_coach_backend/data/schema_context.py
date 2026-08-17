"""
Builds the schema context injected into the prompt.
v1: returned the full schema as a static string (prompt-stuffing baseline).
v2: embeds the question via Voyage AI and retrieves the top-k relevant schema chunks.
"""

import logging
import math
import os
import voyageai
from dotenv import load_dotenv

from siege_coach_backend.clients import proxy_client
from siege_coach_backend.data.connection import get_conn
from siege_coach_backend.data.schema_chunks import CHUNKS

load_dotenv()

logger = logging.getLogger(__name__)

_voyage_client = None

# v1's prompt-stuffing baseline, kept as a fallback for when the RAG retrieval path fails
# (missing VOYAGE_API_KEY, Voyage outage, schema_embeddings query failure) or retrieves nothing
# (issue #118). Derived from the SAME chunk list embed_schema.py embeds (issue #124) -- it
# was previously a hand-maintained parallel copy whose "keep both in sync" comment was the
# only enforcement, and it drifted: a Voyage outage silently dropped the weapon-type format
# warnings and enum values the chunks had gained, regressing the SQL path to v1-era errors.
STATIC_SCHEMA_FALLBACK = (
    "Database: siege_coach (PostgreSQL)\n\n"
    + "\n\n".join(chunk["content"] for chunk in CHUNKS)
)


def _get_voyage():
    global _voyage_client
    if _voyage_client is None:
        _voyage_client = voyageai.Client(api_key=os.getenv("VOYAGE_API_KEY"))
    return _voyage_client


# top_k was 4 while CHUNKS held 10 entries. Issue #151 split win_rate_calculation into a
# player-row-grain chunk and a side/round-grain chunk, taking CHUNKS to 11 without changing
# top_k -- so slot pressure rose by construction, and the two new win-rate chunks began
# displacing chunks that were doing real work. Measured fallout: "Who's the strongest operator?"
# pushed table_round_performance (the only chunk listing this table's columns) to rank 5, after
# which the LLM invented column names and the query failed outright; "...for Secure Area mode?"
# pushed game_notes (which lists the gamemode values) to rank 5 and the LLM guessed
# 'SecureArea' instead of 'SECURE_AREA', returning 0. In both cases the needed chunk sat at rank
# exactly 5, so 5 is the smallest value that fixes them. Tuning parameter, not an architecture
# change -- no ADR.
# NOTE: issue #169 (rank_tiers bridge) added a twelfth chunk without re-measuring retrieval,
# so headroom is already negative -- 12 chunks at top_k=5, one slot further underwater than
# this comment used to claim. Re-measure retrieval ranks when touching CHUNKS, don't assume.
# Issue #17's retrieval eval (eval/retrieval_cases.json) now catches an eviction directly
# instead of via mysterious downstream SQL failures.
def _embed_query(question: str) -> list:
    if proxy_client.enabled():
        body = proxy_client.post("/v1/embed", {"texts": [question], "input_type": "query"})
        return body["embeddings"][0]
    result = _get_voyage().embed([question], model="voyage-3", input_type="query")
    return result.embeddings[0]


def _cosine(a: list, b: list) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(x * x for x in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


def _retrieve(question: str, top_k: int) -> list:
    """Embed the question and return the top-k (chunk_id, content) pairs from
    schema_embeddings, ranked nearest-first by cosine similarity. Similarity is computed
    in-process over every stored row (a dozen 1024-dim vectors, well under a millisecond),
    so the DB needs no vector extension. No error handling -- callers decide whether a
    failure should raise (retrieve_chunk_ids, for eval use) or fall back
    (get_schema_context, for the production SQL-generation path)."""
    q_vec = _embed_query(question)

    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute("SELECT chunk_id, content, embedding FROM schema_embeddings")
        rows = cur.fetchall()
    finally:
        conn.close()

    scored = sorted(
        ((_cosine(q_vec, emb), chunk_id, content) for chunk_id, content, emb in rows),
        key=lambda t: t[0], reverse=True,
    )
    return [(chunk_id, content) for _, chunk_id, content in scored[:top_k]]


def retrieve_chunk_ids(question: str, top_k: int = 5) -> list:
    """Embed the question and return the ranked list of chunk_ids retrieved from
    schema_embeddings, without joining content. Issue #17: the lower-level primitive a
    retrieval-quality eval calls directly, to assert which chunks were retrieved for a
    question before the SQL-generation step runs at all. Unlike get_schema_context, this
    does not fall back on failure -- a broken retrieval must surface as an error, not a
    silently-passing eval case."""
    return [row[0] for row in _retrieve(question, top_k)]


def get_schema_context(question: str, top_k: int = 5) -> str:
    """Embed the question and retrieve the top-k most relevant schema chunks. Falls back to
    STATIC_SCHEMA_FALLBACK (full prompt-stuffing, no retrieval) if the Voyage embed call or the
    schema_embeddings query fails, OR if the query succeeds but returns zero chunks (issue #118:
    schema_embeddings created but never populated) -- so a Voyage outage or an unseeded table
    degrades the historical path rather than crashing or blanking it."""
    try:
        chunks = [row[1] for row in _retrieve(question, top_k)]

        # Issue #118: an existing-but-empty schema_embeddings table (schema.sql run,
        # embed_schema.py never run or failed midway) is not an exception -- the query
        # succeeds with zero rows. Without this guard the SQL model generates against an
        # empty schema prompt and the retry loop's Postgres errors never mention the cause.
        if not chunks:
            logger.warning(
                "get_schema_context: schema_embeddings returned no chunks (table empty? "
                "run scripts/embed_schema.py) -- falling back to static schema"
            )
            return STATIC_SCHEMA_FALLBACK

        return "\n\n".join(chunks)
    except Exception:
        logger.exception("get_schema_context: RAG retrieval failed, falling back to static schema")
        return STATIC_SCHEMA_FALLBACK
