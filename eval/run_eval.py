"""
Eval runner for Siege Coach.

Modes:
  python eval/run_eval.py --seed      # run expected_sql queries and save ground-truth answers
  python eval/run_eval.py             # run the agent against all cases and score it

Usage after loading data:
  1. python eval/run_eval.py --seed   # fill in expected_answer for all cases
  2. python eval/run_eval.py          # score the agent (once agent.py is implemented)
"""

import json
import os
import sys
import argparse
from datetime import datetime
from pathlib import Path
from typing import List, Dict

import psycopg2
import psycopg2.extras
from dotenv import load_dotenv

load_dotenv()

ROOT = Path(__file__).parent.parent
CASES_PATH = ROOT / "eval" / "cases.json"
RESULTS_DIR = ROOT / "eval" / "results"


def get_conn():
    url = os.getenv("DATABASE_URL", "postgresql://localhost/siege_coach")
    return psycopg2.connect(url)


def run_sql(sql: str) -> List[Dict]:
    conn = get_conn()
    try:
        cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        cur.execute(sql)
        return [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()


def rows_equal(a: List[Dict], b: List[Dict]) -> bool:
    """
    Order-insensitive comparison. Checks that each expected row's values appear in a
    matching agent row (agent rows may have extra columns or different column names).
    Values are normalized through JSON to handle Decimal vs str differences.
    """
    if len(a) != len(b):
        return False

    def norm(v):
        return json.dumps(v, sort_keys=True, default=str)

    def row_covered(agent_row, expected_row):
        expected_vals = {norm(v) for v in expected_row.values()}
        agent_vals = {norm(v) for v in agent_row.values()}
        return expected_vals.issubset(agent_vals)

    used = set()
    for exp_row in b:
        matched = False
        for i, agent_row in enumerate(a):
            if i not in used and row_covered(agent_row, exp_row):
                used.add(i)
                matched = True
                break
        if not matched:
            return False
    return True


def seed_expected_answers():
    """Run expected_sql for every case and write the results back into cases.json."""
    cases = json.loads(CASES_PATH.read_text())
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

    CASES_PATH.write_text(json.dumps(cases, indent=2, default=str))
    print(f"\nSeeded {updated}/{len(cases)} cases into {CASES_PATH}")


def run_eval():
    """Run the agent against all cases and print a score."""
    sys.path.insert(0, str(ROOT / "agent"))
    try:
        from agent import answer
    except ImportError as e:
        print(f"Could not import agent: {e}")
        print("Make sure agent/agent.py is implemented and dependencies are installed.")
        sys.exit(1)

    cases = json.loads(CASES_PATH.read_text())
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
                columns = {k.lower() for row in result["rows"] for k in row.keys()}
                ok = any(metric in col for metric in case["acceptable_metrics"] for col in columns)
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
    out_path.write_text(json.dumps({"score": score, "cases": results}, indent=2, default=str))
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
