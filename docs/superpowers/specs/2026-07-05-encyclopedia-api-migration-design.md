# Encyclopedia Data Migration to r6data API — Design Spec

**Date:** 2026-07-05
**Status:** Shipped in v3.21 (brainstormed with user; Approach A chosen from three candidates)
**Branch:** `ground-truth-audit` (carries over from the audit session that surfaced this)

## Problem

The five encyclopedia tables (`operators`, `weapons`, `maps`, `ranks`, `seasons`,
`operator_weapons`) are loaded once from static CSVs in `r6 encyclopedia/`, sourced from a
Kaggle dataset (itself built from the r6data API at some point in the past). That snapshot is
stale: live r6data queries during this session found 28 maps vs. the CSV's 27 (missing
"Calypso Casino") and 43 seasons vs. 42, and the game's actual balance/roster values move with
every patch while the CSV never does.

The ground-truth audit (this session, before this spec) also found a real accuracy bug rooted in
the `maps` table: 752,714 of 4,000,000 `round_performance` rows (18.8%) have `map_id IS NULL`
and are silently excluded from every map-joined historical query, because three raw ranked-dump
map codes never match any encyclopedia map safename:

| Raw code (ranked dump) | Row count | Encyclopedia mismatch |
|---|---|---|
| `FAVELAS` | 247,070 | CSV/API both have singular **"Favela"** |
| `PLANE` | 253,397 | CSV/API both have **"Presidential Plane"** — normalize-and-strip doesn't bridge the words |
| `BARTLETT_U.` | 252,247 | Not in the CSV or the live API at all — Bartlett University is retired |

Switching the encyclopedia's data source to r6data's live API does not, by itself, fix this —
confirmed live: r6data's `/api/maps` still returns "Favela" (singular) and "Presidential Plane",
and has no Bartlett University entry (it can't; the map isn't in the current game). The naming
mismatch needs its own fix regardless of where the encyclopedia data comes from, and Bartlett
University needs a hand-maintained entry regardless of any live source, since no live source will
ever return it.

## Decision

**Approach A — API-backed loader script, same Postgres schema**, with the map-alias fix folded
into the same piece of work (same loader code, same tables, touched once). Rejected
alternatives:

- **B — hybrid with CSV fallback on API failure.** Added resilience for a low-probability
  failure mode on a script the user runs manually and can just retry; not worth the complexity.
- **C — live pass-through, no local storage.** Would require rearchitecting the `historical`
  intent's SQL-generation path (it can't generate SQL against a REST endpoint) for data that
  barely changes. Rejected outright.

Confirmed live against the real API during this session:
- `GET /api/operators`, `/api/weapons`, `/api/maps`, `/api/seasons` all return full lists with no
  pagination, matching the CSV's field set (including `weapons[].operators`, a semicolon-joined
  list identical in shape to the CSV — the `operator_weapons` junction is fully reproducible).
- `GET /api/ranks` requires an explicit `version` param (`v1`-`v6`); the CSV had all versions in
  one file, so the API loader needs 6 calls instead of 1.
- A `name` query filter does **substring** matching, not exact match (`name=Ash` also returned
  Clash, because "ash" is a substring of "Clash") — the loader must fetch the full unfiltered
  list and never rely on the API's own filter for correctness.

## Design

### 1. New script: `db/load_encyclopedia_from_api.py`

Parallel to `db/load.py`, not a replacement — `db/load.py` keeps loading the ranked-dump CSVs
(that data source isn't changing; see GitHub issue #19 for the separate, unresolved question of
population-level historical data). Same five target tables, same column mappings already used by
`load.py`'s `load_operators` / `load_weapons_and_junction` / `load_maps` / `load_ranks` /
`load_seasons` — only the data source changes from CSV rows to API JSON.

- `_r6_get(path, params=None)` — thin GET wrapper mirroring `agent/live_client.py`'s
  `_request()`: same `api-key` header pattern, same timeout/error conventions (raise on
  non-2xx). Lives in the new script, not `live_client.py`, since that module is scoped to
  player-stat endpoints and this is catalog/reference data — different concern, same auth
  pattern.
- `load_ranks_from_api` calls `/api/ranks?version=v{1..6}` six times and unions the results,
  since the CSV's single `version` column spanned all six in one file.
- Every loader fetches the **full unfiltered list** per endpoint (no `name=`/`type=` query
  params) — the substring-match quirk found above makes server-side filtering unsafe for
  anything except pulling one already-known record.

### 2. Upsert semantics (all five loaders)

Today's CSV loaders use `ON CONFLICT (natural key) DO NOTHING` — correct for a one-time
historical load that never repeats. This script's entire purpose is picking up changes on
refresh (a balance patch, a new operator, a renamed map), so every insert becomes
`ON CONFLICT (natural key) DO UPDATE SET <every non-key column> = EXCLUDED.<column>`. The
natural key (`safename` for operators/maps, `name` for weapons, `code` for seasons) must stay
the conflict target so existing row `id`s never change — `round_performance.map_id` /
`operator_id` foreign keys depend on those ids staying stable across refreshes.

### 3. Map alias table (`db/load.py`, `resolve_map()`)

A small hardcoded dict, checked before the existing `normalize_name()` lookup fails:

```python
MAP_ALIASES = {
    "FAVELAS": "favela",
    "PLANE": "presidentialplane",
}
```

Keyed on the *raw* ranked-dump code (pre-normalization) rather than trying to make
`normalize_name()` itself smarter — these are one-off vocabulary mismatches (plural vs.
singular, abbreviated vs. full name), not a normalization rule that generalizes.

### 4. Bartlett University override

One hand-written row inserted directly into `maps` by the new script (not sourced from any API
or CSV, since neither has it): name "Bartlett University", `safename` normalized the same way
(`bartlettuniversity`), with location/release-date/playlists filled in from public knowledge of
the map. `resolve_map()`'s `MAP_ALIASES` gets a third entry: `"BARTLETT_U.": "bartlettuniversity"`.

### 5. Backfill migration for already-loaded data

Steps 3–4 fix future loads only. The 752,714 rows already sitting in `round_performance` with
`map_id IS NULL` need a one-time backfill after the `maps` table is corrected:

```sql
UPDATE round_performance SET map_id = (SELECT id FROM maps WHERE safename = 'favela')
  WHERE map_id IS NULL AND mapname_raw = 'FAVELAS';
UPDATE round_performance SET map_id = (SELECT id FROM maps WHERE safename = 'presidentialplane')
  WHERE map_id IS NULL AND mapname_raw = 'PLANE';
UPDATE round_performance SET map_id = (SELECT id FROM maps WHERE safename = 'bartlettuniversity')
  WHERE map_id IS NULL AND mapname_raw = 'BARTLETT_U.';
```

This is possible because `round_performance` already stores `mapname_raw` alongside `map_id`
(from `load.py`'s existing schema) — the original raw code survives even when the FK lookup
failed at load time.

### 6. Data flow — unchanged for the `historical` intent

`schema_context.py`'s RAG retrieval, `ask_model()`'s SQL generation, and the SQL execution path
need zero changes. Only how the five encyclopedia tables get populated changes; they remain
ordinary local Postgres tables queried the same way afterward.

### 7. Error handling

The whole encyclopedia refresh runs as one atomic transaction, matching `db/load.py`'s existing
`main()` pattern: if any endpoint call fails partway through (network error, auth failure, an
unexpected schema change in the API response), roll back entirely and leave the existing tables
untouched rather than partially refreshing. The script is run manually and re-tried by hand, so
no retry/backoff logic is needed beyond that.

### 8. Testing

- Unit tests for `_r6_get`, each loader's field mapping, the upsert-preserves-id behavior, and
  `resolve_map()`'s alias table (including the Bartlett University case).
- Manual verification run: execute the script against the real API once, confirm row counts
  (28 maps, 43 seasons at time of writing — expect these to keep moving), confirm the backfill
  UPDATEs bring `round_performance`'s `NULL map_id` count from 752,714 to 0.
- **Ground-truth audit resumption:** the 16 encyclopedia-only historical eval cases, and any of
  the 29 ranked-dump cases whose expected values depend on operator/weapon/map reference counts
  (`op_assault_rifle_user_count`, `weapon_used_by_most_operators`, `multi_join_lmg_kills`, and
  the newly-fixed `map_highest_attacker_winrate`), need `--seed` re-run against the corrected
  data once this ships. Scores may shift from today's 49/49 — that's a correction surfacing
  previously-wrong ground truth, not a regression, and should be recorded as such in
  CHANGELOG.md per house rules.

## Out of scope (stated deliberately)

- Replacing or supplementing the 2017 ranked-dump population data — tracked separately as
  GitHub issue #19 (personal historical dataset from `.rec` files), its own brainstorm.
- Scheduling automatic refreshes. This is a manual, on-demand script; if periodic refresh is
  wanted later, that's a separate small addition (e.g. a cron-triggered call), not part of this
  work.
- Any change to `live_client.py` or the player-scoped live-stats path — this work touches only
  the encyclopedia/catalog side of r6data, a data source that path doesn't use.

## Error handling summary

| Case | Behavior |
|------|----------|
| Any API call fails mid-refresh | Roll back the whole transaction; existing tables untouched |
| A raw ranked-dump map code has no encyclopedia match after alias lookup | `map_id` stays `NULL`, row still loads (matches existing behavior for genuinely unknown codes) |
| API's `name`/`type` filters used for anything beyond a known single-record lookup | Not used — loaders always fetch the full list and match client-side |
| Refresh re-run when nothing changed upstream | No-op in effect: `DO UPDATE SET` writes the same values back, ids unchanged |
