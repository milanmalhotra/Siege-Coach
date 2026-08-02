"""
Shared helpers for the eval runners (issue #13).

Before this module, `run_api_eval.py` imported `check_expected_answer`,
`check_required_fields` and `_load_fixture` directly out of `run_live_smoke.py` -- one suite
reaching into another suite's internals -- and `run_sql` was byte-duplicated between
`run_eval.py` and `run_live_smoke.py`. Both now import from here instead.

`eval/` is not an importable package (issue #158), so the runners import this module by plain
name. That resolves because `sys.path[0]` is `eval/` when a runner is executed as a script, and
`tests/eval/conftest.py` inserts the same directory for the test path.
"""

import json
from contextlib import contextmanager
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Dict, List, Tuple
from unittest.mock import patch

import psycopg2
import psycopg2.extras

from siege_coach_backend.data.connection import get_conn

ROOT = Path(__file__).parent.parent
FIXTURES_DIR = ROOT / "eval" / "live_fixtures"


def json_default(o):
    """
    JSON fallback for types psycopg2 hands back that `json` can't encode natively.

    Replaces a bare `default=str` (issue #10). Under `default=str` a `Decimal('12.5')` seeded
    as ground truth becomes the JSON *string* `"12.5"`, which can never compare equal to the
    agent's native `12.5` -- a false FAIL on a correct answer. Decimals therefore serialize as
    numbers and dates as ISO strings; anything else still falls back to `str` so the seeder
    can't crash on an unforeseen type.
    """
    if isinstance(o, Decimal):
        return float(o)
    if isinstance(o, (datetime, date)):
        return o.isoformat()
    return str(o)


def run_sql(sql: str) -> List[Dict]:
    conn = get_conn()
    try:
        cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        cur.execute(sql)
        return [dict(r) for r in cur.fetchall()]
    finally:
        conn.close()


TYPE_CHECKS = {
    "string": lambda v: isinstance(v, str),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "bool": lambda v: isinstance(v, bool),
    "object": lambda v: isinstance(v, dict),
}


def check_required_fields(rows: List[Dict], required_fields: Dict[str, str]) -> Tuple[bool, str]:
    for field, type_name in required_fields.items():
        check = TYPE_CHECKS[type_name]
        for row in rows:
            if field not in row:
                return False, f"field '{field}' missing from row {row}"
            value = row[field]
            if value is None or not check(value):
                return False, f"field '{field}' = {value!r} is not a valid '{type_name}'"
    return True, ""


def _norm(v):
    return json.dumps(v, sort_keys=True, default=json_default)


def check_expected_answer(rows: List[Dict], expected: List[Dict]) -> Tuple[bool, str]:
    """
    For each expected row, some returned row must contain all of that row's values (subset
    match, like run_eval.py's rows_equal) -- but unlike rows_equal, does NOT require the row
    counts to match exactly, since the live selection step (shape_live_rows) is an LLM call
    and its exact row count is less rigidly predictable than a deterministic SQL query.
    """
    for exp_row in expected:
        exp_vals = {_norm(v) for v in exp_row.values()}
        if not any(exp_vals.issubset({_norm(v) for v in row.values()}) for row in rows):
            return False, f"no returned row contains expected values {exp_row} (got {rows})"
    return True, ""


def _load_fixture(username: str, api_type: str) -> dict:
    path = FIXTURES_DIR / f"{username.lower()}_uplay_{api_type}.json"
    if not path.exists():
        raise RuntimeError(
            f"No fixture captured for {username}/{api_type} at {path} -- "
            f"run eval/capture_live_fixtures.py to (re)capture it."
        )
    return json.loads(path.read_text(encoding="utf-8"))


@contextmanager
def frozen_live_api(live_client, live_stats):
    """
    Run the live-data path against frozen fixtures with no real API call and no DB side effects.

    The five `fetch_*` patches swap the HTTP layer for `eval/live_fixtures/`, and `_get_cached`
    is stubbed so a real cached row can never shadow a fixture. Everything above that --
    classification, normalization, shaping -- still runs for real.

    The last three patches close issue #11. The fetchers are mocked *below* `get_live_stats`,
    so before this the function still ran its own persistence: `_upsert_cache` wrote
    fixture-era rows into the real `live_stats_cache` (readable by a live chat session inside
    the cache TTL) and `try_reserve_call` counted phantom calls into `live_api_usage`, skewing
    budget accounting. An eval run must not mutate either table.

    `live_client` and `live_stats` are passed in rather than imported here so this module stays
    free of backend imports beyond the shared connection helper.
    """
    with patch.object(live_client, "fetch_stats",
                      lambda u, p, platform_family="pc": _load_fixture(u, "stats")), \
         patch.object(live_client, "fetch_operator_stats",
                      lambda u, p: _load_fixture(u, "operator_stats")), \
         patch.object(live_client, "fetch_account_info",
                      lambda u, p: _load_fixture(u, "account_info")), \
         patch.object(live_client, "fetch_is_banned",
                      lambda u, p: _load_fixture(u, "ban_status")), \
         patch.object(live_client, "fetch_seasons_stats",
                      lambda u, p: _load_fixture(u, "season_history")), \
         patch.object(live_stats, "_get_cached",
                      lambda username, platform, stat_type: None), \
         patch.object(live_stats, "_upsert_cache", lambda *a, **k: None), \
         patch.object(live_stats.live_budget, "try_reserve_call", lambda *a, **k: True), \
         patch.object(live_stats.live_budget, "release_call", lambda *a, **k: None):
        yield
