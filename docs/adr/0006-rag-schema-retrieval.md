# ADR-0006: RAG schema retrieval for text-to-SQL (after a deliberately naive baseline)

**Status:** Accepted (retroactive — v1 baseline then Phase 2 upgrade, documented 2026-07-24)

## Context

The historical path turns a question into SQL, which requires giving the model the
schema. v1 deliberately did the naive thing — stuff the entire schema description into
every prompt — to establish a measured baseline before adding any retrieval machinery
(this ordering was the point of the eval-first plan, ADR-0002). The full schema context
is large, mostly irrelevant to any single question, and grows with every table added.

## Decision

Phase 2 replaced prompt-stuffing with retrieval: the schema description is split into
purpose-written chunks (`data/schema_context.py`), embedded once via Voyage AI
(`scripts/embed_schema.py`) into the `schema_embeddings` table (originally pgvector, plain float arrays since ADR-0017), and each question retrieves only its
top-k relevant chunks for the SQL prompt. The naive baseline's score stayed in the
CHANGELOG as the comparison point.

## Consequences

- Prompt size per question is bounded and roughly constant as the schema grows;
  irrelevant tables stop distracting the model.
- The upgrade's effect is *measured*, not assumed — the same eval suite scored both
  versions, which is the project's whole methodology in miniature.
- New/changed schema needs re-chunking and re-embedding — a manual step with no drift
  tripwire yet (known backlog item from the 2026-07-10 architecture review).
- Retrieval introduces its own failure mode (the right chunk not retrieved →
  confidently wrong SQL), which the eval suite is the guard against.
