"""SQL/historical agent: generates, validates, and executes SQL against the historical dataset."""

import logging
import re
from typing import Dict, List

import psycopg2.extras

from siege_coach_backend.data.connection import get_agent_conn

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """You are a SQL expert helping answer questions about Rainbow Six Siege match data.
You will be given a database schema and a natural-language question.
Respond with ONLY a single valid PostgreSQL SELECT query — no explanation, no markdown fences.
The query must end with a semicolon.
When a query produces a decimal aggregation (AVG, ratios, percentages, etc.), wrap it in
ROUND(..., 2) rather than returning the raw unrounded value.
A per-round or per-match value (a total divided by a count of rounds or matches) is a rate, not
a proportion: never scale it by 100, even when the question calls it a percentage. Reserve the
_pct, _percent and _rate alias suffixes for a genuine proportion; alias a rate _per_round or
_per_match."""

# Caps the in-memory result size -- fetchall() with no LIMIT can pull all 4M round_performance
# rows into RealDictRow dicts and stall/OOM the server (issue #126). Generous for narration
# (30 rows) and every viz descriptor (<=10 rows), but small enough to never approach a memory
# problem even at the cap.
MAX_RESULT_ROWS = 1000


def extract_sql(text: str) -> str:
    """Strip markdown fences if the model included them despite instructions."""
    text = text.strip()
    # Remove ```sql ... ``` or ``` ... ``` wrappers
    text = re.sub(r"^```(?:sql)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```$", "", text)
    return text.strip()


_ALLOWED_SQL_STARTS = ("select", "with")


class NonSqlResponse(ValueError):
    """The model answered in prose instead of returning a query. A ValueError subclass so the
    caller's retry loop still catches it, but distinguishable from a database failure, which
    would otherwise make the two indistinguishable in the logs."""


def validate_generated_sql(sql: str) -> None:
    """Guardrail layer 3 (issue #24): reject anything that isn't exactly one
    SELECT/WITH statement before it reaches the database. Deliberately naive
    (no SQL parser): a false rejection just raises, and the caller's retry
    loop feeds the message back to the model, which regenerates. Also blocks
    the SET statement that could undo the connection's read-only mode."""
    stripped = sql.strip()
    if not stripped:
        raise ValueError("Generated SQL was rejected: it is empty.")
    body = stripped[:-1].rstrip() if stripped.endswith(";") else stripped
    if ";" in body:
        raise ValueError(
            "Generated SQL was rejected: it must be a single SELECT/WITH "
            "statement, but more than one statement was found."
        )
    if not body:
        raise ValueError("Generated SQL was rejected: it contains no statement.")
    first_word = body.split(None, 1)[0].lower()
    if first_word not in _ALLOWED_SQL_STARTS:
        raise NonSqlResponse(
            "Generated SQL was rejected: only a single SELECT/WITH query is "
            f"allowed, got a statement starting with {first_word!r}."
        )


def run_query(sql: str) -> List[Dict]:
    validate_generated_sql(sql)
    conn = get_agent_conn()
    try:
        cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        cur.execute(sql)
        rows = cur.fetchmany(MAX_RESULT_ROWS + 1)
        if len(rows) > MAX_RESULT_ROWS:
            raise ValueError(
                f"Query returned more than {MAX_RESULT_ROWS} rows. Add a LIMIT clause "
                f"(e.g. LIMIT {MAX_RESULT_ROWS}) or a more selective WHERE/aggregate to "
                f"narrow the result."
            )
        return [dict(r) for r in rows]
    finally:
        conn.close()


def all_values_null(rows: List[Dict]) -> bool:
    """True when a result carries no data despite not being empty. An aggregate whose WHERE
    clause matched nothing returns one row of NULLs rather than zero rows, so a wrong literal
    (a map safename that does not exist) reads as a successful answer to every caller."""
    return bool(rows) and all(v is None for row in rows for v in row.values())


_STRING_LITERAL_RE = re.compile(r"'(?:''|[^'])*'")
_FROM_RE = re.compile(r"\bfrom\b", re.IGNORECASE)


def selects_only_literals(sql: str) -> bool:
    """True when a query is a SELECT with no FROM clause, so every value it returns is a literal
    the model typed. Same family as all_values_null: syntactically a result, carrying no data.
    A model that cannot answer from the schema sometimes writes its refusal as
    SELECT 'no headshot data in the schema' AS note, which executes fine and reaches narration
    and the viz layer as if it were a measurement.

    String literals are blanked first so a sentence containing the word "from" cannot pass the
    query off as a read. Errs toward calling a query real: a FROM anywhere, even inside a
    subquery or a quoted identifier, means no rejection. Text that is not a query at all is
    validate_generated_sql's case, not this one."""
    stripped = sql.strip()
    if not stripped or stripped.split(None, 1)[0].lower() not in _ALLOWED_SQL_STARTS:
        return False
    return not _FROM_RE.search(_STRING_LITERAL_RE.sub("''", stripped))


def build_retry_prompt(question: str, schema: str, failed_sql: str, error: str) -> str:
    return (
        f"{schema}\n\n"
        f"Question: {question}\n\n"
        f"The following SQL query failed:\n{failed_sql}\n\n"
        f"Postgres error:\n{error}\n\n"
        f"Fix the query. Respond with ONLY the corrected SQL query — no explanation, no markdown fences."
    )
