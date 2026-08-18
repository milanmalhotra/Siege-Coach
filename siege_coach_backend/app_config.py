"""
Per-machine desktop settings: %LOCALAPPDATA%\\SiegeCoach\\config.json (SIEGE_COACH_DATA_DIR
overrides the directory). Holds the invite code the tester pasted at first run. Never lives in
the database or the seed. Dev runs (no PROXY_URL) never touch it.
"""

import json
import logging
import os
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

CONFIG_NAME = "config.json"


def data_dir() -> Path:
    configured = os.getenv("SIEGE_COACH_DATA_DIR")
    if configured:
        return Path(configured)
    base = os.getenv("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / "SiegeCoach"


def config_path() -> Path:
    return data_dir() / CONFIG_NAME


def load() -> dict:
    path = config_path()
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        logger.exception("app_config: unreadable %s, treating as empty", path)
        return {}


def save(config: dict) -> Path:
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(config, indent=1), encoding="utf-8")
    os.replace(tmp, path)
    return path


def get_invite_code() -> Optional[str]:
    code = load().get("invite_code")
    return code.strip() if isinstance(code, str) and code.strip() else None


def set_invite_code(code: str) -> None:
    config = load()
    config["invite_code"] = code.strip()
    save(config)
    os.environ["PROXY_INVITE_CODE"] = code.strip()


def apply_to_env() -> None:
    """At sidecar start: a stored code becomes PROXY_INVITE_CODE unless the environment already
    provides one (a developer override)."""
    if os.getenv("PROXY_INVITE_CODE"):
        return
    code = get_invite_code()
    if code:
        os.environ["PROXY_INVITE_CODE"] = code
