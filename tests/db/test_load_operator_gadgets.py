import io
from pathlib import Path
from unittest.mock import MagicMock, patch

from PIL import Image

import load_operator_gadgets as gadget_loader

# A trimmed slice of the real ubisoft.com per-operator page markup (ash/lesion, 2026-08-17),
# enough to exercise CATEGORY_RE and ITEM_RE without vendoring the full ~290KB page. The
# Primary Weapon block is present on purpose: the scrape must ignore it, and the category
# lookahead is the only thing that stops "Gadget" from swallowing it.
ASH_HTML = (
    '<div class="operator__loadout__category"><h2 class="operator__loadout__category__title">'
    '<span data-source="translations" data-innertext="Primary Weapon">Primary Weapon</span></h2>'
    '<div class="operator__loadout__category__items"><div class="operator__loadout__weapon">'
    '<p>R4-C</p><div class="media"><img src="https://example.com/r4c.png" alt=""/></div>'
    '<p>ASSAULT RIFLE</p></div></div></div>'
    '<div class="operator__loadout__category"><h2 class="operator__loadout__category__title">'
    '<span data-source="translations" data-innertext="Gadget">Gadget</span></h2>'
    '<div class="operator__loadout__category__items"><div class="operator__loadout__weapon">'
    '<p>Breach Charge</p><div class="media"><img src="https://example.com/breach.png" alt=""/>'
    '</div><p></p></div><div class="operator__loadout__weapon">'
    '<p>Claymore</p><div class="media"><img src="https://example.com/claymore.png" alt=""/>'
    '</div><p></p></div></div></div>'
    '<div class="operator__loadout__category"><h2 class="operator__loadout__category__title">'
    '<span data-source="translations" data-innertext="Unique Ability">Unique Ability</span></h2>'
    '<div class="operator__loadout__category__items"><div class="operator__loadout__weapon">'
    '<p>BREACHING ROUND</p><div class="media"><img src="https://example.com/breaching.png" '
    'alt=""/></div><p></p></div></div></div>'
    '<div class="scrollToAnchor" data-anchor-id="operator-biography"></div>'
)

LISTING_HTML = (
    '<a href="/en-us/game/rainbow-six/siege/game-info/operators/ash">Ash</a>'
    '<a href="/en-us/game/rainbow-six/siege/game-info/operators/lesion">Lesion</a>'
    '<a href="/en-us/game/rainbow-six/siege/game-info/operators/ash">Ash</a>'  # dup, e.g. mobile nav
)


def _fake_response(text):
    resp = MagicMock()
    resp.text = text
    resp.raise_for_status = MagicMock()
    return resp


class FakeCursor:
    def __init__(self, operator_rows):
        self._operator_rows = operator_rows
        self.executed = []

    def execute(self, sql, params=None):
        self.executed.append((sql, params))

    def fetchall(self):
        return self._operator_rows


def test_normalize_key_strips_spaces_and_punctuation_and_lowercases():
    assert gadget_loader.normalize_key("Breach Charge") == "breachcharge"
    assert gadget_loader.normalize_key("Mag-net System") == "magnetsystem"
    assert gadget_loader.normalize_key("E.G.S. Disruptor") == "egsdisruptor"


def test_normalize_key_decomposes_accents_rather_than_deleting_them():
    # Regression guard for the bug the first scrape shipped: a plain [^a-z0-9] strip DELETED
    # the accented letter, producing knastation.png / volcncanister.png, which the frontend
    # (which decomposes to the base letter) could never find. recparser's cause table spells
    # these ASCII, so the ASCII spelling is what the lookup actually arrives with.
    assert gadget_loader.normalize_key("KÓNA STATION") == "konastation"
    assert gadget_loader.normalize_key("KONA STATION") == "konastation"
    assert gadget_loader.normalize_key("Volcán Canister") == "volcancanister"
    assert gadget_loader.normalize_key("Nøkk") == "nokk"


def test_normalize_key_matches_the_frontends_normalize_icon_name():
    """The loader names files; iconNames.js looks them up. If the two ever disagree the icons
    silently stop resolving, so pin the JS source itself rather than a copy of its rules."""
    js = (Path(__file__).resolve().parents[2] / "siege_coach_frontend" / "src" / "utils"
          / "iconNames.js").read_text(encoding="utf-8")
    # The JS must still do all three things this Python mirrors: the o-slash pre-replacement,
    # NFD decomposition, and stripping combining marks before the alphanumeric filter.
    assert "'ø': 'o'" in js
    assert "normalize('NFD')" in js
    assert r"\p{Mn}" in js
    assert "replace(/[^a-z0-9]/g, '')" in js


def test_fetch_operator_slugs_dedupes_and_sorts():
    with patch("load_operator_gadgets.requests.get", return_value=_fake_response(LISTING_HTML)):
        assert gadget_loader.fetch_operator_slugs() == ["ash", "lesion"]


def test_fetch_gadgets_reads_both_categories_and_ignores_weapons():
    with patch("load_operator_gadgets.requests.get", return_value=_fake_response(ASH_HTML)):
        items = gadget_loader.fetch_gadgets("ash")
    assert items == [
        ("Breach Charge", "https://example.com/breach.png"),
        ("Claymore", "https://example.com/claymore.png"),
        ("BREACHING ROUND", "https://example.com/breaching.png"),
    ]


def test_fetch_gadgets_returns_empty_for_a_page_with_neither_category():
    html = ASH_HTML.split('<div class="operator__loadout__category"><h2', 2)[1]
    with patch("load_operator_gadgets.requests.get", return_value=_fake_response(html)):
        assert gadget_loader.fetch_gadgets("nobody") == []


def _png_with_content(canvas, box):
    """A canvas-sized transparent PNG with an opaque rectangle at `box`."""
    im = Image.new("RGBA", canvas, (0, 0, 0, 0))
    im.paste((255, 255, 255, 255), box)
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


def test_crop_to_content_trims_ubisofts_fixed_canvas():
    # ubisoft.com serves every icon on a 290x100 canvas whatever the artwork's shape. Uncropped,
    # `mask-size: contain` in the feed's 22x22 box fits the CANVAS, so a 33x70 Nitro Cell
    # rendered about 2px wide. Cropping is what makes the icon legible.
    src = _png_with_content((290, 100), (128, 14, 161, 84))  # the real nitrocell bounds
    out = Image.open(io.BytesIO(gadget_loader._crop_to_content(src)))
    m = gadget_loader.ICON_MARGIN_PX
    assert out.size == (33 + 2 * m, 70 + 2 * m)


def test_crop_to_content_keeps_the_margin_inside_the_canvas():
    src = _png_with_content((50, 50), (0, 0, 50, 50))  # content flush to every edge
    out = Image.open(io.BytesIO(gadget_loader._crop_to_content(src)))
    assert out.size == (50, 50)


def test_crop_to_content_passes_through_an_unmeasurable_image():
    buf = io.BytesIO()
    Image.new("RGB", (20, 20), (1, 2, 3)).save(buf, format="PNG")  # no alpha channel
    src = buf.getvalue()
    assert gadget_loader._crop_to_content(src) is src
    # Fully transparent: no bbox to crop to, so it must survive rather than raise.
    blank = _png_with_content((30, 30), (0, 0, 0, 0))
    assert gadget_loader._crop_to_content(blank) is blank


def test_download_icon_crops_png_but_not_other_formats(monkeypatch, tmp_path):
    monkeypatch.setattr(gadget_loader, "ICON_DIR", tmp_path)
    src = _png_with_content((290, 100), (100, 20, 150, 80))

    resp = MagicMock()
    resp.content = src
    resp.raise_for_status = MagicMock()
    monkeypatch.setattr(gadget_loader.requests, "get", lambda *a, **k: resp)

    name = gadget_loader.download_icon("https://example.com/x.png", "x")
    assert (tmp_path / name).read_bytes() != src        # cropped

    svg = b"<svg/>"
    resp.content = svg
    name = gadget_loader.download_icon("https://example.com/y.svg", "y")
    assert (tmp_path / name).read_bytes() == svg        # untouched


def test_load_operator_gadgets_downloads_each_distinct_item_once(monkeypatch):
    monkeypatch.setattr(gadget_loader, "ICON_DIR", MagicMock())
    monkeypatch.setattr(gadget_loader.time, "sleep", lambda *_: None)
    monkeypatch.setattr(gadget_loader, "fetch_operator_slugs", lambda: ["ash", "kapkan"])
    monkeypatch.setattr(gadget_loader, "fetch_gadgets", lambda slug: {
        "ash": [("Claymore", "https://example.com/claymore.png"),
                ("BREACHING ROUND", "https://example.com/breaching.png")],
        # Claymore recurs: one file, but a row for each operator that carries it.
        "kapkan": [("Claymore", "https://example.com/claymore.png"),
                   ("Entry Denial Device", "https://example.com/edd.png")],
    }[slug])

    downloads = []

    def fake_download(icon_url, stem):
        downloads.append(stem)
        return f"{stem}.png"

    monkeypatch.setattr(gadget_loader, "download_icon", fake_download)
    captured = []
    monkeypatch.setattr(gadget_loader.psycopg2.extras, "execute_values",
                        lambda cur, sql, rows, **k: captured.append(rows))

    cur = FakeCursor([(1, "Ash", "ash"), (2, "Kapkan", "kapkan")])
    gadget_loader.load_operator_gadgets(cur)

    assert downloads == ["claymore", "breachinground", "entrydenialdevice"]
    assert captured[0] == [
        (1, "Claymore", "claymore.png", gadget_loader.OPERATOR_URL.format(slug="ash")),
        (1, "BREACHING ROUND", "breachinground.png",
         gadget_loader.OPERATOR_URL.format(slug="ash")),
        (2, "Claymore", "claymore.png", gadget_loader.OPERATOR_URL.format(slug="kapkan")),
        (2, "Entry Denial Device", "entrydenialdevice.png",
         gadget_loader.OPERATOR_URL.format(slug="kapkan")),
    ]


def test_load_operator_gadgets_still_downloads_icons_for_an_unknown_operator(monkeypatch, capsys):
    # An operator newer than the `operators` catalog (noor, on the real run) must not cost us
    # its icons -- they are keyed by item, not operator. Only the DB rows need the operator id.
    monkeypatch.setattr(gadget_loader, "ICON_DIR", MagicMock())
    monkeypatch.setattr(gadget_loader.time, "sleep", lambda *_: None)
    monkeypatch.setattr(gadget_loader, "fetch_operator_slugs", lambda: ["noor"])
    monkeypatch.setattr(gadget_loader, "fetch_gadgets",
                        lambda slug: [("Hive Launcher", "https://example.com/hive.png")])
    downloads = []
    monkeypatch.setattr(gadget_loader, "download_icon",
                        lambda url, stem: downloads.append(stem) or f"{stem}.png")
    captured = []
    monkeypatch.setattr(gadget_loader.psycopg2.extras, "execute_values",
                        lambda cur, sql, rows, **k: captured.append(rows))

    gadget_loader.load_operator_gadgets(FakeCursor([(1, "Ash", "ash")]))

    assert downloads == ["hivelauncher"]
    assert captured == [[]]
    out = capsys.readouterr().out
    assert "noor" in out and "no matching operators row" in out


def test_load_operator_gadgets_warns_when_one_name_serves_two_images(monkeypatch, capsys):
    monkeypatch.setattr(gadget_loader, "ICON_DIR", MagicMock())
    monkeypatch.setattr(gadget_loader.time, "sleep", lambda *_: None)
    monkeypatch.setattr(gadget_loader, "fetch_operator_slugs", lambda: ["ash", "kapkan"])
    monkeypatch.setattr(gadget_loader, "fetch_gadgets", lambda slug: {
        "ash": [("Claymore", "https://example.com/claymore.png")],
        "kapkan": [("Claymore", "https://example.com/claymore-v2.png")],
    }[slug])
    monkeypatch.setattr(gadget_loader, "download_icon", lambda url, stem: f"{stem}.png")
    monkeypatch.setattr(gadget_loader.psycopg2.extras, "execute_values", lambda *a, **k: None)

    gadget_loader.load_operator_gadgets(FakeCursor([(1, "Ash", "ash"), (2, "Kapkan", "kapkan")]))

    out = capsys.readouterr().out
    assert "more than one image" in out
    assert "claymore-v2.png" in out


def test_load_operator_gadgets_warns_on_a_page_with_no_categories(monkeypatch, capsys):
    # Unlike abilities, there is no expected-skip list here: every operator carries gadgets, so
    # an empty page means the markup moved.
    monkeypatch.setattr(gadget_loader, "ICON_DIR", MagicMock())
    monkeypatch.setattr(gadget_loader.time, "sleep", lambda *_: None)
    monkeypatch.setattr(gadget_loader, "fetch_operator_slugs", lambda: ["sentry"])
    monkeypatch.setattr(gadget_loader, "fetch_gadgets", lambda slug: [])
    monkeypatch.setattr(gadget_loader.psycopg2.extras, "execute_values", lambda *a, **k: None)

    gadget_loader.load_operator_gadgets(FakeCursor([]))

    assert "no Gadget or Unique Ability section found" in capsys.readouterr().out
