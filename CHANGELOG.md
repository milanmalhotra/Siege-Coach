# Changelog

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
