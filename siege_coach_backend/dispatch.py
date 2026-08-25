"""The orchestrator: classify_intent() -> pick an agent -> time it -> log a summary line."""

import re
import time
import logging
from typing import Dict, List, Optional

from siege_coach_backend.clients.anthropic_client import ask_model
from siege_coach_backend.clients import proxy_client
from siege_coach_backend.router import classify_intent
from siege_coach_backend.data.schema_context import get_schema_context
from siege_coach_backend.agents.sql import (
    extract_sql,
    run_query,
    build_retry_prompt,
    all_values_null,
    selects_only_literals,
    NonSqlResponse,
    SYSTEM_PROMPT,
)
from siege_coach_backend.agents.evaluation_flow import answer_evaluation
from siege_coach_backend.agents.live import answer_live
from siege_coach_backend.agents.match_detail import answer_match_history
from siege_coach_backend.agents.coaching_signal import answer_coaching_signal
from siege_coach_backend.agents.narration import _attach_narration

logger = logging.getLogger(__name__)

class _NoRowsMatched(Exception):
    """An aggregate came back all-NULL: its filters matched nothing. Routed through the retry
    loop so the model gets one chance to correct a literal it guessed wrong."""


NO_ROWS_MATCHED_RETRY_HINT = (
    "The query ran but every value came back NULL, so its filters matched no rows. Check each "
    "literal in the WHERE clause against the values the schema lists -- a map or operator "
    "safename that does not exist matches nothing and produces exactly this result."
)

NO_ROWS_MATCHED_ANSWER = (
    "No rows in the dataset match that combination of filters, so there is nothing to report "
    "for it. If you named a specific map, operator, or rank, it may be spelled differently "
    "here or absent from this dataset."
)

NOT_IN_DATASET_ANSWER = (
    "The historical dataset does not record what that question needs, so there is no way to "
    "work it out from this data. It covers ranked match and round results, and a stat it never "
    "stored cannot be derived after the fact."
)


_FIRST_PERSON_RE = re.compile(r"\b(i|me|my|mine|myself|we|us|our|ours)\b", re.IGNORECASE)
_COMPARISON_RE = re.compile(r"\b(compare|compared|comparison|vs|versus|better|worse|than)\b",
                            re.IGNORECASE)


def _backfill_self_into_comparison(
    question: str, usernames: List[str], default_username: Optional[str]
) -> List[str]:
    """The classifier drops the first-person self from "compare me and Spoit", returning only
    the other player -- and the empty-list backfill above cannot help, because the list is not
    empty. A comparison then silently answers about the other player alone.

    Requires both a first-person word and comparison wording, so "how do I counter Spoit" stays
    a one-player lookup. The self goes wherever the first-person word sits relative to the named
    player, so "Spoit vs me" does not come back reversed. live.py handles at most two players,
    so a question that already named two is left alone."""
    if not default_username or len(usernames) != 1:
        return usernames
    if usernames[0].casefold() == default_username.casefold():
        return usernames
    self_match = _FIRST_PERSON_RE.search(question)
    if not self_match or not _COMPARISON_RE.search(question):
        return usernames
    named_at = question.casefold().find(usernames[0].casefold())
    if named_at != -1 and named_at < self_match.start():
        return usernames + [default_username]
    return [default_username] + usernames


COACHING_SIGNAL_STAT_TYPES = {"weakest_map", "first_shooter_win_rate", "positioning_approach",
                               "accuracy_trend", "recoil_control"}

# resolve_followup() transcript caps (issue #122): follow-ups reference recent turns, so only
# the last FOLLOWUP_MAX_TURNS Q/A pairs are sent, and each answer (a narration, often several
# hundred chars) is clipped to its first FOLLOWUP_MAX_ANSWER_CHARS chars -- mirroring the
# NARRATION_MAX_ROWS / NARRATION_MAX_CHARS convention of capping every LLM input.
FOLLOWUP_MAX_TURNS = 6
FOLLOWUP_MAX_ANSWER_CHARS = 200

FOLLOWUP_RESOLUTION_SYSTEM_PROMPT = """You rewrite a follow-up question into a fully
self-contained standalone question, using the given conversation history for context.

Rules:
- Your output must ALWAYS be a question, never an answer, never a refusal, never a statement
  about what data you do or don't have access to -- that is a separate step's job, not yours.
- If the follow-up is already self-contained, return it unchanged.
- Carry forward only what the follow-up is actually missing. A player, operator, map, date or
  specific match from earlier turns belongs in the rewrite ONLY when the follow-up is asking
  about that same thing.
- A follow-up that names something new REPLACES the previous subject, it does not narrow it.
  "What about Thorn" after a question about one match is asking about Thorn, and that match
  must NOT appear in the rewrite.
- Never add a map, a date or a specific match the follow-up did not ask for. Inheriting a scope
  silently is worse than a slightly vaguer question. "Show me my last match" after a question
  about a map means their last match, NOT their last match on that map -- leave the map out.
- Keep the asker's point of view exactly as they wrote it. A question about "my" stats stays
  "my"; never rewrite it to "your". The rewrite is still the player asking, not you answering.
- Never turn a name into a place. Operators, players and weapons are not maps -- write "for
  Thorn" or "with Thorn", never "on Thorn".
- If some detail genuinely can't be inferred from the history, keep the follow-up close to its
  original wording rather than inventing an answer or expressing uncertainty.

Respond with ONLY the rewritten (or unchanged) question text -- no explanation, no markdown,
no preamble."""


def _log_answer_summary(question: str, classification: dict, result: dict, *,
                         classify_ms: int, total_ms: int,
                         fetch_ms: Optional[int] = None,
                         narrate_ms: Optional[int] = None,
                         non_sql_attempts: int = 0) -> None:
    parts = [f'question="{question[:80]}"', f"intent={classification.get('intent')}"]
    if classification.get("stat_type"):
        parts.append(f"stat_type={classification['stat_type']}")
    parts.append(f"source={result.get('source')}")
    if "retries" in result:
        parts.append(f"retries={result['retries']}")
    if non_sql_attempts:
        parts.append(f"non_sql_attempts={non_sql_attempts}")
    parts.append(f"classify_ms={classify_ms}")
    if fetch_ms is not None:
        parts.append(f"fetch_ms={fetch_ms}")
    if narrate_ms is not None:
        parts.append(f"narrate_ms={narrate_ms}")
    parts.append(f"total_ms={total_ms}")
    parts.append(f"error={result.get('error')}")
    logger.info("answer " + " ".join(parts))


def _generate_sql(prompt: str) -> tuple:
    """Wraps ask_model()+extract_sql() so an LLM outage can't escape answer() as a raised
    exception -- every other LLM call site in this module already follows the never-raise
    contract answer()'s docstring promises (issue #115). Returns (sql, None) on success or
    (None, error_string) on failure.
    """
    try:
        return extract_sql(ask_model(prompt, system=SYSTEM_PROMPT)), None
    except Exception as e:
        logger.exception("answer(): SQL generation from ask_model() failed")
        return None, str(e)


def answer(question: str, verbose: bool = False, max_retries: int = 2, narrate: bool = True,
           default_username: Optional[str] = None) -> dict:
    """
    Returns {sql, rows, error, retries, source, live_meta, narration}.
    error is None on success, a string on failure after all retries are exhausted, and a
    plain-English sentence when the dataset holds nothing the question could be answered from.
    retries is the number of retry attempts used (0 = succeeded on the first try).
    source is "sql" (default, historical dataset), "live" (a specific player's live stats),
    "replay_match_history" (locally ingested replay data), "replay_coaching_signal" (weakest
    map / gunfight win rate / positioning approach, also locally ingested), or "out_of_scope".
    live_meta is only present when source == "live".
    narration is only present on sql/live results that returned rows without an error:
    a 1-3 sentence coach-voice prose answer, or None when narration failed (consumers
    fall back to rendering the raw rows). Pass narrate=False to skip narration entirely
    (no "narration" key at all) -- for callers like the eval runners that never read it
    and would otherwise pay for a discarded ask_model() call on every case.
    default_username is the chat UI's signed-in gamertag; only consulted when a live_player
    question names nobody -- deterministic backfill, no prompt changes.

    Logs one INFO "answer ..." summary line per call (intent, source, retries, per-phase
    timing) right before returning.
    """
    start = time.monotonic()

    # A remembered proxy rejection that affects the LLM scope (bad invite code, app too
    # old, LLM quota) would only produce more failing calls -- every path starts with
    # classification -- so refuse up front with the same message. An r6data-scoped quota
    # block deliberately does NOT short-circuit: historical and local replay questions
    # never touch r6data, and the live path folds the rejection into its own error.
    blocked = proxy_client.blocked_reason(proxy_client.SCOPE_LLM)
    if blocked:
        result = {"sql": None, "rows": [], "retries": 0, "source": "proxy", "error": blocked}
        _log_answer_summary(question, {"intent": "blocked"}, result,
                             classify_ms=0, total_ms=round((time.monotonic() - start) * 1000))
        return result

    classification = classify_intent(question)
    classify_ms = round((time.monotonic() - start) * 1000)

    if classification["intent"] == "live_player" and default_username:
        if not classification.get("usernames"):
            classification["usernames"] = [default_username]
        else:
            classification["usernames"] = _backfill_self_into_comparison(
                question, classification["usernames"], default_username)

    if classification["intent"] == "out_of_scope":
        if verbose:
            print(f"\n[routed to OUT OF SCOPE] {classification}\n")
        result = {
            "sql": None, "rows": [], "retries": 0, "source": "out_of_scope",
            "error": "That's outside what I can help with — I only answer questions about "
                     "Rainbow Six Siege stats, operators, weapons, maps, and players.",
        }
        _log_answer_summary(question, classification, result, classify_ms=classify_ms,
                             total_ms=round((time.monotonic() - start) * 1000))
        return result

    def _narrate_and_log(result, fetch_ms, non_sql_attempts=0):
        """
        The tail every rows-type answer path shares: optionally narrate (timed), then emit the
        one-line answer summary with all four timings, then hand the result back.

        Extracted because this block was repeated verbatim at four call sites -- the coaching
        signal, match-history, live and SQL-success paths (issue #41). The logging work that
        introduced it deliberately avoided a shared abstraction to keep instrumentation a
        mechanical one-line-per-site diff; that tradeoff stops paying once a change to the
        narration-timing logic has to be made in four places or the paths silently diverge.

        Closes over question/classification/classify_ms/narrate/start, which are fixed for the
        whole call; fetch_ms differs per path because each measures its own fetch.
        """
        narrate_ms = None
        if narrate:
            narrate_start = time.monotonic()
            result = _attach_narration(question, result)
            narrate_ms = round((time.monotonic() - narrate_start) * 1000)
        _log_answer_summary(question, classification, result, classify_ms=classify_ms,
                             fetch_ms=fetch_ms, narrate_ms=narrate_ms,
                             total_ms=round((time.monotonic() - start) * 1000),
                             non_sql_attempts=non_sql_attempts)
        return result

    if classification["intent"] == "live_player":
        if verbose:
            print(f"\n[routed to LIVE player lookup] {classification}\n")
        fetch_start = time.monotonic()
        if classification.get("stat_type") == "evaluation":
            result = answer_evaluation(question, classification)
            fetch_ms = round((time.monotonic() - fetch_start) * 1000)
            _log_answer_summary(question, classification, result, classify_ms=classify_ms,
                                 fetch_ms=fetch_ms,
                                 total_ms=round((time.monotonic() - start) * 1000))
            return result
        if classification.get("stat_type") in COACHING_SIGNAL_STAT_TYPES:
            signal_result = answer_coaching_signal(question, classification)
            fetch_ms = round((time.monotonic() - fetch_start) * 1000)
            return _narrate_and_log(signal_result, fetch_ms)
        if classification.get("stat_type") == "match_history":
            match_result = answer_match_history(question, classification)
            fetch_ms = round((time.monotonic() - fetch_start) * 1000)
            return _narrate_and_log(match_result, fetch_ms)
        live_result = answer_live(question, classification)
        fetch_ms = round((time.monotonic() - fetch_start) * 1000)
        return _narrate_and_log(live_result, fetch_ms)

    schema = get_schema_context(question)
    prompt = f"{schema}\n\nQuestion: {question}"
    fetch_start = time.monotonic()
    generated_sql, gen_error = _generate_sql(prompt)
    if gen_error is not None:
        fetch_ms = round((time.monotonic() - fetch_start) * 1000)
        error_result = {"sql": None, "rows": [], "error": gen_error, "retries": 0, "source": "sql"}
        _log_answer_summary(question, classification, error_result, classify_ms=classify_ms,
                             fetch_ms=fetch_ms, total_ms=round((time.monotonic() - start) * 1000))
        return error_result

    non_sql_attempts = 0
    for attempt in range(max_retries + 1):
        if verbose:
            print(f"\n[SQL attempt {attempt}]\n{generated_sql}\n")
        if selects_only_literals(generated_sql):
            # A query with nothing to read from is the model refusing in SQL. Executing it
            # would hand narration and the viz layer a one-row result whose only value is a
            # sentence, so answer the refusal honestly instead. No retry: the schema will not
            # have grown a column between attempts.
            logger.warning("answer(): the model answered with a constant SELECT, treating the "
                           "question as unanswerable from the dataset: %s", generated_sql)
            fetch_ms = round((time.monotonic() - fetch_start) * 1000)
            error_result = {"sql": generated_sql, "rows": [], "error": NOT_IN_DATASET_ANSWER,
                            "retries": attempt, "source": "sql"}
            _log_answer_summary(question, classification, error_result,
                                 classify_ms=classify_ms, fetch_ms=fetch_ms,
                                 total_ms=round((time.monotonic() - start) * 1000),
                                 non_sql_attempts=non_sql_attempts)
            return error_result
        try:
            rows = run_query(generated_sql)
            if all_values_null(rows):
                raise _NoRowsMatched(NO_ROWS_MATCHED_RETRY_HINT)
            fetch_ms = round((time.monotonic() - fetch_start) * 1000)
            sql_result = {"sql": generated_sql, "rows": rows, "error": None,
                          "retries": attempt, "source": "sql"}
            return _narrate_and_log(sql_result, fetch_ms, non_sql_attempts)
        except Exception as e:
            error = str(e)
            if isinstance(e, NonSqlResponse):
                non_sql_attempts += 1
            if attempt == max_retries:
                if isinstance(e, _NoRowsMatched):
                    # The model gets the diagnostic hint; the player gets a sentence that does
                    # not read as a claim about their own account.
                    error = NO_ROWS_MATCHED_ANSWER
                logger.exception("answer(): SQL generation failed after %d retries", attempt)
                fetch_ms = round((time.monotonic() - fetch_start) * 1000)
                error_result = {"sql": generated_sql, "rows": [], "error": error,
                                "retries": attempt, "source": "sql"}
                _log_answer_summary(question, classification, error_result,
                                     classify_ms=classify_ms, fetch_ms=fetch_ms,
                                     total_ms=round((time.monotonic() - start) * 1000),
                                     non_sql_attempts=non_sql_attempts)
                return error_result
            if isinstance(e, NonSqlResponse):
                logger.warning("answer(): SQL attempt %d returned prose, not SQL, retrying: %s",
                               attempt, error)
            else:
                logger.warning("answer(): SQL attempt %d failed, retrying: %s", attempt, error)
            retry_prompt = build_retry_prompt(question, schema, generated_sql, error)
            generated_sql, gen_error = _generate_sql(retry_prompt)
            if gen_error is not None:
                fetch_ms = round((time.monotonic() - fetch_start) * 1000)
                error_result = {"sql": None, "rows": [], "error": gen_error,
                                "retries": attempt, "source": "sql"}
                _log_answer_summary(question, classification, error_result,
                                     classify_ms=classify_ms, fetch_ms=fetch_ms,
                                     total_ms=round((time.monotonic() - start) * 1000),
                                     non_sql_attempts=non_sql_attempts)
                return error_result


def resolve_followup(history: List[Dict[str, str]], question: str) -> str:
    """
    Rewrites `question` into a fully self-contained standalone question using `history` (a
    list of {"question": str, "answer": str} pairs from earlier turns in this conversation),
    so downstream classify_intent()/answer() never need conversation context of their own.
    Returns `question` unchanged -- with zero ask_model() calls -- when `history` is empty,
    which is the common case for a conversation's first turn. Never raises: any failure folds
    into returning the original, unmodified question, matching every other LLM-calling
    function's contract in this codebase.

    The model's output is validated before being trusted, the same defensive pattern
    classify_intent()/shape_live_rows() already use elsewhere in this file: if it doesn't look
    like a question (doesn't end in "?"), that's treated as a failed resolution -- e.g. the
    model answering the question directly instead of rewriting it -- and falls back to the
    original, unresolved follow-up rather than passing non-question text downstream.

    The transcript sent to the model is capped to the last FOLLOWUP_MAX_TURNS turns, with each
    answer clipped to FOLLOWUP_MAX_ANSWER_CHARS characters (issue #122).
    """
    if not history:
        return question

    def _clip(answer: str) -> str:
        if len(answer) <= FOLLOWUP_MAX_ANSWER_CHARS:
            return answer
        return answer[:FOLLOWUP_MAX_ANSWER_CHARS] + "..."

    recent = history[-FOLLOWUP_MAX_TURNS:]
    transcript = "\n\n".join(
        f"Q: {turn['question']}\nA: {_clip(turn['answer'])}" for turn in recent
    )
    prompt = f"Conversation so far:\n{transcript}\n\nFollow-up question: {question}"

    try:
        resolved = ask_model(prompt, system=FOLLOWUP_RESOLUTION_SYSTEM_PROMPT).strip()
        if not resolved or not resolved.endswith("?"):
            return question
        return resolved
    except Exception:
        logger.exception("resolve_followup failed")
        return question
