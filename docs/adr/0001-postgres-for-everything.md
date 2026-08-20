# ADR-0001: Postgres for everything — pgvector in the app database, no separate vector store

**Status:** Accepted (retroactive — decided at project start / Phase 2, documented 2026-07-24). The pgvector clause is superseded by [ADR-0017](0017-in-process-schema-chunk-similarity.md) (2026-08-17); "one Postgres, no separate vector store" still holds.

## Context

The project needs a relational store for the ~20 GB Season 5 ranked dump, the
encyclopedia tables, live-API caching, and replay-derived stats — and, from Phase 2 on,
vector similarity search over embedded schema chunks for the text-to-SQL RAG step. The
fashionable default is a dedicated vector database (Pinecone, Chroma, Qdrant) next to
the relational one.

## Decision

One local PostgreSQL instance holds everything. Vector search uses the pgvector
extension in the same database (`schema_embeddings` table); there is no second data
system of any kind.

## Consequences

- One connection string, one backup story, one thing to run locally. For a
  single-user local tool, a second data system would be pure operational overhead.
- Schema chunks and the schema they describe live in the same database — no
  cross-system consistency problem.
- pgvector's exact/IVF search is far more capability than a few dozen schema chunks
  need; scale is a non-issue by design.
- Trade-off accepted: no managed-vector-DB conveniences (hosted scaling, hybrid
  search APIs). Irrelevant at this scale, and Postgres was already the user's
  strongest tool — learning compounds instead of fragmenting.
