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
background on first run while the welcome screen shows progress. Per-machine runtime state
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
- The seeded replay rows carry the parser version they were built with, so a tester's own
  ingestion never re-processes or collides with them (folders are keyed by match id).
- Accepted downside: the seed goes stale as the dev database grows and must be rebuilt per
  release; and the author's match history is public by construction in every install.
