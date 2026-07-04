# Replay-Derived Coaching Signals — Additive Overlay Design (Phase 3.5.2)

**Status:** Approved for implementation planning

**Context:** Phase 3.5.2 ("live-data retrieval architecture") was captured in the plan doc as an
open question about whether/how to add vector retrieval over live-player and replay data, and was
flagged as entangled with 3.5.3 (chat UI) via 3.5.5 (replay ingestion). The 3.5.5 spec
(`2026-07-03-replay-ingestion-design.md`) already resolved that entanglement — its on-demand-CLI-
scan design doesn't force 3.5.3's tech-stack decision, and it stores replay data relationally, not
as embeddings. This brainstorm re-examined 3.5.2 on its own and reframed it: the underlying goal
("let the LLM reference my growing match history to spot patterns") isn't a retrieval problem at
all. It's a deterministic-compute-then-explain problem, identical in shape to the already-shipped
Impact Score feature (Phase 3.5.4) — compute exact aggregates in code, then run a narrowly-scoped
LLM step that explains already-correct numbers rather than inventing them.

**Why not vector embeddings or fine-tuning:**
- Fine-tuning bakes knowledge into model weights — wrong tool here: expensive, doesn't refresh as
  new matches are ingested, and LLMs are unreliable at exact arithmetic recalled from training
  rather than computed fresh.
- Vector embedding/RAG suits *unstructured, semantically fuzzy* content. Replay data
  (`replay_operator_round_stats`, `replay_engagements`, `replay_matches`) is fully structured,
  numeric data — the questions in scope ("what have I been doing wrong," "how can I improve on
  attack/defense") are answerable as SQL aggregates over that structured data, not similarity
  search over embedded rows.
- Relational querying is what this project already does for the historical `round_performance`
  table, and it scales for free: every newly-ingested `.rec` file is just more rows, no
  re-embedding or retraining step required.

**Why this is additive to Impact Score, not a rubric change:** `router.py`'s existing
classification rules already route "what should I improve"/"what's my weakness"-style
first-person questions to `stat_type: "evaluation"` — confirmed by reading the current
`CLASSIFY_SYSTEM_PROMPT`. So the work isn't new routing, it's enriching the explanation step
`answer_evaluation()` already runs for that stat_type. The 0-100 score itself
(`evaluation.py`/`score_operator()`/`score_roster()`) stays completely untouched: recomputing the
weighted total to fold in replay data was considered (Approach B) and rejected, because it would
make the score numerically incomparable over time (a change today vs. a rubric change next month
would look identical to real improvement) and would touch the already-tested scoring math behind
the current 49/49 historical + 22/22 live passing suite. A wholly separate new stat_type
(Approach C) was also considered and rejected — it would solve a routing ambiguity that doesn't
actually exist, since "what should I improve" already lands correctly on `"evaluation"` today.

## In scope for this pass

- A new query function, `get_coaching_signals(username: str) -> Optional[dict]`, computing three
  replay-derived signals via direct SQL against the 3.5.5 replay tables:
  1. **Shot accuracy trend** — average `shot_accuracy_pct` from `replay_operator_round_stats`,
     split Attacker/Defender via the `side` column (matches the side-aware framing "evaluation"
     questions already use). If enough rounds exist across two time windows (earliest vs. most
     recent half of ingested rounds), note improving/declining direction; otherwise report the
     current average with no trend claim.
  2. **First-shooter engagement win rate** — from `replay_engagements`, win rate when
     `first_shooter` matches the username vs. when it doesn't, surfacing a duel-initiative
     pattern.
  3. **Weakest map (replay-based)** — `replay_operator_round_stats` joined to `replay_matches` on
     `match_id`, grouped by map, surfacing the lowest-accuracy/win-rate map when there's enough
     per-map volume to be meaningful.
- A single minimum-rounds threshold gating the whole function: below it, `get_coaching_signals()`
  returns `None` (no partial/noisy signals reported individually) — mirrors the existing
  `evaluation.MIN_ROUNDS_PLAYED` low-sample pattern already used for the Impact Score itself.
- Wiring `get_coaching_signals()`'s result into `answer_evaluation()` and `_explain_evaluation()`
  in `agent/agent.py`, and updating `EVALUATION_EXPLANATION_SYSTEM_PROMPT` with rules for using
  the signals additively when present.
- Graceful no-op behavior when there isn't enough replay data yet — expected to be the common case
  for a long time, given ~12-file local `.rec` retention and that ingestion only just started.

## Explicitly out of scope

- Direct factual replay lookups (e.g. "what's my shot accuracy on Ace," "how many rounds have I
  played on Bank") — deliberately deferred; this pass is scoped to the coaching/weakness narrative
  layer only, not wiring replay tables into the general text-to-SQL schema context.
- Any change to the 0-100 Impact Score computation itself (`evaluation.py`) — considered and
  rejected as Approach B above.
- A new/separate stat_type or router changes — considered and rejected as Approach C above;
  `"evaluation"` already routes these questions correctly.
- Vector embeddings or any retrieval-over-embeddings mechanism for replay or live data — the
  reframing above concluded this isn't the right tool for this data shape.
- New eval cases in `eval/cases.json`/`live_cases.json` — replay data is currently too sparse for
  a reliable exact-value eval case; this feature is unit-tested only for now, consistent with how
  3.5.5 itself was tested.

## Architecture

```
"What have I been doing wrong?"
  -> router.py classify_intent() -- UNCHANGED, already routes to
     intent: "live_player", stat_type: "evaluation"
  -> agent.answer_evaluation() -- existing function, one addition:
     after computing `scores` (existing 0-100 breakdown, untouched),
     calls get_coaching_signals(username)
  -> get_coaching_signals() queries the replay tables directly via SQL
     (psycopg2, same pattern as every other DB access in this codebase).
     Returns None if below the minimum-rounds threshold.
  -> if None: today's explanation flow runs completely unchanged (the
     common case for now)
  -> if present: passed alongside the existing score breakdown into
     _explain_evaluation()'s prompt; the system prompt gains rules for
     folding signals in additively, never overriding or contradicting
     the numeric score
```

### Components

- **`agent/replay_ingest.py`**: new `get_coaching_signals(username: str) -> Optional[dict]`.
  Lives here because this module already owns all replay-table read/write access (mirrors how
  `live_stats.py` owns all live-cache access) — this is a new query function alongside its
  existing ingestion functions, not a new concern requiring a new file.
- **`agent/agent.py`**: `answer_evaluation()` gains one call to `get_coaching_signals(username)`,
  threaded into `_explain_evaluation()`. `EVALUATION_EXPLANATION_SYSTEM_PROMPT` gains rules
  describing how to use the signals when present.
- **No router changes.**
- **No schema/table changes** — reuses `replay_operator_round_stats`, `replay_engagements`,
  `replay_matches` exactly as shipped in 3.5.5.

## Error handling

- `get_coaching_signals()` never raises — same never-raise contract as every other live-data
  function in this codebase (`get_live_stats`, `answer_live`, `answer_evaluation`). Any DB error,
  missing data, or unexpected shape folds into returning `None`, never surfaces as a user-facing
  error, and never blocks the existing score/explanation from returning.
- Below the minimum-rounds threshold: same as above — `None`, not an error.
- `_explain_evaluation()`'s existing forbidden-terms guard (`_FORBIDDEN_EXPLANATION_TERMS`) stays
  as-is; no new terms needed since these are real computed signals, not fabricated ones.

## Testing

- Unit tests for `get_coaching_signals()` against fixture DB state (same fixture-based,
  exact-value pattern used throughout Impact Score and replay ingestion): a username with enough
  replay rows across map/side splits produces the expected trend/win-rate/weakest-map values; a
  username with too few rows returns `None`.
- New test case(s) for `answer_evaluation()`: replay signals present → they appear in the
  explanation prompt payload; replay signals absent (today's default state) → behavior is
  byte-for-byte identical to before this change, protecting the existing 49/49 + 22/22 passing
  suite from regressing.
- No new eval cases needed this pass (see "Explicitly out of scope").

## Open items to verify during implementation

- Exact minimum-rounds threshold value — proposed to mirror `evaluation.MIN_ROUNDS_PLAYED`, but
  should be sanity-checked against realistic near-term replay volume (a handful of matches at
  most, given local retention) rather than assumed.
- Whether the "two time windows" trend comparison (earliest vs. most recent half of rounds) is
  the right granularity once real data volume is known, or whether a coarser/finer split reads
  better in practice.

## Noted for later, not part of this pass

The user upgraded their r6data subscription during this session, gaining more replay storage
quota (previously the free-tier 10-slot cap the 3.5.5 spec treated as a hard ceiling) and possibly
other tier changes. Worth revisiting 3.5.5's quota-management assumptions once the new plan's
actual limits are confirmed — this could relax some of the "derive and discard, treat 10 as a hard
ceiling" defensiveness in that design, and increases how much real replay data will be available to
feed this feature's signals over time.
