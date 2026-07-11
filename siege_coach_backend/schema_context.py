"""
Builds the schema context injected into the prompt.
v1: returned the full schema as a static string (prompt-stuffing baseline).
v2: embeds the question via Voyage AI and retrieves the top-k relevant schema chunks.
"""

import os
import voyageai
from dotenv import load_dotenv

from siege_coach_backend.data.connection import get_conn

load_dotenv()

_voyage_client = None


def _get_voyage():
    global _voyage_client
    if _voyage_client is None:
        _voyage_client = voyageai.Client(api_key=os.getenv("VOYAGE_API_KEY"))
    return _voyage_client


def get_schema_context(question: str, top_k: int = 4) -> str:
    """Embed the question and retrieve the top-k most relevant schema chunks."""
    client = _get_voyage()
    result = client.embed([question], model="voyage-3", input_type="query")
    q_vec = result.embeddings[0]

    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute(
            """
            SELECT content
            FROM schema_embeddings
            ORDER BY embedding <=> %s::vector
            LIMIT %s
            """,
            (q_vec, top_k),
        )
        chunks = [row[0] for row in cur.fetchall()]
    finally:
        conn.close()

    return "\n\n".join(chunks)
