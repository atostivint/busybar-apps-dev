#!/usr/bin/env python3
"""Offline preview for the doomsday-clock BUSY Bar app.

Composes the generated .anim layers exactly like app.scene() does (sky -> scene
-> corner -> time -> corruption overlay), then paints LED-style PNGs and a GIF.
No manager, bar or k3s needed. The decoder, device font atlas and LED renderer
are the same generic helpers preview_noel.py uses.

    python tools/preview_doomsday.py             # regenerate every preview
    python tools/preview_doomsday.py --list      # list the outputs

Pillow is required here and only here; the app stays stdlib-only.
"""
from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
APP_DIR = ROOT / "apps" / "doomsday-clock"
ASSETS = APP_DIR / "assets"
OUT = HERE / "preview"

sys.path.insert(0, str(HERE))
sys.path.insert(0, str(APP_DIR))
import app as doom            # noqa: E402
import preview_noel as pn     # noqa: E402


def rgb(hex_color):
    value = hex_color.lstrip("#")
    return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))


def decode(name):
    _w, _h, fps, frames = pn.decode_anim(ASSETS / name)
    return frames, fps


def compose(level, frame_index, moment=None):
    """One composed 72x16 BGRA frame, in the app's z-order."""
    moment = moment or datetime(2026, 12, 4, 12, 34)
    phase = doom.PHASES[doom.phase_at(level)]
    sky, _ = decode(f"doom_sky_{phase}.anim")
    scene, _ = decode(f"doom_scene_{phase}.anim")
    overlay, _ = decode(doom.overlay_for(level))

    frame = bytes(pn.W * pn.H * 4)
    frame = pn.over(frame, sky[frame_index % len(sky)])
    frame = pn.over(frame, scene[frame_index % len(scene)])
    text = doom.time_text(moment, False, level, "total", seed=9)
    frame = pn.draw_text_solid(frame, text, "extra_large", 36, 8, "center",
                               rgb(doom.color_for(level)), atlas)
    corner = doom.corner_text(moment, datetime(2026, 12, 25, 0, 0))
    frame = pn.draw_text_solid(frame, corner, "tiny", 71, -1, "top_right",
                               rgb(doom.CORNER_COLOR), atlas)
    frame = pn.over(frame, overlay[frame_index % len(overlay)])
    return frame, text


def phase_sheet():
    """Five panels, one per phase, with the real time-corruption decision."""
    titles = ["0 - NOEL", "1 - EVEIL", "2 - AGENTS", "3 - CRYPTO", "4 - AGI"]
    panels = []
    for i, level in enumerate((5, 30, 50, 70, 95)):
        frame, text = compose(level, 42 if level >= 80 else 90)
        img = pn.led_image(frame)
        d = ImageDraw.Draw(img)
        d.text((12, 2), f"{titles[i]}  level={level}  time={text}", fill=(255, 255, 255))
        panels.append(img)
    gap = 12
    sheet = Image.new("RGB", (panels[0].width, sum(p.height for p in panels) + gap * (len(panels) + 1)),
                      (8, 8, 10))
    y = gap
    for panel in panels:
        sheet.paste(panel, (0, y))
        y += panel.height + gap
    sheet.save(OUT / "doomsday_phases.png")
    print(f"wrote {OUT / 'doomsday_phases.png'}")


def loop_gif():
    """A short loop of the final phase, sampled across one 300-frame sky loop."""
    frames = []
    for i in range(24):
        frame, _text = compose(95, i * 12)
        frames.append(pn.led_image(frame))
    frames[0].save(OUT / "doomsday_fin.gif", save_all=True, append_images=frames[1:],
                   duration=90, loop=0)
    print(f"wrote {OUT / 'doomsday_fin.gif'}")


def main(argv=None):
    global atlas
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--list", action="store_true", help="list the outputs")
    args = parser.parse_args(argv)
    if args.list:
        for name in ("doomsday_phases.png", "doomsday_fin.gif"):
            print(name)
        return 0
    atlas_path, source = pn.resolve_atlas(None)
    atlas = pn.load_atlas(atlas_path)
    print(f"font atlas: {atlas_path} ({source})")
    OUT.mkdir(parents=True, exist_ok=True)
    phase_sheet()
    loop_gif()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
