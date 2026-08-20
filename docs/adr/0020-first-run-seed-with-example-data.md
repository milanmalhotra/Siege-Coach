# ADR-0020: First-run seed ships real GreasyJam data as the Example Data identity

**Status:** Accepted (2026-08-19)

## Context

A fresh desktop install has an empty database: no ranked sample for the historical path, no
schema embeddings for retrieval, and nothing for a tester without their own replays to look
at. The welcome screen offers "Try it with example data", which acts as if GreasyJam (the
author's own account) is signed in.

## Decision

`db/build_seed_dump.py` snapshots the dev database (reference tables, the 4M-row ranked
sample, `schema_embeddings`, and GreasyJam's 39 ingested replay matches) as per-table
zstd-compressed COPY streams in one 74.7 MB tar; `seed_restore.py` restores it in the
background on first run while the welcome screen shows progress. Every stream names its
columns and the manifest records that list, so the restore never depends on the building
database's physical column order matching the restoring one's; the manifest's `format` is
checked on load and an older seed is refused rather than loaded positionally. Per-machine runtime state
(`live_stats_cache`, `live_api_usage`, `rank_lookup_failures`) is excluded. Example Data mode
is then purely a frontend profile (`{gamertag: 'GreasyJam', example: true}`); no backend
mode exists.

The shipped replay data is not anonymized. It is the same match history anyone can pull from
r6data by gamertag, plus positional data derived from the author's own local replay files; the
teammate and opponent gamertags in it are visible in-game to anyone who played those matches.

## Consequences

- A tester reaches a fully working app (historical, replay and live paths) in about a minute,
  before entering anything.
- Per-table COPY text is version-independent and needs no pg_dump/pg_restore, which the
  embedded Postgres build does not ship.
- Naming the columns costs a manifest that is bigger and a format that must be bumped when the
  writer changes, in exchange for the restore being independent of column order. Format 1 did
  not name them: a dev database whose columns sit in `ALTER TABLE` history order rather than
  `schema.sql` order shipped `replay_matches` and `round_performance_data` shifted by a column
  in v3.65, which read as "no match history found" and as scrambled historical joins.
- The seeded replay rows carry the parser version they were built with, so a tester's own
  ingestion never re-processes or collides with them (folders are keyed by match id).
- The load suspends foreign-key checks so table order does not matter, then re-checks every
  key and row count before committing (about 6 seconds against the 4M-row table, on a restore
  that already takes a minute). It catches a snapshot whose rows point at missing lookups, not
  a shift between columns that share a type and carry no key.
- A release carrying a newer seed restores over the old one, keyed on the manifest's
  `created_at` recorded in `seed_state`. That TRUNCATEs the replay tables, so a tester's own
  ingested matches go with it; the app posts `/api/reingest` afterwards to rebuild them from
  the `.rec` files, which the restore cannot touch.
- Accepted downside: the seed goes stale as the dev database grows and must be rebuilt per
  release; the author's match history is public by construction in every install; and a
  re-seed costs the tester an ingestion wait, with nothing recoverable for one whose replay
  folder has since gone away.
