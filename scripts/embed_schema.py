"""
One-time script: embed schema chunks and store in the schema_embeddings table.
Run once after setting up the DB, or whenever the schema description changes.

The chunk texts themselves live in siege_coach_backend/data/schema_chunks.py (issue #124:
one source of truth shared with STATIC_SCHEMA_FALLBACK) -- edit them there, then re-run this.

Usage: python scripts/embed_schema.py
"""

import os
import psycopg2
import psycopg2.extras
import voyageai
from dotenv import load_dotenv

from siege_coach_backend.data.connection import get_conn
from siege_coach_backend.data.schema_chunks import CHUNKS

load_dotenv()


def main():
    client = voyageai.Client(api_key=os.getenv("VOYAGE_API_KEY"))

    texts = [c["content"] for c in CHUNKS]
    print(f"Embedding {len(texts)} chunks via Voyage AI...")
    result = client.embed(texts, model="voyage-3", input_type="document")
    embeddings = result.embeddings
    dim = len(embeddings[0])
    print(f"Done. Dimension: {dim}")

    conn = get_conn()
    cur = conn.cursor()

    cur.execute(f"""
        CREATE TABLE IF NOT EXISTS schema_embeddings (
            id SERIAL PRIMARY KEY,
            chunk_id TEXT UNIQUE NOT NULL,
            content TEXT NOT NULL,
            embedding DOUBLE PRECISION[]
        )
    """)

    rows = [
        (chunk["id"], chunk["content"], embeddings[i])
        for i, chunk in enumerate(CHUNKS)
    ]
    psycopg2.extras.execute_values(
        cur,
        """
        INSERT INTO schema_embeddings (chunk_id, content, embedding)
        VALUES %s
        ON CONFLICT (chunk_id) DO UPDATE
            SET content = EXCLUDED.content,
                embedding = EXCLUDED.embedding
        """,
        rows,
        template="(%s, %s, %s::double precision[])",
    )

    conn.commit()
    cur.close()
    conn.close()
    print(f"Stored {len(rows)} chunks in schema_embeddings.")


if __name__ == "__main__":
    main()
