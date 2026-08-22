"""
Rebuilds the Windows app icons from the committed SVG marks, rasterizing each size at its native
resolution with headless Chrome.

Downscaling one large bitmap loses the thin "R6" strokes entirely below 48px, which left the
taskbar icon reading as a bare "SC" shield. Sizes at or below SIMPLE_MAX therefore use the
two-path favicon mark, which is drawn to survive there; larger sizes use the full R6/SC mark.

Only the icons the NSIS bundle actually ships are regenerated. The Square*, android, ios and
icns files belong to targets this project does not build, so they are left alone.

Usage: venv/Scripts/python scripts/build_app_icons.py [--chrome PATH]
"""

import argparse
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
FULL_MARK = ROOT / "siege_coach_frontend/src/assets/logo-mark.svg"
SIMPLE_MARK = ROOT / "siege_coach_frontend/public/favicon.svg"
ICON_DIR = ROOT / "siege_coach_desktop/src-tauri/icons"

# Above this the full mark's "R6" and divider still resolve; at or below it they do not.
SIMPLE_MAX = 24

ICO_SIZES = [16, 24, 32, 48, 64, 256]
PNG_OUTPUTS = {32: "32x32.png", 64: "64x64.png", 128: "128x128.png",
               256: "128x128@2x.png", 512: "icon.png"}

CHROME_CANDIDATES = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
]


def find_chrome(explicit):
    if explicit:
        if not Path(explicit).is_file():
            sys.exit(f"chrome not found at {explicit}")
        return explicit
    for path in CHROME_CANDIDATES:
        if Path(path).is_file():
            return path
    found = shutil.which("chrome") or shutil.which("google-chrome")
    if found:
        return found
    sys.exit("chrome not found; pass --chrome PATH")


def render(chrome, svg, size, workdir):
    """Rasterize one SVG to a transparent size x size PNG, centered.

    The marks are portrait, so letterboxing them inside a square img lands the artwork on a
    fractional x offset and smears every vertical stroke. Render at the natural aspect against
    the left edge instead, then center in Python where the offset can be a whole pixel.
    """
    page = workdir / f"{svg.stem}-{size}.html"
    local = workdir / svg.name
    if not local.exists():
        local.write_bytes(svg.read_bytes())
    page.write_text(
        "<style>html,body{margin:0;padding:0;background:transparent}"
        f"img{{display:block;height:{size}px;width:auto}}</style>"
        f'<img src="{svg.name}">',
        encoding="utf-8",
    )
    out = workdir / f"{svg.stem}-{size}.png"
    subprocess.run(
        [chrome, "--headless", "--disable-gpu", "--no-sandbox", "--hide-scrollbars",
         "--force-device-scale-factor=1", "--default-background-color=00000000",
         f"--window-size={size},{size}", f"--screenshot={out}", str(page)],
        check=True, capture_output=True,
    )
    im = Image.open(out).convert("RGBA")
    box = im.getchannel("A").getbbox()
    if box is None:
        sys.exit(f"{svg.name} rendered blank at {size}px")
    art = im.crop(box)
    if art.width > size or art.height > size:
        sys.exit(f"{svg.name} rendered {art.size}, larger than the {size}px frame")
    canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    canvas.alpha_composite(art, ((size - art.width) // 2, (size - art.height) // 2))
    return canvas


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--chrome", help="path to chrome.exe")
    args = ap.parse_args()
    chrome = find_chrome(args.chrome)

    for svg in (FULL_MARK, SIMPLE_MARK):
        if not svg.is_file():
            sys.exit(f"missing source mark: {svg}")

    with tempfile.TemporaryDirectory() as tmp:
        workdir = Path(tmp)
        cache = {}

        def at(size):
            if size not in cache:
                svg = SIMPLE_MARK if size <= SIMPLE_MAX else FULL_MARK
                cache[size] = render(chrome, svg, size, workdir)
                print(f"  {size:>3}px  {svg.name}")
            return cache[size]

        print("rendering:")
        layers = [at(s) for s in ICO_SIZES]
        for size, name in PNG_OUTPUTS.items():
            at(size).save(ICON_DIR / name)

        # Pillow's ICO writer resamples from one image, so hand it the largest and pass the
        # per-size renders as append_images to keep each one exactly as rendered.
        layers[-1].save(ICON_DIR / "icon.ico", format="ICO",
                        sizes=[(s, s) for s in ICO_SIZES], append_images=layers[:-1])

    print(f"\nwrote icon.ico ({', '.join(str(s) for s in ICO_SIZES)}) "
          f"and {len(PNG_OUTPUTS)} png sizes to {ICON_DIR.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
