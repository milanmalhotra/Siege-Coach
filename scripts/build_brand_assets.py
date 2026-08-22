"""
Derives the app's SVG marks from the Inkscape sources in brand/.

The sources stay untouched. Everything here is derived: the tracing bitmaps and editor
namespaces are dropped, the page-sized canvas is cropped to the artwork, and the full logo's
shield is scaled down and re-centered on its wordmark (see SHIELD_SCALE).

The bounding boxes in SRC were measured off the sources by hand, so re-drawing the artwork's
geometry invalidates them even though the paths still extract cleanly. Check the output when the
sources change shape. Raster app icons are a separate step: scripts/build_app_icons.py.

Usage: venv/Scripts/python scripts/build_brand_assets.py [--source-dir brand]
"""

import argparse
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

SVG = "http://www.w3.org/2000/svg"
ET.register_namespace("", SVG)

ROOT = Path(__file__).resolve().parent.parent

# Bounding boxes measured off the sources in root coordinates, unstroked. Padding is half the
# widest stroke in each file, which is what the crop has to give back.
SRC = {
    "mark":    ("R6SC Logo.svg",      (70.332,  99.888,  69.336, 86.166), 4.47949 / 2),
    "full":    ("R6SC Full Logo.svg", (14.441, 118.939, 160.740, 65.126), 3.29445 / 2),
    "favicon": ("R6SC Favicon.svg",   (67.251, 111.712,  69.336, 86.166), 4.47949 / 2),
}
TITLES = {"mark": "Siege Coach", "full": "Siege Coach - Match Analytics",
          "favicon": "Siege Coach"}
DEST = {
    "mark":    ["siege_coach_frontend/src/assets/logo-mark.svg"],
    "full":    ["siege_coach_frontend/src/assets/logo-full.svg"],
    "favicon": ["siege_coach_frontend/public/favicon.svg"],
}

# As authored, the full logo's shield overshoots its wordmark at both ends: the shield spans
# y 118.9-184.1 while the whole text block only spans 129.7-156.8. Scale it about its own
# right edge (so the gap to SIEGE is preserved) and re-center it on the text block.
SHIELD_IDS = {"path8", "text2", "text4", "path4"}
SHIELD_SCALE = 0.86
SHIELD_BOX = (14.441, 118.939, 49.619, 65.126)                 # x, y, w, h
TEXT_BOX = (70.748, 129.662, 175.343 - 70.748, 156.849 - 129.662)

# Inkscape writes editor-only cruft into every style; keep only what draws. The glyphs are
# already outlined paths, so the font-* declarations it leaves behind do nothing.
KEEP = {"fill", "fill-opacity", "stroke", "stroke-opacity", "stroke-width", "stroke-dasharray",
        "opacity"}


def clean_decls(style):
    out = []
    for decl in style.split(";"):
        if ":" not in decl:
            continue
        k, v = decl.split(":", 1)
        k, v = k.strip(), v.strip()
        if k in KEEP and not (k == "opacity" and v == "1"):
            out.append((k, v))
    return out


def shield_transform():
    sx, sy, sw, sh = SHIELD_BOX
    s = SHIELD_SCALE
    tx = (sx + sw) * (1 - s)                                    # pin the right edge
    ty = (TEXT_BOX[1] + TEXT_BOX[3] / 2) - s * (sy + sh / 2)    # center on the text block
    return s, tx, ty


def full_viewbox(pad):
    s, tx, ty = shield_transform()
    sx, sy, sw, sh = SHIELD_BOX
    x0 = min(tx + s * sx, TEXT_BOX[0])
    x1 = max(sx + sw, TEXT_BOX[0] + TEXT_BOX[2])                # right edge is pinned
    y0 = min(ty + s * sy, TEXT_BOX[1])
    y1 = max(ty + s * (sy + sh), TEXT_BOX[1] + TEXT_BOX[3])
    return x0 - pad, y0 - pad, x1 - x0 + 2 * pad, y1 - y0 + 2 * pad


def build(key, src_path, box, pad, title):
    tree = ET.parse(src_path)
    layer = next(g for g in tree.getroot().iter(f"{{{SVG}}}g") if g.get("id") == "layer3")

    if key == "full":
        x, y, w, h = full_viewbox(pad)
    else:
        x, y, w, h = box[0] - pad, box[1] - pad, box[2] + 2 * pad, box[3] + 2 * pad
    vb = f"{x:.3f} {y:.3f} {w:.3f} {h:.3f}"

    root = ET.Element(f"{{{SVG}}}svg", {
        "viewBox": vb, "width": f"{w:.3f}", "height": f"{h:.3f}",
        "role": "img", "aria-label": title,
    })
    ET.SubElement(root, f"{{{SVG}}}title").text = title

    grp = ET.SubElement(root, f"{{{SVG}}}g")
    gd = clean_decls(layer.get("style", ""))
    if gd:
        grp.set("style", ";".join(f"{k}:{v}" for k, v in gd))
    # viewBox is in root coordinates, so the layer's own transform has to come along.
    if layer.get("transform"):
        grp.set("transform", layer.get("transform"))

    shield_g = None
    if key == "full":
        s, tx, ty = shield_transform()
        shield_g = ET.SubElement(grp, f"{{{SVG}}}g",
                                 {"transform": f"translate({tx:.5f},{ty:.5f}) scale({s})"})

    for path in layer.findall(f"{{{SVG}}}path"):
        parent = shield_g if (shield_g is not None and path.get("id") in SHIELD_IDS) else grp
        attrs = {"d": path.get("d")}
        if path.get("transform"):
            attrs["transform"] = path.get("transform")
        decls = clean_decls(path.get("style", ""))

        # The tagline is authored near-black, invisible on a dark background. Emit its colors as
        # presentation attributes rather than an inline style, so a stylesheet can override them
        # wherever the file is inlined; an inline style would outrank any CSS rule. Keyed on
        # aria-label, not the fill, which has already been changed once upstream.
        if path.get("aria-label") == "MATCH ANALYTICS":
            attrs["class"] = "logo-tagline"
            for k, v in decls:
                if k in ("fill", "stroke"):
                    attrs[k] = v
            decls = [(k, v) for k, v in decls if k not in ("fill", "stroke")]

        if decls:
            attrs["style"] = ";".join(f"{k}:{v}" for k, v in decls)
        ET.SubElement(parent, f"{{{SVG}}}path", attrs)

    ET.indent(root, space="  ")
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode") + "\n", vb


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--source-dir", default="brand", help="directory holding the Inkscape sources")
    args = ap.parse_args()
    source_dir = Path(args.source_dir)
    if not source_dir.is_absolute():
        source_dir = ROOT / source_dir

    for key, (name, box, pad) in SRC.items():
        src_path = source_dir / name
        if not src_path.is_file():
            sys.exit(f"missing source: {src_path}")
        out, vb = build(key, src_path, box, pad, TITLES[key])
        for dest in DEST[key]:
            (ROOT / dest).write_text(out, encoding="utf-8")
            print(f"{dest:<52} viewBox={vb}")


if __name__ == "__main__":
    main()
