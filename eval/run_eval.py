"""
Eval runner for Siege Coach.

Modes:
  python eval/run_eval.py --seed      # run expected_sql queries and save ground-truth answers
  python eval/run_eval.py             # run the agent against all cases and score it

Usage after loading data:
  1. python eval/run_eval.py --seed   # fill in expected_answer for all cases
  2. python eval/run_eval.py          # score the agent
"""

import json
import math
import os
import sys
import argparse
from datetime import datetime
from pathlib import Path
from typing import List, Dict

import psycopg2
import psycopg2.extras
from dotenv import load_dotenv

from siege_coach_backend.data.connection import get_conn

load_dotenv()

ROOT = Path(__file__).parent.parent
CASES_PATH = ROOT / "eval" / "cases.json"
RESULTS_DIR = ROOT / "eval" / "results"


def run_sql(sql: str) -> List[Dict]:
    conn = get_conn()
    try:
        cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        cur.execute(sql)
        return [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()


# Tokens too generic to count as evidence that two column names mean the same thing.
_STOPWORD_TOKENS = {"total", "avg", "average", "num", "per", "of", "the"}

# An expected column made up entirely of these tokens (e.g. `count`) names the
# aggregate, not the thing aggregated -- it constrains nothing about the agent's
# chosen name (COUNT(DISTINCT matchid) AS unique_matches), so it matches any column.
_GENERIC_AGGREGATE_TOKENS = {"count", "n", "num", "value", "result", "total"}

# The mirror rule on the AGENT side: Postgres's default output names for unaliased
# aggregates (SELECT SUM(nbkills) -> column `sum`). The LLM nondeterministically omits
# the alias (observed live 2026-07-31: chained_lmg_attacker_bank_diamond_kills
# oscillated PASS/FAIL on exactly this), and the default name says which aggregate
# ran, not what was aggregated -- no evidence of a wrong column. Exact names only:
# a CHOSEN name like sum_deaths still needs real compatibility.
_AGENT_DEFAULT_AGGREGATE_NAMES = {"sum", "count", "avg", "min", "max"}

# Column names with no shared token are still compatible when each contains a token
# from the same group. Groups exist because the agent's LLM-generated SQL renames
# freely: in real runs `rounds` came back as times_played/usage_count/round_entries
# and `name` came back as `map`.
_SYNONYM_GROUPS = [
    {"name", "map", "operator", "weapon", "location", "code", "role", "type",
     "gamemode", "mode", "season", "rank"},
    {"count", "entries", "rounds", "times", "usage", "played"},
]


def _tokens(col: str) -> set:
    # crude singular/plural normalization: kills/kill, rounds/round
    return {t.rstrip("s") or t for t in col.lower().split("_") if t}


def _columns_compatible(expected_col: str, agent_col: str) -> bool:
    if expected_col.lower() == agent_col.lower():
        return True
    e, a = _tokens(expected_col), _tokens(agent_col)
    if e <= {t.rstrip("s") for t in _GENERIC_AGGREGATE_TOKENS}:
        return True
    if agent_col.lower() in _AGENT_DEFAULT_AGGREGATE_NAMES:
        return True
    stop = {t.rstrip("s") for t in _STOPWORD_TOKENS}
    if (e & a) - stop:
        return True
    for group in _SYNONYM_GROUPS:
        g = {t.rstrip("s") for t in group}
        if e & g and a & g:
            return True
    return False


def rows_equal(a: List[Dict], b: List[Dict]) -> bool:
    """
    Order-insensitive comparison of agent rows `a` against expected rows `b`.

    Each expected column must pair with exactly one agent column -- injectively, the
    same pairing for every row -- whose name is semantically compatible (exact match,
    shared token, or same synonym group) and whose values match row-for-row. Agent
    rows may carry extra columns. Values are normalized through JSON to handle
    Decimal vs str differences.

    Name compatibility (not equality) is required because the agent's SQL is
    LLM-generated and renames columns freely; see _columns_compatible. Before #120
    this function compared bare value sets, so a right number in a wrong column
    scored PASS.
    """
    if len(a) != len(b):
        return False
    if not b:
        return True

    def norm(v):
        return json.dumps(v, sort_keys=True, default=str)

    expected_cols = sorted({c for row in b for c in row})
    agent_cols = sorted({c for row in a for c in row})

    def assignments(idx, used):
        """Yield every injective, name-compatible mapping expected_col -> agent_col."""
        if idx == len(expected_cols):
            yield {}
            return
        col = expected_cols[idx]
        for ac in agent_cols:
            if ac in used or not _columns_compatible(col, ac):
                continue
            for rest in assignments(idx + 1, used | {ac}):
                yield {col: ac, **rest}

    exp_view = sorted(
        tuple(norm(row[c]) if c in row else "\x00missing-expected" for c in expected_cols)
        for row in b
    )
    for mapping in assignments(0, frozenset()):
        agent_view = sorted(
            tuple(norm(row[mapping[c]]) if mapping[c] in row else "\x00missing-agent"
                  for c in expected_cols)
            for row in a
        )
        if exp_view == agent_view:
            return True
    return False


# Sanity ranges for acceptable_metrics cases, keyed by the metric substrings used in
# cases.json. Before #120 only the column NAME was checked, so win_rate = 9999.0
# scored PASS. Ranges are deliberately loose -- they catch absurdity, not inaccuracy.
_METRIC_SANITY = {
    "win_rate": (0, 100),
    "winrate": (0, 100),
    "kd": (0, 20),
    "kill": (0, 10_000_000),
    "health": (1, 300),
    "round": (1, 1_000_000_000),
    "count": (1, 1_000_000_000),
}
_DEFAULT_SANITY = (0, 1e12)


def _is_sane_number(v, lo, hi) -> bool:
    if isinstance(v, bool):
        return False
    try:
        x = float(v)
    except (TypeError, ValueError):
        return False
    return math.isfinite(x) and lo <= x <= hi


def metrics_sane(rows: List[Dict], metrics: List[str]) -> bool:
    """
    True when some column whose name contains one of the metric substrings holds
    finite numeric values inside that metric's sanity range, across every row.
    """
    if not rows:
        return False
    columns = {k.lower() for row in rows for k in row}
    for metric in metrics:
        lo, hi = _METRIC_SANITY.get(metric, _DEFAULT_SANITY)
        for col in columns:
            if metric not in col:
                continue
            values = [row[k] for row in rows for k in row if k.lower() == col]
            if values and all(_is_sane_number(v, lo, hi) for v in values):
                return True
    return False


def seed_expected_answers():
    """Run expected_sql for every case and write the results back into cases.json."""
    cases = json.loads(CASES_PATH.read_text(encoding="utf-8"))
    updated = 0
    for case in cases:
        sql = case.get("expected_sql")
        if not sql:
            continue
        try:
            rows = run_sql(sql)
            case["expected_answer"] = rows
            updated += 1
            print(f"  [{case['id']}] -> {rows[:2]}{'...' if len(rows) > 2 else ''}")
        except Exception as e:
            print(f"  [{case['id']}] ERROR: {e}")

    # encoding matters on Windows: without it, read/write default to the locale codepage
    # (cp1252), which mojibakes any literal UTF-8 in the file on every seed round-trip.
    CASES_PATH.write_text(json.dumps(cases, indent=2, default=str), encoding="utf-8")
    print(f"\nSeeded {updated}/{len(cases)} cases into {CASES_PATH}")


def run_eval():
    """Run the agent against all cases and print a score."""
    try:
        from siege_coach_backend.dispatch import answer
    except ImportError as e:
        print(f"Could not import agent: {e}")
        print("Make sure siege_coach_backend/dispatch.py is implemented and dependencies are installed.")
        sys.exit(1)

    cases = json.loads(CASES_PATH.read_text(encoding="utf-8"))
    results = []
    passed = 0

    for case in cases:
        cid = case["id"]

        if case.get("expect_decline"):
            print(f"  [{cid}] ({case['difficulty']}) {case['question'][:60]}...", end=" ", flush=True)
            result = answer(case["question"], narrate=False)
            ok = result.get("source") == "out_of_scope" and bool(result.get("error"))
            status = "PASS" if ok else f"FAIL (source={result.get('source')}, error={result.get('error')})"
            if ok:
                passed += 1
            print(status)
            results.append({**case, "status": status, "agent_sql": result.get("sql"), "agent_rows": result.get("rows")})
            continue

        if case.get("acceptable_metrics"):
            print(f"  [{cid}] ({case['difficulty']}) {case['question'][:60]}...", end=" ", flush=True)
            result = answer(case["question"], narrate=False)
            ok = False
            if not result.get("error") and result.get("rows"):
                ok = metrics_sane(result["rows"], case["acceptable_metrics"])
            status = "PASS" if ok else f"FAIL (error={result.get('error')}, rows={result.get('rows')})"
            if ok:
                passed += 1
            print(status)
            results.append({**case, "status": status, "agent_sql": result.get("sql"), "agent_rows": result.get("rows")})
            continue

        expected = case.get("expected_answer")
        if expected is None:
            print(f"  [{cid}] SKIP — no expected_answer (run --seed first)")
            results.append({**case, "status": "skipped", "agent_sql": None, "agent_rows": None})
            continue

        print(f"  [{cid}] ({case['difficulty']}) {case['question'][:60]}...", end=" ", flush=True)
        result = answer(case["question"], narrate=False)
        ok = False
        if result["error"]:
            status = f"ERROR: {result['error']}"
        else:
            ok = rows_equal(result["rows"], expected)
            status = "PASS" if ok else "FAIL"

        if ok:
            passed += 1
        print(status)
        results.append({
            **case,
            "status": status,
            "agent_sql": result.get("sql"),
            "agent_rows": result.get("rows"),
        })

    scored_cases = [
        c for c in cases
        if c.get("expected_answer") is not None or c.get("expect_decline") or c.get("acceptable_metrics")
    ]
    total = len(scored_cases)
    score = f"{passed}/{total} ({100*passed//total if total else 0}%)"
    print(f"\nScore: {score}")

    # Save timestamped result file
    RESULTS_DIR.mkdir(exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_path = RESULTS_DIR / f"eval_{ts}.json"
    out_path.write_text(json.dumps({"score": score, "cases": results}, indent=2, default=str),
                        encoding="utf-8")
    print(f"Results saved to {out_path}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--seed", action="store_true",
                        help="Populate expected_answer by running expected_sql queries")
    args = parser.parse_args()

    if args.seed:
        print("Seeding expected answers from database...")
        seed_expected_answers()
    else:
        print("Running eval...")
        run_eval()


if __name__ == "__main__":
    main()
