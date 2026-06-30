"""
Thin wrapper around the Anthropic API.
All LLM calls go through ask_model() so swapping models or adding caching
is a one-file change.
"""

import os
from typing import Optional
import anthropic
from dotenv import load_dotenv

load_dotenv()

_client = None


def _get_client():
    global _client
    if _client is None:
        _client = anthropic.Anthropic(api_key=os.getenv("ANTHROPIC_API_KEY"))
    return _client


def ask_model(prompt: str, system: Optional[str] = None, model: str = "claude-sonnet-4-6") -> str:
    """Send a prompt and return the text response."""
    messages = [{"role": "user", "content": prompt}]
    kwargs = {"model": model, "max_tokens": 2048, "messages": messages}
    if system:
        kwargs["system"] = system
    response = _get_client().messages.create(**kwargs)
    return response.content[0].text
