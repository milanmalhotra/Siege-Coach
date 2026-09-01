# Architecture Decision Records

Short records of the decisions that shaped this codebase, in the
[Nygard format](https://cognitect.com/blog/2011/11/15/documenting-architecture-decisions):
Context → Decision → Consequences. All ten were written retroactively on 2026-07-24 —
the decisions themselves date from the versions cited inside each record (CHANGELOG.md
is the authority on when things shipped).

New significant decisions get the next number, in the same format, in the same commit
as the change they describe.

| # | Decision |
|---|---|
| [0001](0001-postgres-for-everything.md) | Postgres for everything — pgvector in the app database, no separate vector store |
| [0002](0002-eval-first-development.md) | Eval-first development with a hand-rolled runner |
| [0003](0003-single-door-llm-wrapper.md) | `ask_model()` is the single door to the LLM |
| [0004](0004-llm-for-language-not-computation.md) | The LLM handles language; deterministic code handles computation |
| [0005](0005-never-raise-contract.md) | Never-raise contract at every data boundary |
| [0006](0006-rag-schema-retrieval.md) | RAG schema retrieval for text-to-SQL (after a deliberately naive baseline) |
| [0007](0007-three-intent-router.md) | A three-intent classifier routes every question |
| [0008](0008-idempotent-schema-no-migrations.md) | One idempotent `schema.sql` instead of a migration framework |
| [0009](0009-stateless-backend.md) | Stateless backend — the frontend owns conversation state |
| [0010](0010-local-rec-parsing.md) | Replays are parsed locally via r6-rec-parser, not uploaded |
| [0011](0011-warning-vs-error-in-live-payload.md) | `warning` vs `error` in the live-data answer payload |
| [0012](0012-natural-key-fk-for-rank-tiers.md) | A tier bridge table with a natural-key FK, not a surrogate-id normalization |
| [0013](0013-rebuild-and-swap-for-bulk-normalization.md) | Rebuild-and-swap for bulk normalization, behind a name-preserving view |
| [0014](0014-rank-at-match-time-via-seasonal-history.md) | Rank-at-match-time via r6data's seasonalStats history, resolved post-ingestion |
| [0015](0015-match-replay-endpoint-outside-dispatch.md) | Match replay data bypasses the NL dispatch pipeline |
| [0016](0016-kill-cause-over-loadout-primary.md) | The kill feed reports the parser's per-kill cause, not the loadout primary |
| [0017](0017-in-process-schema-chunk-similarity.md) | Schema-chunk similarity computed in-process, not by pgvector (partially supersedes 0001) |
| [0018](0018-hosted-proxy-with-invite-codes.md) | One hosted proxy holds the vendor keys, gated by invite codes |
| [0019](0019-tauri-desktop-packaging.md) | Desktop packaging — Tauri shell, PyInstaller sidecar, embedded Postgres |
| [0020](0020-first-run-seed-with-example-data.md) | First-run seed ships real GreasyJam data as the Example Data identity |
| [0021](0021-replay-endpoint-carries-shots-and-engagement-facts.md) | The replay endpoint carries per-bullet shots and computed engagement facts |
| [0022](0022-native-replay-frames.md) | Replay frames land on the recording's own ticks, not a fixed grid |
