# Changelog

## v3.8 — Fixed hostage_defender_winrate (role vs. winrole confusion)
**Historical eval score: 39/39 (100%)**

### Root cause
The agent's generated SQL for "What is the defender win rate in Hostage mode?" was:
```sql
SELECT ROUND(100.0 * SUM(CASE WHEN winrole = 'Defender' THEN 1 ELSE 0 END)
  / COUNT(DISTINCT matchid || '-' || roundnumber), 2) AS defender_win_rate
FROM round_performance WHERE gamemode = 'HOSTAGE';
```
This confused two different columns: `role` (which side *this row's player* played) and
`winrole` (which side *won* the round — the same value repeated across all ~10 player-rows of
that round). With no `role` filter, the numerator summed rows from both attackers and
defenders in defender-won rounds, while the denominator counted distinct rounds instead of
rows — a numerator/denominator granularity mismatch that produced win rates over 100%
(observed: 503.94%).

### What changed
- `agent/embed_schema.py` — the `win_rate_calculation` schema chunk (already retrieved for this
  question — this was a prompt-quality bug, not a retrieval-recall bug) now explicitly
  distinguishes `role` from `winrole` and calls out the exact failure mode: don't filter/count
  on `winrole` instead of `role`, and don't use `COUNT(DISTINCT matchid, roundnumber)` as the
  denominator.
- Re-ran `agent/embed_schema.py` to re-embed and upsert the updated chunk.

### Verification
- Direct re-run of the question: agent now generates `WHERE role = 'Defender' AND gamemode =
  'HOSTAGE'` with plain `COUNT(*)`, returning `55.41` — exact match.
- Full 39-case historical eval: **39/39 (100%)**, no regressions.

### Status
This was the last known open item from Phase 3. Phase 3 is now fully closed: self-correcting
retry loop, 39/39 historical eval, live-player questions answered end-to-end, live-data eval
harness at 5/5. Next up: Phase 4, the writeup.

---

## v3.7 — Live-data eval harness
**Live smoke score: 5/5 (100%)**

### What changed
- `eval/live_cases.json` — 5 structural cases: three real questions about a known player
  (`GreasyJam`) covering all three stat types (`stats`, `operator_stats`, `account_info`), one
  deliberately nonexistent username (exercises the not-found path), and one historical question
  that must NOT route to the live path (a free router-boundary check — costs no API quota).
- `eval/run_live_smoke.py` — a separate runner from `run_eval.py`, on purpose. Live player
  stats change over time, so there's no fixed expected answer to seed. Instead each case
  declares what a *correct-shaped* answer looks like: expected intent/source, whether an error
  is expected, and a `required_fields` map of field name -> type that the returned rows must
  satisfy. Saves timestamped results to `eval/results/` alongside the historical eval runs.

### What was found
- First run: 4/5. The `rank` field from the live `stats` endpoint is a numeric tier ID (e.g.
  `22`), not a string rank name like "Platinum" — my case had assumed the wrong type. Not an
  agent bug: `live_stats.py`'s `normalize_live_rows()` correctly passes through whatever the API
  returns, and the numeric ID is consistent with how the historical `ranks` table maps numeric
  MMR ranges to names. Fixed the case's expected type; re-ran to **5/5 (100%)**.

### Status
Closes the one open item from Phase 3 (`live_smoke_eval_harness`). Historical eval remains at
38/39 (97%) — the known `hostage_defender_winrate` bug is still open and untouched by this work.

---

## v3.6 — Router wiring: agent.answer() can now handle live-player questions
**Historical eval score: 38/39 (97%) — unchanged, confirming zero regression.**

### What changed
- `agent/router.py` — `classify_intent(question)`, reuses `ask_model()` (no separate
  Anthropic client) to classify a question as `"historical"` or `"live_player"` and, for the
  latter, extract `username`/`platform`/`stat_type`. Falls back to `"historical"` on any
  parse failure, so a classification glitch degrades to the existing well-tested SQL path
  instead of crashing.
- `agent/agent.py` — `answer()` now classifies first. Historical questions are unaffected
  (same SQL path as before, now tagged `"source": "sql"`). Live-player questions route to a
  new `answer_live()`, which calls `live_stats.get_live_stats()` and returns an additive
  `{"sql": None, "rows", "error", "retries": 0, "source": "live", "live_meta": {...}}` shape
  — existing callers reading `sql`/`rows`/`error`/`retries` are unaffected.
- `main()` prints live-specific metadata (username/platform, whether the platform was assumed,
  cache hit/stale) instead of the SQL debug print when `source == "live"`.

### Verification
- Classification tested against 7 questions (4 historical, 3 live-player phrasings) — all
  routed correctly, including correctly inferring `platform: "uplay"` from "PC" mentioned in
  the question text.
- Re-ran the full 39-case historical eval: **38/39 (97%), identical to v3.3/v3.4** — same
  known `hostage_defender_winrate` failure, nothing else changed. Confirms the new
  classification step doesn't misroute any historical question.
- Two real end-to-end live questions against `agent.answer()`: "What rank is GreasyJam on
  PC?" (routed to `stats`, correct platform, fresh fetch) and "What's GreasyJam's K/D on
  their most played operator?" (routed to `operator_stats`, platform correctly assumed +
  flagged since none was stated, fresh fetch).

### Answer-shaping gap, found and fixed same version
Initially the live path had no answer-shaping step — it returned all rows from the API
response verbatim ("K/D on their most played operator" returned all 76 operators, not the
top one), whereas the SQL path gets this for free because the model writes
`ORDER BY ... LIMIT 1` into the query itself. Fixed with `agent.py`'s new
`shape_live_rows(question, rows)`: a second `ask_model()` call that selects/sorts down to
the row(s) that answer the question. Treated strictly as a **selection** step, not a
computation step — every row it returns is validated against the original fetched rows
(exact match required), and if the model invents or alters a value, or its output can't be
parsed, it falls back to the original unshaped rows rather than trusting unverified output.
Verified with 4 mocked scenarios (valid selection trusted, altered value rejected, malformed
output rejected, single-row input skips the LLM call entirely) plus 2 real re-runs of the
earlier live questions — "most played operator" now correctly returns just the Ace row (846
rounds, the actual max), and "what rank" now correctly returns just the `ranked` board row
instead of both `ranked` and `casual`. Both real re-runs were cache hits, so zero additional
r6data quota spent.

### Honest assessment
Routing works and doesn't regress the historical eval, which was the main risk here. The
answer-shaping fix closes a real precision gap and was worth doing in the same version since
it was caught immediately during verification, before moving on to build the eval harness on
top of an incomplete live path.

---

## v3.5 — Live r6data API client, cache, and rate-limit budget (Phase 3.3, part 1)
**No eval score for this version — infrastructure only, not yet wired into `agent.answer()`.**

### What changed
- New tables: `live_stats_cache` (raw JSON per username/platform/stat_type, with a
  `fetched_at` timestamp) and `live_api_usage` (call counters per rate-limit tier/time-bucket).
- `agent/live_client.py` — raw HTTP transport to `api.r6data.com`, the only place real
  network calls to r6data happen (mirrors `model.py`'s role for the Anthropic API).
- `agent/live_budget.py` — tracks calls against the free tier's rate-limit tiers and refuses
  new calls at 95% of any tier's cap.
- `agent/live_stats.py` — orchestrates cache lookup -> budget check -> API call -> cache
  write -> row normalization. Falls back to stale cache on quota exhaustion or API errors
  rather than failing outright.
- Cache TTL: 24 hours by default (`LIVE_STATS_TTL_HOURS` env var, no code change needed to
  adjust later).

### Two real corrections made mid-build, not assumed upfront
1. **The free-tier limit is not 2500/month — it's three separate tiers: 40/minute,
   400/hour, 2500/**day**.** This came from the API's own `X-RateLimit-*-Limit` response
   headers during a live test call, not from the dashboard number the user had reported
   earlier (which was presumably just labeled ambiguously). `live_budget.py` was rewritten
   mid-implementation to track all three tiers instead of a single monthly counter, once this
   was caught. Went back to the user to confirm the redesign before continuing rather than
   quietly proceeding on the wrong assumption.
2. **"Player not found" is not a clean 404.** It's an HTTP `500` whose JSON body embeds a
   string-encoded nested error (`CollectorResultStatus::NotFound`). Confirmed with a real
   test call against a nonexistent username before writing the detection logic, rather than
   guessing the error shape.
3. **Failed API calls still consume quota.** Confirmed via the `X-RateLimit-Day-Remaining`
   header decrementing on the not-found test call — so `live_stats.py` records budget usage
   for not-found responses and real (non-network-failure) error responses, not just successes.

### Verification
- `live_budget.py`: fully verified with mocked timestamps and zero real API calls — confirmed
  the guard trips at 95% of the minute-tier cap without touching the real day's counter.
- `live_client.py`: verified against 4 mocked scenarios (not-found, auth error, generic 5xx,
  success) plus 1 real call to confirm the real API integration works end-to-end.
- `live_stats.py`: verified against 7 mocked scenarios (cache miss/hit, force-refresh, TTL
  staleness, budget-exhausted-with/without-cache-fallback, not-found-still-records-usage)
  plus 2 real calls confirming the cache and budget tables update correctly together and a
  same-TTL-window repeat call correctly skips the API and costs zero quota.
- Real quota spent building and verifying this: **4 calls today**, all in the "day" tier
  bucket, nowhere near any of the three caps.

### Honest assessment
The rate-limit correction is the headline finding here — building the budget guard around a
wrong premise (2500/month) would have made it far more conservative than necessary, and
would have been embarrassing to discover after the fact rather than during a live test call.
This is exactly the kind of thing the plan doc's "verify before relying on it" note was
guarding against.

### What's next (v3.6)
Wire this into `agent.answer()` via a new intent-classification step (SQL/historical vs.
live-player), re-run the full 39-case historical eval to confirm zero regression, and build
the separate structural live-smoke-test harness (not blended into the exact-match eval score).

---

## v3.3 — Expanded eval set (39 cases) + schema bug fix
**Score: 38/39 (97%)**

### What changed
- Fixed a bug in `agent/embed_schema.py`'s `game_notes` chunk: it claimed `gamemode` values were
  `'BOMB', 'HOSTAGE', 'SECURE'` and `platform` values were `'PC', 'XB1', 'PS4'`. Real values are
  `'SECURE_AREA'` (not `'SECURE'`) and `'XONE'` (not `'XB1'`). This was wrong grounding info sitting
  in the retrieval index — could have caused generated `WHERE gamemode = 'SECURE'` clauses to
  silently return zero rows. Re-ran `embed_schema.py` to push the fix into `schema_embeddings`.
- Expanded eval set from 20 to 39 cases (plan doc target was ~40). New coverage: weapons table
  (previously only touched via joins), seasons table (previously untested), ranks table (previously
  untested), platform/gamemode filtering, junction-table aggregation from the weapons side,
  `COUNT(DISTINCT ...)` patterns (unique matches, unique operators), a top-5 (multi-row) case, and a
  deliberate join-fanout trap (`multi_join_lmg_kills` — several operators have 2+ weapons of the
  same type, so a naive join across `round_performance`/`operator_weapons`/`weapons` would
  double-count kills; the correct approach uses a subquery for distinct operator IDs).
- Verified every new case against the real DB before seeding: checked for ties (dropped a
  "highest-damage Assault Rifle" case after finding a 4-way tie at damage=47 — no single correct
  answer, bad ground truth), confirmed entity names exist, confirmed no ties at LIMIT boundaries.
- Skipped the "adversarial/ambiguous" case category from the plan doc (e.g. "who's the best
  defender?") — confirmed with the user that this dataset has no principled way to grade "best,"
  since that requires per-player longitudinal data (trends, success rate by operator) that's
  planned for the live-data phase (3.3 in the plan doc), not available yet.

### Findings from the new cases

**Ambiguous question phrasing (eval design issue, not an agent bug)** — Initial phrasing "How many
rounds were played on PC?" is ambiguous between player-round row count and unique-round count. The
agent chose `COUNT(DISTINCT matchid, roundnumber)` — a defensible, arguably more human-intuitive
reading — while my ground truth assumed `COUNT(*)`. Fixed by rephrasing to "How many round entries
are recorded on the PC platform?", matching the unambiguous convention already established by
`map_clubhouse_round_count`. Same fix applied to the PS4 and Secure Area count cases. All 3 now pass.

**`hostage_defender_winrate` (medium) — FAIL, genuine bug.** Agent SQL:
```sql
SELECT ROUND(100.0 * SUM(CASE WHEN winrole = 'Defender' THEN 1 ELSE 0 END)
             / COUNT(DISTINCT matchid || '-' || roundnumber), 2) AS defender_win_rate
FROM round_performance WHERE gamemode = 'HOSTAGE';
```
Mismatched aggregation granularity: the numerator counts **rows** where `winrole = 'Defender'`
(one row per player, so inflated ~5-10x), but the denominator counts **deduplicated rounds**.
Result: an impossible `503.94%` win rate. Every other win-rate case in the eval (established since
v1) consistently uses `COUNT(*)` as the denominator with a same-granularity numerator — this one
broke that pattern by attempting round-deduplication and mismatched the two sides of the ratio.

### Honest assessment
39 cases is a much more reliable signal than 20 — this run immediately surfaced both an eval design
flaw (ambiguous phrasing) and a real agent bug (mismatched aggregation granularity) that a smaller
set likely wouldn't have caught. 97% is a strong number but not 100%, which is a healthier place to
be than the previous 20/20 — it means the eval set is doing its job of finding real gaps.

### What to improve in v3.4
- Add prompt guidance: for win-rate calculations, use `COUNT(*)` as the denominator to match the
  numerator's row-level granularity (`haswon`/`winrole` are per-player-round columns) — don't
  attempt round-deduplication for these.
- Wire in live data via the r6data API (plan doc 3.3) — the last major phase 3 item, and the
  prerequisite for the ambiguous/adversarial eval cases skipped this round.

---

## v3.2 — Prompt fixes: rounding + name/safename guidance
**Score: 20/20 (100%)**

### What changed
- `agent/agent.py`: added a rounding instruction to `SYSTEM_PROMPT` — decimal aggregations
  (AVG, ratios, percentages) must be wrapped in `ROUND(..., 2)`. This is static/global, not
  retrieval-dependent, since it applies to every query regardless of which schema chunks come back.
- `agent/embed_schema.py`: updated the `table_maps` chunk to state that `name` is the display
  name and `safename` is the normalized/lowercase form for internal matching — prefer `name` in
  output. Re-ran `embed_schema.py` to re-embed the updated chunk into `schema_embeddings`
  (`ON CONFLICT DO UPDATE` on `chunk_id`, so this updates in place rather than duplicating rows).

### Result vs v3.1
- `op_clubhouse_avg_kills` (hard) — now PASS. Verified the fix is real, not a lucky rerun: agent SQL
  now explicitly wraps the aggregation in `ROUND(AVG(rp.nbkills), 2)` and returns `'0.85'` instead
  of the raw `'0.84901797224539319026'`.
- `map_highest_attacker_winrate` (hard) — still PASS (was already passing in v3.1, likely on model
  variance rather than a fix). Can't yet confirm the safename/name guidance was the deciding factor
  for this specific case, but it's the right fix to have in place regardless.
- All 20 cases now pass. **This is the first 100% score in the project.**

### Honest assessment
Both fixes were targeted at named, understood root causes (not speculative prompt tweaking), and
the rounding fix in particular is directly verifiable in the generated SQL. A 20/20 score on a
20-case eval set is a milestone, but the set is still small — a single new hard case could easily
surface a new failure mode. This is exactly why growing the eval set is the next step, not a reason
to stop measuring.

### What to improve in v3.3+
- Grow the eval set toward ~40 cases (plan doc 3.2) before trusting 100% as a stable number.
- Wire in live data via the r6data API (plan doc 3.3) — the last major phase 3 item.

---

## v3.1 — Validation / retry loop
**Score: 19/20 (95%)**

### What changed
- `agent/agent.py`: `answer()` now catches SQL execution errors (bad column, syntax error, etc.)
  and retries up to 2 times, feeding the failed SQL + the exact Postgres error back to the model
  so it can self-correct. Returns a `retries` count alongside `sql`/`rows`/`error`.
- Verified with mocked failure scenarios: confirmed the agent self-corrects on a bad-column error
  within one retry, and confirmed it terminates cleanly (returns the real error, doesn't loop
  forever) when all attempts fail.

### Result vs v2.2
- `map_highest_attacker_winrate` (hard) flipped from FAIL to PASS — but this is **not** attributable
  to the retry loop. That case wasn't a SQL execution error last time (the query ran fine, it just
  selected `safename` instead of `name`), so the retry path never triggers for it. This looks like
  ordinary model variance between runs, not a fix taking effect.
- `op_clubhouse_avg_kills` (hard) — still FAIL, unchanged. Agent returns raw unrounded
  `AVG`: `"0.84901797224539319026"` instead of `"0.85"`. This is a correct, successfully-executing
  query with a formatting mismatch — not something a retry-on-error loop can catch, since there's
  no error to catch. Confirms this needs a prompt-level fix (rounding guidance), not a retry.

### Honest assessment
The retry loop is real infrastructure and is verified working (self-correction + capped retries),
but neither of the two v2.2 failures were SQL execution errors, so it didn't fix either one. The
score moved from 18/20 to 19/20 on what looks like model variance. The retry loop's value will
show up on *future* failures that are genuine SQL errors — not on this eval set's current failures.

### What to improve in v3.2
- Add rounding guidance to the system prompt (ROUND() on decimal aggregations) to fix
  `op_clubhouse_avg_kills`.
- Add a schema note preferring `maps.name` over `maps.safename` for display output.
- Grow the eval set toward ~40 cases (next phase step) — 20 cases is too small to distinguish
  real improvement from run-to-run model variance, as this run demonstrates.


## v1 — Full schema in prompt (baseline)
**Score: 3/5 (60%)**

### What works
- Operator encyclopedia queries (counts, filters by side)
- Cross-dataset aggregations (total kills by operator)
- Multi-join queries with GROUP BY (top operator by wins on a map)

### Failures

**op_ash_weapons** (easy) — FAIL
- Question: "What weapons can Ash use?"
- Agent returned the correct 4 weapons but included extra columns (`type`, `damage`, `fire_rate`, etc.)
- Expected: `[{"name": "G36C"}, ...]`
- Got: `[{"name": "G36C", "type": "Assault Rifle", "damage": 38, ...}, ...]`
- Root cause: prompt doesn't constrain output columns; model returns "helpful" extra data

**clubhouse_gold_winrate_by_role** (hard) — FAIL
- Question: "What is the win rate for attackers vs defenders on Clubhouse at Gold rank?"
- Agent got the right numbers but wrong format and extra columns
- Expected: `win_rate_pct` as rounded percentage string `"53.06"`, no extra columns
- Got: `win_rate` as raw float `0.5306`, plus an extra `total_rounds` column
- Root cause: prompt doesn't specify output format or column naming conventions

### What to improve in v2
- Prompt should instruct the model to return only the columns needed to answer the question
- Prompt should specify number formatting (e.g. percentages as rounded values, not raw floats)

---

## v2 — pgvector schema retrieval (RAG)
**Score: 3/5 (60%)**

### What changed
- Replaced full-schema prompt stuffing with pgvector similarity search (Voyage AI embeddings)
- Schema broken into 10 chunks; top-4 most relevant chunks retrieved per question
- Fixed a bug in the eval comparator: `Decimal` vs `str` type mismatch caused a spurious failure in v1

### What works
- Operator encyclopedia queries (counts, filters by side)
- Cross-dataset aggregations (total kills by operator)
- Win rate calculation with correct column name and percentage format (previously failing in v1)

### Failures

**op_ash_weapons** (easy) — FAIL (persistent from v1)
- Agent returned all 4 correct weapons but included extra columns (`type`, `damage`, `fire_rate`, etc.)
- Root cause: prompt doesn't tell the model to select only the columns needed to answer the question

**map_clubhouse_top_operator** (medium) — FAIL (regression from v1)
- Agent returned the correct answer (Jäger, 8845 wins) but used column alias `total_wins` instead of `wins`
- v1 passed this case; v2 regressed — RAG retrieved different context that changed the generated SQL style
- Root cause: no constraint on column naming in the prompt

### Key finding
RAG didn't improve the overall score — it shifted *which* cases passed. v2 passed the hard win-rate case
that v1 failed, but regressed on a medium case v1 passed. Net result: 3/5 either way.
This suggests the bottleneck isn't schema retrieval — it's output format consistency.

### What to improve in v3
- Add a self-correcting retry loop for SQL errors
- Expand eval set beyond 5 cases to get a more reliable signal

---

## v2.1 — Value-based eval comparator
**Score: 5/5 (100%)**

### What changed
- Rewrote the eval comparator to check that expected values appear in agent rows rather than
  requiring exact key-value matches. Agent rows may have extra columns or different column names
  and still pass, as long as all expected values are present.
- Reverted the "short literal aliases" prompt instruction that caused column name regressions.

### Honest assessment
The 5/5 score reflects a more lenient comparator, not a smarter agent. The agent was always
getting the right data — the eval was failing on presentation (column names, extra columns).
The new comparator tests what actually matters: did the agent return the correct values?

The 5-case eval set is still too small to draw strong conclusions. The real work in v3 is
expanding to ~20 cases so the score is meaningful.

---

## v2.2 — Expanded eval set (20 cases)
**Score: 18/20 (90%)**

### What changed
- Expanded eval set from 5 to 20 cases covering easy/medium/hard difficulty
- This is the first score that's large enough to be statistically meaningful

### Failures

**op_clubhouse_avg_kills** (hard) — FAIL
- Question: "Which operator had the highest average kills per round on Clubhouse?"
- Agent returned raw unrounded AVG: `"0.84901797224539319026"` instead of `"0.85"`
- Agent correctly identified Fuze but didn't apply ROUND() to the result
- Root cause: no instruction in the prompt about rounding decimal aggregations

**map_highest_attacker_winrate** (hard) — FAIL
- Question: "Which map had the highest attacker win rate?"
- Agent selected `m.safename` ("chalet") instead of `m.name` ("Chalet")
- The win rate value was correct (54.30) but the map name didn't match
- Root cause: agent chose safename over name without guidance on which to prefer

### What to improve in v3
- Add a retry loop: catch SQL errors and feed them back to the model for self-correction
- Add a note in the schema context that `maps.name` is the display name and `maps.safename` is lowercase/normalized — prefer `name` for output
- Consider adding rounding guidance to the system prompt for decimal aggregations
