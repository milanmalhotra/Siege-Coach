"""
Text-to-SQL agent for Siege Coach.
Takes a natural-language question, generates SQL via Claude, runs it, returns results.

v1: naive — schema stuffed in prompt, no retry loop.
"""

import os
import re
import json
from typing import List, Dict, Optional
import psycopg2
import psycopg2.extras
from dotenv import load_dotenv

from model import ask_model
from schema_context import get_schema_context
from router import classify_intent
from live_stats import get_live_stats

load_dotenv()

SHAPE_SYSTEM_PROMPT = """You are given a list of data rows (JSON) and a natural-language
question about Rainbow Six Siege player stats. Select ONLY the row(s) that directly answer
the question -- e.g. if asked about the "most played" operator, return the single row with
the highest rounds_played/matches_played; if asked about a specific named operator, return
only that operator's row.

Respond with ONLY a JSON array containing the selected row(s), no markdown fences, no
explanation. Copy each selected row EXACTLY as given -- do not add, remove, or modify any
field or value. If no row(s) clearly answer the question, return the full original list
unchanged."""

SYSTEM_PROMPT = """You are a SQL expert helping answer questions about Rainbow Six Siege match data.
You will be given a database schema and a natural-language question.
Respond with ONLY a single valid PostgreSQL SELECT query — no explanation, no markdown fences.
The query must end with a semicolon.
When a query produces a decimal aggregation (AVG, ratios, percentages, etc.), wrap it in
ROUND(..., 2) rather than returning the raw unrounded value."""

DEFAULT_LIVE_PLATFORM = "uplay"  # PC; assumed when a live-player question doesn't state one


def get_conn():
    url = os.getenv("DATABASE_URL", "postgresql://localhost/siege_coach")
    return psycopg2.connect(url)


def extract_sql(text: str) -> str:
    """Strip markdown fences if the model included them despite instructions."""
    text = text.strip()
    # Remove ```sql ... ``` or ``` ... ``` wrappers
    text = re.sub(r"^```(?:sql)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```$", "", text)
    return text.strip()


def run_query(sql: str) -> List[Dict]:
    conn = get_conn()
    try:
        cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        cur.execute(sql)
        rows = cur.fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def build_retry_prompt(question: str, schema: str, failed_sql: str, error: str) -> str:
    return (
        f"{schema}\n\n"
        f"Question: {question}\n\n"
        f"The following SQL query failed:\n{failed_sql}\n\n"
        f"Postgres error:\n{error}\n\n"
        f"Fix the query. Respond with ONLY the corrected SQL query — no explanation, no markdown fences."
    )


def _canonical(row: dict) -> str:
    return json.dumps(row, sort_keys=True, default=str)


def shape_live_rows(question: str, rows: List[Dict]) -> List[Dict]:
    """
    Filters/sorts already-fetched live rows down to the one(s) that answer the question
    (e.g. "most played operator" -> the single top row), using ask_model() as a selection
    step -- never a computation step. Every returned row is validated against the original
    set; if the model invents or alters a value, or its output can't be parsed, this falls
    back to returning the original rows unchanged rather than trusting unverified output.
    """
    if len(rows) <= 1:
        return rows

    original_by_canonical = {_canonical(r) for r in rows}
    prompt = f"Question: {question}\n\nRows:\n{json.dumps(rows, default=str)}"
    raw = ask_model(prompt, system=SHAPE_SYSTEM_PROMPT)

    try:
        text = re.sub(r"^```(?:json)?\s*", "", raw.strip(), flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)
        shaped = json.loads(text.strip())
        if not isinstance(shaped, list) or not shaped:
            return rows
        if not all(_canonical(r) in original_by_canonical for r in shaped):
            return rows  # model altered/invented a row -- don't trust it
        return shaped
    except (json.JSONDecodeError, ValueError, TypeError):
        return rows


def answer_live(question: str, classification: dict) -> dict:
    """
    Returns {"sql": None, "rows": [...], "error": str|None, "retries": 0, "source": "live",
             "live_meta": {"username", "platform", "stat_type", "cache_hit", "stale",
                           "fetched_at", "platform_assumed"}}.
    Never lets an exception escape -- all failure modes fold into "error".
    """
    username = classification.get("username")
    stat_type = classification.get("stat_type") or "stats"
    platform = classification.get("platform")
    platform_assumed = platform is None
    platform = platform or DEFAULT_LIVE_PLATFORM

    if not username:
        return {
            "sql": None, "rows": [], "error": "Please specify a player username.",
            "retries": 0, "source": "live",
            "live_meta": {"username": None, "platform": platform, "stat_type": stat_type,
                          "cache_hit": False, "stale": False, "fetched_at": None,
                          "platform_assumed": platform_assumed},
        }

    result = get_live_stats(username, platform, stat_type)
    error = result["error"]
    if error and platform_assumed and not result["rows"]:
        error += f" (assumed platform '{platform}' since none was specified — try naming PC/PSN/Xbox explicitly.)"

    rows = result["rows"]
    if not error and rows:
        rows = shape_live_rows(question, rows)

    return {
        "sql": None, "rows": rows, "error": error, "retries": 0, "source": "live",
        "live_meta": {
            "username": username, "platform": platform, "stat_type": stat_type,
            "cache_hit": result["cache_hit"], "stale": result["stale"],
            "fetched_at": result["fetched_at"], "platform_assumed": platform_assumed,
        },
    }


def answer(question: str, verbose: bool = False, max_retries: int = 2) -> dict:
    """
    Returns {sql, rows, error, retries, source, live_meta}.
    error is None on success, a string on failure after all retries are exhausted.
    retries is the number of retry attempts used (0 = succeeded on the first try).
    source is "sql" (default, historical dataset) or "live" (a specific player's live stats).
    live_meta is only present when source == "live".
    """
    classification = classify_intent(question)
    if classification["intent"] == "live_player":
        if verbose:
            print(f"\n[routed to LIVE player lookup] {classification}\n")
        return answer_live(question, classification)

    schema = get_schema_context(question)
    prompt = f"{schema}\n\nQuestion: {question}"
    generated_sql = extract_sql(ask_model(prompt, system=SYSTEM_PROMPT))

    for attempt in range(max_retries + 1):
        if verbose:
            print(f"\n[SQL attempt {attempt}]\n{generated_sql}\n")
        try:
            rows = run_query(generated_sql)
            return {"sql": generated_sql, "rows": rows, "error": None, "retries": attempt, "source": "sql"}
        except Exception as e:
            error = str(e)
            if attempt == max_retries:
                return {"sql": generated_sql, "rows": [], "error": error, "retries": attempt, "source": "sql"}
            retry_prompt = build_retry_prompt(question, schema, generated_sql, error)
            generated_sql = extract_sql(ask_model(retry_prompt, system=SYSTEM_PROMPT))


def main():
    import sys
    if len(sys.argv) < 2:
        print("Usage: python agent/agent.py \"your question here\"")
        sys.exit(1)

    question = " ".join(sys.argv[1:])
    print(f"Question: {question}\n")

    result = answer(question, verbose=True)

    if result.get("source") == "live":
        meta = result["live_meta"]
        note = f"[live: {meta['username']}@{meta['platform']}"
        if meta["platform_assumed"]:
            note += " (assumed)"
        note += f", cache_hit={meta['cache_hit']}, stale={meta['stale']}]"
        print(note)
    elif result["retries"]:
        print(f"(self-corrected after {result['retries']} retry attempt(s))")

    if result["error"]:
        print(f"Error: {result['error']}")
    else:
        rows = result["rows"]
        print(f"{len(rows)} row(s) returned:")
        for row in rows[:20]:
            print(" ", row)
        if len(rows) > 20:
            print(f"  ... and {len(rows) - 20} more")


if __name__ == "__main__":
    main()
