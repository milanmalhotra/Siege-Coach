# Siege Coach Impact Score — Side-Aware Scoring & Attacker/Defender Split Design

**Status:** Approved for implementation planning
**Context:** This follows directly from the Impact Score feature (Phase 3.5.4, spec:
`2026-07-03-player-evaluation-impact-score-design.md`), currently mid-implementation on branch
`impactScore1`. While reviewing that feature's eval case `live_best_operator_greasyjam` against
real GreasyJam fixture data, two real problems surfaced in the roster-wide "best operator" /
"weakness" / "main recommendation" logic:

1. **Sample-size noise let barely-played operators outrank real mains.** The original 20-round
   floor (`MIN_ROUNDS_PLAYED`) is a bare pass/fail cutoff, not a reliability signal — an operator
   with 21 rounds (Doc) beat operators with hundreds of rounds purely from a small-sample lucky
   win streak. **This half is already fixed and staged**: `evaluation.score_roster()` gained a
   `top_n` cap (default 20) that restricts roster-wide comparisons to a player's N most-played
   operators, not every operator they've ever touched with 20+ rounds. This spec revises that
   cap's value (see below) but does not redesign the mechanism.
2. **Entry Success Rate is weighted identically for Attackers and Defenders, despite being a
   fundamentally attacker-framed metric** (opening kills/deaths when *entering* a site). This
   penalizes genuinely strong Defenders (Thorn: 245 rounds, 1.63 K/D, 58.5% win rate, but a
   mediocre real 37.93% entry rate drags his total down) while letting Defenders with a lucky
   near-zero-sample entry stat (Mira: 1 total entry event, scored as a "perfect" 100%) win
   instead. Splitting the roster into Attacker/Defender comparisons alone does **not** fix this —
   verified directly against the fixture, Mira still tops an Attacker/Defender-split Defender-only
   list under the unchanged formula.

## Why this isn't just a formula tweak

Two research findings shape this design:

1. **A "which operator is best" question doesn't have one honest answer.** Attacker and Defender
   operators do fundamentally different jobs (entering/pushing a site vs. holding/trading), so
   ranking them on one combined scale and picking a single "best" is comparing apples to oranges.
   The fix isn't just a formula adjustment — it's recognizing this is really two questions, and
   answering both.
2. **There's no sourced rubric for side-specific component weights.** The source knowledge base
   doc (`R6S_Player_Evaluation_Knowledge_Base.md`) says to "adjust expectations by operator role"
   (design principle #3) but gives no side-specific weight table. Inventing one (e.g. weighting
   Survival/Clutch higher for Defenders) would repeat the mistake this project already ruled out
   once for KOST/Trade Rate/Utility Efficiency/Objective Contribution — faking an unsourced number
   instead of excluding what isn't real. So this spec makes the narrowest defensible change:
   **excluding** Entry Success Rate for Defenders (using the same "component excluded, weight
   redistributed" mechanism the code already has for missing data), not reweighting the rest of
   the rubric for them.

Both changes were verified against the real `eval/live_fixtures/greasyjam_uplay_operator_stats.json`
fixture before being locked in:

| Change | Best Attacker | Best Defender |
|---|---|---|
| Formula unchanged, roster split by side, `top_n=20` | Ram 57.55 (unaffected) | Mira 68.64 (still wrong) |
| + Entry Success Rate excluded for Defenders, `top_n=20` per side | Ram 57.55 | Echo 67.67 (new small-sample fluke: 30 rounds) |
| + `top_n` reduced to 10 per side | **Ram 57.55** | **Thorn 61.26** (Mira 59.27, Echo excluded) |

The `top_n=10` reduction was necessary because splitting a 76-operator combined pool into two
~37-operator side pools makes a flat `top_n=20` far less selective (>50% of the side's roster
instead of ~26%), letting fluky low-round operators back in.

## In scope for this pass

- Excluding Entry Success Rate from the Defender scoring formula unconditionally (not just when
  data is missing), redistributing its weight across the remaining Defender components.
- Reducing `evaluation.TOP_N_MOST_PLAYED`'s default from 20 to 10, used per-side.
- Splitting roster-wide "best operator" / "biggest weakness" / "who should I main" questions into
  an Attacker answer and a Defender answer by default.
- Detecting when a question already asks about one side specifically (e.g. "who's my best
  attacker?") via simple keyword matching (mirroring the existing `_wants_weakest_operator()`
  pattern) and answering with just that side in that case, using the existing single-operator
  response shape unchanged.
- Updated eval cases and unit tests covering all of the above.

## Explicitly out of scope

- **Full side-specific weight tables** (Approach 3 considered and rejected — see above; no
  sourced rubric exists for it).
- **The mode/season API research spike** (whether `operatorStats` or a sibling r6data endpoint
  can be filtered by ranked/casual/quickplay or by season) — a separate, independent research
  task, not blocking this work and not addressed here.
- **Replay-file (`.rec`) ingestion for true duel/kill-attribution data** — already a distinct
  future phase (3.5.5) in the project roadmap; not folded into this pass.
- **Inferring a side from operator archetype language** (e.g. "entry fragger" implying Attacker,
  "anchor"/"roamer" implying Defender) — only literal attacker/defender/attack/defense/defence
  keywords are recognized. Archetype inference is a fuzzier, higher-risk classification problem
  not needed to resolve the concrete bug this spec fixes.

## Architecture changes

### 1. `agent/evaluation.py`

- `score_operator(row)`: Entry Success Rate is now excluded whenever `row["side"] != "Attacker"`,
  unconditionally — not only when `first_bloods + first_deaths == 0` as today. This applies to
  every caller of `score_operator()`, including named-Defender-operator lookups (e.g. "What's my
  Impact Score on Thorn?" now excludes Entry Success Rate too, not just roster comparisons).
- `TOP_N_MOST_PLAYED` constant changes from `20` to `10`. `score_roster()` itself is otherwise
  unchanged — it stays side-agnostic; callers filter to one side before calling it.

### 2. `agent/agent.py`

New keyword-based side detector, mirroring `_wants_weakest_operator()`:
```python
_ATTACKER_KEYWORDS = ("attacker", "attack")
_DEFENDER_KEYWORDS = ("defender", "defense", "defence")

def _wants_specific_side(question: str) -> Optional[str]:
    q = question.lower()
    wants_atk = any(kw in q for kw in _ATTACKER_KEYWORDS)
    wants_def = any(kw in q for kw in _DEFENDER_KEYWORDS)
    if wants_atk and not wants_def:
        return "Attacker"
    if wants_def and not wants_atk:
        return "Defender"
    return None  # neither or both mentioned -> default to a both-sides answer
```

`answer_evaluation()`'s no-named-operator branch now checks `_wants_specific_side(question)`:

- **A side is detected** — filter `fetch["rows"]` to that side, run `evaluation.score_roster()`,
  pick best/weakest. Return the existing **flat single-operator shape** (same as a named-operator
  answer). If that side has zero eligible operators, return an error (e.g. `"Not enough Attacker
  rounds played yet for a reliable score."`). Reuses the existing `_explain_evaluation()`
  unchanged — no new explanation code needed for this branch.
- **No side detected (default)** — split into `attacker_rows`/`defender_rows`, score each side
  independently, pick best/weakest per side. Returns a **new nested shape**:
  `{"attacker": {...}|None, "defender": {...}|None}`. `None` for a side means that side has no
  operator with enough rounds played yet, not an error — the other side's answer is still valid.
  If **both** sides are empty, falls back to the existing `"Not enough rounds played yet for a
  reliable score."` error.

This nested shape only applies to roster-wide, no-side-specified questions. Named-operator
questions and single-side questions keep the existing flat shape.

New explanation prompt and function for the both-sides case:
```python
ROSTER_EVALUATION_EXPLANATION_SYSTEM_PROMPT = """You are explaining a Rainbow Six Siege player's
"Siege Coach Impact Score" results across their roster. You will be given up to two entries --
their best (or weakest) Attacker and their best (or weakest) Defender operator by Impact Score --
each with the operator's role/side and a JSON breakdown of score components.

Rules:
- If both an Attacker and a Defender entry are given, mention both operators by name and note
  they're being highlighted separately because Attacker and Defender roles play very differently.
- If only one side is given (the player doesn't have enough rounds on the other side yet), only
  discuss that one operator and don't imply anything about the missing side.
- Never rely on K/D alone -- weigh it alongside the other components.
- Consider each operator's role when discussing K/D (e.g. Support operators shouldn't be judged
  the same as fraggers).
- Do not mention Entry Success Rate for a Defender operator -- it is not part of their score.
- Highlight whichever components most influenced each operator's total score.
- Do not mention KOST, Trade Rate, Utility Efficiency, or Objective Contribution -- these are
  not part of this score.
- Keep the explanation to 2-5 sentences total.

Respond with ONLY the explanation text, no markdown, no preamble."""
```

`_explain_evaluation()` and the new `_explain_roster_evaluation()` currently would duplicate the
"call `ask_model()`, then discard the response if it mentions a forbidden metric term" logic —
this gets pulled into one small shared helper (e.g. `_run_explanation_model(prompt, system)`) used
by both, rather than copy-pasted a third time.

### 3. Eval harness (`eval/run_live_smoke.py`, `eval/live_cases.json`)

`check_evaluation_response()` needs to detect and validate both response shapes: if `scores` has
`"attacker"`/`"defender"` keys, validate each present side against `expected_scores["attacker"]`/
`["defender"]`; otherwise validate the existing flat shape unchanged.

The 3 existing roster-wide cases get updated expected values (hand-verified against the fixture
and `agent/evaluation.py`'s formula, per this project's existing eval convention):

| Case | Expected Attacker | Expected Defender |
|---|---|---|
| `live_best_operator_greasyjam` | Ram, 57.55 | Thorn, 61.26 |
| `live_weakness_greasyjam` | Deimos, 36.89 | Caveira, 51.44 |
| `live_main_recommendation_greasyjam` | Ram, 57.55 | Thorn, 61.26 |

Two additions: a new case for side-specific phrasing (e.g. "Who's GreasyJam's best attacker?"),
and a new named-Defender-operator case (e.g. "What's GreasyJam's Impact Score on Thorn?") to
confirm the Entry Success Rate exclusion shows up correctly through the full pipeline, not just
in unit tests.

## Error handling

- No username / API fetch error / named-operator-not-found: unchanged from the existing feature.
- Roster-wide, a specific side requested, that side has zero eligible operators: new error,
  `"Not enough {side} rounds played yet for a reliable score."`
- Roster-wide, no side requested, **both** sides empty: existing fallback error, unchanged
  wording.
- Roster-wide, no side requested, **one** side empty: not an error — a valid partial answer
  (`{"attacker": {...}, "defender": None}` or vice versa), with the explanation step told to only
  discuss the side that has data.
- Explanation call fails or returns a forbidden term: falls back to `explanation: None` with
  `scores` still populated — same pattern as today, now applying to both explanation functions.

## Testing

- `tests/test_evaluation.py`: new test proving Entry Success Rate is excluded for a Defender row
  even when it has valid (non-zero-denominator) entry data, to prove this is a role-based
  exclusion and not just the existing missing-data exclusion. Update the `top_n` default test
  added earlier this session to reflect the new default of 10.
- `tests/test_agent_evaluation.py`: update the existing roster-wide "best"/"weakness" tests for
  the new nested shape; add tests for a side-specific question (flat shape, scoped to one side),
  one side with no eligible data (partial nested answer), neither side with eligible data
  (existing error), and a named-Defender-operator lookup excluding Entry Success Rate.
- `eval/run_live_smoke.py` / `eval/live_cases.json`: updated as described above.
- Full regression after all changes: `pytest tests/`, `eval/run_eval.py`, `eval/run_live_smoke.py`
  (with and without `--live`), confirming zero regressions, same standard as every prior version.

## Open items to verify during implementation

- `_wants_specific_side()`'s keyword list is a starting point (`attacker`/`attack`,
  `defender`/`defense`/`defence`) — worth testing against a handful of real phrasings during
  implementation (e.g. "how am I on defense", "best attack-side operator") the same way every
  other keyword/classification heuristic in this codebase gets manually spot-checked before being
  trusted.
