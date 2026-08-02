# ADR-0013: Rebuild-and-swap for bulk normalization, behind a name-preserving view

**Status:** Accepted (2026-08-01)

## Context

`round_performance`'s 19 enum-like TEXT columns (weapons, attachments, gamemode, platform,
skillrank, sides, end-round reason) held **614 MB** of a **1,341 MB** heap — measured, not
estimated — despite each having a fixed vocabulary of 2 to 46 values. Issue #170 proposed replacing
them with SMALLINT foreign keys.

Two constraints made the obvious implementation wrong.

**The prescribed migration could not deliver the saving.** #170 specified a phased migration that
adds `_id` columns alongside the existing TEXT ones and drops nothing, per ADR-0008's
no-down-migration stance. Adding a column alongside cannot reduce storage — it adds 145 MB of ids
while retaining 614 MB of TEXT. Worse, backfilling ids with `UPDATE` writes a new row version for
all 4M rows under MVCC, roughly doubling the heap until vacuumed, and reclaiming that space then
requires `VACUUM FULL` or `pg_repack` — an ACCESS EXCLUSIVE lock plus a full rewrite. The issue's
stated 300-400 MB reduction was unachievable by its own method (it also understated the ceiling:
the real figure is 469 MB of heap).

**The column names are a public interface.** They are documented to the LLM in
`siege_coach_backend/data/schema_chunks.py` and appear throughout `eval/cases.json`. Replacing
`skillrank` with `skillrank_id` would force every LLM-generated query to write joins, degrading
text-to-SQL accuracy on a project whose headline metric is exactly that.

## Decision

**Rebuild rather than update.** Build the normalized table with `CREATE TABLE AS SELECT`, add
constraints and indexes, then swap it in by dropping the old table inside one transaction. No
`UPDATE`, therefore no MVCC bloat, no `VACUUM FULL`, and indexes are built dense. Cost is ~900 MB
of transient disk instead of an in-place rewrite.

**Keep the public name on a view.** The physical table is `round_performance_data`, carrying
`*_id` SMALLINT columns. A view named `round_performance` reproduces the original 34 columns in
their original order by `LEFT JOIN`ing 12 lookup tables. Postgres eliminates a `LEFT JOIN` to a
unique key when the column is not referenced, so a query touching none of these columns plans
identically to before — verified against the real view.

**Verify by fingerprint, not by inspection.** Before and after the swap, capture row count,
numeric aggregates, the full value→count distribution of all 19 columns, and a content hash over
the first 200k rows ordered by id (which catches per-row misalignment that aggregate counts would
miss). The two must be identical. They were.

**Refuse to guess when a value will not resolve.** `rp_weapons` carries a nullable `weapon_id`
linking to the real `weapons` encyclopedia, populated for 60 of 62 values. `Shield` has no
encyclopedia row and `HK417` does not match by name; both are left NULL rather than aliased onto a
near neighbour — the same call as issue #169's Stadium 2020.

This is a carve-out from **ADR-0008**: `schema.sql` remains the single idempotent description of
the *current* schema, but a one-time structural rebuild lives in `scripts/`, is itself idempotent
(it detects an already-migrated database and no-ops), and `schema.sql` is rewritten to describe the
post-rebuild world. ADR-0008's "no migration framework" holds; "no down migrations" does not
survive a rebuild that drops the old table, and this ADR records that.

It also discharges **ADR-0012**'s deferred consequence. #169 attached a natural-key foreign key to
`round_performance.skillrank` precisely to avoid a 4M-row rewrite for a 1.3% return, and said the
surrogate-id swap belonged in #170 as one pass over all 19 columns. That is what happened;
`fk_rp_skillrank` is replaced by `fk_rpd_skillrank` on `skillrank_id`.

## Consequences

- **Result:** 1,673 MB → 840 MB total (heap 1,341 → 622, indexes 331 → 219), a 50% reduction, with
  data proven byte-identical and all four eval suites unchanged.
- **A second view now exists.** `db/CLAUDE.md`'s "exactly one view" rule (which named
  `replay_match_player_summary`) is no longer true, and the new one is far more load-bearing: it is
  the only way anything reads the ranked dump.
- **The view is not writable, so `db/load.py` had to change.** A 19-join view is not
  auto-updatable; `INSERT INTO round_performance` now fails outright. The loader was repointed at
  `round_performance_data` and resolves each value to its lookup id, inserting a genuinely new
  value (a weapon a later CSV introduces) rather than failing on a foreign-key violation or
  dropping it to NULL. Deliberately *not* papered over with an `INSTEAD OF` trigger, which would
  hide the id-resolution requirement rather than surface it. An end-to-end test loads a real
  one-row CSV and reads it back through the view.
- **`CREATE TABLE AS SELECT` does not carry the `BIGSERIAL` default.** The rebuilt table had a
  primary key but no sequence, so the next insert failed on a NOT NULL `id`. `attach_id_sequence()`
  re-creates one positioned past the highest existing id, and is idempotent so a database migrated
  before the fix can be repaired without another rebuild. Worth remembering for any future CTAS
  rebuild: constraints, defaults, indexes, and sequences all have to be re-attached by hand.
- **Grants do not survive the swap.** The agent role's `SELECT` lived on the dropped table;
  `db/setup_agent_role.py` must be re-run after the rebuild. The upside is that
  `round_performance_data` is deliberately left ungranted, so LLM-generated SQL cannot reach the
  surrogate keys at all — a tighter boundary than before.
- **Query plans gained joins.** Elimination handles the unreferenced case, but a query grouping by
  several of these columns now hash-joins several lookups. The tables are 2-62 rows, so the cost is
  negligible, but it is not zero and plans are harder to read.
- **A new value now requires a lookup insert.** Previously any string could be stored. This is the
  intended integrity gain, and it will surface as a foreign-key violation at load time rather than
  as an unjoinable value discovered months later — the failure mode issue #169 spent a version
  cleaning up.
