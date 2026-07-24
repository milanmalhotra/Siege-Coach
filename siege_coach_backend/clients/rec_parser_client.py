"""Single door for r6-rec-parser (issue #66/Phase 4). The only place in this codebase that
imports recparser directly -- everything downstream (derive_local_round_stats,
derive_local_engagements, the ingestion loop) only ever talks to parse_match_local(). Mirrors
r6data_client.py's role for the HTTP API and anthropic_client.py's for LLM calls.

recparser is an optional dependency (see requirements.txt) -- it's imported lazily inside each
function, not at module level, so the rest of the app can start and run without it installed;
only actually calling into replay ingestion raises RecParserError."""
from pathlib import Path


class RecParserError(Exception):
    """Raised for any r6-rec-parser failure (missing/empty folder, decode error, or the
    dependency not being importable at all) -- callers never see recparser's own exception
    types directly."""


def current_parser_version() -> str:
    try:
        from recparser import PARSER_VERSION
    except ImportError as e:
        raise RecParserError(f"r6-rec-parser is not installed/importable: {e}") from e
    return PARSER_VERSION


def parse_match_local(folder: Path) -> dict:
    """Parses one match folder with r6-rec-parser in lenient mode (strict=False) -- a
    per-round decode issue is recorded in that round's "_errors" list rather than aborting
    the whole match. Raises RecParserError on anything that prevents getting usable data at
    all: missing folder, no .rec files, or a hard parse failure."""
    try:
        from recparser.errors import StreamError
        from recparser.match import parse_match
    except ImportError as e:
        raise RecParserError(f"r6-rec-parser is not installed/importable: {e}") from e

    try:
        return parse_match(folder, strict=False)
    except (StreamError, FileNotFoundError, ValueError) as e:
        raise RecParserError(f"r6-rec-parser failed for {folder}: {e}") from e
