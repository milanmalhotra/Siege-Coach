# Eval Expansion Design (Phase 3.5.1)

**Status:** Approved for implementation planning
**Context:** Siege Coach closed Phase 3 at 39/39 (100%) historical eval + 5/5 (100%) live-data
smoke eval, with no known bugs. Before starting the Phase 4 writeup, the user identified three
independent gaps to close first (documented in `siege-coach-plan.md` as Phase 3.5): broader eval
coverage, live-player vector retrieval, and a chat UI. This spec covers the first of those three:
**eval expansion** — specifically, growing the eval set to cover realistic user question types
that the current 39 historical + 5 live-smoke cases don't test.

## Why this isn't just "write more JSON cases"

The user supplied 20 candidate real-user questions. Investigating them revealed that most
require either data the system doesn't have, or a capability (multi-player comparison, a
"my identity" concept, an out-of-scope intent) that doesn't exist in `router.py`/`agent.py`
yet. Eval cases can't test a capability that doesn't exist, so this spec includes the small,
bounded architecture changes needed as prerequisites — the eval cases layer on top of them.

## In scope for this pass

Question categories, and what each needs:

| Category | Needs | Test surface |
|---|---|---|
| Historical comparisons (operator vs operator) | Nothing new — existing SQL path | `cases.json` |
| Historical chained/stacked filters | Nothing new — existing SQL path | `cases.json` |
| Historical ambiguous questions ("How good is Ash?") | Policy only (see below) | `cases.json` |
| Historical out-of-scope/off-topic questions | New `out_of_scope` router intent | `cases.json` |
| Live player-vs-player comparison | Router: multi-username extraction; `answer_live`: fetch+compare both | `live_cases.json` |
| Live phrasing variety (platform stated, casual phrasing, edge-case usernames) | Nothing new | `live_cases.json` |
| Live "my/I" question → clarifying question | Router: recognize first-person phrasing as `live_player` intent; `agent.py`: real clarifying-question response | `live_cases.json` |
| Live playtime ("how much has X played") | Nothing new — sum `timePlayedMs` across `operator_stats` rows | `live_cases.json` |
| Live weakness/best-operator/main-recommendation (explicit username) | Nothing new — existing `operator_stats` + `shape_live_rows` | `live_cases.json` |
| Live ban lookup ("has X been banned, and why?") | New `ban_status` stat_type: `live_client.fetch_is_banned`, `live_stats.py` normalization, router classification | `live_cases.json` |
| Live season trend/history ("am I improving?") | New `season_history` stat_type: `live_client.fetch_seasons_stats`, `live_stats.py` normalization, router classification | `live_cases.json` (structural only — see scope note) |

### Scope note: no natural-language explanation layer

Today, `agent.answer()` returns raw rows; there is no step that explains the numbers in prose.
This spec does **not** add one. For ambiguous historical questions, "pick a reasonable
interpretation and say so" means the agent picks a defensible metric and the result's column
name reflects it (e.g. `ash_win_rate_pct`) — not a natural-language sentence. For "am I
improving?", the agent returns season-by-season rows (checkable structurally: has `kd_ratio`,
`rank_points`, ordered most-recent-first) rather than a computed "yes/no, because X" verdict.
Actually explaining answers in prose is chat-UI-era scope (Phase 3.5.3), not this pass.

## Explicitly out of scope / backlog

Carried over from the original triage, now with sharper reasoning from the r6data API research:

- **Cheating "evidence"/inference, smurfing detection** — no data source grounds an inference
  like this safely; asserting a *named, real player* is cheating without solid grounding is a
  defamation/harassment risk. (The `ban_status` feature above is different in kind: it reports
  Ubisoft's own recorded ban history, not an AI-generated accusation.)
- **Aim-anomaly comparison to Champions** — no aim-tracking data exists anywhere in this stack.
- **Report frequency / suspicious-match counts** — no such data is exposed by r6data beyond the
  ban record itself.
- **Charm-season lookup** — `charms.csv` is explicitly excluded from loading per the project's
  existing data notes; would need to be loaded and checked for a season mapping first.
- **Attack/defend strategy guides** — no strategy knowledge base exists; the model's own
  training knowledge would be ungrounded and goes stale as the game patches.
- **Nemesis / "who kills me most"** — requires r6data's replay API, which (a) only ingests
  matches the user has personally uploaded as `.rec` files (not a free pull of arbitrary match
  history, 10 stored matches on the free tier), and (b) has an unconfirmed per-kill field
  schema — the docs show placeholder objects; the killer/victim/weapon/timestamp shape is
  inferred from an unrelated open-source replay parser, not verified against r6data's own API.
  Needs a real verification pass with an uploaded replay before it's buildable at all.
- **MMR squad-gap rule** — a static game-design fact, not a data question. Doesn't fit the SQL
  or live-player path; would need a third "general knowledge" intent, which is its own
  discussion, not a natural fit for "eval expansion."

## Architecture changes

### 1. `router.py`

- `classify_intent()` changes from extracting a single `username` to a `usernames: List[str]`
  field (1 or 2 entries) — needed for player-vs-player comparison questions.
- Add a third top-level intent: `"out_of_scope"`, for questions unrelated to Siege data
  entirely (e.g. "what's the weather in Paris?"). The classifier prompt gets a rule: if the
  question isn't about Siege operators/weapons/maps/matches/players at all, classify as
  `out_of_scope` rather than forcing it into `historical`.
- Add a rule recognizing first-person phrasing ("I", "my", "me") as `live_player` intent even
  when no username is stated — this currently misroutes to `historical` (confirmed via direct
  test: "What is my K/D?" → `{"intent": "historical", "username": None, ...}`, which would
  generate nonsensical SQL against a dataset with no player-identity column at all).
- Extend the `stat_type` enum with two new values: `"ban_status"` and `"season_history"`, with
  classification guidance (ban/cheating/reported phrasing → `ban_status`; improving/trend/
  history/season-over-season phrasing → `season_history`).

### 2. `agent/live_client.py`

Two new functions, following the existing pattern (raw HTTP transport only, no caching/budget
logic — that stays in `live_stats.py`):

```python
def fetch_seasons_stats(username: str, platform: str) -> dict:
    return _request({"type": "seasonsStats", "nameOnPlatform": username, "platformType": platform})

def fetch_is_banned(username: str, platform: str) -> dict:
    return _request({"type": "isBanned", "nameOnPlatform": username, "platformType": platform})
```

Both verified live against `GreasyJam`/`uplay`: `isBanned` returns
`{"username", "platform", "isBanned", "banAlerts": [...]}`; `seasonsStats` returns
`{"data": {"platformInfo", "metadata", "segments": [{"type": "season", "attributes": {"season",
"gamemode", "sessionType"}, "metadata": {"name", "seasonName", "shortName", ...}, "stats": {
"matchesPlayed", "matchesWon", "matchesLost", "kills", "deaths", "kdRatio", "rankPoints",
"maxRankPoints"}}, ...]}}` — one segment per season, most recent first in the observed response.

### 3. `agent/live_stats.py`

- Add both new stat_types to `FETCHERS`.
- `normalize_live_rows()` gets two new branches:
  - `"ban_status"` → single row: `{"is_banned": bool, "ban_count": int, "reasons": [str, ...],
    "most_recent_ban_date": str|None}`, derived from `banAlerts`.
  - `"season_history"` → one row per segment: `{"season": int, "season_name": str,
    "matches_played": int, "matches_won": int, "matches_lost": int, "kd_ratio": float,
    "rank_points": int, "max_rank_points": int}`, in the order the API returns them
    (most-recent-first, per the verified real response).
- Caching (`live_stats_cache`, 24h TTL) and budget tracking apply unchanged — these are just two
  more `stat_type` values in the same existing pipeline.

### 4. `agent/agent.py`

- `answer_live()` handles 1 or 2 usernames. With 2, it calls `get_live_stats` for each and
  passes both row sets to `shape_live_rows` (or a small comparison-specific variant) so the
  model can select/contrast the relevant fields — e.g. "who's better" resolves to comparing
  `kd`/`rank_points` between the two fetched profiles.
- When `live_player` intent has no username (including the "my/I" case), return a real
  clarifying-question response — e.g. `{"error": "Which player? Please give me your gamertag
  and platform (PC/PSN/Xbox)."}` — replacing today's flatter "Please specify a player username."
  message with wording that reads as an actual clarifying question, consistent with how the
  user wants first-person questions handled (asking for their gamertag rather than assuming an
  identity via config).
- Add a branch for `out_of_scope` intent: return a polite decline (no SQL generation attempted,
  no live API call attempted).

## Test accounts

Two real, verified-reachable accounts for live-path eval cases, both PC/`uplay`:
- `GreasyJam` — existing, used throughout v3.4–v3.7 testing.
- `Xquiset` — new, supplied by the user specifically for two-player comparison cases; verified
  reachable via a live `stats` call during this design pass.

## Error handling

- Unknown/unparseable classifier output: unchanged — falls back to `historical` (existing,
  tested behavior, e.g. `router.classify_intent`'s existing try/except).
- `out_of_scope` questions: never reach SQL generation or the live API — decline immediately
  after classification.
- Live comparison with one of two usernames not found: return the error for the failing lookup
  plus whatever succeeded, rather than discarding the whole comparison (exact shape to be
  decided during implementation planning — flagged here as an open question, not a blocking
  one, since it affects a small number of eval cases either way).

## Testing

- New historical cases (comparisons, chained filters, ambiguous, out-of-scope) added to
  `eval/cases.json`, scored via the existing exact/value-based comparator in `run_eval.py`
  (except out-of-scope cases, which need a structural check — "did the agent decline without
  attempting SQL" — rather than a row-value comparison; likely needs a small
  `run_eval.py` extension to handle a `expect_decline` case shape, to be worked out in the
  implementation plan).
- New live cases (comparison, phrasing variety, my/I clarifying question, playtime, weakness/
  best-operator/main, ban lookup, season trend) added to `eval/live_cases.json`, scored via the
  existing structural `run_live_smoke.py` harness (field-presence/type checks), which already
  supports this pattern.
- Re-run the full 39-case historical eval and 5-case live smoke eval after these changes to
  confirm no regressions, same as every prior version in this project's history.

## Open items to verify during implementation

- Exact comparison-answer shape for two-username `answer_live` calls (return both full row
  sets with a comparison note, vs. a single merged/diffed row) — small decision, doesn't change
  the overall design.
- Whether `run_eval.py` needs a new case shape (`expect_decline`) for out-of-scope cases, or
  whether these are better tested through `run_live_smoke.py`-style structural checking instead
  of the value-based historical comparator. Likely the latter, since "did it decline" isn't a
  row-value comparison — to be resolved when the implementation plan is written.
