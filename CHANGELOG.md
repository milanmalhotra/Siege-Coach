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
