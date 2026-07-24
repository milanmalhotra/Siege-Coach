import os
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from siege_coach_backend.clients.rec_parser_client import (
    RecParserError, current_parser_version, parse_match_local,
)

BORDER = Path(os.environ.get(
    "REC_SAMPLE_BORDER",
    r"C:\Users\mnm04\Desktop\Siege Coach\Saved Border Match"
    r"\Match-2026-07-11_19-40-20-14148",
))


def test_current_parser_version_returns_a_string():
    assert isinstance(current_parser_version(), str)
    assert current_parser_version()


def test_parse_match_local_raises_recparsererror_on_missing_folder(tmp_path):
    with pytest.raises(RecParserError):
        parse_match_local(tmp_path / "does-not-exist")


def test_parse_match_local_raises_recparsererror_on_empty_folder(tmp_path):
    with pytest.raises(RecParserError):
        parse_match_local(tmp_path)


def test_parse_match_local_wraps_import_error(tmp_path):
    # recparser is now imported lazily inside parse_match_local (so the rest of the app can
    # start without it installed) -- simulate it being missing via sys.modules rather than
    # patching a module-level name that no longer exists.
    with patch.dict(sys.modules, {"recparser": None, "recparser.match": None, "recparser.errors": None}):
        with pytest.raises(RecParserError):
            parse_match_local(tmp_path)


@pytest.mark.skipif(not BORDER.exists(), reason="real Border sample not present")
def test_parse_match_local_real_folder():
    d = parse_match_local(BORDER)
    assert d["matchID"] == "a3e58861-8764-4cd9-a9e3-5740ebe2ac1c"
    assert len(d["rounds"]) == 3
    assert d["parserVersion"] == current_parser_version()
