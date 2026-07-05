"""
Loads the five encyclopedia tables (operators, weapons, maps, ranks, seasons) plus the
operator_weapons junction table from r6data's live catalog endpoints, replacing the static
Kaggle CSV snapshot in db/load.py -- that CSV is stale (confirmed live: 28 maps vs. its 27,
43 seasons vs. its 42). db/load.py's ranked-dump loading is untouched; see GitHub issue #19
for the separate, unresolved question of population-level historical data.

Run manually whenever you want to refresh (e.g. after a game balance patch):
    venv/Scripts/python db/load_encyclopedia_from_api.py
"""

import os

import psycopg2.extras
import requests
from dotenv import load_dotenv

from load import _safe_int, get_conn, normalize_name

load_dotenv()

CATALOG_BASE_URL = "https://api.r6data.com/api"


class R6DataCatalogError(Exception):
    def __init__(self, status_code, body):
        self.status_code = status_code
        self.body = body
        super().__init__(f"r6data catalog API error (status {status_code}): {body[:300]}")


def _get_api_key():
    key = os.getenv("R6DATA_API_KEY")
    if not key:
        raise RuntimeError("R6DATA_API_KEY not set in environment")
    return key


def _r6_get(path, params=None):
    """
    GET one r6data catalog endpoint (e.g. 'operators', 'maps') and return the parsed JSON list.
    Never passes name/type filters -- r6data's own filters do substring matching (confirmed:
    name=Ash also returns Clash), so callers always fetch the full list and filter client-side.
    """
    headers = {"api-key": _get_api_key()}
    try:
        r = requests.get(f"{CATALOG_BASE_URL}/{path}", headers=headers, params=params or {}, timeout=15)
    except requests.RequestException as e:
        raise R6DataCatalogError(0, str(e))

    if r.status_code >= 400:
        raise R6DataCatalogError(r.status_code, r.text)

    return r.json()
