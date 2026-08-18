# PyInstaller spec for the desktop sidecar: siege_coach_backend.desktop frozen as a one-folder
# build (fast startup, no per-launch extraction). Build from the repo root:
#   venv/Scripts/python -m PyInstaller siege_coach_desktop/sidecar.spec --noconfirm \
#       --distpath siege_coach_desktop/dist --workpath siege_coach_desktop/build
# The Tauri shell ships the whole dist/siege-coach-backend/ folder as a resource and spawns
# the exe inside it. Postgres binaries, the seed tar and the frontend build are separate
# resources located via SIEGE_COACH_PG_BIN / SIEGE_COACH_SEED / SIEGE_COACH_STATIC_DIR.

import importlib.util
import os

from PyInstaller.utils.hooks import collect_submodules

block_cipher = None

# r6-rec-parser is an editable install; PyInstaller cannot follow setuptools' import hook, so
# point it at the checkout directly.
_recparser = importlib.util.find_spec("recparser")
_recparser_root = os.path.dirname(os.path.dirname(_recparser.origin)) if _recparser else None

hidden = (
    collect_submodules("siege_coach_backend")
    + collect_submodules("recparser")
    + collect_submodules("uvicorn")
    + ["anthropic", "voyageai", "psycopg2", "dotenv", "compression.zstd", "requests"]
)

a = Analysis(
    ["../siege_coach_backend/desktop.py"],
    pathex=[".."] + ([_recparser_root] if _recparser_root else []),
    binaries=[],
    # embedded_pg resolves db/ relative to the package root, which inside the bundle is _internal/.
    datas=[("../db/schema.sql", "db"), ("../db/setup_agent_role.py", "db")],
    hiddenimports=hidden,
    hookspath=[],
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib", "pytest", "IPython", "notebook"],
    cipher=block_cipher,
    noarchive=False,
)
pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="siege-coach-backend",
    debug=False,
    strip=False,
    upx=False,
    console=True,
)
coll = COLLECT(exe, a.binaries, a.zipfiles, a.datas, strip=False, upx=False, name="siege-coach-backend")
