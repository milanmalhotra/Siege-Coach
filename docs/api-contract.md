# Siege Coach — Backend ↔ Frontend API Contract

Source of truth: `siege_coach_backend/server.py` (endpoints), `dispatch.answer()` and the
agents' docstrings (payload shapes), `siege_coach_frontend/src/api.js` + `chatLogic.js` +
`vizspec.js`/`descriptors.js` (what the frontend actually consumes). This doc is
documentation, not generated — if you change an endpoint or an answer field, update this
file in the same commit.

The server is single-user and loopback-only: no auth, CORS allowed only for the Vite dev
origins (`http://localhost:5173`, `http://127.0.0.1:5173`). In dev the frontend talks to
`http://localhost:8000` (`VITE_API_BASE`, default). In the desktop build the backend also
serves the built frontend at `/` (`server.static_dir()`), the bundle is built with
`VITE_API_BASE=` (empty, same origin), and `python -m siege_coach_backend.desktop` binds a
free `127.0.0.1` port and writes it to `%LOCALAPPDATA%\SiegeCoach\port` for the Tauri shell.

**Error convention, project-wide:** domain failures travel *inside* a `200` body as
`{"error": "..."}` — the never-raise contract. A non-2xx status only happens when
something escapes that contract (or FastAPI itself rejects the request, e.g. `422` on a
malformed body); the frontend turns those into a thrown `ApiError` and shows
`Request failed: ...` in the chat.

---

## 1. Endpoints

### POST `/api/ask` — ask the coach a question

Request (`AskRequest`):

```jsonc
{
  "question": "how did I do in my last 3 matches?",
  "history": [                       // prior turns, oldest first; [] on the first turn
    { "question": "...", "answer": "..." }
  ],
  "gamertag": "GreasyJam"            // the signed-in gamertag; may be null
}
```

- `history` feeds `resolve_followup()`, which rewrites the question to stand alone —
  see [§3](#3-conversation-state-contract).
- `gamertag` is only consulted when a live-player question names nobody; it's injected
  as the username deterministically (no prompt changes).

Response: `200` with one of the answer-payload variants in [§2](#2-the-answer-payload-variant-by-variant).
If `answer()` itself throws (contract breach), the handler returns `200` with a bare
`{"error": "..."}` and no other fields.

### POST `/api/setup` — validate the welcome screen and kick off ingestion

Request (`SetupRequest`):

```jsonc
{
  "gamertag": "GreasyJam",
  "replay_dir": "C:\\Users\\me\\Documents\\My Games\\Rainbow Six - Siege\\...\\MatchReplay",
  "platform": "uplay"                // optional, defaults to "uplay"
}
```

Response — both fields are validated independently so the UI can show both errors at once:

```jsonc
{
  "ok": false,
  "errors": {
    "gamertag": "Gamertag not found on Ubisoft servers",   // or null
    "replay_dir": "Folder not found or contains no .rec files"  // or null
  }
}
```

On `ok: true` the server starts **one** background daemon thread running replay
ingestion (a second `/api/setup` while one is running does not start another) and the
UI transitions to polling `/api/ingest-status`. Known simplification: a transient
r6data outage also renders as "not found" — the user just retries.

### POST `/api/reingest` — re-run ingestion after a re-seed

```jsonc
// request
{ "replay_dir": "C:\Users\me\Documents\My Games\Rainbow Six - Siege\<id>\MatchReplays" }
// response
{ "ok": true, "started": true }
```

Starts the same background ingestion `/api/setup` does, sharing the one-thread guard, so
`started` is `false` when a run is already going. Unlike `/api/setup` it validates nothing:
these values were validated when the tester first entered them, and re-checking the gamertag
would spend a live-API call and fail outright offline. A `replay_dir` that has since gone away
is not an error either -- ingestion finds no folders and reports zero.

### GET `/api/setup-defaults` — prefill the replay folder

`{"replay_dir": string|null}`: the first existing `MatchReplay` folder under any Steam library
(from `steamapps/libraryfolders.vdf`) or Ubisoft Connect's games dir (`data/replay_dir_detect.py`).
`WelcomeCard` fills an empty replay-folder field with it; never overwrites a typed or stored value.

### GET `/api/app-config` and POST `/api/invite-code` — desktop first run

`GET /api/app-config` -> `{"proxy": bool, "invite_code_set": bool, "app_version": str}`. When
`proxy` is true and no code is set, `App.jsx` shows `InviteCodeCard` before anything else.
`POST /api/invite-code` `{"code"}` -> `{"ok": bool, "label": str|null, "error": str|null}`;
the backend verifies the code against the proxy's `/v1/whoami`, then stores it in
`%LOCALAPPDATA%\SiegeCoach\config.json` and the process environment. Never raises; a proxy
rejection's own message comes back as `error`. In dev (`PROXY_URL` unset) `proxy` is false and
the gate never shows.

### GET `/api/bootstrap-status` — first-run seed restore progress (desktop build)

```jsonc
{ "state": "idle" | "restoring" | "done" | "error",
  "table": "round_performance_data" | null, "tables_done": 13, "tables_total": 28,
  "bytes_done": 21922808, "bytes_total": 74674976, "error": null | "...",
  "replaced": false, "phase": "loading" | "verifying" }
```

`phase` stays `loading` while the COPY streams go in and turns to `verifying` for the row-count
and foreign-key pass that runs before the commit; `state` remains `restoring` throughout, so
the gate holds until the transaction is decided either way. A seed that fails verification
rolls back whole and reports `error`, leaving an empty database rather than a populated one
that answers with rows joined to the wrong lookups.

`idle` means nothing to restore (always the case in dev). `replaced` says whether the restore
overwrote a populated database rather than filling an empty one; a release carrying a newer
seed restores again, which TRUNCATEs the replay tables and so discards whatever the tester had
ingested. `App.jsx` reacts by posting `/api/reingest`, decided by
`shouldReingestAfterRestore()` in `bootstrapStatus.js` (pure, tested). `App.jsx` polls this on mount and
renders `FirstRunGate` -- a splash while the status is unknown, a progress bar while
`restoring`, and an explicit failure view (showing `error`) on `error` -- before any other
view, so neither a stored profile nor the welcome form can reach a database mid-restore. The
continue/settle/give-up decision is `nextBootstrapPoll()` in `bootstrapStatus.js` (pure,
tested); after 5 consecutive fetch failures the gate opens rather than dead-ending, and the
ask/setup paths report unreachability themselves. The whole 74.7 MB seed (4M ranked rows,
GreasyJam's replays, reference tables, schema embeddings) takes about a minute.

The hosted-proxy client remembers rejections per scope: 401/426 block everything, an LLM-quota
429 blocks everything (every path classifies first), but an r6data-quota 429 only makes live
lookups degrade to the cache/error -- historical and local replay questions keep working.

### GET `/api/ingest-status` — poll ingestion progress

Response (the server's single piece of cross-request state, a lock-guarded in-memory dict):

```jsonc
{
  "state": "running",        // "idle" | "running" | "done" | "error"
  "matches_done": 4,
  "matches_total": 12,
  "rounds_ingested": 31,
  "phase": "ingesting"       // "ingesting" | "enriching" -- enrichment runs after all matches
                              // finish ingesting, so matches_done/matches_total stay at their
                              // final values while phase is "enriching"
}
```

`phase` is not reset when `state` reaches `"done"`/`"error"` -- it simply stops mattering, since
the frontend stops polling and moves on regardless of `phase`'s last value.

---

## 2. The answer payload, variant by variant

Every `/api/ask` response shares a common envelope; which extra fields appear depends on
which agent answered. The discriminator is `source` — **except** for Impact Score
evaluations, which reuse `source: "live"` and are recognized by the presence of a
`scores` key instead.

| Always present | Meaning |
|---|---|
| `source` | `"sql"` \| `"live"` \| `"replay_match_history"` \| `"replay_match_detail"` \| `"replay_coaching_signal"` \| `"out_of_scope"` |
| `error` | `null` on success, a human-readable string on failure |
| `retries` | SQL self-correction attempts used (always `0` for non-SQL sources) |
| `rows` / `sql` | present on rows-shaped variants; `sql` is non-null only for `source: "sql"` |

`warning` is present (string or `null`) only on `source: "live"` results (including the
`scores`-shaped evaluation variant) — absent entirely on every other source. Unlike `error`,
`warning` never means the data should be discarded.

How the frontend consumes any variant (`chatLogic.js` → the chat bubble,
`vizspec.js`/`descriptors.js` → the viz panel):

- **Chat bubble** (`renderAnswer()`, first match wins): `error` → the error text;
  `scores` present → `explanation`; `match_detail` present → `explanation`;
  `narration` present → narration; else a pointer to the viz panel (or "No data
  returned." when `rows` is empty). The `warning` text is prefixed ahead of the
  branch's own text for the narration/visuals-pointer/no-data branch AND the `scores`
  branch (issue #114); `error` and `match_detail` results never carry a `warning` —
  data is never silently dropped in favor of a bare warning message.
- **Source badge** (`describeSource()`, `dataSource.js`): `source` is also rendered as a
  one-line provenance caption under the chat bubble and under the viz panel's header, so a
  player can tell which of the three populations an answer came from (issue #298). The
  mapping is frontend-only, with no field added to the payload. `sql` → "Season 5 ranked,
  2017"; `live` (including the `scores` variant) → "Live account stats"; the three
  `replay_*` sources → "Your local replays". `out_of_scope`, `proxy`, a result carrying an
  `error`, and a payload with no `source` at all get no badge, since none of them has a
  population to name. Any other `source` value falls back to an explicit "Source unknown"
  rather than an empty badge, so a new backend source ships visibly rather than silently.
- **Viz panel** (`answerToVizSpec()`): errored and out-of-scope results produce nothing;
  `scores` → radar card(s); otherwise a descriptor keyed by
  `live:{live_meta.stat_type}` or by `source`; any rows-shaped result with no
  descriptor falls back to generic auto-generated cards (`fallback.js`).
- The panel always shows the **most recent** viz-worthy answer, scanning newest-first.

### 2a. `source: "sql"` — historical dataset

```jsonc
{
  "sql": "SELECT o.name, ... FROM round_performance rp JOIN operators o ...",
  "rows": [ { "name": "Tachanka", "win_rate": 0.54 } ],   // column names come from the generated SQL
  "error": null,
  "retries": 0,                     // >0 = the retry loop had to fix the SQL
  "source": "sql",
  "narration": "Tachanka tops the table at a 54% round win rate." // or null when narration failed
}
```

Consumers: narration → chat bubble; rows → viz panel via the generic fallback cards
(there is no `sql` descriptor). The `sql` and `retries` fields are **ignored by the UI**
— only the CLI's verbose mode surfaces them.

A `sql` answer can also carry `rows: []` plus a plain-English `error`, which the UI renders as
the answer text with no viz. Two cases produce it: an aggregate whose filters matched nothing,
and a question the dataset has no column for, which the model tends to answer with a `FROM`-less
SELECT of a literal sentence. Both are refusals, so neither is allowed to reach the UI as a row.

`fallbackCards()` reuses the `rate-comparison` card for a two-row result only when a real
detection heuristic confirms a genuine rate: the metric column's name matches `_pct`/
`_percent`/`_rate` AND its values are numeric and fall in \[0, 100\] (or \[0, 1\], rescaled the
same way `fmtCell` does — see the `win_rate: 0.54` example above, a real raw-SQL fraction).
Anything else (an arbitrary two-row result that could be counts, not a rate) stays a ranked
`bars` card, never forced through the rate-comparison verdict framing (issue #225, deferred
out of #207's scope).

### 2b. `source: "live"` — live player stats (generic)

`rank` is the ladder tier the player would name out loud ("Platinum 4", "Champions",
"Unranked"), derived from `rank_points` by `domain/rank_tiers.py`. It is deliberately not
r6data's own `rank`, which is an internal tier ID that no surface renders and that reads like a
ladder position when a narration model restates it.

`next_rank` and `rp_to_next_rank` are the rung directly above and the points needed to reach it
("Platinum 3", 100). Divisions count down inside a tier. Both are `null` at and above Champions
and while unranked. They exist because a coach voice names the next rung unprompted, and a
number that appears in no row is dropped by the narration guard along with the whole answer.

```jsonc
{
  "sql": null,
  "rows": [ { "player": "GreasyJam", "board": "ranked", "season_id": 38, "season_name": "Steel Wave",
              "rank": "Diamond 5", "next_rank": "Diamond 4", "rp_to_next_rank": 80,
              "rank_points": 3120, "max_rank_points": 3305,
              "kills": 812, "deaths": 790, "wins": 41, "losses": 38, "scope": "current_season" } ],
  "error": null,
  "warning": null,                    // set (string) when serving stale/partial data, see below
  "retries": 0,
  "source": "live",
  "live_meta": {
    "usernames": ["GreasyJam"], "platform": "uplay", "stat_type": "stats",
    "cache_hit": true, "stale": false, "fetched_at": "2026-07-24T18:03:11Z",
    "platform_assumed": true          // no platform named in the question; default applied
  },
  "narration": "..."                  // or null
}
```

When the rate-limit budget is exhausted or a live r6data call fails but a cached result exists,
`get_live_stats()` serves the stale cache with `error: null` and `warning` set to a
human-readable explanation (e.g. `"Rate-limit budget exhausted; showing last cached result."`)
— `rows` and `live_meta.stale: true` are still present, so the UI shows real data with a note
instead of nothing (issue #114). The same applies to a two-player comparison where only one
player's fetch fails: the surviving player's rows are still returned, with the failure folded
into `warning`.

Row fields vary by `stat_type` (they're normalized r6data responses — see
`data/live_stats.py`). The `"stats"` stat_type's rows additionally carry a `season_name`
field (`str | None`), resolved locally from the numeric `season_id` via the `seasons`
table — no extra live-API call (issue #153).

**`"operator_stats"` rows carry two win rates and two play counts** (issue #299):
`round_win_percent` / `rounds_played` are round-scoped, `match_win_percent` /
`matches_played` are match-scoped, and the two routinely disagree. Every consumer must name
which one it is showing. `round_win_percent` was previously called `win_percent`, a name that
let the narration and the panel present two different numbers as "win rate".

**`"stats"` rows carry a `scope` field** (issue #154): `"current_season"` on rows from the
`stats` fetcher (rank/MMR only exists here — an r6data limitation, not a choice), or
`"career"` on supplemental rows from the `career_stats` fetcher (all-time/lifetime totals,
`kills`/`deaths`/`wins`/`losses`/`kd_ratio`/`matches_played`, no rank fields). The career fetch
only runs when the router's `season_named` classification is false (the question doesn't name
or scope a season) — a "stats" question that does name a season is unaffected and only ever
returns `scope: "current_season"` rows, as before this fix. When both scopes are present,
`shape_live_rows`'s selection step (not a fixed rule) decides which answers the question,
preferring `career` unless rank/MMR is specifically asked about.

`live_meta.stat_type` picks the viz descriptor: `stats` →
rank card + K/D tiles, `operator_stats` → bar charts + table, `account_info` /
`playtime` / `ban_status` → tile rows, `season_history` → trend cards. Two-player
comparison questions return both players' rows in the one `rows` list, each row tagged
with its `player` field. The `stats`/`operator_stats` descriptors (`descriptors.js`) key
off `player` to keep both players' rows distinct and label cards/bars per-player instead
of one silently overwriting the other (issue #135).

### 2c. `source: "live"` **with `scores`** — Impact Score evaluation

```jsonc
{
  "scores": {                          // one of THREE shapes, see below
    "operator": "Ash", "side": "attacker", "total": 71, "low_sample": false,
    "components": { "gunfight_efficiency": { "value": 78, "weight": 0.35 } /* , ... */ },
    "roster_average": { "gunfight_efficiency": 65 /* , ... */ }, // per-component average
    "roster_ranges": { "gunfight_efficiency": { "min": 40, "max": 80 } /* , ... */ },
                                          // across the player's other same-side operators
                                          // (issue #213) -- the radar's reference polygon.
                                          // null when fewer than 2 operators qualify.
                                          // Frontend-only: never reaches the LLM prompt.
    "roster": [                          // roster-wide questions only (absent for a
                                          // named-operator question, issue #211): the top
      { "operator": "Ash", "total": 71 }, // 5 scored operators on this side, score_roster()'s
      { "operator": "Sledge", "total": 64 } // own descending order, winner included -- a
    ]                                     // ranked bars card beside the winner's radar.
                                          // Frontend-only: never reaches the LLM prompt.
  },
  "explanation": "Your Ash impact is carried by strong entry duels...", // LLM prose, or null
  "error": null,
  "retries": 0,
  "source": "live",
  "live_meta": { "stat_type": "evaluation" /* , same fields as 2b */ }
}
```

`scores` shapes: a single operator breakdown (named-operator question), a single
best/weakest pick from the roster (roster-wide question), or
`{"attacker": {...}, "defender": {...}}` (side-split question, either side possibly
absent). No `rows`, no `narration` — the chat bubble shows `explanation`, the viz panel
renders one radar card per operator breakdown, with a "LOW SAMPLE" badge on any side whose
`low_sample` is true (issue #141) so a score off a handful of rounds doesn't look as
confident as one off hundreds. Scoring itself is 100% deterministic (`domain/impact_score.py`);
the LLM only writes `explanation`.

### 2d. `source: "replay_match_history"` — recent matches from ingested replays

```jsonc
{
  "sql": null,
  "rows": [ { "map": "Chalet", "mode": "Bomb", "blue_score": 4, "orange_score": 2,
              "kills": 9, "deaths": 5, "shot_accuracy_pct": 34.2,
              "won": true } ],         // the asked player's own result; null = unresolvable
  "error": null, "retries": 0,
  "source": "replay_match_history",
  "narration": "...",                  // or null
  "history_meta": {                    // success only; absent on error payloads
    "requested_count": 3,              // the "last N" the question asked for, or null
    "mode": "ranked",                  // resolved playlist filter, or null
    "map": null,                       // resolved map filter, or null
    "date_phrase": null,               // raw date phrase the query filtered on, or null
    "total_matches": 3                 // rows returned after all filters
  }
}
```

Viz: summary tiles (matches/record/no result/kills/deaths/K/D, plus a verdict line — "Won N
of M, X.XX K/D" — when at least one shown match has a known result, issue #218) + a per-match
table with a toned W/L RESULT column (issue #140; rows with `won: null` show an em dash).
A shown match with `won: null` is a match the player played, so it counts toward MATCHES, the
table and the K/D, but it has no result for the record. The number of those is shown as its own
NO RESULT tile whenever a record is shown, and the verdict names it ("Won 1 of 2 with a recorded
result, 1 without, 1.29 K/D."), so MATCHES always equals RECORD plus NO RESULT (issue #304).
The tiles aggregate exactly the rows the table shows (the 8 most recent when truncated), and
`history_meta` supplies the scope label ("LAST 8 OF 38 MATCHES · RANKED") so tiles, table,
and narration can't silently describe three different sets (issue #210). The table's rows
are grouped under calendar-day headers, each with its own W/L + K/D aggregate label (e.g.
"AUG 10, 2026 · 1-1 · 0.78 K/D"; "DATE UNKNOWN" for a match with no parseable `played_at`)
instead of a flat list — tracker.gg's date-grouped history pattern (issue #220). `tones`/
`toneColumn` stay flat, indexed by absolute row position across every group, not per-group.
100% local Postgres — never touches the r6data API.

`mode` here is the objective type (Bomb, SecureArea, Hostage), not the playlist. A "last 3
ranked matches"-style question filters internally on `replay_matches.match_type` (Ranked,
QuickMatch, Standard, ...) but that field isn't itself part of the row shape.

### 2e. `source: "replay_match_detail"` — one match, round by round

Returned when a match-history question is about exactly one match ("how did I do in my
last game?"). A playlist qualifier narrows which match that is rather than downgrading the
answer to the 2d list shape: "my last ranked match" selects the most recent match whose
`match_type` matches the named playlist (issue #176).

```jsonc
{
  "sql": null,
  "rows": [],                          // always empty on this variant
  "match_detail": {
    "match_id": "...", "username": "GreasyJam", "played_at": "2026-07-23T21:40:00Z",
    "map": "Clubhouse", "mode": "Bomb", "blue_score": 4, "orange_score": 3,
    "won": true,                         // "username"'s own win/loss, resolved independently
                                          // of blue/orange (those are keyed to the recording
                                          // client's team, not necessarily "username" -- a
                                          // multi-player recording can be asked about any
                                          // captured player). null when undeterminable (a tie,
                                          // or missing team data).
    "duration_minutes": 22.5,            // approximate -- span between the first and last
                                          // round's recorded timestamp, plus the average
                                          // inter-round gap as a stand-in for the last round's
                                          // own length. null for a single-round recording or
                                          // missing round timestamps.
    "times_last_alive": 2,               // how many rounds "username" became the sole
                                          // surviving member of their team while an enemy was
                                          // still alive, regardless of whether they then won
                                          // or died -- broader than any round's is_clutch,
                                          // which also requires surviving AND winning. null
                                          // when raw_response is unavailable.
    "rounds": [                          // every captured player, grouped by side
      {
        "round_number": 0,
        "round_won": true,               // "username"'s own team's result for THIS round
                                          // (issue #143), derived from teams[].score against
                                          // the round's teams[].startingScore, falling back to
                                          // the previous round's scores (issue #315;
                                          // teams[].won is unreliable). null when
                                          // unresolvable. Tones the round tab strip.
        "attack": [ { "username": "GreasyJam", "operator": "Ace",
                      "kills": 2, "deaths": 1, "shots_fired": 74, "shots_hit": 21,
                      "shot_accuracy_pct": 28.4,
                      "headshots": 1,      // headshot KILLS, off the same kill feed as `kills`,
                                          // so never greater than `kills`. Null only on legacy
                                          // rows derived before that source change.
                      "headshot_pct": 4.76,  // headshots per shot HIT, not per kill; null when
                                          // shots_hit is 0. Numerator and denominator come from
                                          // different sources (kill feed vs hits telemetry), so
                                          // this can exceed 100 and has no read consumers. The
                                          // scoreboard's HS% column is headshots/kills instead,
                                          // computed client-side.
                      "primary_weapon": "R4-C", "secondary_weapon": "M45 MEUSOC",
                      "is_clutch": false,  // sole survivor who then survived AND won; the
                                          // round winner is resolved the same way as
                                          // round_won (issues #306, #315), so an
                                          // unresolvable round is never a clutch
                      "rank_points_at_match": 3100 },  // null if unresolved (most rows today)
                    ],   // no "side" key -- the grouping is the side
        "defense": [ /* same shape; empty on solo/local recordings */ ],
        "kill_feed": [                   // ordered chronologically; the clock counts DOWN
          { "type": "death",  "text": "Mxagic died",                "time_in_seconds": 113.0,
            "actor_operator": "Thermite" },
          { "type": "kill",   "text": "GreasyJam killed Xquiset",   "time_in_seconds": 81.0,
            "actor_operator": "Ash",
            "killer": "GreasyJam", "target": "Xquiset",
            "killer_operator": "Ash", "kill_cause": "R4-C", "kill_cause_confirmed": true,
            "target_operator": "Rook" },
          { "type": "plant",  "text": "GreasyJam planted the bomb", "time_in_seconds": 63.0,
            "actor_operator": "Ash" },
          { "type": "disable", "text": "MeanBarrel disabled the defuser",
            "time_in_seconds": 20.0, "actor_operator": "Rook" }
          // every entry gets "actor_operator" -- the acting player's operator (the killer for
          // a kill, the planter or the disabler for those events, the player who died for a
          // death), resolved from this round's loadouts[] by username. "kill" entries ALSO get
          // killer/target/*_operator and kill_cause/kill_cause_confirmed (actor_operator
          // duplicates killer_operator there -- kept universal so the frontend has one field
          // name regardless of event type). Any operator field can be null when the username
          // has no loadout entry (e.g. a bot, or a round rec-parser didn't capture the
          // player's loadout for).
          //
          // A "plant" entry whose named player was DEFENDING that round is rendered without a
          // name ("The bomb was planted") and with a null actor_operator. Attackers plant the
          // defuser and defenders disable it, so such an event names someone who cannot have
          // done it; the plant itself is real, so the entry stays, and no attacker is invented
          // to credit. A plant whose side cannot be resolved keeps its attribution.
          //
          // A "disable" is a defender stopping the planted defuser, and is deliberately not
          // called a defuse: the defuser is what defuses the bomb, and that outcome wins the
          // round for the ATTACKERS.
          //
          // kill_cause is what caused the kill: a primary OR secondary weapon, a gadget, a
          // unique ability, or "MELEE". It comes from r6-rec-parser's per-kill `cause` (v0.2.7+)
          // and so is independent of loadouts.
          //
          // kill_cause_confirmed says whether that is a fact or an inference. The parser
          // extracts a cause id for every kill but can only name about two thirds of them; for
          // the rest kill_cause falls back to the killer's PRIMARY weapon and this flag is
          // false. Consumers must not present an unconfirmed cause as fact -- the chat UI dims
          // the icon and appends "(weapon not confirmed)" to its label. kill_cause is null only
          // when neither a named cause nor a loadout primary exists, and the flag is then false.
        ],
        "engagements": [ /* the replay endpoint's shape for this round, plus "caption"; [] when unavailable */ ],
        "origin": 195.0,   // the replay endpoint's own round-start timer, so an engagement's
                           // elapsed kill_t converts back to the kill feed's countdown clock
                           // (origin - kill_t); null when the round has no readable positions
        "hit_link": { "hits_total": 19, "linked": 11, "pct": 57.9 }  // mirrors the replay
                           // endpoint's own hit_link for this round; null before parser 0.4.0
                           // or without a census
      }
    ]
  },
  "explanation": "...",                // LLM match summary, or null
  "highlight_round": 1,                // 0-based round_number, deterministic, not LLM-chosen:
                                        // "username"'s first clutch round, else their
                                        // highest-kill round (ties toward the more recent
                                        // round), else their most recent round. null when
                                        // there's no match_detail to highlight into. Bounds
                                        // the narration caption budget and the frontend's
                                        // highlightRoundIndex; the round tabs themselves open
                                        // on R1 regardless.
  "error": null, "retries": 0,
  "source": "replay_match_detail"
}
```

Chat bubble shows `explanation`; viz renders match tiles (scoped to `username`), a launch card
with two actions ("View Match Replay" and "Investigate Individual Fights", the latter listing
every engagement across the whole match, not just one round), and a round-tabs card carrying
both sides' scoreboards and that round's kill feed. `username` is echoed back precisely so the
tiles can stay player-scoped now that `rounds[]` holds the whole lobby. The round-tabs card
always opens on R1, so the player picks a round themselves; it tone-highlights `username`'s own
scoreboard row regardless of which round is open. `highlight_round` still resolves to an array
index on the card (`highlightRoundIndex`), kept for a future "jump to the interesting round"
affordance, but nothing auto-selects it.

`rounds[].origin` is the same `origin` the replay endpoint returns for that round. The card
needs it because `engagements[].kill_t` is elapsed while `kill_feed[].time_in_seconds` counts
down, so without it the two lists would show different clocks for the same kill.

`rounds[].hit_link` is the same `hit_link` the replay endpoint returns for that round; see
below for what it means.

`rounds[].engagements` carries the same list as the replay endpoint for that round, built by the
same `replay_positions` helpers off the same stored JSON, so the card and the clip agree. It is
`[]` for a round with no stored raw data, no captured positions, or a positions block that
cannot be read -- that last case is contained per round, so a malformed round costs only its own
engagements, never the scoreboard or the match card.

Each engagement here also carries `"caption"`: a narrated string for at most two of `username`'s
own fights (as killer or victim) in the round named by `highlight_round`, `null` for every other
engagement. `narrate_rows()` writes it from the engagement's own `facts` -- reusing
`facts.first_shot.player` under the name `first_shot_player`, never the stored `first_shooter`
column, so every number in the caption traces back to the same rays and window -- plus a scope
note telling the model to say "field of view" rather than "could see" (walls aren't in the data)
and to name at most one thing to work on. The caption hedges hit counts by the round's own
`hit_link.pct`: below `HIT_LINK_FIRM_PCT` (80) it says "at least N landed" and never calls a shot
a miss, at or above it "N of M shots landed" is fair. `null` on narration failure or when the
budget of two is spent, same as `explanation`.

The flat `engagements` and `play_by_play` fields were removed in v3.53 (issue #60) rather than
kept alongside the per-round shape -- single consumer, no external API contract to preserve.
`replay_engagements` the table still exists, still backs the coaching-signal path, and is what
`rounds[].engagements` above is built from.

### The replay endpoint this answer's "View Match Replay" card opens: GET `/api/replay/{match_id}/{round_number}`

Not an `/api/ask` answer variant — a standalone REST endpoint the frontend fetches directly when
the user clicks the launch card above, identified by `match_id` and `round_number` rather than a
question (ADR-0015). The frontend fetches it lazily, once per round, from `VizPanel`'s own
`openReplay` UI state — never through the chat's question/answer flow or `history`.

Request: path params only (`match_id: str`, `round_number: int`), no body.

Response, one of two shapes, both `200` (never a non-2xx — the never-raise contract, ADR-0005):

```jsonc
// available: true — one entry per player captured in this round
{
  "available": true,
  "duration_s": 187.4,
  "origin": 195.0,                    // round's nominal timer at round start; real game clock is origin - elapsed
  "teams": {                          // the score entering THIS round (not after it) -- null entries if unavailable
    "your_team": { "role": "defense", "score": 0 },
    "enemy_team": { "role": "attack", "score": 1 }
  },
  "players": [
    {
      "username": "GreasyJam",
      "side": "attack",                  // "attack" | "defense" | null (side/operator unresolved)
      "operator": "Ace",                 // or null
      "frames": [                        // one per recorded tick, elapsed seconds ascending
        { "t": 0.0, "x": 12.4, "y": -3.1, "z": 0.0, "yaw": 87.5, "lean": 0, "pitch": -2.1 },   // yaw/pitch null if unresolved
        { "t": 0.035, "x": 12.6, "y": -3.0, "z": 0.0, "yaw": 88.1, "lean": 1, "pitch": 4.8 }   // lean -1 left, 0 centered, 1 right
      ],
      "death": { "t": 94.2, "x": 10.1, "y": -1.4, "z": 0.0 },  // or null if the player survived the round
      "shot_times": [12.4, 12.8, 45.0],                       // elapsed seconds of each trigger-pull; [] if none/unresolved
      "shots": [                                               // one per ray attributed to this player, elapsed ascending (v3.73)
        { "t": 12.4, "x": 12.4, "y": -3.1, "z": 1.18, "yaw": 87.5, "pitch": -2.0, "range_m": 14.2,
          "hit": null, "target": null }                        // hit/target populate once the parser links rays to hits
      ]
    }
  ],
  "unattributed_shots": 374,    // rays with no shooter this round; never placed on a player
  "hit_link": { "hits_total": 19, "linked": 11, "pct": 57.9 },   // null before parser 0.4.0 or without a census
  "engagements": [              // this round's stored kills, kill_t ascending (v3.73); [] if none
    {
      "id": 8412,
      "killer": "GreasyJam", "victim": "Mxagic",
      "kill_t": 94.2,                   // elapsed seconds, the same basis as frames[].t
      "first_shooter": "GreasyJam",     // from replay_engagements, not recomputed here
      "outcome": "won", "headshot": true,
      "kill_cause": "R4-C", "kill_cause_confirmed": true,
      "clip": { "start_t": 88.9, "end_t": 95.2 },   // clamped to [0, duration_s]
      "facts": {
        "first_sight": { "player": "GreasyJam", "t": 91.9, "lead_s": 0.4 },
        "first_shot":  { "player": "GreasyJam", "t": 92.4, "lead_s": 0.6 },
        "reaction_s": 0.5,              // first sight to that player's own first shot; null if either is unknown
        "shots": { "a": 6, "b": 2 },    // a is the killer, b the victim, over the 10 s before the kill
        "hits": { "a": 3, "b": 1 },     // null until the parser links rays to hits
        "closest_miss_deg": { "a": 1.2, "b": 4.8 },   // null when no miss was aimed at the other player
        "distance_m": 11.3,             // ground distance at the kill; null without both traces
        "victim_moving": true,          // moved more than 0.5 m in the second before dying; null without frames
        "coverage": { "a_rays": true, "b_rays": true, "a_trace": true, "b_trace": true,
                      "hit_link_pct": 57.9 }   // the round's own hit_link.pct, or null; see below
      }
    }
  ]
}
// available: false — no stored data, wrong source, out-of-range round, or no captured positions
{ "available": false, "reason": "no positions captured for this round" }
```

`get_match_replay()` (`data/replay_positions.py`) reads the same `raw_response` JSON
`replay_ingest.py` already stores per match — no new ingestion, no LLM involvement. The position,
yaw, lean and pitch channels keep their own independent source rates: `domain/position_frames.py`
unions them onto the recording's real tick timestamps and holds each channel between its own
samples, so every value returned is a recorded sample or a hold of one, never an interpolation.
Lean and pitch contribute a timestamp only where their value changes, since a repeat carries no
information a hold does not already reproduce. Native ticks run at about 28.6 Hz, so a frame gap
is typically 0.035s rather than a fixed step.

`lean` is the player's applied lean direction (-1 left, 0 centered, 1 right), available from
r6-rec-parser 0.4.2. It is `null` on every frame of a match parsed before that version, so a
consumer must degrade rather than assume centered. Like every other channel it is held rather than
interpolated, and being categorical it is the reason nothing else is either: a midpoint between a
left and a right lean would be a centered frame the player never had. The parser decodes direction only,
so there is no lean amount or camera offset in the payload.

`pitch` is the player's per-tick look pitch in degrees, positive up, available from
r6-rec-parser 0.4.3. It is `null` on every frame of a match parsed before that version, so a
consumer must degrade rather than assume a level camera. The engine clamps it to plus or minus
75 degrees. It is a world angle: a consumer projecting a target relative to the camera's aim has
to subtract it, as the first-person panel does.

`shot_times` comes from `raw_response.rounds[i].shots` (individual trigger-pull events, not a
continuous firing state) grouped by `shooter` username and converted to elapsed seconds via the
same `origin` basis as `frames`/`death`. A shot with no resolved `shooter` (unattributed) is
dropped, never guessed onto a player.

`shots` come from `raw_response.rounds[i].shotRays`; `range_m` is where the ray met the level
(it passes through players); `hit` is `true`/`false` only when the parser emitted `hitIndex`,
`null` before that; `target` is the parser's nearest-player judgment `{player, miss_deg,
distance_m}` when present.

`engagements` joins the stored `replay_engagements` rows for this round to the frames and shots
above. The row supplies the identities and the outcome (`first_shooter`, `outcome`, `headshot`,
`kill_cause`); `clip` and `facts` are computed at request time by the pure functions in
`domain/engagement_facts.py`, never stored (ADR-0021). `kill_t` converts the row's countdown
`time_in_seconds` to elapsed via the same `origin` basis as `frames`. "In view" behind
`first_sight` is a 45-degree solid-angle facing cone (bearing and elevation together, around a
level aim) within 30 m ground distance, not line of sight; walls are not in the data. The
parser's yaw is a quarter turn from math convention (`yaw = atan2(dy, dx) - 90`); the facts
convert before comparing. A row whose player is missing from `players` still appears, with
empty frames and shots and the `coverage` flags saying so. Any failure computing the list degrades
it to `[]`; the
frames are never disturbed.

`hit_link` reads `raw_response.rounds[i]._census.shotRays.hitLink`, the parser's own count of
how many of the round's hits it could tie back to a specific bullet (`geometric` + `timeOnly`
out of `hitsTotal`); it is `null` for a match parsed before parser 0.4.0 introduced that link,
or for a round with no census at all. The ray channel misses some bullets (parser #41 is the
tracking issue on that side), so `linked` is a lower bound on real hits and an unlinked hit is
never read as a miss. On a `timeOnly` link the parser has not traced the ray geometrically, so
`shots[].target` is its nearest-player guess rather than the actual victim by construction; a hit
flash driven by that shot can land on a bystander standing near the real target.

`teams` comes from `raw_response.rounds[i].teams`, always 2 entries named literally `"YOUR
TEAM"`/`"ENEMY TEAM"` (the replay header's own labels, from the recording player's perspective,
not a real clan/lobby name) -- matched by name, not position, since which index is "yours" isn't
guaranteed stable. `score` is each team's `startingScore` (entering this round), not `score`
(after this round's result) -- the value the in-game HUD actually shows during playback.

`roster_ranges` is the per-component min and max across the same scored roster, and is what
the radar scales each axis by (issue #287). The raw component values are not comparable across
axes -- `kd` is normalized 0-100 while the rest are raw percentages, so an identical 100 means
"K/D at or above 1.3" on one axis and "100%" on another. An absolute quality scale is not
available: the evaluation knowledge base defines bands for win rate and K/D only, which is why
every other component carries `tier: null`. Scaling against the player's own roster needs no
thresholds the data does not have. Frontend-only, like `roster_average`, and `null` for a
roster under two operators -- the frontend falls back to raw values then, and for any response
predating the field.

### 2f. `source: "replay_coaching_signal"` — weakest map / gunfight / positioning

Row shape depends on `stat_type` (never itself present in the payload — the frontend
descriptor keys on which fields are present instead). `weakest_map` returns one row per map
that meets the minimum-rounds gate, **weakest first by `score`**; the paired-rate `stat_type`s
return exactly one row.

`score` (0-100, higher is stronger) is `domain/map_weakness.py`'s blend of win rate and shot
accuracy, each shrunk toward the player's own overall figure by how much data backs that map,
so a single match cannot top or bottom the list on one result. Ordering was accuracy alone
until issue #282, which is why the frontend still falls back to `accuracy` when `score` is
absent. `win_rate` is `null` for a map whose results could not be resolved; such a map is
ranked on accuracy against the player's baseline rather than treated as losses.

```jsonc
// weakest_map -- every qualifying map, not just the single worst one (issue #206)
{ "rows": [
  { "map": "Calypso Casino", "accuracy": 13.15, "rounds": 3,
    "win_rate": 0.0, "matches": 2, "score": 26.55 },
  { "map": "Chalet", "accuracy": 10.05, "rounds": 6,
    "win_rate": 66.7, "matches": 3, "score": 42.31 }
], ... }
// first_shooter_win_rate
{ "rows": [ { "shot_first_win_rate": 71.43, "shot_first_engagements": 84,
              "not_shot_first_win_rate": 38.2, "not_shot_first_engagements": 66 } ], ... }
// positioning_approach
{ "rows": [ { "holding_win_rate": 55.0, "holding_engagements": 40,
              "swinging_win_rate": 44.0, "swinging_engagements": 71 } ], ... }
// accuracy_trend -- one row per side with >= 1 round present (issue #214)
{ "rows": [
  { "side": "Attacker", "accuracy": 28.4, "trend": "improving", "rounds": 20 },
  { "side": "Defender", "accuracy": 35.1, "trend": "stable", "rounds": 15 }
], ... }
// recoil_control -- one row per side with burst data (v3.69)
{ "rows": [
  { "side": "Attacker", "avg_vertical_drift_deg": 5.2, "avg_abs_vertical_drift_deg": 5.6,
    "avg_spread_deg": 1.5, "median_first_pitch_deg": -6.0, "tap_ratio": 0.25, "rounds": 16,
    "trend": "improving", "ray_coverage_pct": 90.0 },
  { "side": "Defender", "avg_vertical_drift_deg": 7.1, "avg_abs_vertical_drift_deg": 7.4,
    "avg_spread_deg": 2.0, "median_first_pitch_deg": -8.0, "tap_ratio": 0.3, "rounds": 8,
    "trend": "declining", "ray_coverage_pct": 90.0 }
], ... }
```

`avg_vertical_drift_deg` is signed (which way the muzzle tends to go); `avg_abs_vertical_drift_deg`
is the size of the drift, and `trend` runs on it, since a round mixing rising and falling bursts
cancels toward 0 in the signed mean (issue #334).

`recoil_control` answers also carry a top-level `spray` key beside `rows` (v3.72), the data for
the per-weapon spray cards; it is `null` when no weapon has at least 5 bursts of 3+ bullets:

```jsonc
"spray": {
  "min_shots": 3,
  "weapons": [
    { "weapon": "PDW9", "bursts": 46, "shown": 40,
      "avg_abs_vertical_drift_deg": 2.75, "avg_spread_deg": 2.36, "kill_bursts": 6,
      "paths": [ [[0, 0], [0.3, 1.1], [0.5, 2.4]], /* ...up to 40, oldest first */ ],
      "kills": [0, 1, 0 /* parallel to paths */] }
    /* ...up to 3 weapons, most bursts first */
  ]
}
```

A path entry is `[dyaw, dpitch]` in degrees from the burst's first bullet, pitch positive up. A
third element (`1` hit, `0` miss) is reserved for when the parser links rays to hits; readers must
accept both lengths. `weapon` is the loadout primary, not confirmed per bullet. Narration never
sees `spray`.

Win rates are 0-100 scale, not 0-1 fractions. `trend` is `"improving"` | `"declining"` |
`"stable"` | `null` (too few rounds on that side to say).

Envelope is otherwise identical to 2d (`sql: null`, `retries: 0`, plus `narration`).
`weakest_map` renders as a ranked `bars` card (MAP ACCURACY, descending like every other bars
card so charts stay visually consistent app-wide), with the map(s) tied for lowest accuracy
tagged a `bad` tone rather than sorted to the top (issue #206, superseding the unshipped part
of #137/#138), plus a verdict line naming the weakest map, its accuracy, and its rounds (issue
#218). The two paired-rate shapes render as a `rate-comparison` card: two horizontal bars
(percent + sample-size sub-label) plus a one-line verdict naming the higher-rate side and the
delta; a bucket under a stricter display-only sample-size bar (20, independent of the
backend's own hard-floor `MIN_ENGAGEMENTS_FOR_*` gates) gets a LOW SAMPLE badge and the
verdict gains a "treat as provisional" caveat (issue #219). `accuracy_trend` renders as a
`tiles` card (one tile per side, an arrow suffix for improving/declining/stable, `good`/`bad`
tone for improving/declining) — a genuinely computed trend that previously reached only the
evaluation explanation's LLM prompt, never a player-visible answer of its own (issue #214).
100% local Postgres (added v3.36 — these questions previously misrouted to evaluation;
dedicated viz added v3.59, issue #137). `recoil_control` renders as a `tiles` card (RECOIL
CONTROL, one tile per side showing average vertical drift in degrees with the same arrow and
tone convention; `trend` runs on the magnitude of the drift, so improving means the aim
ends a burst closer to where it started whichever direction it wandered; a COVERAGE tile
appears only when under 80% of the round's shots could be attributed; a side with no
multi-bullet bursts shows `taps only`). Degrees, not percentages: there is no reference for a
good value yet, so no grade is shown.

**The deterministic verdict line is a generic card mechanism, not specific to
`rate-comparison`** (issue #218): any card sets a `verdict` string and the viz panel renders
it below that card's own content, always computed by the descriptor, never the LLM. Currently
set by `rate-comparison`, `weakest_map`'s `bars` card, `replay_match_history`'s summary
`tiles` (2d, "Won N of M, X.XX K/D" when at least one shown match has a known result), and the
two-player career `compare` card (2b, "Player leads on N of M metrics" or "Even across N
ranked metrics," counting only `ranked: true` metrics and omitted when none survive).

### 2g. `source: "out_of_scope"`

```jsonc
{ "sql": null, "rows": [], "retries": 0, "source": "out_of_scope",
  "error": "That's outside what I can help with — I only answer questions about Rainbow Six Siege stats, operators, weapons, maps, and players." }
```

The refusal is delivered *as the `error` string* — the chat bubble shows it, the viz
panel skips it.

### 2h. Bare error (contract breach)

`{"error": "..."}` with no other fields — only when `answer()` itself raised, which the
never-raise contract is supposed to prevent. `renderAnswer()` handles it via the same
`error`-first branch.

---

## 2i. The hosted proxy's contract (desktop builds only)

Not part of the backend<->frontend surface: this is what `clients/proxy_client.py` speaks to
`siege_coach_proxy/` when `PROXY_URL` is set (ADR-0018). Every request carries
`X-Invite-Code` and `X-App-Version`.

| Endpoint | Body / params | 200 response |
|---|---|---|
| `POST /v1/ask-model` | the `ask_model()` kwargs: `model`, `messages`, `max_tokens`, `temperature`, optional `system` (string or cache_control block list) | `{"text": str, "usage": {input_tokens, output_tokens, cache_creation_input_tokens, cache_read_input_tokens}}` |
| `POST /v1/embed` | `{"texts": [str], "input_type": "query"}` | `{"embeddings": [[float, ...]]}` |
| `GET /v1/r6data` | `path` (one of `/r6/api/v2/profile`, `/r6/api/v2/operators`) plus r6data's query params, forwarded verbatim | `{"status": <r6data HTTP status>, "body": <r6data body text>}` -- the backend re-applies its own r6data status handling to these |
| `GET /v1/whoami` | none | `{"label", "daily_token_cap", "daily_r6data_cap", "used_today": {tokens, llm_calls, r6data_calls}}` |
| `GET /v1/health` | none, no code needed | `{"ok": true, "min_app_version": str|null}` |

Rejections are `{"error": {"code", "message", ...}}` with `message` safe to show verbatim:
`401 invalid_invite_code`, `426 upgrade_required` (+`min_version`), `429 quota_exceeded`
(+`resets_at`, next UTC midnight) or `429 shared_r6data_budget` (+`resets_at`, next minute),
`400 model_not_allowed`, `413` prompt or embed too large, `502 upstream_error`. The backend
remembers 401/426/429 and refuses `answer()` up front with the same message until the reset
passes (`source: "proxy"`, `error: message`).

## 3. Conversation state contract

The server keeps **no** conversation state. Each `/api/ask` request carries the full
history, rebuilt by the frontend on every turn:

- The frontend stores, per turn: the question, the **rendered answer string** (the exact
  text shown in the chat bubble — narration/explanation/error, *not* the raw result
  dict), and the raw result (kept only client-side, for the viz panel).
- `buildHistory()` sends `{question, answer}` pairs for every completed turn — the
  in-flight turn (answer still `null`) is excluded.
- Server-side, `resolve_followup()` uses that transcript to rewrite the new question
  into a standalone one ("what about on defense?" → "What is GreasyJam's K/D on
  defense?"), so nothing downstream ever needs history. First turn (`history: []`)
  skips the LLM call entirely. Only the most recent `FOLLOWUP_MAX_TURNS` (6) turns are
  sent to the model, with each answer truncated to `FOLLOWUP_MAX_ANSWER_CHARS` (200)
  characters — the frontend still sends the full, untruncated history; the cap is
  applied server-side only.

Implication worth knowing: since history contains the *prose* answers rather than raw
rows, follow-up resolution can only carry forward facts that made it into a chat bubble.

## 4. The welcome / ingestion polling flow

**Example Data mode** bypasses this flow entirely: the welcome card's secondary button stores
`{gamertag: 'GreasyJam', replayDir: null, example: true}` and goes straight to chat; every
`/api/ask` then carries `gamertag: 'GreasyJam'`, whose replay rows come from the first-run
seed. `TopBar` shows an "Example data" chip while that profile is active.

```mermaid
sequenceDiagram
    participant W as WelcomeCard
    participant S as server.py
    participant T as ingest thread

    W->>S: POST /api/setup {gamertag, replay_dir}
    Note over S: validates both fields independently<br/>(gamertag against r6data, folder for .rec files)
    alt any field invalid
        S-->>W: {ok: false, errors: {gamertag, replay_dir}}
        Note over W: shows field-level errors, user fixes and resubmits
    else both valid
        S->>T: start daemon thread (if none running)
        S-->>W: {ok: true, errors: {gamertag: null, replay_dir: null}}
        loop poll every tick until a terminal state (5 consecutive fetch failures = bail)
            W->>S: GET /api/ingest-status
            S-->>W: {state: "running", matches_done, matches_total, rounds_ingested, phase}
        end
        W->>S: GET /api/ingest-status
        S-->>W: {state: "done", ...}
        Note over W: on "done" OR "error" it hands off to the chat view<br/>(a failed ingest doesn't block chatting) and App saves<br/>{gamertag, replayDir} to localStorage as the profile
    end
```

The poll loop's failure tolerance lives in `pollState.js` (`nextPollState()`): a
successful poll resets the failure counter; `MAX_CONSECUTIVE_POLL_FAILURES` (5)
consecutive failed fetches abort into an error state. `state: "error"` from the server
(ingestion itself blew up) also ends the loop.
