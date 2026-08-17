"""
Thin wrapper around the Anthropic API.
All LLM calls go through ask_model() so swapping models, tuning retry/timeout behavior,
or adding accounting is a one-file change.

Retry behavior is the SDK's own (anthropic >= 0.40): exponential backoff on connection
errors and 408/409/429/5xx responses, up to MAX_RETRIES attempts per call. A request that
still fails after retries raises -- every caller in this codebase already folds exceptions
into its own never-raise error contract.

temperature defaults to 0.0 because most call sites are decision steps (intent
classification, SQL generation, row shaping, follow-up resolution) that the eval suites
score against exact expected values -- determinism is the point. Prose call sites
(narration, coach explanations) explicitly pass temperature=1.0.
"""

import os
import threading
from typing import Optional
import anthropic
from dotenv import load_dotenv

from siege_coach_backend.clients import proxy_client

load_dotenv()

DEFAULT_MODEL = os.getenv("ANTHROPIC_MODEL", "claude-sonnet-4-6")
MAX_RETRIES = int(os.getenv("ANTHROPIC_MAX_RETRIES", "4"))
TIMEOUT_SECS = float(os.getenv("ANTHROPIC_TIMEOUT_SECS", "60"))

_client = None

# Process-lifetime usage counters. Guarded by a lock because the FastAPI server runs
# handlers in a threadpool, so concurrent ask_model() calls are possible. Only successful
# calls are counted -- a call that raises never produced a usage block to read.
_usage_lock = threading.Lock()
_usage = {"calls": 0, "input_tokens": 0, "output_tokens": 0,
          "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0}


def _get_client():
    global _client
    if _client is None:
        _client = anthropic.Anthropic(
            api_key=os.getenv("ANTHROPIC_API_KEY"),
            max_retries=MAX_RETRIES,
            timeout=TIMEOUT_SECS,
        )
    return _client


def get_usage() -> dict:
    """Returns a copy of the process-lifetime counters:
    {"calls", "input_tokens", "output_tokens",
     "cache_creation_input_tokens", "cache_read_input_tokens"}.
    The cache_* fields are 0 for calls that never set cache_system=True; a nonzero
    cache_read_input_tokens is the signal that caching is actually paying off."""
    with _usage_lock:
        return dict(_usage)


def reset_usage() -> None:
    with _usage_lock:
        _usage.update(calls=0, input_tokens=0, output_tokens=0,
                       cache_creation_input_tokens=0, cache_read_input_tokens=0)


def _record_usage(usage) -> None:
    """usage is the SDK's usage object, or the plain dict the proxy returns."""
    def field(name):
        if isinstance(usage, dict):
            return usage.get(name, 0) or 0
        return getattr(usage, name, 0) or 0
    with _usage_lock:
        _usage["calls"] += 1
        for name in ("input_tokens", "output_tokens",
                     "cache_creation_input_tokens", "cache_read_input_tokens"):
            _usage[name] += field(name)


def ask_model(prompt: str, system: Optional[str] = None, model: Optional[str] = None,
              temperature: float = 0.0, cache_system: bool = False) -> str:
    """Send a prompt and return the text response. model=None uses DEFAULT_MODEL.

    cache_system=True marks the system prompt with an ephemeral cache_control breakpoint,
    so the Anthropic API caches it (~90% cheaper on a hit) instead of reprocessing it every
    call. Only worth setting on call sites whose system prompt is identical across calls --
    if it's built dynamically (e.g. with interpolated per-call content), caching it just pays
    the ~25% write premium on every call for a cache that never hits.
    """
    messages = [{"role": "user", "content": prompt}]
    kwargs = {"model": model or DEFAULT_MODEL, "max_tokens": 2048,
              "temperature": temperature, "messages": messages}
    if system:
        if cache_system:
            kwargs["system"] = [{"type": "text", "text": system,
                                  "cache_control": {"type": "ephemeral"}}]
        else:
            kwargs["system"] = system
    if proxy_client.enabled():
        body = proxy_client.post("/v1/ask-model", kwargs)
        _record_usage(body.get("usage") or {})
        return body["text"]
    response = _get_client().messages.create(**kwargs)
    _record_usage(getattr(response, "usage", None))
    return response.content[0].text
