"""
Scrapes each operator's Unique Ability name + icon from ubisoft.com's public operator pages and
loads siege_coach's operator_abilities table, downloading each ability's icon image into
siege_coach_frontend/resources/abilities/<safename>.<ext>.

The three Recruit rows in `operators` have no individual unique-ability page -- Recruit's kit is
a selectable secondary gadget, not a single unique ability like every other operator -- and are
intentionally skipped. Sentry and Striker (Y9S2's replacements for the legacy Recruit) are
skipped for the same reason: confirmed against their live pages, both have Primary Weapon /
Secondary Weapon / Gadget categories only, no Unique Ability category at all.

Run manually to (re)populate or refresh after a new operator ships:
    venv/Scripts/python db/load_operator_abilities.py
"""

import html
import os
import re
import time
from pathlib import Path

import psycopg2.extras
import requests
from dotenv import load_dotenv

from siege_coach_backend.data.connection import get_conn

load_dotenv()

LISTING_URL = "https://www.ubisoft.com/en-us/game/rainbow-six/siege/game-info/operators"
OPERATOR_URL = "https://www.ubisoft.com/en-us/game/rainbow-six/siege/game-info/operators/{slug}"
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
ICON_DIR = Path(__file__).resolve().parent.parent / "siege_coach_frontend" / "resources" / "abilities"

SLUG_RE = re.compile(r'href="[^"]*game-info/operators/([a-z0-9-]+)"')

# Confirmed against the rendered page for denari (2026-08-04): the Unique Ability card is the
# only entry under the "Unique Ability" loadout category heading, structured as
# <h2 ...data-innertext="Unique Ability">...</h2><div class="...items">
#   <div class="...weapon"><p>ABILITY NAME</p><div class="media"><img src="ICON URL" .../></div>
# No __NEXT_DATA__ or other embedded JSON exists on this page -- it's server-rendered static HTML.
ABILITY_RE = re.compile(
    r'data-innertext="Unique Ability">Unique Ability</span></h2>'
    r'<div class="operator__loadout__category__items">'
    r'<div class="operator__loadout__weapon"><p>([^<]+)</p>'
    r'<div class="media"><img src="([^"]+)"'
)


def normalize_key(name):
    """Lowercase + strip everything but letters/digits, so 'Solid Snake' and slug 'solid-snake'
    both collapse to 'solidsnake'. Every operator.safename in this DB is already ASCII (loaded
    from r6data's catalog with diacritics stripped), and every ubisoft.com slug is already ASCII
    too, so no unicode normalization is needed here -- unlike iconNames.js, which also has to
    handle accented display names."""
    return re.sub(r"[^a-z0-9]", "", name.lower())


def fetch_operator_slugs():
    r = requests.get(LISTING_URL, headers=HEADERS, timeout=20)
    r.raise_for_status()
    return sorted(set(SLUG_RE.findall(r.text)))


def fetch_ability(slug):
    r = requests.get(OPERATOR_URL.format(slug=slug), headers=HEADERS, timeout=20)
    r.raise_for_status()
    m = ABILITY_RE.search(r.text)
    if not m:
        return None
    return html.unescape(m.group(1).strip()), m.group(2)


def download_icon(icon_url, dest_stem):
    ext = os.path.splitext(icon_url.split("?")[0])[1] or ".png"
    dest = ICON_DIR / f"{dest_stem}{ext}"
    resp = requests.get(icon_url, headers=HEADERS, timeout=20)
    resp.raise_for_status()
    dest.write_bytes(resp.content)
    return dest.name


def load_operator_abilities(cur):
    cur.execute("SELECT id, name, safename FROM operators")
    by_key = {}
    for oid, name, safename in cur.fetchall():
        by_key[normalize_key(safename)] = (oid, name)

    slugs = fetch_operator_slugs()
    print(f"  found {len(slugs)} operator pages")

    rows = []
    skipped = []
    unmatched = []
    for slug in slugs:
        result = fetch_ability(slug)
        if result is None:
            skipped.append(slug)
            continue
        ability_name, icon_url = result

        match = by_key.get(normalize_key(slug))
        if not match:
            unmatched.append((slug, ability_name))
            continue
        oid, op_name = match

        icon_filename = download_icon(icon_url, normalize_key(slug))
        rows.append((oid, ability_name, icon_filename, OPERATOR_URL.format(slug=slug)))
        print(f"    {op_name}: {ability_name} -> resources/abilities/{icon_filename}")
        time.sleep(0.3)

    expected_skips = {"sentry", "striker"}
    unexpected_skips = [s for s in skipped if s not in expected_skips]
    if unexpected_skips:
        print(f"  WARNING: no Unique Ability section found for: {unexpected_skips}")
    if unmatched:
        print(f"  WARNING: scraped operators with no matching operators row: {unmatched}")

    psycopg2.extras.execute_values(
        cur,
        """
        INSERT INTO operator_abilities (operator_id, ability_name, icon_filename, source_url)
        VALUES %s
        ON CONFLICT (operator_id) DO UPDATE SET
            ability_name = EXCLUDED.ability_name,
            icon_filename = EXCLUDED.icon_filename,
            source_url = EXCLUDED.source_url,
            scraped_at = now()
        """,
        rows,
    )
    print(f"  operator_abilities: {len(rows)} rows")


def main():
    ICON_DIR.mkdir(parents=True, exist_ok=True)
    conn = get_conn()
    conn.autocommit = False
    cur = conn.cursor()
    try:
        print("Scraping operator unique abilities from ubisoft.com...")
        load_operator_abilities(cur)
        conn.commit()
        print("Done.")
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()
        conn.close()


if __name__ == "__main__":
    main()
