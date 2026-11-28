#!/usr/bin/env python3
"""Offline preview renderer for the noel-clock BUSY Bar app.

Renders the composed 72x16 screen -- sky -> moon -> scene -> corner label ->
time -- straight from the generated .anim assets, with the real device font
glyphs from the manager's font atlas. No manager, bar, emulator or k3s needed:
it decodes the "bicycle1" .anim format the app's generator writes and paints
LED-style PNGs (and one GIF) at 10x scale.

    python tools/preview_noel.py               # regenerate every preview
    python tools/preview_noel.py --list        # print files, sizes, dimensions
    python tools/preview_noel.py --check-maps  # assert maps match app.py
    python tools/preview_noel.py --help

This tool only touches its own output files under tools/preview/noel_*.
Pillow (PIL) is required here and only here; the app itself stays stdlib-only.
"""
from __future__ import annotations

import argparse
import json
import os
import struct
import sys
from pathlib import Path

from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
ASSETS = HERE.parent / "apps" / "noel-clock" / "assets"
PREVIEW = HERE / "preview"
REPO_ROOT = HERE.parent

W, H = 72, 16
CELL = 10           # 1 LED -> 10x10 block
BORDER = 10         # dark margin around the 720x160 panel -> 740x180 output
OUT_W, OUT_H = W * CELL + 2 * BORDER, H * CELL + 2 * BORDER

# The manager's font atlas (device glyph bitmaps, baked from the firmware TTFs).
# Resolution (see resolve_atlas): --atlas, then $BUSYBAR_FONT_ATLAS, then the
# busybar-manager checkout sitting next to this repo.
ATLAS_ENV = "BUSYBAR_FONT_ATLAS"
SIBLING_ATLAS = (REPO_ROOT.parent / "busybar-manager" / "web" / "public"
                 / "fonts" / "font-atlas.json")

TIME_COLOR = (255, 210, 122)        # warm gold  #FFD27A
COUNTDOWN_COLOR = (201, 160, 99)    # muted gold #C9A063

# ---------------------------------------------------------------------------
# Theme maps. SOURCE OF TRUTH: apps/noel-clock/app.py (STYLES / WEATHERS / MOONS
# and asset()). They are copied here on purpose so this preview can import
# Pillow without dragging it into the stdlib-only app; --check-maps asserts the
# copies still match. Night assets replace the leading "noel_" with "night_".
# ---------------------------------------------------------------------------
STYLES = {
    "sapin": "noel_scene_sapin.anim",
    "chalet": "noel_scene_chalet.anim",
    "bonhomme": "noel_scene_bonhomme.anim",
    "village": "noel_scene_village.anim",
    "nouvelan": "noel_scene_nouvelan.anim",
}
WEATHERS = {
    "neige": "noel_sky_neige.anim",
    "blizzard": "noel_sky_blizzard.anim",
    "claire": "noel_sky_claire.anim",
    "aurore": "noel_sky_aurore.anim",
    "brouillard": "noel_sky_brouillard.anim",
    "pluie": "noel_sky_pluie.anim",
}
MOONS = {
    "full": "noel_moon_full.anim",
    "half": "noel_moon_half.anim",
    "crescent": "noel_moon_crescent.anim",
    "blue": "noel_moon_blue.anim",
}


DAY_PREFIX = "noel_"
NIGHT_PREFIX = "night_"


def asset(name, night):
    # The generated night set replaces the leading "noel_" with "night_"
    # (noel_sky_neige.anim -> night_sky_neige.anim), exactly like the app's
    # fixed app.asset(). A name without the "noel_" prefix is not mangled: it
    # keeps its own name after the "night_" prefix, so nothing maps to "".
    if not night:
        return name
    suffix = name[len(DAY_PREFIX):] if name.startswith(DAY_PREFIX) else name
    return NIGHT_PREFIX + suffix


# ---------------------------------------------------------------------------
# .anim decoder ("bicycle1" format, as written by tools/make_anim.py)
# ---------------------------------------------------------------------------
ANIM_HEADER = "<8s BBBB HHBB II II"   # magic, flags, w, h, color mode, max mask,
                                      # max pixels, fps, pad, sections len,
                                      # frames len, section count, frame count
COLOR_BGRA8888 = 2


def decode_anim(path):
    """Decode a .anim file -> (width, height, fps, [BGRA8888 frame, ...]).

    Each frame is width*height*4 bytes in B,G,R,A order. The first frame of the
    (single) "default" section is stored whole; later frames are stored as only
    the pixels that changed, addressed by a per-pixel bitmap mask.
    """
    data = Path(path).read_bytes()
    (magic, flags, w, h, color, _mmask, _mpix, fps, _pad,
     sections_len, frames_len, section_count, frame_count) = struct.unpack(
        ANIM_HEADER, data[:struct.calcsize(ANIM_HEADER)])
    if magic != b"bicycle1":
        raise ValueError(f"{path}: not a bicycle1 .anim (magic {magic!r})")
    if color != COLOR_BGRA8888:
        raise ValueError(f"{path}: unexpected color mode {color}")

    header_size = struct.calcsize(ANIM_HEADER)
    # section table: <III start end frame_offset> + name + NUL, per section
    off = header_size
    for _ in range(section_count):
        _start, _end, _frame_off = struct.unpack("<III", data[off:off + 12])
        end = data.index(b"\x00", off + 12)
        off = end + 1
    frames_chunk = data[header_size + sections_len:
                        header_size + sections_len + frames_len]

    frames, previous, pos = [], None, 0
    for _ in range(frame_count):
        enc, mask_bits, pixel_len = struct.unpack("<BHH", frames_chunk[pos:pos + 5])
        pos += 5
        mask_enc = enc >> 4
        mask_size = (mask_bits + 7) // 8
        mask_data = frames_chunk[pos:pos + mask_size]
        pos += mask_size
        changed = frames_chunk[pos:pos + pixel_len]
        pos += pixel_len
        if mask_enc == 1:            # whole frame
            frame = changed
        elif mask_enc == 0:          # identical to the previous frame
            frame = previous
        else:                        # bitmap: changed pixels only (MSB first)
            buf = bytearray(previous)
            ci = 0
            for pi in range(mask_bits):
                if mask_data[pi // 8] & (128 >> (pi % 8)):
                    buf[pi * 4:pi * 4 + 4] = changed[ci * 4:ci * 4 + 4]
                    ci += 1
            frame = bytes(buf)
        frames.append(frame)
        previous = frame

    assert all(len(f) == w * h * 4 for f in frames), f"{path}: bad frame size"
    return w, h, fps, frames


# ---------------------------------------------------------------------------
# Font atlas: the firmware-true rasterizer (mirrors manager web/src/lib/emu).
# ---------------------------------------------------------------------------
ATLAS_KEY = {
    "tiny": "tiny", "small": "small", "normal": "normal", "condensed": "condensed",
    "bold": "bold", "large": "large", "extra_large": "extra_large", "global": "global",
    "medium": "normal", "big": "extra_large",
}
# [firmware ascent, firmware line height] per device font.
FW_METRICS = {
    "tiny": (5, 6), "small": (7, 9), "normal": (9, 11), "condensed": (9, 11),
    "bold": (9, 11), "large": (11, 13), "extra_large": (12, 14), "global": (8, 11),
}
ALIGN = {
    "top_left": (0, 0), "top_mid": (0.5, 0), "top_right": (1, 0),
    "mid_left": (0, 0.5), "center": (0.5, 0.5), "mid_right": (1, 0.5),
    "bottom_left": (0, 1), "bottom_mid": (0.5, 1), "bottom_right": (1, 1),
}


def load_atlas(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def rasterize(text, font_id, atlas):
    """Text -> {"w", "h", "mask": bytearray, "adv"} in LED pixels, firmware-true.

    Matches the emulator's rasterize(): pen advances by the atlas advance, the
    mask is firmware-line-height tall, and each glyph is shifted down by
    (firmware ascent - atlas ascent) so on-screen text lands like the hardware.
    """
    fk = ATLAS_KEY.get(font_id, "normal")
    font = atlas.get(fk)
    if not font:
        return None
    fw = FW_METRICS.get(fk, FW_METRICS["normal"])
    dy_off = fw[0] - font["ascent"]
    pen, max_right, parts = 0, 0, []
    for ch in text:
        g = font["glyphs"].get(str(ord(ch))) or font["glyphs"].get("63")
        if not g:
            continue
        parts.append((pen, g))
        max_right = max(max_right, pen + g["ox"] + g["w"])
        pen += g["adv"]
    w = max(1, max(pen, max_right))
    h = fw[1]
    mask = bytearray(w * h)
    for px0, g in parts:
        for ry, hex_row in enumerate(g["rows"]):
            if not hex_row:
                continue
            bits = int(hex_row, 16)
            total = len(hex_row) * 4
            yy = g["oy"] + dy_off + ry
            if yy < 0 or yy >= h:
                continue
            for rx in range(g["w"]):
                if (bits >> (total - 1 - rx)) & 1:
                    xx = px0 + g["ox"] + rx
                    if 0 <= xx < w:
                        mask[yy * w + xx] = 1
    return {"w": w, "h": h, "mask": mask, "adv": pen}


def anchor(x, y, align, w, h):
    a = ALIGN.get(align, (0, 0))
    return x - round(w * a[0]), y - round(h * a[1])


def draw_text_solid(frame, text, font_id, x, y, align, rgb, atlas):
    """Overwrite the text glyphs onto a BGRA frame, exactly like the firmware
    (solid, no alpha: text sits on top of whatever is behind it)."""
    m = rasterize(text, font_id, atlas)
    if not m:
        return
    dx, dy = anchor(x, y, align, m["w"], m["h"])
    buf = bytearray(frame)
    for yy in range(m["h"]):
        for xx in range(m["w"]):
            if m["mask"][yy * m["w"] + xx]:
                sx, sy = dx + xx, dy + yy
                if 0 <= sx < W and 0 <= sy < H:
                    i = (sy * W + sx) * 4
                    buf[i], buf[i + 1], buf[i + 2], buf[i + 3] = rgb[2], rgb[1], rgb[0], 255
    return bytes(buf)


# ---------------------------------------------------------------------------
# Compositing
# ---------------------------------------------------------------------------
def over(base, layer):
    """Alpha-composite a BGRA layer over an opaque-BGRA base (source-over)."""
    out = bytearray(base)
    for i in range(0, len(layer), 4):
        a = layer[i + 3]
        if not a:
            continue
        if a == 255:
            out[i:i + 4] = layer[i:i + 4]
            continue
        k = a / 255.0
        for c in range(3):
            out[i + c] = round(layer[i + c] * k + out[i + c] * (1 - k))
    return bytes(out)


def compose(layer_frames, frame_index, time_text, corner_text, atlas, night=False):
    """Stack sky -> moon -> scene, then the corner label and the time on top.

    `layer_frames` is [sky_frames, moon_frames, scene_frames]; each is a list of
    BGRA frames and all share the same fps, so one frame_index addresses all.
    """
    base = bytes(W * H * 4)  # opaque black: the bar starts from "off"
    for frames in layer_frames:
        base = over(base, frames[frame_index % len(frames)])
    if corner_text:
        base = draw_text_solid(base, corner_text, "tiny",
                               71, -1, "top_right", COUNTDOWN_COLOR, atlas)
    if time_text:
        base = draw_text_solid(base, time_text, "extra_large",
                               36, 8, "center", TIME_COLOR, atlas)
    return base


# ---------------------------------------------------------------------------
# LED-style image
# ---------------------------------------------------------------------------
def led_image(frame):
    """One BGRA frame -> a 740x180 RGB LED-style image (10x panel + 10px margin)."""
    img = Image.new("RGB", (W * CELL, H * CELL), (14, 14, 16))
    d = ImageDraw.Draw(img)
    for y in range(H):
        for x in range(W):
            i = (y * W + x) * 4
            b, g, r, a = frame[i], frame[i + 1], frame[i + 2], frame[i + 3]
            lit = a > 0 and (r + g + b) > 0
            box = [x * CELL + 1, y * CELL + 1, x * CELL + CELL - 2, y * CELL + CELL - 2]
            d.ellipse(box, fill=(r, g, b) if lit else (30, 30, 34))
    canvas = Image.new("RGB", (OUT_W, OUT_H), (10, 10, 12))
    canvas.paste(img, (BORDER, BORDER))
    return canvas


# ---------------------------------------------------------------------------
# The preview set
# ---------------------------------------------------------------------------
COMBOS = [
    {"name": "day_sapin_neige_full",     "night": False, "style": "sapin",
     "weather": "neige", "moon": "full", "time": "12:34", "corner": "J-27"},
    {"name": "day_chalet_blizzard_half", "night": False, "style": "chalet",
     "weather": "blizzard", "moon": "half", "time": "08:05", "corner": "J-27"},
    {"name": "day_village_aurore_blue",  "night": False, "style": "village",
     "weather": "aurore", "moon": "blue", "time": "21:47", "corner": "N-6"},
    {"name": "day_nouvelan_claire_full", "night": False, "style": "nouvelan",
     "weather": "claire", "moon": "full", "time": "23:59", "corner": "NOEL"},
    {"name": "night_sapin_neige_full",   "night": True, "style": "sapin",
     "weather": "neige", "moon": "full", "time": "12:34", "corner": "J-27"},
    {"name": "night_nouvelan_aurore_blue", "night": True, "style": "nouvelan",
     "weather": "aurore", "moon": "blue", "time": "00:01", "corner": "2027"},
]
GIF_COMBO = {"style": "sapin", "weather": "neige", "moon": "full",
             "night": False, "time": "12:34", "corner": "J-27"}
GIF_NAME = "day_sapin_neige"
GIF_SAMPLES = 20            # frames sampled across one 300-frame loop


def stack_files(style, weather, moon, night):
    return [ASSETS / asset(WEATHERS[weather], night),
            ASSETS / asset(MOONS[moon], night),
            ASSETS / asset(STYLES[style], night)]


def verify_counts():
    """Decode the asset classes once and check the documented frame counts."""
    expected = {
        "noel_sleigh.anim": 60,
        "noel_shooting_star.anim": 30,
        "noel_sky_neige.anim": 300,
        "noel_scene_sapin.anim": 300,
        "noel_moon_full.anim": 300,
    }
    print("== .anim decode verification ==")
    for name, want in expected.items():
        path = ASSETS / name
        w, h, fps, frames = decode_anim(path)
        ok = len(frames) == want
        print(f"{name}: {len(frames)} frames (want {want}) {w}x{h} @ {fps}fps "
              f"{'OK' if ok else '*** MISMATCH ***'}")
        if not ok:
            sys.exit(f"frame count mismatch in {name}: {len(frames)} != {want}")


def build_all(atlas):
    PREVIEW.mkdir(parents=True, exist_ok=True)
    # clear only this tool's own outputs
    for old in list(PREVIEW.glob("noel_*.png")) + list(PREVIEW.glob("noel_*.gif")):
        old.unlink()

    cache = {}

    def frames(path):
        if path not in cache:
            cache[path] = decode_anim(path)[3]
        return cache[path]

    print("== previews ==")
    for combo in COMBOS:
        files = stack_files(combo["style"], combo["weather"], combo["moon"], combo["night"])
        layers = [frames(f) for f in files]
        fr = compose(layers, 0, combo["time"], combo["corner"], atlas, combo["night"])
        out = PREVIEW / f"noel_{combo['name']}.png"
        led_image(fr).save(out)
        print(f"wrote {out.relative_to(HERE.parent)} "
              f"({out.stat().st_size:,} bytes)")

    # the motion GIF: 20 sampled frames of the day sapin + neige loop
    files = stack_files(GIF_COMBO["style"], GIF_COMBO["weather"], GIF_COMBO["moon"],
                        GIF_COMBO["night"])
    layers = [frames(f) for f in files]
    step = 300 // GIF_SAMPLES
    imgs = []
    for k in range(GIF_SAMPLES):
        f = k * step
        fr = compose(layers, f, GIF_COMBO["time"], GIF_COMBO["corner"], atlas,
                     GIF_COMBO["night"])
        imgs.append(led_image(fr).convert("P", palette=Image.ADAPTIVE, colors=128))
    gif_path = PREVIEW / f"noel_{GIF_NAME}.gif"
    imgs[0].save(gif_path, save_all=True, append_images=imgs[1:], duration=750, loop=0)
    print(f"wrote {gif_path.relative_to(HERE.parent)} ({gif_path.stat().st_size:,} bytes)")


def list_outputs():
    print("== preview files ==")
    paths = sorted(list(PREVIEW.glob("noel_*.png")) + list(PREVIEW.glob("noel_*.gif")))
    if not paths:
        print("(none -- run `python tools/preview_noel.py` first)")
        return
    for p in paths:
        with Image.open(p) as im:
            dims = f"{im.width}x{im.height}"
        print(f"{p.name:40s} {p.stat().st_size:>9,} bytes  {dims}")


def resolve_atlas(explicit):
    """--atlas, then $BUSYBAR_FONT_ATLAS, then the sibling manager checkout.

    An explicit choice (flag or env var) is authoritative: if it points nowhere
    we stop and say so, rather than silently rendering with a different atlas.
    Returns (path, source label).
    """
    if explicit:
        path = Path(explicit)
        if not path.exists():
            sys.exit(f"font atlas not found at --atlas path: {path}")
        return path, "--atlas"
    env = os.environ.get(ATLAS_ENV)
    if env:
        path = Path(env)
        if not path.exists():
            sys.exit(f"font atlas not found at {ATLAS_ENV}={path}")
        return path, ATLAS_ENV
    if SIBLING_ATLAS.exists():
        return SIBLING_ATLAS, "sibling manager checkout"
    sys.exit(
        "font atlas not found; checked:\n"
        f"  {ATLAS_ENV}: (unset)\n"
        f"  sibling manager: {SIBLING_ATLAS}\n"
        "pass --atlas PATH, set BUSYBAR_FONT_ATLAS, or check out "
        "busybar-manager next to this repo")


def check_maps():
    """Import apps/noel-clock/app.py and assert this tool's copies of STYLES,
    WEATHERS, MOONS and the asset() naming rule still match it.

    app.py is stdlib only (its module-level imports are anim and ha), so it is
    safe to import here without pulling Pillow into it. Prints explicit PASS/FAIL
    lines and returns True only if every check passes.
    """
    import importlib.util

    app_path = REPO_ROOT / "apps" / "noel-clock" / "app.py"
    if not app_path.exists():
        print(f"FAIL: cannot find {app_path}")
        return False
    app_dir = str(app_path.parent)
    added = app_dir not in sys.path
    if added:
        sys.path.insert(0, app_dir)     # let app.py resolve its sibling anim/ha
    module = None
    try:
        spec = importlib.util.spec_from_file_location("_noel_app_for_check", app_path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
    except Exception as exc:            # must import cleanly; report, do not guess
        print(f"FAIL: importing {app_path} raised {type(exc).__name__}: {exc}")
        return False
    finally:
        if added and app_dir in sys.path:
            sys.path.remove(app_dir)

    try:
        results = []
        for label, ours, theirs in (("STYLES", STYLES, module.STYLES),
                                    ("WEATHERS", WEATHERS, module.WEATHERS),
                                    ("MOONS", MOONS, module.MOONS)):
            ok = ours == theirs
            detail = f"{len(ours)} entries" if ok else f"preview={ours!r} app={theirs!r}"
            results.append((label, ok, detail))
        # asset() naming: every mapped name plus non-"noel_" names, day and night
        names = sorted(set(list(STYLES.values()) + list(WEATHERS.values())
                           + list(MOONS.values())
                           + ["noel_custom.anim", "custom.anim", "sleigh.anim"]))
        for name in names:
            for night in (False, True):
                ours, theirs = asset(name, night), module.asset(name, night)
                ok = ours == theirs
                detail = (f"{ours!r}" if ok
                          else f"preview={ours!r} app={theirs!r}")
                results.append((f"asset({name!r}, night={night})", ok, detail))
        all_ok = all(ok for _label, ok, _detail in results)
        print("== --check-maps (preview vs apps/noel-clock/app.py) ==")
        for label, ok, detail in results:
            print(f"{label}: {'PASS' if ok else 'FAIL'}  ({detail})")
        print("== all map checks PASS ==" if all_ok else "== MAP CHECK FAILED ==")
        return all_ok
    finally:
        sys.modules.pop("_noel_app_for_check", None)


def build_parser():
    p = argparse.ArgumentParser(
        prog="preview_noel",
        description="Offline LED-style preview of the noel-clock app: decode the "
                    "generated .anim assets and compose sky -> moon -> scene -> "
                    "corner -> time into 740x180 PNGs (plus one motion GIF).")
    p.add_argument("--list", action="store_true",
                   help="print every generated preview file with size and dimensions")
    p.add_argument("--check-maps", action="store_true",
                   help="import apps/noel-clock/app.py and assert this tool's "
                        "theme maps and asset() naming match it")
    p.add_argument("--atlas", type=str, default=None,
                   help="path to the manager's font-atlas.json (default: "
                        "$BUSYBAR_FONT_ATLAS, else ../busybar-manager/...)")
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    if args.list:
        list_outputs()
        return
    if args.check_maps:
        sys.exit(0 if check_maps() else 1)
    atlas_path, source = resolve_atlas(args.atlas)
    verify_counts()
    atlas = load_atlas(atlas_path)
    print(f"font atlas: {atlas_path} (source: {source}; "
          f"fonts: {', '.join(atlas)})")
    build_all(atlas)


if __name__ == "__main__":
    main()
