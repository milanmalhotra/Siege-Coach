# ADR-0012: A tier bridge table with a natural-key foreign key, not a surrogate-id normalization

**Status:** Accepted (2026-08-01)

## Context

`round_performance.skillrank` and `ranks.name` describe rank at two different granularities, from
two different sources. `ranks` is r6data's catalog of rank **divisions** — `Gold 3`, with an MMR
band, one row per division per rank-system version (21 in v1–v3, 37 in v6, which added Emerald and
took Gold to five divisions). `skillrank` comes from the Season 5 ranked dump, which recorded only
the bare **tier** — `Gold`. The division was never in the source data and cannot be recovered by
parsing.

`docs/schema.md` described these as "matched by string, not enforced foreign keys," implying the
join would work if attempted. It could not. Five of seven tiers (3,343,919 of 4,000,000 rows) had
no exact match against `ranks.name` at all, and the two that appeared to match were worse than a
clean miss: `Unranked` matches six `ranks` rows (one per version) and `Diamond` four, so the join
silently fans those rows out. It was unusable for 100% of the table.

The obvious fix — normalize `skillrank` into a `SMALLINT` foreign key to a lookup table — is also
the direction issue #170 proposes for this and 18 other enum-like TEXT columns. Measured against
the live table, doing it for `skillrank` alone would save 18 MB of a 1,341 MB heap (1.3%), and only
if the TEXT column were dropped *and* the table repacked. Adding an `_id` column alongside and
dropping nothing — which is what ADR-0008's no-down-migration stance and #170's own stated plan
prescribe — is storage-**negative**: 26 MB of retained TEXT plus 7.8 MB of new id column. The
backfill would also rewrite all 4M row versions, roughly doubling the heap until vacuumed, against
a table that `pg_stat_user_tables` shows has never been vacuumed.

## Decision

Introduce `rank_tiers` as the shared entity both sides reference, and point
`round_performance.skillrank` at it with a foreign key on the **existing TEXT column**, referencing
the unique natural key:

```sql
ALTER TABLE round_performance
    ADD CONSTRAINT fk_rp_skillrank FOREIGN KEY (skillrank) REFERENCES rank_tiers(name);
```

`ranks` divisions additionally carry a conventional surrogate `tier_id` FK to the same table.
`rank_tiers` is derived from `ranks` rather than hardcoded, so a future rank-system version that
adds a tier is picked up automatically; `sort_order` comes from each tier's lowest `min_mmr`, which
sorts Emerald between Platinum and Diamond without special-casing.

Postgres permits a foreign key against any `UNIQUE` column, so this yields full referential
integrity and a verified 1:1 join across all 4,000,000 rows with no data migration — the constraint
validates in a single scan and rewrites nothing.

The surrogate-id swap is explicitly deferred to #170, to be done once across all 19 enum-like
columns together with a drop-and-repack phase, rather than rewriting a 4M-row table twice.

## Consequences

- **The two references to `rank_tiers` are asymmetric.** `ranks.tier_id` is an integer FK to the
  primary key; `round_performance.skillrank` is a TEXT FK to the natural key. This is a genuine
  modeling wart and will look inconsistent to anyone reading the schema cold. It is the accepted
  cost of not rewriting 4M rows for a 1.3% storage return.
- **Renaming a tier becomes a wider operation.** With a surrogate key, renaming `Champion` touches
  one row. With the natural-key FK it requires `ON UPDATE CASCADE` (not currently declared) or a
  coordinated update. Rank tier names have been stable across six rank-system versions, so this is
  judged low risk — but it is a real constraint that did not exist before.
- **Ingestion into `round_performance` can now fail** where it previously accepted anything. A
  ranked dump containing a tier absent from `rank_tiers` will raise a `ForeignKeyViolation` rather
  than silently storing an unjoinable value. That is the intended behavior, and the failure is loud
  rather than latent, but it is a new failure mode for `db/load.py`.
- **`schema.sql` gained a guarded constraint.** The FK can only be attached once `rank_tiers` is
  populated, so it lives in a `DO` block conditioned on the table being non-empty and every
  `skillrank` value matching. This keeps `schema.sql` safe to run against an unseeded database, at
  the cost of the constraint appearing only on a second run — the same pattern the file already
  uses for `ranks_name_version_key`. `scripts/backfill_rank_tiers.py` does both passes in order.
- **#170's estimate needs revising.** The measurements behind this decision show its stated
  300-400 MB reduction is unachievable via its own proposed add-alongside approach. Recorded on
  that issue.
