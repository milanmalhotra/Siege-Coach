"""CLI entrypoint. Run: python -m siege_coach_backend.cli "your question here\""""

import logging
import os
import sys

from siege_coach_backend.config.logging_config import configure_logging
from siege_coach_backend.data.replay_ingest import sync_replays
from siege_coach_backend.dispatch import answer

logger = logging.getLogger(__name__)


def main():
    configure_logging()
    if len(sys.argv) < 2:
        print("Usage: python -m siege_coach_backend.cli \"your question here\"")
        sys.exit(1)

    sync_replays(os.getenv("R6_REPLAY_DIR"))

    question = " ".join(sys.argv[1:])
    print(f"Question: {question}\n")

    try:
        result = answer(question, verbose=True)
    except Exception as e:
        logger.exception("answer() failed for question=%r", question)
        print(f"Error: {e}")
        sys.exit(1)

    if result.get("source") == "out_of_scope":
        print(result["error"])
        return

    if result.get("source") == "live":
        meta = result["live_meta"]
        note = f"[live: {', '.join(meta['usernames'])}@{meta['platform']}"
        if meta["platform_assumed"]:
            note += " (assumed)"
        note += f", cache_hit={meta['cache_hit']}, stale={meta['stale']}]"
        print(note)
    elif result["retries"]:
        print(f"(self-corrected after {result['retries']} retry attempt(s))")

    if result.get("warning"):
        print(f"Note: {result['warning']}")

    if result["error"]:
        print(f"Error: {result['error']}")
    elif "scores" in result:
        scores = result["scores"]
        if scores and ("attacker" in scores or "defender" in scores):
            for side_key in ("attacker", "defender"):
                pick = scores.get(side_key)
                if pick:
                    print(f"{side_key.capitalize()}: {pick['operator']} -- {pick['total']}/100")
        elif scores:
            print(f"{scores['operator']}: {scores['total']}/100")
        if result.get("explanation"):
            print(f"\n{result['explanation']}")
    elif "match_detail" in result:
        detail = result["match_detail"]
        if detail:
            print(f"{detail['map']} ({detail['mode']}) -- {detail['blue_score']}-{detail['orange_score']}, "
                  f"{len(detail['rounds'])} round(s) tracked")
        if result.get("explanation"):
            print(f"\n{result['explanation']}")
    else:
        if result.get("narration"):
            print(f"{result['narration']}\n")
        rows = result["rows"]
        print(f"{len(rows)} row(s) returned:")
        for row in rows[:20]:
            print(" ", row)
        if len(rows) > 20:
            print(f"  ... and {len(rows) - 20} more")


if __name__ == "__main__":
    main()
