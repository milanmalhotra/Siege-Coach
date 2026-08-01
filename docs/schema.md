# Siege Coach — Database Schema

Source of truth: `db/schema.sql`. This diagram is documentation, not generated from the DDL —
if you change the schema, update this file in the same commit.

Split into three diagrams matching `schema.sql`'s own sections (encyclopedia + historical
dataset, live API integration, replay ingestion) rather than one combined diagram — a single
12-entity diagram is what produced the unreadable, overlapping draw.io attempt this file
replaces.

## 1. Encyclopedia + historical dataset (Phase 0–1)

`operators`/`weapons`/`maps`/`ranks`/`seasons` are small reference tables loaded from Kaggle
CSVs. `round_performance` is the Season 5 ranked dump — one row per player per round, ~20 GB
across 22 files (only 1 loaded by default).

```mermaid
erDiagram
    operators ||--o{ operator_weapons : has
    weapons ||--o{ operator_weapons : has
    operators ||--o{ round_performance : "played as"
    maps ||--o{ round_performance : "played on"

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

    maps {
        int id PK
        text name
        text safename UK
        text location
        text release_date
        text playlists
        text map_reworked
    }

    ranks {
        int id PK
        text name
        int min_mmr
        int max_mmr
        text version
    }

    seasons {
        int id PK
        text name
        text map
        text description
        text code UK
        date start_date
    }

    round_performance {
        bigint id PK
        int dateid
        text platform
        text gamemode
        text mapname_raw "e.g. CLUB_HOUSE"
        int map_id FK
        bigint matchid
        int roundnumber
        text objectivelocation
        text winrole "Attacker or Defender"
        text endroundreason
        int roundduration "seconds"
        int clearancelevel
        text skillrank "e.g. Gold, Platinum"
        text role "Attacker or Defender"
        int team
        boolean haswon
        text operator_raw "e.g. SWAT-CASTLE"
        int operator_id FK
        int nbkills
        boolean isdead
        text primaryweapon
        text primaryweapontype
        text primarysight
        text primarygrip
        text primaryunderbarrel
        text primarybarrel
        text secondaryweapon
        text secondaryweapontype
        text secondarysight
        text secondarygrip
        text secondaryunderbarrel
        text secondarybarrel
        text secondarygadget
    }

    loaded_ranked_files {
        text filename PK
        int row_count
        timestamptz loaded_at
    }
```

**Not shown as relationships (no FK constraint exists):** `ranks` and `seasons` are standalone
lookup tables — `round_performance.skillrank` and any season reference are plain text columns
matched by string, not enforced foreign keys. `loaded_ranked_files` is also standalone — it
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
(40/minute, 400/hour, 2500/day). Both tables are independent — no FK relationship between them.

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
    replay_matches ||--o{ replay_match_player_summary : derives
    replay_operator_round_stats ||--o{ replay_match_player_summary : derives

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
        text map
        text mode "gamemode.name -- objective type (Bomb, SecureArea, Hostage)"
        int rounds_count
        timestamptz ingested_at
        int blue_score "added v3.18, future ingestions only"
        int orange_score "added v3.18, future ingestions only"
        text match_type "matchType.name -- playlist (Ranked, QuickMatch, Standard...)"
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
    }

    replay_engagements {
        bigint id PK
        text match_id FK
        int round_number
        text player_a "the shooter who got the kill"
        text player_b "the victim"
        text first_shooter "derived heuristic, not from r6data"
        text winner "derived heuristic, not from r6data"
        text outcome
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
    }
```

**Not a real FK:** `ingested_replays.match_id` is a plain `TEXT` column populated after a
successful upload, not a foreign-key constraint — the row exists (with `match_id = NULL`) even
when ingestion fails.

**Failed-folder retry semantics (issue #116):** `failed_parser_version` stamps the r6-rec-parser
version a failed folder failed under. Ingestion planning skips a failed folder whose stamp
matches the current parser version (same parser, same deterministic failure) and retries it
automatically on a parser upgrade. `NULL` means "retry next launch" — empty folders (whose
`.rec` files may not exist yet) are deliberately left unstamped, as are failures where recording
itself died (issue #117). A later success clears the stamp.

**`mode` vs. `match_type`:** two distinct r6-rec-parser fields, easy to conflate. `mode` is
`gamemode.name` — the objective type (Bomb, SecureArea, Hostage). `match_type` is
`matchType.name` — the matchmaking playlist (Ranked, QuickMatch, Standard, Unranked,
CustomGameLocal, CustomGameOnline; see `r6-rec-parser/recparser/ids.py`'s `MATCH_TYPES`). A
"last ranked match"-style question filters on `match_type`, never on `mode` — an earlier version
filtered playlist questions against `mode`, which could never match since no gamemode name
contains a playlist name.

**This project's only view.** `replay_match_player_summary` is `CREATE OR REPLACE VIEW`, the
only view in the whole schema — everything else is `CREATE TABLE IF NOT EXISTS`, with
incremental columns added via `ALTER TABLE ... ADD COLUMN IF NOT EXISTS` across many versions
(not just the `blue_score`/`orange_score` addition — e.g. `parser_version` in v3.31). It backs
`get_match_history()` in `siege_coach_backend/data/replay_ingest.py` and is never exposed to
LLM-generated SQL — only queried through that one hand-written, parameterized function.
