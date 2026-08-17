# ADR-0017: Schema-chunk similarity computed in-process, not by pgvector

**Status:** Accepted (2026-08-17). Partially supersedes ADR-0001: Postgres still holds
everything, including the embeddings, but the vector extension is no longer used.

## Context

Siege Coach is being packaged as an installable Windows application that runs an embedded
Postgres from portable binaries on the user's PC (epic #229). pgvector has no official Windows
build; shipping it means compiling the extension per Postgres version and per release. The
only vector workload is `schema_embeddings`: twelve 1024-dim Voyage vectors, one nearest-k
query per historical question. ADR-0001 already noted that pgvector was "far more capability
than a few dozen schema chunks need".

## Decision

`schema_embeddings.embedding` is a plain `DOUBLE PRECISION[]` column. `schema_context.py`
selects every row and ranks by cosine similarity in Python, then takes the top-k. `schema.sql`
no longer creates the `vector` extension and converts a pre-existing `vector(1024)` column in
place. `scripts/embed_schema.py` writes plain arrays. Nothing about what is stored, where, or
how it is refreshed changes.

## Consequences

- Embedded Postgres can be stock EDB binaries with no extension build step. The dev database
  no longer needs pgvector installed either.
- The retrieval eval (`eval/run_retrieval_eval.py`) returned identical top-5 rankings on all
  13 cases before and after the swap.
- Accepted downside: every retrieval reads all rows and computes similarity in the app
  process. At twelve rows this is well under a millisecond and needs no index; if the chunk
  count ever grew into the thousands this decision should be revisited, and ADR-0001's
  reasoning for pgvector would apply again.
- ADR-0001's "no separate vector store" holds unchanged; only its "pgvector" clause is
  superseded.
