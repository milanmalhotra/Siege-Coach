"""MatchReplay auto-detection for the welcome form: Steam libraries from libraryfolders.vdf,
Ubisoft Connect's games dir, first existing folder wins, None otherwise."""
from pathlib import Path

import siege_coach_backend.data.replay_dir_detect as detect


def _steam(tmp_path, libs):
    root = tmp_path / "Steam"
    (root / "steamapps").mkdir(parents=True)
    body = "\n".join(f'\t"{i}"\n\t{{\n\t\t"path"\t\t"{str(p).replace(chr(92), chr(92) * 2)}"\n\t}}' for i, p in enumerate(libs))
    (root / "steamapps" / "libraryfolders.vdf").write_text('"libraryfolders"\n{\n' + body + "\n}\n", encoding="utf-8")
    return root


def test_steam_libraries_include_root_and_vdf_paths(tmp_path):
    root = _steam(tmp_path, [tmp_path / "Steam", tmp_path / "D_SteamLibrary"])
    libs = detect.steam_libraries(root)
    assert libs[0] == root
    assert tmp_path / "D_SteamLibrary" in libs


def test_candidates_cover_steam_and_ubisoft_without_duplicates(tmp_path):
    root = _steam(tmp_path, [tmp_path / "Steam"])
    ubi = tmp_path / "Ubisoft" / "games"
    cands = detect.candidate_dirs(steam_roots=[root], ubisoft_roots=[ubi])
    assert cands == [
        root / "steamapps" / "common" / detect.SIEGE_DIR / detect.MATCH_REPLAY,
        ubi / detect.SIEGE_DIR / detect.MATCH_REPLAY,
    ]


def test_detect_returns_first_existing_or_none(tmp_path):
    root = _steam(tmp_path, [tmp_path / "Lib2"])
    ubi = tmp_path / "Ubisoft" / "games"
    assert detect.detect_replay_dir(steam_roots=[root], ubisoft_roots=[ubi]) is None
    target = tmp_path / "Lib2" / "steamapps" / "common" / detect.SIEGE_DIR / detect.MATCH_REPLAY
    target.mkdir(parents=True)
    assert detect.detect_replay_dir(steam_roots=[root], ubisoft_roots=[ubi]) == str(target)


def test_missing_vdf_is_fine(tmp_path):
    root = tmp_path / "NoSteam"
    assert detect.steam_libraries(root) == [root]
