"""
Text-to-SQL agent for Siege Coach.
Takes a natural-language question, generates SQL via Claude, runs it, returns results.

v1: naive — schema stuffed in prompt, no retry loop.
"""

import os
import re
from typing import List, Dict, Optional
import psycopg2
import psycopg2.extras
from dotenv import load_dotenv

from model import ask_model
from schema_context import get_schema_context

load_dotenv()

SYSTEM_PROMPT = """You are a SQL expert helping answer questions about Rainbow Six Siege match data.
You will be given a database schema and a natural-language question.
Respond with ONLY a single valid PostgreSQL SELECT query — no explanation, no markdown fences.
The query must end with a semicolon."""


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


def answer(question: str, verbose: bool = False) -> dict:
    """
    Returns {sql, rows, error}.
    error is None on success, a string on failure.
    """
    schema = get_schema_context(question)
    prompt = f"{schema}\n\nQuestion: {question}"

    generated_sql = extract_sql(ask_model(prompt, system=SYSTEM_PROMPT))
    if verbose:
        print(f"\n[SQL]\n{generated_sql}\n")

    try:
        rows = run_query(generated_sql)
        return {"sql": generated_sql, "rows": rows, "error": None}
    except Exception as e:
        return {"sql": generated_sql, "rows": [], "error": str(e)}


def main():
    import sys
    if len(sys.argv) < 2:
        print("Usage: python agent/agent.py \"your question here\"")
        sys.exit(1)

    question = " ".join(sys.argv[1:])
    print(f"Question: {question}\n")

    result = answer(question, verbose=True)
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
