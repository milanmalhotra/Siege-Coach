# ADR-0008: One idempotent `schema.sql` instead of a migration framework

**Status:** Accepted (retroactive — pattern set at project start, formalized as tables grew, documented 2026-07-24)

## Context

The schema evolves constantly — a dozen tables plus incremental columns added across
many versions. Migration frameworks (Alembic, Flyway) exist to sequence schema changes
across many environments and deployers. This project has exactly one database, one
developer, and no production/staging split.

## Decision

`db/schema.sql` is a single file designed to be **safely re-run in full at any time**:
`CREATE TABLE IF NOT EXISTS` for tables, `ALTER TABLE ... ADD COLUMN IF NOT EXISTS`
for later additions, and the project's one view (`replay_match_player_summary`,
v3.18) via `CREATE OR REPLACE`. Applying "the schema" always means running the whole
file.

## Consequences

- Zero migration tooling to install, version, or debug; a fresh clone and the
  long-lived dev database run the same one command.
- The file reads as the complete current schema (with its history visible in the
  `ADD COLUMN` trail) rather than as a chain of deltas to mentally replay.
- No down-migrations and no rename/type-change story — destructive changes need
  hand-written one-off SQL (e.g. the v3.27 engagement-outcome backfill rode alongside
  as a one-time script, `db/backfill_engagement_outcomes.py`).
- The 2026-07-10 review flagged the missing migrations ledger (§4.5) as the thing to
  revisit *if* this ever grows a second environment; until then the simplicity wins.
