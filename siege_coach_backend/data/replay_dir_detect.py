"""
Guesses where Siege writes match replays on this machine so the welcome form can prefill it.
Steam: every library listed in steamapps/libraryfolders.vdf (plus the install root itself);
Ubisoft Connect: the launcher's games directory. Pure filesystem probing, no registry, and the
first existing MatchReplay folder wins. Returns None rather than guessing when nothing exists.
"""

import os
import re
from pathlib import Path
from typing import List, Optional

SIEGE_DIR = "Tom Clancy's Rainbow Six Siege"
MATCH_REPLAY = "MatchReplay"


def _steam_roots() -> List[Path]:
    roots = []
    for env in ("ProgramFiles(x86)", "ProgramFiles"):
        base = os.getenv(env)
        if base:
            roots.append(Path(base) / "Steam")
    return roots


def steam_libraries(steam_root: Path) -> List[Path]:
    """The Steam install itself plus every library in libraryfolders.vdf. The vdf is a simple
    key/value tree; only the "path" entries matter, so a regex is enough."""
    libs = [steam_root]
    vdf = steam_root / "steamapps" / "libraryfolders.vdf"
    if vdf.is_file():
        try:
            text = vdf.read_text(encoding="utf-8", errors="replace")
        except OSError:
            text = ""
        for m in re.finditer(r'"path"\s+"([^"]+)"', text):
            libs.append(Path(m.group(1).replace("\\\\", "\\")))
    return libs


def _ubisoft_roots() -> List[Path]:
    roots = []
    for env in ("ProgramFiles(x86)", "ProgramFiles"):
        base = os.getenv(env)
        if base:
            roots.append(Path(base) / "Ubisoft" / "Ubisoft Game Launcher" / "games")
    return roots


def candidate_dirs(steam_roots: Optional[List[Path]] = None,
                   ubisoft_roots: Optional[List[Path]] = None) -> List[Path]:
    """Every place a MatchReplay folder could be, most likely first, existing or not."""
    out = []
    for root in (steam_roots if steam_roots is not None else _steam_roots()):
        for lib in steam_libraries(root):
            out.append(lib / "steamapps" / "common" / SIEGE_DIR / MATCH_REPLAY)
    for root in (ubisoft_roots if ubisoft_roots is not None else _ubisoft_roots()):
        out.append(root / SIEGE_DIR / MATCH_REPLAY)
    seen, unique = set(), []
    for p in out:
        key = str(p).lower()
        if key not in seen:
            seen.add(key)
            unique.append(p)
    return unique


def detect_replay_dir(**kw) -> Optional[str]:
    for candidate in candidate_dirs(**kw):
        if candidate.is_dir():
            return str(candidate)
    return None
