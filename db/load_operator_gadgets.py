"""
Scrapes every operator's Gadget and Unique Ability items from ubisoft.com's public operator
pages and loads siege_coach's operator_gadgets table, downloading each distinct item's icon
into siege_coach_frontend/resources/gadgets/<normalized-item-name>.<ext>.

Both loadout categories land in ONE directory, keyed by ITEM name rather than operator name,
because that is what the kill feed needs to look up: r6-rec-parser's kill `cause` names the
item that caused the kill ("NITRO CELL", "ENTRY DENIAL DEVICE"), with no operator attached.
The two categories are also one namespace in the parser's own tables -- 55 of its 95 gadget
names are unique-ability items -- so splitting them here would invent a distinction the data
does not have. This is the deliberate difference from load_operator_abilities.py, which keys
resources/abilities/ by operator for the separate per-operator ability display.

Icons repeat heavily across operators (Barbed Wire and Bulletproof Camera appear on dozens),
so each distinct item is downloaded exactly once per run.

Run manually to (re)populate or refresh after a new operator ships:
    venv/Scripts/python db/load_operator_gadgets.py
"""

import html
import io
import os
import re
import time
import unicodedata
from pathlib import Path

import psycopg2.extras
import requests
from PIL import Image
from dotenv import load_dotenv

from siege_coach_backend.data.connection import get_conn

load_dotenv()

LISTING_URL = "https://www.ubisoft.com/en-us/game/rainbow-six/siege/game-info/operators"
OPERATOR_URL = "https://www.ubisoft.com/en-us/game/rainbow-six/siege/game-info/operators/{slug}"
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
ICON_DIR = Path(__file__).resolve().parent.parent / "siege_coach_frontend" / "resources" / "gadgets"

SLUG_RE = re.compile(r'href="[^"]*game-info/operators/([a-z0-9-]+)"')

SCRAPED_CATEGORIES = ("Gadget", "Unique Ability")

# The operator loadout block is a flat run of sibling category divs, each headed by an <h2>
# carrying data-innertext="<category>". A category's items run until the next category heading
# or the end of the block, so the lookahead is what bounds it -- there is no closing marker
# unique to one category. Confirmed against the rendered pages for ash, lesion, kapkan and
# smoke (2026-08-17); the pages are server-rendered static HTML with no embedded JSON.
CATEGORY_RE = re.compile(
    r'data-innertext="(' + "|".join(SCRAPED_CATEGORIES) + r')">(?:\1)</span></h2>'
    r'(.*?)(?=<div class="operator__loadout__category">|<div class="scrollToAnchor")',
    re.S,
)
ITEM_RE = re.compile(
    r'<div class="operator__loadout__weapon"><p>([^<]+)</p>'
    r'.*?<div class="media"><img src="([^"]+)"',
    re.S,
)


def normalize_key(name):
    """Lowercase + strip everything but letters/digits, matching iconNames.js's basename
    convention so the frontend can resolve a cause name straight to a file.

    This MUST stay byte-for-byte equivalent to normalizeIconName() in
    siege_coach_frontend/src/utils/iconNames.js, including the NFD decomposition. Item names
    here are not ASCII -- "KÓNA STATION" and "Volcán Canister" both ship accented -- and a
    plain [^a-z0-9] strip would DELETE the accented letter ("knastation") where the frontend
    decomposes it to its base letter ("konastation"), so the icon would never resolve. The
    parser's own cause table spells these ASCII ("KONA STATION"), which is the spelling the
    lookup actually arrives with. tests/db/test_load_operator_gadgets.py pins the agreement.
    """
    s = name
    for frm, to in {"ø": "o", "Ø": "O"}.items():
        s = s.replace(frm, to)
    s = unicodedata.normalize("NFD", s)
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    return re.sub(r"[^a-z0-9]", "", s.lower())


def fetch_operator_slugs():
    r = requests.get(LISTING_URL, headers=HEADERS, timeout=20)
    r.raise_for_status()
    return sorted(set(SLUG_RE.findall(r.text)))


def fetch_gadgets(slug):
    """[(item_name, icon_url), ...] across both scraped categories for one operator, in page
    order. Empty when the page has neither category (Recruit-style kits)."""
    r = requests.get(OPERATOR_URL.format(slug=slug), headers=HEADERS, timeout=20)
    r.raise_for_status()
    items = []
    for _category, block in CATEGORY_RE.findall(r.text):
        for name, icon_url in ITEM_RE.findall(block):
            items.append((html.unescape(name.strip()), icon_url))
    return items


# Uniform transparent margin left around the cropped artwork, in px of the source image.
ICON_MARGIN_PX = 4


def _crop_to_content(png_bytes):
    """Trim the transparent padding around a downloaded icon, or return it unchanged if it has
    no alpha channel to measure or is entirely transparent.

    ubisoft.com serves every icon on a fixed 290x100 canvas regardless of the artwork's own
    shape, so a tall narrow gadget like the Nitro Cell occupies about 33x70 of it. The kill feed
    renders these in a 22x22 box with `mask-size: contain`, which fits the CANVAS, not the
    artwork -- leaving the Nitro Cell about 2px wide and unrecognisable. The vendored weapon
    SVGs do not have this problem because their art fills their viewBox. Cropping here rather
    than in CSS keeps the fix in one place and makes the committed files honest about their
    own dimensions.
    """
    im = Image.open(io.BytesIO(png_bytes))
    if im.mode not in ("RGBA", "LA", "P"):
        return png_bytes
    im = im.convert("RGBA")
    bbox = im.getchannel("A").getbbox()
    if bbox is None:
        return png_bytes
    left, top, right, bottom = bbox
    m = ICON_MARGIN_PX
    im = im.crop((max(0, left - m), max(0, top - m),
                  min(im.width, right + m), min(im.height, bottom + m)))
    out = io.BytesIO()
    im.save(out, format="PNG", optimize=True)
    return out.getvalue()


def download_icon(icon_url, dest_stem):
    ext = os.path.splitext(icon_url.split("?")[0])[1] or ".png"
    dest = ICON_DIR / f"{dest_stem}{ext}"
    resp = requests.get(icon_url, headers=HEADERS, timeout=20)
    resp.raise_for_status()
    content = resp.content
    if ext.lower() == ".png":
        content = _crop_to_content(content)
    dest.write_bytes(content)
    return dest.name


def load_operator_gadgets(cur):
    cur.execute("SELECT id, name, safename FROM operators")
    by_key = {normalize_key(safename): (oid, name) for oid, name, safename in cur.fetchall()}

    slugs = fetch_operator_slugs()
    print(f"  found {len(slugs)} operator pages")

    rows = []
    downloaded = {}      # normalized item name -> (icon_filename, source icon_url)
    variant_urls = {}    # same name seen with a different image: reported, not silently picked
    empty = []
    unmatched = []
    for slug in slugs:
        items = fetch_gadgets(slug)
        if not items:
            empty.append(slug)
            continue

        # An operator absent from `operators` (a season newer than the catalog load) still
        # yields usable icons, because icons are keyed by ITEM, not operator -- and its items
        # are mostly shared ones anyway. Only the DB rows need the operator id, so download
        # first and skip just the insert. Skipping the download too would silently leave a
        # hole in the icon set that no warning connects back to a stale operators table.
        match = by_key.get(normalize_key(slug))
        if not match:
            unmatched.append(slug)
        oid, op_name = match if match else (None, slug)

        for item_name, icon_url in items:
            key = normalize_key(item_name)
            if key in downloaded:
                icon_filename, seen_url = downloaded[key]
                if seen_url != icon_url:
                    variant_urls.setdefault(item_name, set()).add(icon_url)
            else:
                icon_filename = download_icon(icon_url, key)
                downloaded[key] = (icon_filename, icon_url)
                print(f"    {op_name}: {item_name} -> resources/gadgets/{icon_filename}")
            if oid is not None:
                rows.append((oid, item_name, icon_filename, OPERATOR_URL.format(slug=slug)))
        time.sleep(0.3)

    # Sentry and Striker have no Unique Ability section, but they DO carry gadgets, so unlike
    # load_operator_abilities.py neither is an expected skip here -- an empty page means the
    # markup moved and the scrape needs re-checking.
    if empty:
        print(f"  WARNING: no Gadget or Unique Ability section found for: {empty}")
    if unmatched:
        print(f"  WARNING: scraped slugs with no matching operators row: {unmatched}")
    if variant_urls:
        print(f"  WARNING: same item name served from more than one image: "
              f"{ {k: sorted(v) for k, v in variant_urls.items()} }")

    psycopg2.extras.execute_values(
        cur,
        """
        INSERT INTO operator_gadgets (operator_id, gadget_name, icon_filename, source_url)
        VALUES %s
        ON CONFLICT (operator_id, gadget_name) DO UPDATE SET
            icon_filename = EXCLUDED.icon_filename,
            source_url = EXCLUDED.source_url,
            scraped_at = now()
        """,
        rows,
    )
    print(f"  operator_gadgets: {len(rows)} rows, {len(downloaded)} distinct icons")


def main():
    ICON_DIR.mkdir(parents=True, exist_ok=True)
    conn = get_conn()
    conn.autocommit = False
    cur = conn.cursor()
    try:
        print("Scraping operator gadgets and unique abilities from ubisoft.com...")
        load_operator_gadgets(cur)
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
