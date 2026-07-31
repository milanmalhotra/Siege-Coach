"""Prompt-side hygiene for third-party strings (issue #123). Other players' gamertags and
r6data-supplied text land verbatim inside LLM prompts; a crafted string can try to steer the
coaching prose. sanitize_untrusted() strips such strings down to a harmless charset at
prompt-assembly time -- the raw values stay untouched in the DB and API payloads (the UI
renders them safely; only the LLM prompt needs the defensive copy)."""

import re

# Everything a legitimate gamertag or "X killed Y" line needs; drops quotes, braces,
# newlines, and other structure an injection would lean on.
_ALLOWED_CHARS_RE = re.compile(r"[^A-Za-z0-9_.\- ]+")
_WHITESPACE_RUN_RE = re.compile(r"\s+")

UNTRUSTED_STRING_MAX_CHARS = 120


def sanitize_untrusted(text: str, max_chars: int = UNTRUSTED_STRING_MAX_CHARS) -> str:
    """Reduces a third-party string to [A-Za-z0-9_.- ] (spaces collapsed) and caps its
    length. Zero cost to legitimate gamertags -- Ubisoft names only ever use letters,
    digits, '.', '_', and '-'."""
    cleaned = _WHITESPACE_RUN_RE.sub(" ", text)
    cleaned = _ALLOWED_CHARS_RE.sub("", cleaned)
    return cleaned.strip()[:max_chars]
