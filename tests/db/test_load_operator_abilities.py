from unittest.mock import MagicMock, patch

import load_operator_abilities as ability_loader

# A trimmed slice of the real ubisoft.com per-operator page markup (denari, 2026-08-04), enough
# to exercise ABILITY_RE without vendoring the full ~280KB page.
DENARI_HTML = (
    '<div class="operator__loadout__category"><h2 class="operator__loadout__category__title">'
    '<span data-source="translations" data-innertext="Gadget">Gadget</span></h2>'
    '<div class="operator__loadout__category__items"><div class="operator__loadout__weapon">'
    '<p>Observation Blocker</p><div class="media"><img src="https://example.com/blocker.png" '
    'alt="" loading="lazy"/></div><p></p></div></div></div>'
    '<div class="operator__loadout__category"><h2 class="operator__loadout__category__title">'
    '<span data-source="translations" data-innertext="Unique Ability">Unique Ability</span></h2>'
    '<div class="operator__loadout__category__items"><div class="operator__loadout__weapon">'
    '<p>T.R.I.P. Connector</p><div class="media">'
    '<img src="https://staticctf.ubisoft.com/r6s-operator-ability-denari.png" alt="" loading="lazy"/>'
    '</div><p></p></div></div></div>'
)

# Kaid's real page wraps his ability name in HTML-entity quotes.
KAID_HTML = DENARI_HTML.replace("T.R.I.P. Connector", "&quot;Rtila&quot; Electroclaw").replace(
    "r6s-operator-ability-denari.png", "r6s-operator-ability-kaid.png"
)

# Sentry's real page (confirmed live 2026-08-04): Primary Weapon / Secondary Weapon / Gadget
# only, no Unique Ability category at all.
SENTRY_HTML = (
    '<div class="operator__loadout__category"><h2 class="operator__loadout__category__title">'
    '<span data-source="translations" data-innertext="Gadget">Gadget</span></h2>'
    '<div class="operator__loadout__category__items"><div class="operator__loadout__weapon">'
    '<p>Barbed Wire</p><div class="media"><img src="https://example.com/wire.png" '
    'alt="" loading="lazy"/></div><p></p></div></div></div>'
)

LISTING_HTML = (
    '<a href="/en-us/game/rainbow-six/siege/game-info/operators/denari">Denari</a>'
    '<a href="/en-us/game/rainbow-six/siege/game-info/operators/kaid">Kaid</a>'
    '<a href="/en-us/game/rainbow-six/siege/game-info/operators/sentry">Sentry</a>'
    '<a href="/en-us/game/rainbow-six/siege/game-info/operators/denari">Denari</a>'  # dup, e.g. mobile nav
)


def _fake_response(text):
    resp = MagicMock()
    resp.text = text
    resp.raise_for_status = MagicMock()
    return resp


def test_normalize_key_strips_spaces_and_hyphens_and_lowercases():
    assert ability_loader.normalize_key("Solid Snake") == "solidsnake"
    assert ability_loader.normalize_key("solid-snake") == "solidsnake"
    assert ability_loader.normalize_key("T.R.I.P.") == "trip"


def test_fetch_operator_slugs_dedupes_and_sorts():
    with patch("load_operator_abilities.requests.get", return_value=_fake_response(LISTING_HTML)):
        slugs = ability_loader.fetch_operator_slugs()
    assert slugs == ["denari", "kaid", "sentry"]


def test_fetch_ability_extracts_name_and_icon_url():
    with patch("load_operator_abilities.requests.get", return_value=_fake_response(DENARI_HTML)):
        result = ability_loader.fetch_ability("denari")
    assert result == (
        "T.R.I.P. Connector",
        "https://staticctf.ubisoft.com/r6s-operator-ability-denari.png",
    )


def test_fetch_ability_unescapes_html_entities():
    # Kaid's real page wraps his ability name in &quot; entities -- these must come through as
    # literal double quotes, not the raw entity text.
    with patch("load_operator_abilities.requests.get", return_value=_fake_response(KAID_HTML)):
        name, _ = ability_loader.fetch_ability("kaid")
    assert name == '"Rtila" Electroclaw'


def test_fetch_ability_returns_none_when_no_unique_ability_section():
    # Sentry and Striker (Y9S2's Recruit replacements) have no Unique Ability category.
    with patch("load_operator_abilities.requests.get", return_value=_fake_response(SENTRY_HTML)):
        result = ability_loader.fetch_ability("sentry")
    assert result is None


def test_download_icon_writes_file_named_by_dest_stem(tmp_path, monkeypatch):
    monkeypatch.setattr(ability_loader, "ICON_DIR", tmp_path)
    resp = MagicMock()
    resp.content = b"\x89PNG fake bytes"
    resp.raise_for_status = MagicMock()
    with patch("load_operator_abilities.requests.get", return_value=resp):
        filename = ability_loader.download_icon("https://example.com/x/icon.png?v=2", "denari")
    assert filename == "denari.png"
    assert (tmp_path / "denari.png").read_bytes() == b"\x89PNG fake bytes"


class FakeCursor:
    def __init__(self, operator_rows):
        self._operator_rows = operator_rows
        self.executed = []

    def execute(self, sql, params=None):
        self.executed.append((sql, params))

    def fetchall(self):
        return self._operator_rows


def test_load_operator_abilities_matches_by_normalized_safename(monkeypatch, tmp_path):
    monkeypatch.setattr(ability_loader, "ICON_DIR", tmp_path)
    monkeypatch.setattr(ability_loader.time, "sleep", lambda *_: None)
    monkeypatch.setattr(ability_loader, "fetch_operator_slugs", lambda: ["denari", "sentry"])

    def fake_fetch_ability(slug):
        return {
            "denari": ("T.R.I.P. Connector", "https://example.com/denari.png"),
            "sentry": None,
        }[slug]

    monkeypatch.setattr(ability_loader, "fetch_ability", fake_fetch_ability)
    monkeypatch.setattr(ability_loader, "download_icon", lambda icon_url, stem: f"{stem}.png")

    captured = []
    monkeypatch.setattr(
        ability_loader.psycopg2.extras,
        "execute_values",
        lambda cur, sql, rows, **k: captured.append(rows),
    )

    cur = FakeCursor([(78, "Denari", "denari")])
    ability_loader.load_operator_abilities(cur)

    assert captured == [[(78, "T.R.I.P. Connector", "denari.png", ability_loader.OPERATOR_URL.format(slug="denari"))]]


def test_load_operator_abilities_reports_unmatched_scrape(monkeypatch, capsys):
    monkeypatch.setattr(ability_loader, "ICON_DIR", MagicMock())
    monkeypatch.setattr(ability_loader.time, "sleep", lambda *_: None)
    monkeypatch.setattr(ability_loader, "fetch_operator_slugs", lambda: ["ghost-operator"])
    monkeypatch.setattr(
        ability_loader, "fetch_ability", lambda slug: ("Made Up Gadget", "https://example.com/x.png")
    )
    monkeypatch.setattr(ability_loader, "download_icon", lambda *a: "unused.png")
    monkeypatch.setattr(ability_loader.psycopg2.extras, "execute_values", lambda *a, **k: None)

    cur = FakeCursor([(78, "Denari", "denari")])  # no operator matches "ghost-operator"
    ability_loader.load_operator_abilities(cur)

    captured = capsys.readouterr()
    assert "ghost-operator" in captured.out
    assert "no matching operators row" in captured.out


def test_load_operator_abilities_skips_sentry_and_striker_without_warning(monkeypatch, capsys):
    monkeypatch.setattr(ability_loader, "ICON_DIR", MagicMock())
    monkeypatch.setattr(ability_loader.time, "sleep", lambda *_: None)
    monkeypatch.setattr(ability_loader, "fetch_operator_slugs", lambda: ["sentry", "striker"])
    monkeypatch.setattr(ability_loader, "fetch_ability", lambda slug: None)
    monkeypatch.setattr(ability_loader.psycopg2.extras, "execute_values", lambda *a, **k: None)

    cur = FakeCursor([])
    ability_loader.load_operator_abilities(cur)

    captured = capsys.readouterr()
    assert "WARNING: no Unique Ability section found" not in captured.out
