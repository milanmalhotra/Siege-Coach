# Siege Coach — Database Schema

Source of truth: `db/schema.sql`. This diagram is documentation, not generated from the DDL —
if you change the schema, update this file in the same commit.

Split into three diagrams matching `schema.sql`'s own sections (encyclopedia + historical
dataset, live API integration, replay ingestion) rather than one combined diagram — a single
12-entity diagram is what produced the unreadable, overlapping draw.io attempt this file
replaces.

## 1. Encyclopedia + historical dataset (Phase 0–1)

`operators`/`weapons`/`maps`/`ranks`/`seasons` are small reference tables, loaded from r6data's
live catalog by `db/load_encyclopedia_from_api.py` (which superseded the stale Kaggle CSV
snapshot `db/load.py` still carries). That catalog lags the live game and is not always right, so
the loader also carries ubisoft.com-sourced corrections, each dropped automatically once r6data
catches up: `PENDING_OPERATOR_ROWS`, `PENDING_WEAPON_ROWS` and `PENDING_SEASON_ROWS` for rows the
catalog has never published, `PENDING_OPERATOR_WEAPONS` for `operator_weapons` pairs it fails to
produce, and `WEAPON_NAME_CORRECTIONS` for names it spells wrong. `rank_tiers` is derived from
`ranks` by the same loader.

The `operator_weapons` pairs matter more than their size suggests: the junction is built from each
weapon's `operators` field, so a gun r6data has never heard of contributes no pairs at all. That is
why Solid Snake had none — r6data lists him on no weapon, and two of his three guns were absent
from `weapons` entirely. Ballistic shields (Blitz, Clash, Fuze, Montagne) are deliberately absent:
no source models them as weapons, so those four carry fewer pairs than their loadouts suggest.
`round_performance` is the Season 5 ranked dump — one row per player per round, ~20 GB
across 22 files (only 1 loaded by default). `operator_abilities` is scraped from ubisoft.com's
public per-operator pages by `db/load_operator_abilities.py`, not r6data — one row per operator
with a published Unique Ability section. The three `Recruit` rows and Y9S2's `Sentry`/`Striker`
(Recruit's replacements) have no row: all three pick from selectable secondary gadgets rather
than carrying one signature ability. `icon_filename` names a file downloaded alongside it into
`siege_coach_frontend/resources/abilities/`.

`operator_gadgets` is scraped from the same pages by `db/load_operator_gadgets.py`, and covers
both the `Gadget` and `Unique Ability` loadout categories — several rows per operator, so its
key is `(operator_id, gadget_name)`. It overlaps `operator_abilities` deliberately rather than
replacing it: `operator_abilities` answers "what is THIS operator's ability" and keys its icons
by operator, while `operator_gadgets` backs the match-detail kill feed, which starts from an
item name with no operator attached (r6-rec-parser's per-kill `cause`) and so needs icons keyed
by item. Ability items are included for that reason — the parser draws no gadget/ability
distinction. `icon_filename` is shared by every operator carrying the same item and lands in
`siege_coach_frontend/resources/gadgets/` (90 files); it is the item name with non-alphanumerics
stripped after NFD accent decomposition, matching `src/utils/iconNames.js` so the frontend
resolves a cause name to a file with no lookup table.

```mermaid
erDiagram
    operators ||--o{ operator_weapons : has
    weapons ||--o{ operator_weapons : has
    operators ||--o{ round_performance_data : "played as"
    operators ||--o| operator_abilities : has
    operators ||--o{ operator_gadgets : carries
    maps ||--o{ round_performance_data : "played on"
    rank_tiers ||--o{ round_performance_data : "ranked at"
    rank_tiers ||--o{ ranks : "divided into"
    rp_weapons ||--o{ round_performance_data : "primary/secondary"
    weapons ||--o| rp_weapons : "catalogued as"

    operators {
        int id PK
        text name
        text safename UK
        text realname
        text birthplace
        int age
        text date_of_birth
        text season_introduced
        int health "1 low - 3 high"
        int speed "1 slow - 3 fast"
        text unit
        text country_code
        text_array roles
        text side "attacker or defender"
    }

    weapons {
        int id PK
        text name UK
        text type
        int damage
        int fire_rate
        int ammo
        int max_ammo
        int difficulty
        text scopes
        text barrels
        text grips
    }

    operator_weapons {
        int operator_id PK "composite PK with weapon_id, also FK to operators"
        int weapon_id PK "composite PK with operator_id, also FK to weapons"
    }

    operator_abilities {
        int operator_id PK "also FK to operators"
        text ability_name
        text icon_filename "basename under resources/abilities/"
        text source_url "the ubisoft.com page scraped"
        timestamptz scraped_at
    }

    operator_gadgets {
        int operator_id PK "composite PK with gadget_name, also FK to operators"
        text gadget_name PK "composite PK with operator_id"
        text icon_filename "basename under resources/gadgets/, shared across operators"
        text source_url "the ubisoft.com page scraped"
        timestamptz scraped_at
    }

    maps {
        int id PK
        text name
        text safename UK
        text location
        text release_date
        text playlists
        text map_reworked
    }

    rank_tiers {
        int id PK
        text name UK "Copper..Champion + Unranked"
        int sort_order "ascending skill"
    }

    ranks {
        int id PK
        text name "a division, e.g. Gold 3"
        int min_mmr
        int max_mmr
        text version
        int tier_id FK
    }

    seasons {
        int id PK
        text name
        text map
        text description
        text code UK
        date start_date
    }

    round_performance_data {
        bigint id PK
        int dateid
        text mapname_raw "e.g. CLUB_HOUSE"
        int map_id FK
        bigint matchid
        int roundnumber
        text objectivelocation
        int roundduration "seconds"
        int clearancelevel
        int team
        boolean haswon
        text operator_raw "e.g. SWAT-CASTLE"
        int operator_id FK
        int nbkills
        boolean isdead
        smallint platform_id FK
        smallint gamemode_id FK
        smallint winrole_id FK
        smallint role_id FK
        smallint endroundreason_id FK
        smallint skillrank_id FK
        smallint primaryweapon_id FK
        smallint primaryweapontype_id FK
        smallint primarysight_id FK
        smallint primarygrip_id FK
        smallint primaryunderbarrel_id FK
        smallint primarybarrel_id FK
        smallint secondaryweapon_id FK
        smallint secondaryweapontype_id FK
        smallint secondarysight_id FK
        smallint secondarygrip_id FK
        smallint secondaryunderbarrel_id FK
        smallint secondarybarrel_id FK
        smallint secondarygadget_id FK
    }

    rp_weapons {
        smallint id PK
        text name UK
        int weapon_id FK "nullable link to the weapons encyclopedia"
    }

    loaded_ranked_files {
        text filename PK
        int row_count
        timestamptz loaded_at
    }
```

### `round_performance` is a view; `round_performance_data` is the table (issue #170)

Every query in this codebase, and every LLM-generated query, reads **`round_performance`** — a view
that presents the original 34 columns exactly as they were before v3.52. Nothing needs to know the
storage changed.

Underneath, `round_performance_data` stores the 19 enum-like columns as `SMALLINT` foreign keys
into 12 small lookup tables (`rp_weapons`, `rp_sights`, `rp_barrels`, `rp_sides`,
`rp_end_round_reasons`, …, plus `rank_tiers` from #169). Primary/secondary pairs share a lookup
where they share a domain — barrels overlap in 7 of 8 values, sights 5 of 7, `winrole`/`role` are
identical.

As TEXT those columns were 614 MB of a 1,341 MB heap. The rebuild took the table from **1,673 MB to
840 MB total** (heap 1,341 → 622, indexes 331 → 219) with data proven byte-identical.

Three things worth knowing before touching this:

- **The view exists to protect the column names.** They are documented to the LLM in
  `schema_chunks.py` and queried by name throughout `eval/cases.json`. Postgres eliminates a
  `LEFT JOIN` to a unique key when the column isn't referenced, so a query touching none of them
  plans exactly as it did before — there is no cost to the indirection.
- **The view is not writable.** A 19-join view is not auto-updatable, so `db/load.py` writes to
  `round_performance_data` and resolves each value to its lookup id, inserting genuinely new values
  as it encounters them.
- **`db/setup_agent_role.py` must be re-run after a rebuild.** The grant lived on the old table.
  `round_performance_data` is intentionally left ungranted, so LLM-generated SQL can reach the view
  but never the surrogate keys.

`haswon` has no index: it is 49/51 selectivity and the planner chose a sequential scan over the old
`idx_rp_haswon` for every representative query shape. Rationale and the rejected alternatives are in
`docs/adr/0013-rebuild-and-swap-for-bulk-normalization.md`.

### Rank tiers vs rank divisions (issue #169)

`ranks` and `round_performance.skillrank` describe rank at **two different granularities**, from
two different sources, and an earlier version of this document wrongly implied they could be
joined ("matched by string, not enforced foreign keys"):

- `ranks` comes from r6data's catalog, one row per **division** per rank-system version — `Gold 3`
  with an MMR band. 21 rows in v1–v3, 37 in v6 (which added Emerald and took Gold to 5 divisions).
- `round_performance.skillrank` comes from the Season 5 ranked dump, which only ever recorded the
  bare **tier** — `Gold`. The division was never in the source data and cannot be recovered.

So `rp.skillrank = ranks.name` was never usable: 5 of 7 tiers (3,343,919 of 4,000,000 rows) had no
exact match at all, and the two that appeared to match were worse than useless — `Unranked` matches
6 `ranks` rows (one per version) and `Diamond` 4, silently fanning out those rows on join.

`rank_tiers` is the shared entity that makes the relationship expressible: `skillrank` is a real FK
to `rank_tiers.name`, and every `ranks` division points at its parent tier via `tier_id`. The join
is now 1:1 across all 4M rows. The FK deliberately references the unique natural key rather than a
surrogate id — that buys full referential integrity with no 4M-row rewrite, whose ~18 MB payoff
would not survive the MVCC bloat of the `UPDATE`. Issue #170 owns the id swap, as one pass over all
19 enum-like columns rather than a second rewrite for this one.

**Not shown as relationships (no FK constraint exists):** `seasons` is a standalone lookup table —
any season reference is a plain text column matched by string. `loaded_ranked_files` is also standalone — it
tracks which ranked CSV filenames have been ingested into `round_performance` (added issue
#111) so re-running `db/load.py` or bumping `--ranked-files` skips already-loaded files instead
of re-inserting them; it has no FK relationship to `round_performance`.

### `round_performance` grain: round-scoped vs player-scoped columns

`round_performance` is **one row per player per round**, so its columns divide into two kinds.
This distinction decides the correct denominator for any win rate, and getting it wrong is a
silent correctness bug rather than an error (issue #151).

| | Columns | Behaviour |
|---|---|---|
| **Round-scoped** | `matchid`, `roundnumber`, `map_id`/`mapname_raw`, `gamemode`, `platform`, `dateid`, `objectivelocation`, `winrole`, `endroundreason` | Constant across every row of a round |
| **Player-scoped** | `role`, `team`, `haswon`, `operator_id`/`operator_raw`, `skillrank`, `clearancelevel`, the weapon/sight/grip/underbarrel/barrel/gadget columns, `nbkills`, `isdead` | Vary from player to player within one round |

Measured over a 20,000-round sample: `skillrank` took more than one value within 19,425 of those
rounds and `clearancelevel` within 19,999, while `platform`, `gamemode`, `map_id`, `winrole`,
`objectivelocation`, `dateid` and `endroundreason` varied within **0**. (`roundduration` varied
within 2,275 — treat it as player-scoped despite being conceptually per-round.)

Two consequences:

1. **A side's win rate whose filters are all round-scoped** (a map, a game mode, a platform)
   partitions the rounds into two complementary halves, so it must deduplicate to one row per
   round — `SELECT DISTINCT matchid, roundnumber, winrole` — before aggregating. Rows per round
   are uneven (1–5 per side, varying independently between the sides and correlated with which
   side won), so a player-row `COUNT(*)` denominator weights each round by recorded headcount and
   inflates **both** sides: Clubhouse attack + defence came out at 101.92% instead of 100%.
   Attacker + defender **must** total 100% here.

2. **A win rate about, or restricted to, a player-scoped column** stays at player-row grain with a
   plain `COUNT(*)` denominator — including a by-side split filtered on `skillrank` or
   `clearancelevel`. Such a filter selects a **subpopulation of players, not a partition of each
   round**: 5,569 of the 23,191 Clubhouse rounds containing a Gold player had Gold players on only
   one of the two sides. "Gold attackers" and "Gold defenders" are therefore different sets of
   rounds, and the two sides are **not** expected to total 100% — Clubhouse at Gold is 53.06% /
   52.64% = 105.70%, which correctly quantifies how much Gold players outperform the overall
   average on both sides. Moving such a filter inside the dedup CTE would force the total to 100%
   but silently redefine the metric as "rounds containing at least one Gold player on either
   side", which answers a different question.

A third rule follows from the same split: **to restrict rows to one side, filter on `role`, never
on `winrole`.** `role` is the side that row's own player played; `winrole` names the round's winner
and is identical on every row of the round, so filtering on it keeps both sides' players. Attacker
losses are `role = 'Attacker' AND haswon = false`; `winrole = 'Defender'` is every player-row of
every defender-won round, roughly twice as many.

`tests/eval/test_cases_integrity.py` enforces these against `eval/cases.json`, though not all by
the same mechanism:

| Rule | How it is enforced | Cases covered |
|---|---|---|
| 1 — round-scoped side win rate must dedup to round grain | **structurally** — `expected_sql` must contain a CTE selecting `DISTINCT` over `matchid` + `roundnumber` | 5 |
| 1 — ...and the two sides must total 100% | by **sum**, but currently covers **0 cases**: the suite has no two-sided case whose filters are all round-scoped, so this one cannot fire until such a case is added | 0 |
| 2 — player-scoped filter stays at player-row grain | **structurally** — no player-scoped column may appear inside a round-dedup CTE — plus a requirement that such cases' `notes` state they are not expected to total 100% | 46 / 2 |

Rule 3 is guidance only; nothing in `cases.json` currently asserts it.

## 2. Live API integration (Phase 3.3)

Caches r6data API responses and tracks call budget against the free tier's rate limits
(40/minute, 200/hour, 400/day on the v2 free tier). Both tables are independent — no FK relationship between them.

```mermaid
erDiagram
    live_stats_cache {
        int id PK
        text username "lowercased"
        text platform "uplay, psn, xbl, steam"
        text stat_type "account_info, stats, operator_stats, etc."
        jsonb raw_json
        timestamptz fetched_at
    }

    live_api_usage {
        text bucket_key PK "e.g. minute:2026-07-02T01:16"
        int calls_used
        timestamptz updated_at
    }
```

`live_stats_cache` has a `UNIQUE (username, platform, stat_type)` constraint (not expressible as
a Mermaid PK marker, since the surrogate `id` is the real primary key).

## 3. Replay ingestion (Phase 3.5.5, extended in v3.18)

One row per ingested `.rec` match, per round, and per kill, plus a view aggregating the two
round-level tables into a per-match-per-player summary.

```mermaid
erDiagram
    replay_matches ||--o{ replay_operator_round_stats : "has rounds"
    replay_matches ||--o{ replay_engagements : "has kills"
    replay_matches ||--o{ replay_shot_bursts : "has bursts"
    replay_matches ||--o{ replay_match_player_summary : derives
    replay_operator_round_stats ||--o{ replay_match_player_summary : derives
    replay_matches ||--o{ replay_player_ranks : "has rank snapshots"

    ingested_replays {
        text folder_name PK
        text status "success, failed, skipped_backlog"
        text match_id "not a real FK -- plain text"
        timestamptz processed_at
        text failed_parser_version "parser version a failed folder failed under"
    }

    replay_matches {
        text match_id PK
        timestamptz played_at
        text map "resolved maps.name, NOT the raw parser code"
        text mode "gamemode.name -- objective type (Bomb, SecureArea, Hostage)"
        int rounds_count
        timestamptz ingested_at
        int blue_score "recording player's team; last round teams[].score (v3.56)"
        int orange_score "opposing team; last round teams[].score (v3.56)"
        text match_type "matchType.name -- playlist (Ranked, QuickMatch, Standard...)"
        int map_id FK "NULL for maps absent from the encyclopedia"
    }

    replay_operator_round_stats {
        bigint id PK
        text match_id FK
        int round_number
        text username
        text operator
        text side "Attacker or Defender"
        int shots_fired
        int shots_hit
        numeric shot_accuracy_pct "NULL if 0 shots fired, never 0"
        int kills
        int deaths
        int bursts "NULL when no shotRays for this player-round (v3.69)"
        numeric avg_vertical_drift_deg "signed, degrees over bursts with 2+ bullets"
        numeric avg_abs_vertical_drift_deg "same bursts, magnitude; the trend runs on this"
        numeric avg_spread_deg
        numeric median_first_pitch_deg
        numeric tap_ratio "single-bullet bursts over all bursts"
        numeric ray_coverage_pct "per round: attributed rays over all rays"
    }

    replay_engagements {
        bigint id PK
        text match_id FK
        int round_number
        text player_a "the shooter who got the kill; teamkills excluded (v3.56)"
        text player_b "the victim"
        text first_shooter "derived heuristic, not from r6data"
        text winner "derived heuristic, not from r6data"
        text outcome
        text kill_cause "weapon, gadget, ability or melee behind the kill"
        boolean kill_cause_confirmed "FALSE means the primary-weapon guess, never count it as fact"
    }

    replay_shot_bursts {
        bigint id PK
        text match_id FK
        int round_number
        text username
        text side
        text operator
        text weapon "loadout primary; the ray does not say which gun fired"
        numeric started_at_secs "countdown clock"
        int shots
        numeric duration_secs
        numeric first_pitch_deg
        numeric vertical_drift_deg
        numeric horizontal_drift_deg
        numeric peak_vertical_deg
        numeric spread_deg
        int kills_in_burst
        jsonb path "[[dyaw, dpitch], ...] degrees from the first bullet; NULL before v3.72"
    }

    replay_player_ranks {
        bigint id PK
        text match_id FK
        text username
        text rank_name_at_match
        int rank_points_at_match
        text rank_color_at_match
        timestamptz rank_resolved_at "NULL until resolved; immutable once set"
    }

    rank_lookup_failures {
        text username PK
        timestamptz failed_at
    }

    replay_match_player_summary {
        text match_id
        timestamptz played_at
        text map
        text mode
        int blue_score
        int orange_score
        text username
        bigint rounds_played
        bigint kills
        bigint deaths
        bigint shots_fired
        bigint shots_hit
        numeric shot_accuracy_pct
        text match_type
        bigint rounds_with_shot_data "rounds carrying shot data; accuracy covers only these"
    }
```

**Bursts, not raw shots (v3.69).** `replay_shot_bursts` groups one shooter's `shotRays` into
bursts wherever the gap between consecutive bullets exceeds `BURST_GAP_SECS` (0.25s), separating
an auto-fire string from a re-tap; `siege_coach_backend/domain/recoil.py` does the segmentation
and the per-burst angle math. Bullet counts are as the parser recovered them, not an exact count,
so nothing downstream may derive a rate of fire or magazine fraction from `shots`. A single-bullet
burst is a tap: it is stored, but excluded from every drift and spread average, including the
`avg_*` and `median_*` columns on `replay_operator_round_stats`. The table carries no
`schema_embeddings` chunk, so LLM-generated SQL cannot reach it.

**Not a real FK:** `ingested_replays.match_id` is a plain `TEXT` column populated after a
successful upload, not a foreign-key constraint — the row exists (with `match_id = NULL`) even
when ingestion fails.

**Failed-folder retry semantics (issue #116):** `failed_parser_version` stamps the r6-rec-parser
version a failed folder failed under. Ingestion planning skips a failed folder whose stamp
matches the current parser version (same parser, same deterministic failure) and retries it
automatically on a parser upgrade. `NULL` means "retry next launch" — empty folders (whose
`.rec` files may not exist yet) are deliberately left unstamped, as are failures where recording
itself died (issue #117). A later success clears the stamp.

**Rank-at-match-time (ADR-0014):** `replay_player_ranks` holds one row per (match, player) —
rank is a fact about a specific match, not a mutable property of a player, so it is a separate
table rather than a column on `replay_operator_round_stats` (which is per-round, and would
duplicate the same value across every round of a match). `NULL` means not yet resolved; once
`rank_resolved_at` is set, the row is immutable history that a later enrichment pass must never
overwrite. It is populated by `siege_coach_backend/data/rank_enrichment.py`, not by
`replay_ingest.py` directly.

**Quota hardening (issues #185, #186):** `rank_lookup_failures` backs off re-fetching a player
whose last r6data lookup failed (wrong platform, private profile, deleted account) for
`RANK_ENRICHMENT_BACKOFF_HOURS` (default 24h), and `enrich_ranks()` caps real r6data calls to
`RANK_ENRICHMENT_MAX_CALLS_PER_SWEEP` (default 10) per invocation — both read by
`siege_coach_backend/data/rank_enrichment.py`, neither touches `live_stats.py`'s shared cache.

**`mode` vs. `match_type`:** two distinct r6-rec-parser fields, easy to conflate. `mode` is
`gamemode.name` — the objective type (Bomb, SecureArea, Hostage). `match_type` is
`matchType.name` — the matchmaking playlist (Ranked, QuickMatch, Standard, Unranked,
CustomGameLocal, CustomGameOnline; see `r6-rec-parser/recparser/ids.py`'s `MATCH_TYPES`). A
"last ranked match"-style question filters on `match_type`, never on `mode` — an earlier version
filtered playlist questions against `mode`, which could never match since no gamemode name
contains a playlist name.

**`map` holds a resolved map name, not parser output (issue #169).** r6-rec-parser reports a map
as its own internal code — `BorderY10`, `ConsulateY7` — and falls back to a literal
`Map(<numeric id>)` string for ids missing from its hand-maintained `recparser.ids.MAPS` table.
Both forms were stored verbatim and read straight back out by the `weakest_map` coaching signal,
so users were told their weakest map was `BorderY10`. Ingestion now resolves the value against
`maps` (strip the season/year suffix, match `safename`) and stores `maps.name` plus a `map_id` FK;
the raw parser output remains in `raw_response`. `scripts/backfill_replay_map.py` re-resolves
existing rows and is safely re-runnable.

Two consequences worth knowing. `map_id` is NULL for a real map the encyclopedia catalog doesn't
list — the retired Stadium 2020 is the only live example — which keeps `map` readable rather than
aliasing it onto a different, similarly-named map (`Stadium Alpha`). And a stored `Map(<id>)` is
**not** evidence the id is unknowable today: `recparser.ids.MAPS` grows by hand without a
`PARSER_VERSION` bump, and all 11 such rows found in 2026-07 resolved cleanly against a later
table. `parser_version` cannot be used to detect this staleness.

**One of the schema's two views.** `replay_match_player_summary` is `CREATE OR REPLACE VIEW`;
the other is `round_performance`, which v3.52 (issue #170) turned into a view over the
physical `round_performance_data` table — see ADR-0013. Everything else is
`CREATE TABLE IF NOT EXISTS`, with incremental columns added via
`ALTER TABLE ... ADD COLUMN IF NOT EXISTS` across many versions (not just the
`blue_score`/`orange_score` addition — e.g. `parser_version` in v3.31). It backs
`get_match_history()` in `siege_coach_backend/data/replay_ingest.py` and is never exposed to
LLM-generated SQL — only queried through that one hand-written, parameterized function.
