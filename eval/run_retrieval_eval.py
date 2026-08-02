"""
Retrieval eval (issue #17): the fifth suite.

The other suites only check the FINAL generated SQL's correctness, so a retrieval
regression (an embedding model change, a bad chunk edit, a top_k tuning change) can
silently degrade which schema chunks reach the SQL-generation prompt while still passing
the easy end-to-end cases -- and only show up as confusing SQL failures on harder ones,
with nothing pointing at retrieval as the cause. Issue #151 is a real instance of exactly
this: growing win_rate_calculation evicted table_round_performance and game_notes from the
top-5 set for unrelated questions, and it took a deliberate retrieval-set comparison to
diagnose.

Each case pins a question to the chunk_id(s) that MUST be in the top-k retrieved set --
not the full ranked set, since other chunks may legitimately also be relevant. This calls
retrieve_chunk_ids() directly (siege_coach_backend/data/schema_context.py), before the
SQL-generation step runs at all -- real Voyage embed calls, no mocking, same as the
narration eval's real ask_model() calls.

Usage: venv/Scripts/python eval/run_retrieval_eval.py
"""

import json
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

from siege_coach_backend.data.schema_context import retrieve_chunk_ids  # noqa: E402

ROOT = Path(__file__).parent.parent
CASES_PATH = ROOT / "eval" / "retrieval_cases.json"
RESULTS_DIR = ROOT / "eval" / "results"


def check_case(case: dict, retrieved: list) -> tuple:
    missing = [cid for cid in case["must_include_chunk_ids"] if cid not in retrieved]
    if missing:
        return False, f"missing {missing} from retrieved {retrieved}"
    return True, ""


def run():
    cases = json.loads(CASES_PATH.read_text(encoding="utf-8"))
    results = []
    passed = 0
    for case in cases:
        cid = case["id"]
        print(f"  [{cid}] {case['question'][:60]}...", end=" ", flush=True)
        try:
            retrieved = retrieve_chunk_ids(case["question"])
            ok, detail = check_case(case, retrieved)
            status = "PASS" if ok else f"FAIL: {detail}"
        except Exception as e:
            retrieved = None
            status = f"ERROR: {e}"
            ok = False
        if ok:
            passed += 1
        print(status)
        results.append({**case, "status": status, "retrieved_chunk_ids": retrieved})

    total = len(cases)
    score = f"{passed}/{total} ({100 * passed // total if total else 0}%)"
    print(f"\nRetrieval eval score: {score}")

    RESULTS_DIR.mkdir(exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_path = RESULTS_DIR / f"retrieval_eval_{ts}.json"
    out_path.write_text(json.dumps({"score": score, "cases": results}, indent=2, default=str),
                        encoding="utf-8")
    print(f"Results saved to {out_path}")


if __name__ == "__main__":
    run()
