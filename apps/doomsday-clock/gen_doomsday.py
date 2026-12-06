#!/usr/bin/env python3
"""Generates the hand-drawn .anim art for the doomsday-clock BUSY Bar app.

Every pixel is drawn here from code (one character = one LED). Stdlib only.
No art is copied, traced, tinted or imported from halloween-clock or noel-clock:
only the generic "bicycle1" container layout is shared with the other apps.

The screen is 72x16. Five looks tell one story, from cosy Christmas to the end:

    doom_sky_noel / doom_scene_noel          drifting snowdrifts (noel-clock model), fir tree, gold star
    doom_sky_anomalie / doom_scene_anomalie  grey fog + TV-static noise, observer drone
    doom_sky_invasion / doom_scene_invasion  code rain, robot with red eyes
    doom_sky_crypt / doom_scene_crypt        quantum hex rain, wireframe tree, P=NP
    doom_sky_fin / doom_scene_fin            neural data stream, HAL AI core, chrome snowman

Two overlays play on top of the digits (low/high corruption). One-shot events are
drawn last by the app: a calm set for the NOEL phase (peaceful sleigh, shooting
star, twinkling gift, one Santa-hat whale) and the hijacked ones (drone sleigh,
booby-trapped present, robot, crack, static, HAL, elf-bots, EMP, panic banner,
reindeer, pod of container-whales, Tron Recognizer and light cycle) from phase 1 up.

All loops are 300 frames at 20 fps = 15 s, chosen to divide 60 s: a minute
redraw restarts them exactly on the minute. Every moving term is periodic over
300 frames, so frame 300 is byte-identical to frame 0 (--seam checks it).

    python apps/doomsday-clock/gen_doomsday.py            # regenerate everything
    python apps/doomsday-clock/gen_doomsday.py --list     # list the assets
    python apps/doomsday-clock/gen_doomsday.py --seam     # verify the loops
    python apps/doomsday-clock/gen_doomsday.py --check    # verify sizes and fps
"""
from __future__ import annotations

import argparse
import math
import random
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "assets"
W, H = 72, 16
FPS = 20
FRAMES = 300

# ---- the "bicycle1" container, the only thing shared with other apps -------
MAGIC = b"bicycle1"
COLOR_BGRA8888 = 2
HEADER = "<8s BBBB HHBB II II"


def _bgra(frame):
    out = bytearray(len(frame))
    for i in range(0, len(frame), 4):
        r, g, b, a = frame[i:i + 4]
        if a:
            out[i:i + 4] = bytes((b, g, r, a))
    return bytes(out)


def _frame_bytes(pixels, previous):
    """(payload bytes, mask encoding, mask bit count, changed byte count).

    The third header field is a BYTE count: the firmware and the preview
    decoder slice that many bytes after the (optional) per-pixel bitmap.
    """
    if previous is None:
        return pixels, 1, 0, len(pixels)
    flags = [pixels[i:i + 4] != previous[i:i + 4] for i in range(0, len(pixels), 4)]
    if not any(flags):
        return b"", 0, 0, 0
    if all(flags):
        return pixels, 1, 0, len(pixels)
    changed = bytearray()
    bitmap = bytearray((len(flags) + 7) // 8)
    for i, flag in enumerate(flags):
        if flag:
            changed.extend(pixels[i * 4:i * 4 + 4])
            bitmap[i // 8] |= 0x80 >> (i % 8)
    return bytes(bitmap) + bytes(changed), 4, len(flags), len(changed)


def write_anim(path, frames, width=W, height=H, fps=FPS):
    assert 0 < width <= 255 and 0 < height <= 255
    assert all(len(f) == width * height * 4 for f in frames)
    pixels = [_bgra(f) for f in frames]
    encoded, offsets, max_mask, max_pixels, previous = [], [], 0, 0, None
    for frame in pixels:
        data, mask, bits, count = _frame_bytes(frame, previous)
        encoded.append(struct.pack("<BHH", mask << 4, bits, count) + data)
        max_mask, max_pixels = max(max_mask, bits), max(max_pixels, count)
        previous = frame
    section_name = b"default\0"
    section_len = 12 + len(section_name)
    offset = struct.calcsize(HEADER) + section_len
    for data in encoded:
        offsets.append(offset)
        offset += len(data)
    section = struct.pack("<III", 0, len(pixels) - 1, offsets[0]) + section_name
    body = b"".join(encoded)
    head = struct.pack(HEADER, MAGIC, 0, width, height, COLOR_BGRA8888,
                       max_mask, max_pixels, fps, 0, len(section), len(body), 1,
                       len(pixels))
    path.write_bytes(head + section + body)


# ---- tiny drawing helpers ----------------------------------------------------
def blank():
    return bytearray(W * H * 4)


def put(fr, x, y, color, alpha=None):
    if not (0 <= x < W and 0 <= y < H):
        return
    r, g, b, a = color
    if alpha is not None:
        a = alpha
    if a <= 0:
        return
    i = (y * W + x) * 4
    if a >= 255:
        fr[i:i + 4] = bytes((r, g, b, 255))
        return
    br, bg, bb, ba = fr[i:i + 4]
    fr[i:i + 4] = bytes((int(r * a / 255 + br * (255 - a) / 255),
                         int(g * a / 255 + bg * (255 - a) / 255),
                         int(b * a / 255 + bb * (255 - a) / 255), max(a, ba)))


def fill(fr, color, alpha=255):
    for y in range(H):
        for x in range(W):
            put(fr, x, y, color, alpha)


def rect(fr, x0, y0, x1, y1, color, alpha=255):
    for y in range(max(0, y0), min(H, y1 + 1)):
        for x in range(max(0, x0), min(W, x1 + 1)):
            put(fr, x, y, color, alpha)


def line(fr, x0, y0, x1, y1, color, alpha=255):
    dx, dy = abs(x1 - x0), abs(y1 - y0)
    sx, sy = (1 if x0 < x1 else -1), (1 if y0 < y1 else -1)
    err = dx - dy
    while True:
        put(fr, x0, y0, color, alpha)
        if x0 == x1 and y0 == y1:
            break
        e2 = 2 * err
        if e2 > -dy:
            err -= dy
            x0 += sx
        if e2 < dx:
            err += dx
            y0 += sy


def sprite(fr, rows, x, y, palette, alpha=255):
    for dy, row in enumerate(rows):
        for dx, ch in enumerate(row):
            color = palette.get(ch)
            if color:
                put(fr, x + dx, y + dy, color, alpha)


def noise(f, x, y, salt=0):
    """Deterministic, periodic pseudo-random float in [0, 1)."""
    value = (x * 73856093) ^ (y * 19349663) ^ ((f % FRAMES) * 83492791) ^ (salt * 1013904223)
    return ((value & 0xFFFFFFFF) * 2654435761 & 0xFFFFFFFF) / 4294967296.0


def move(value, speed, span):
    """Position that wraps exactly every FRAMES frames (fixed point)."""
    return ((value * FRAMES + speed * f_index) % (span * FRAMES)) // FRAMES


f_index = 0  # set by frames_for(); helpers never read another frame


# ---- a 3x5 ASCII font for the words that appear inside the art --------------
GLYPHS = {
    "0": ("111", "101", "101", "101", "111"),
    "1": ("010", "110", "010", "010", "111"),
    "2": ("111", "001", "111", "100", "111"),
    "3": ("111", "001", "111", "001", "111"),
    "4": ("101", "101", "111", "001", "001"),
    "5": ("111", "100", "111", "001", "111"),
    "6": ("111", "100", "111", "101", "111"),
    "7": ("111", "001", "010", "010", "010"),
    "8": ("111", "101", "111", "101", "111"),
    "9": ("111", "101", "111", "001", "111"),
    "A": ("010", "101", "111", "101", "101"),
    "B": ("110", "101", "110", "101", "110"),
    "C": ("011", "100", "100", "100", "011"),
    "D": ("110", "101", "101", "101", "110"),
    "E": ("111", "100", "110", "100", "111"),
    "F": ("111", "100", "110", "100", "100"),
    "G": ("011", "100", "101", "101", "011"),
    "H": ("101", "101", "111", "101", "101"),
    "I": ("111", "010", "010", "010", "111"),
    "K": ("101", "101", "110", "101", "101"),
    "L": ("100", "100", "100", "100", "111"),
    "M": ("101", "111", "111", "101", "101"),
    "N": ("101", "111", "111", "111", "101"),
    "O": ("111", "101", "101", "101", "111"),
    "P": ("111", "101", "111", "100", "100"),
    "R": ("110", "101", "110", "101", "101"),
    "S": ("011", "100", "010", "001", "110"),
    "T": ("111", "010", "010", "010", "010"),
    "U": ("101", "101", "101", "101", "111"),
    "V": ("101", "101", "101", "010", "010"),
    "W": ("101", "101", "111", "111", "101"),
    "X": ("101", "101", "010", "101", "101"),
    "Y": ("101", "101", "010", "010", "010"),
    "Z": ("111", "001", "010", "100", "111"),
    "!": ("010", "010", "010", "000", "010"),
    "?": ("110", "001", "010", "000", "010"),
    "=": ("000", "111", "000", "111", "000"),
    ".": ("000", "000", "000", "000", "010"),
    ":": ("000", "010", "000", "010", "000"),
    "-": ("000", "000", "111", "000", "000"),
    " ": ("000", "000", "000", "000", "000"),
}


def word(fr, text, x, y, color, alpha=255):
    for i, ch in enumerate(text):
        rows = GLYPHS.get(ch.upper())
        if rows is None:
            continue
        for dy, row in enumerate(rows):
            for dx, bit in enumerate(row):
                if bit == "1":
                    put(fr, x + i * 4 + dx, y + dy, color, alpha)


# ---- palettes (RGBA) ---------------------------------------------------------
C = {
    "navy": (6, 17, 31, 255), "ice": (221, 238, 255, 255),
    "star": (255, 246, 210, 255), "gold": (255, 210, 122, 255),
    "fir": (12, 107, 58, 255), "fir2": (24, 155, 86, 255),
    "snow": (235, 245, 255, 255), "trunk": (90, 56, 38, 255),
    "red": (255, 59, 48, 255), "crimson": (255, 20, 30, 255),
    "cyan": (53, 230, 255, 255), "magenta": (255, 47, 208, 255),
    "green": (23, 255, 122, 255), "green2": (120, 255, 160, 255),
    "metal": (150, 172, 194, 255), "steel": (88, 106, 130, 255),
    "purple": (150, 92, 255, 255), "amber": (255, 176, 0, 255),
    "ember": (255, 122, 0, 255), "white": (255, 255, 255, 255),
    "black": (0, 0, 0, 255), "bone": (240, 236, 220, 255),
    "coal": (34, 38, 48, 255),
    "carrot": (255, 130, 20, 255), "dark_red": (90, 12, 16, 255),
    "snow_shadow": (168, 204, 242, 255), "fog": (172, 180, 192, 255),
    # Docker-whale blue (Moby) + darker shade for tail/belly
    "docker": (65, 182, 230, 255), "docker_d": (36, 140, 200, 255),
}

# Shared 11x12 silhouette across all 5 phases (placed at x=4, y=2 -> x=4..14, y=2..13)
TREE = [
    ".....*.....",
    "....***....",
    "....***....",
    "...*****...",
    "...*****...",
    "..*******..",
    "..*******..",
    ".*********.",
    ".*********.",
    "..*******..",
    "....ttt....",
    "....ttt....",
]
TOWER_TREE = [
    ".....m.....",
    "....dmd....",
    "....dmd....",
    "...dmrmd...",
    "...ddmdd...",
    "..dmrmrmd..",
    "..dddddd...",
    ".dmrmrmrmd.",
    ".ddddddddd.",
    "..ddmmmdd..",
    "....ddd....",
    "....ddd....",
]
WIRE_TREE = [
    ".....g.....",
    "....g.g....",
    "....g.g....",
    "...g...g...",
    "...g...g...",
    "..g.....g..",
    "..g.....g..",
    ".g.......g.",
    ".g.......g.",
    "..gpppppg..",
    "....p.p....",
    "....p.p....",
]
AI_CORE = [
    "...mmmmm...",
    "..mdddddm..",
    ".mdkkkkkdm.",
    "mdkrrrrrkdm",
    "mdkrrarrkdm",
    "mdkraaarkdm",
    "mdkrrarrkdm",
    "mdkrrrrrkdm",
    ".mdkkkkkdm.",
    "..mdddddm..",
    "...mmmmm...",
]
DRONE_PEEK = [
    "..m..",
    ".ddd.",
    "dcrcd",
    ".ddd.",
    "..d..",
]
ROBOT = [
    ".....a.....",
    ".....a.....",
    "..ddddddd..",
    ".dmmmmmmmd.",
    ".dmr...rmd.",
    ".dmmmmmmmd.",
    ".dmm...mmd.",
    ".dmrrrrrmd.",
    "..ddddddd..",
    "...d...d...",
]
# 9x10 T-800 Snowman at x=59..67, y=5..14 (keeps y=0..4 clear for corner badge)
SNOWMAN_NOEL = [
    "..hhhhh..",
    ".hhhhhhh.",
    "..sssss..",
    "..scscc..",
    "..ssoss..",
    "..sssss..",
    ".sssssss.",
    ".ssscsms.",
    ".sssssss.",
    "..sssss..",
]
SNOWMAN_INVASION = [
    "..ddddd..",
    ".ddddddd.",
    "..ssddd..",
    "..scdrd..",
    "..ssomd..",
    "..ssddd..",
    ".ssddddd.",
    ".sscdmrd.",
    ".ssddddd.",
    "..ddddd..",
]
SNOWMAN_CRYPT = [
    "..ddddd..",
    ".dmmmmmd.",
    "..mbbbm..",
    "..mbrmb..",
    "..mmmmm..",
    "...mmm...",
    ".dmmrmmd.",
    ".dmmdmmd.",
    ".dmmmmmd.",
    "..d...d..",
]
SLEIGH = [
    "....rr...r......g....g..",
    "...rrrr..rr....ggg..ggg.",
    "..rrrrrr.rrr....gggggg..",
    ".rrrrrrrrrrrr..gggggggg.",
    "gggggggggggggggggggggggg",
]
ELF_BOT = [
    ".gg.",
    "gmmg",
    "mrrm",
    "m..m",
    "d..d",
]
REINDEER = [
    "...g..g.",
    "....tt..",
    "....ttr.",
    ".tttttt.",
    "tttttt..",
    ".t...t..",
    ".t...t..",
]

TREE_PAL = {"*": C["fir"], "t": C["trunk"], ".": None}
TOWER_PAL = {"m": C["metal"], "d": C["steel"], "r": C["red"], ".": None}
WIRE_PAL = {"g": C["cyan"], "p": C["purple"], ".": None}
AI_CORE_PAL = {"m": C["metal"], "d": C["steel"], "k": C["coal"], "r": C["crimson"], "a": C["amber"], ".": None}
DRONE_PAL = {"d": C["steel"], "m": C["metal"], "c": C["cyan"], "r": C["crimson"], ".": None}
ROBOT_PAL = {"a": C["gold"], "d": C["steel"], "m": C["metal"], "r": C["red"], ".": None}
SNOWMAN_PAL = {
    "h": C["coal"], "s": C["snow"], "c": C["coal"], "o": C["carrot"],
    "m": C["metal"], "d": C["steel"], "r": C["crimson"], "b": C["bone"], ".": None,
}
NIGHT_SNOWMAN_PAL = dict(SNOWMAN_PAL, h=C["steel"], c=C["amber"])
# Calm phase keeps a real snowman at night too: a crimson Santa hat instead of
# the coal one (invisible on the black night sky) or the steel robot helmet.
NIGHT_SNOWMAN_NOEL_PAL = dict(SNOWMAN_PAL, h=C["crimson"])
SLEIGH_PAL = {"r": C["crimson"], "g": C["gold"], ".": None}
# Moby the docker whale, facing left: containers stacked on the back (c/d/a),
# eye (e), tail fluke + belly shade (t/s), Santa hat for the cozy variant (h/w).
WHALE = [
    "..cc..dd.....",
    "..cc..dd...t.",
    ".bbbbbbbbbbtt",
    "bbbbbbbbbb...",
    "bbb.ebbbb....",
    ".bbbbbbbb....",
    "..ssssss.....",
]
WHALE_SMALL = [
    ".aa.....",
    "bbb...t.",
    "bbebb.tt",
    ".bbbb...",
    "..ss....",
]
WHALE_COZY = [
    "..w..........",
    ".hhh.......t.",
    ".bbbbbbbbbbtt",
    "bbbbbbbbbb...",
    "bbb.ebbbb....",
    ".bbbbbbbb....",
    "..ssssss.....",
]
WHALE_PAL = {"b": C["docker"], "e": C["coal"], "c": C["crimson"], "d": C["gold"],
             "a": C["fir2"], "t": C["docker_d"], "s": C["docker_d"],
             "h": C["crimson"], "w": C["white"], ".": None}
# Tron universe: the Recognizer surveillance ship (orange hull, amber glow) and
# a light cycle (white rider, cyan frame, amber wheels).
RECOGNIZER = [
    ".......r.......",
    ".......rrr.....",
    "..rrrrrrrrrrr..",
    ".rrrr..r..rrrr.",
    "roo...rrr...oor",
    "..o.......o....",
]
RECOGNIZER_PAL = {"r": C["ember"], "o": C["amber"], ".": None}
CYCLE = [
    ".w.",
    "wcw",
    "o.o",
]
CYCLE_PAL = {"w": C["white"], "c": C["cyan"], "o": C["amber"], ".": None}
ELF_PAL = {"g": C["fir2"], "m": C["metal"], "r": C["crimson"], "d": C["steel"], ".": None}
REINDEER_PAL = {"g": C["gold"], "t": C["trunk"], "r": C["crimson"], ".": None}

# 30-unit Morse "SOS" (... --- ...) at 2 frames/unit = 60 frames (divides 300)
SOS_PATTERN = "101010011101110111001010100000"


def _sos_on(f):
    return SOS_PATTERN[(f // 2) % len(SOS_PATTERN)] == "1"


# ---- skies ------------------------------------------------------------------
# Calm snow = the plain noel-clock model: soft organic snowdrift bands drifting
# in the sky (no falling point flakes — 64 dots on 72x16 read as noise, not snow).
# All temporal terms are integer cycles over FRAMES, so the loop is seamless.
NEIGE_DRIFT = dict(base=11.0, amps=[1.4, 0.8, 0.4], cycs=[2, 3, 5],
                   wls=[26.0, 9.0, 4.5], phases=[0.0, 1.1, 2.7])


def drift_top(x, f, d):
    """Top contour (y) of a snowdrift band at column x, frame f."""
    t = d["base"]
    for a, c, wl, ph in zip(d["amps"], d["cycs"], d["wls"], d["phases"]):
        t += a * math.sin(2 * math.pi * c * f / FRAMES + x * (2 * math.pi / wl) + ph)
    return t


def snowdrift_bands(fr, f, night=False):
    """Drifting snowdrift bands, clamped out of the time-glyph band (x 19..53)
    and the corner countdown (x 53..70, y<=5), and to y<12 (the scene's ground
    hill owns rows 12..15). White crest, ice-blue shadow line, white base."""
    for x in range(W):
        top = int(round(drift_top(x, f, NEIGE_DRIFT)))
        if 19 <= x <= 53:
            top = max(top, 13)
        if 53 <= x <= 70:
            top = max(top, 6)
        for y in range(max(0, top), 12):
            depth = y - top
            col = C["snow"] if (depth < 1 or depth >= 3) else C["snow_shadow"]
            put(fr, x, y, col, 255 if night else 128)


def sky_noel(fr, f, night=False):
    if night:
        fill(fr, C["black"])
    else:
        # Same vertical gradient as the plain noel-clock day sky.
        for y in range(H):
            t = y / (H - 1)
            col = tuple(int(a + (b - a) * t) for a, b in zip((34, 52, 88), (12, 22, 46))) + (255,)
            rect(fr, 0, y, W - 1, y, col)
    for y in range(H):
        for x in range(W):
            if noise(0, x, y, 3) < 0.06:
                if night:
                    if (f // 15 + x + y) % 5 != 0:
                        put(fr, x, y, C["star"], 255)
                else:
                    put(fr, x, y, C["star"], int(60 + 110 * (0.5 + 0.5 * math.sin(2 * math.pi * f / 300 + x))))
    snowdrift_bands(fr, f, night=night)


def sky_anomalie(fr, f, night=False):
    fill(fr, C["black"] if night else (7, 19, 26, 255))
    # Grey fog banks drifting sideways, like freezing mist (visible brouillard).
    for bank in range(3):
        y0 = 4 + bank * 5
        off = move(bank * 31 + 8, 5 + bank * 3, W + 20) - 10
        for i in range(12):
            x = (off + i) % W
            a = int((80 if night else 50) * math.sin(math.pi * i / 12.0))
            if a > 0:
                rect(fr, x, y0, x, y0 + 1, C["fog"], a)
    # The weird effect is TV static ("neige statique"), not snow: sparse noise
    # pixels that flicker every frame (noise() is periodic over FRAMES, so the
    # loop stays seamless). The corner countdown stays readable.
    for y in range(H):
        for x in range(W):
            if x >= 53 and y <= 5:
                continue
            n = noise(f, x, y, 7)
            if n > (0.84 if night else 0.90):
                a = int(90 + 160 * noise(f, x, y, 8))
                put(fr, x, y, C["bone"] if n > 0.95 else C["white"], a)
    for band in (37, 38, 112, 113, 114, 198, 199, 200, 261):
        if f == band:
            y = (band // 7) % H
            rect(fr, 0, y, W - 1, y + 1, C["magenta"], 255 if night else 90)
            rect(fr, 0, y + 3, W - 1, y + 3, C["cyan"], 255 if night else 110)


def sky_invasion(fr, f, night=False):
    fill(fr, C["black"] if night else (3, 16, 11, 255))
    if not night:
        for x in range(0, W, 9):
            rect(fr, x, 0, x, H - 1, C["green"], 28)
    step = (f * 20) // FRAMES
    for col in range(0, W, 6 if night else 4):
        head = (col * 5 + step) % 20 - 5
        for trail in range(3 if night else 4):
            y = head - trail * 5
            if 0 <= y < H:
                glyph = random.Random(col * 31 + trail * 7 + step).choice("01ABCDEF")
                alpha = 255 if night else (210 - trail * 45)
                color = C["green"] if trail == 0 else (C["fir2"] if night else C["green"])
                word(fr, glyph, col, y, color, alpha)
    if noise(f, 6, 9, 5) > 0.92:
        rect(fr, 18, 0, 53, 1, C["green2"], 255 if night else 70)


def sky_crypt(fr, f, night=False):
    fill(fr, C["black"] if night else (10, 7, 18, 255))
    tick = f // 25
    for y in range(0, H, 5):
        for x in range(0, W, 6 if night else 4):
            if x + 2 >= 55 and y <= 5:
                continue
            if noise(tick, x, y, 8) < (0.35 if night else 0.55):
                glyph = random.Random(x * 13 + y * 7 + tick).choice("0123456789ABCDEF")
                alpha = 255 if night else (90 if y >= 5 else 130)
                col = C["cyan"] if (x + y + tick) % 3 == 0 else C["purple"]
                word(fr, glyph, x, y, col, alpha)
    line(fr, 48, 0, 30, 15, C["purple"], 255 if night else 110)
    line(fr, 32, 0, 50, 15, C["cyan"], 255 if night else 95)
    if not night:
        line(fr, 56, 6, 44, 15, C["purple"], 80)
    if f in (60, 61, 160, 161, 162, 250):
        word(fr, "KEY0", 1, 0, C["cyan"], 255 if night else 220)


def sky_fin(fr, f, night=False):
    fill(fr, C["black"] if night else (14, 4, 10, 255))
    scan_y = move(0, 16, H)
    x_end = 54 if scan_y <= 5 else W - 1
    rect(fr, 0, scan_y, x_end, scan_y, (28, 8, 16, 255) if night else C["crimson"], 255 if night else 32)
    prev_y = (scan_y - 1) % H
    if not night:
        rect(fr, 0, prev_y, 54 if prev_y <= 5 else W - 1, prev_y, C["cyan"], 16)
    rng = random.Random(41)
    for idx in range(32):
        x0, y0, speed = rng.randrange(W), rng.randrange(H), rng.choice((1, 2, 3))
        x = move(x0, 0, W)
        y = move(y0, -speed * H, H)
        if x >= 55 and y <= 5:
            continue
        col = C["gold"] if idx % 2 == 0 else C["cyan"]
        put(fr, x, y, col, 255 if night else 190)


SKIES = {
    "noel": sky_noel, "anomalie": sky_anomalie, "invasion": sky_invasion,
    "crypt": sky_crypt, "fin": sky_fin,
}


# ---- right-zone helper: T-800 snowman (x=59..67, y=5..14) -------------------
# SY=5 lifts the sprite one row so its feet (y=14) rest ON the snow hill whose
# crest under the snowman is y=15 (see ground()), instead of sinking into it.
SY = 5
def draw_snowman(fr, phase, f, night=False):
    """Snowman at x=59..67, y=5..14 mutating across all 5 phases."""
    if phase == 0:
        # Calm Christmas keeps a real snowman at night: crimson Santa hat.
        pal = NIGHT_SNOWMAN_NOEL_PAL if night else SNOWMAN_PAL
    else:
        pal = NIGHT_SNOWMAN_PAL if night else SNOWMAN_PAL
    if phase == 0:
        sprite(fr, SNOWMAN_NOEL, 59, SY, pal)
    elif phase == 1:
        sprite(fr, SNOWMAN_NOEL, 59, SY, pal)
        if (f // 10) % 3 != 0:
            put(fr, 64, SY + 3, C["crimson"], 255)
    elif phase == 2:
        sprite(fr, SNOWMAN_INVASION, 59, SY, pal)
        if f % 60 < 8:
            rect(fr, 64, SY + 3, 70, SY + 3, C["crimson"], 255)
    elif phase == 3:
        sprite(fr, SNOWMAN_CRYPT, 59, SY, pal)
        eye = C["magenta"] if (f // 15) % 2 else C["crimson"]
        put(fr, 63, SY + 3, eye, 255)
    else:
        chrome_pal = dict(pal, b=C["metal"], r=C["metal"])
        sprite(fr, SNOWMAN_CRYPT, 59, SY, chrome_pal)
        put(fr, 62, SY + 3, C["cyan"], 255)
        put(fr, 64, SY + 3, C["crimson"] if (f // 15) % 2 == 0 else C["red"], 255)
        put(fr, 63, SY + 6, C["gold"] if (f // 20) % 2 == 0 else C["cyan"], 255)
        for idx, dx in enumerate((0, 2, 6, 8)):
            y = SY + move(idx * 2, -10, 10)
            put(fr, 59 + dx, y, C["gold"] if idx % 2 == 0 else C["cyan"], 255)


# ---- scenes (left x=0..17 + right x=59..67; x=18..55 stays open for digits) --
def hill_top(x, base=13):
    """Organic snow-hill contour: two low-frequency sines of x only, so the
    ground is static and gently rolling, never a stepped sawtooth (same model
    as the plain noel-clock hill)."""
    t = base
    t += 0.7 * math.sin(2 * math.pi * x / 23.0)
    t += 0.45 * math.sin(2 * math.pi * x / 9.0 + 1.3)
    return int(round(t))


def ground(fr, night=False):
    """Static opaque snow hill: bright crest, ice-blue shadow line, snow base.
    The digit band (x 19..53) is clamped down so the clock stays readable, and
    the hill dips to the bottom row under the snowman (x 58..68) so it stands
    on the snow instead of sinking into it."""
    for x in range(W):
        top = hill_top(x)
        if 19 <= x <= 53:
            top = max(top, 13)
        if 58 <= x <= 68:
            top = max(top, 15)
        for y in range(max(0, top), H):
            col = C["snow_shadow"] if y - top == 1 else C["snow"]
            put(fr, x, y, col, 255)


def scene_noel(fr, f, night=False):
    # The snowman is drawn BEFORE the hill, but the hill dips to y=15 under it
    # (x 58..68), so its feet at y=14 rest ON the snow instead of sinking in.
    draw_snowman(fr, 0, f, night=night)
    ground(fr, night=night)
    sprite(fr, TREE, 4, 2, TREE_PAL)
    # Gold star centered at the tree tip (x=9, y=1..2)
    put(fr, 9, 1, C["gold"], 255)
    put(fr, 8, 2, C["gold"], 255)
    put(fr, 9, 2, C["star"], 255)
    put(fr, 10, 2, C["gold"], 255)
    for bx, by, bcol, phase in (
        (8, 6, C["red"], 0), (10, 8, C["gold"], 75),
        (6, 10, C["cyan"], 150), (11, 10, C["red"], 225),
    ):
        if math.sin(2 * math.pi * (f + phase) / 300) > -0.25:
            put(fr, bx, by, bcol, 255)
    rect(fr, 2, 14, 5, 15, C["crimson"], 255)
    put(fr, 3, 14, C["gold"], 255)
    put(fr, 4, 15, C["gold"], 255)
    rect(fr, 12, 14, 15, 15, C["fir2"], 255)
    put(fr, 13, 14, C["red"], 255)


def scene_anomalie(fr, f, night=False):
    draw_snowman(fr, 1, f, night=night)   # hill dips to y=15 here: feet rest on the snow
    ground(fr, night=night)
    sprite(fr, TREE, 4, 2, TREE_PAL)
    for row in range(5, 10):
        if noise(f, row, 2, 12) > 0.78:
            rect(fr, 4, row, 14, row, C["black"] if night else C["navy"], 255)
    # Star mutates into a pulsing HAL 9000 crimson optic lens
    if (f % 75) < 69:
        put(fr, 9, 2, C["crimson"] if (f // 10) % 2 == 0 else C["red"], 255)
        if (f // 20) % 2 == 0:
            put(fr, 9, 1, C["steel"], 255)
            put(fr, 8, 2, C["steel"], 255)
            put(fr, 10, 2, C["steel"], 255)
    # Ornaments blink Morse SOS (... --- ...)
    if _sos_on(f):
        for bx, by in ((8, 6), (10, 8), (6, 10), (11, 10)):
            put(fr, bx, by, C["amber"], 255)
    # Twitching gift box
    gx = 3 if (f in (40, 41, 190, 191)) else 2
    rect(fr, gx, 14, gx + 3, 15, C["crimson"], 255)
    # Floating observer drone bobbing gently inside x=13..17, y=4..9
    drone_y = 4 if (f // 15) % 2 == 0 else 5
    drone_pal = dict(DRONE_PAL, r=C["crimson"] if (f // 10) % 2 == 0 else C["amber"])
    sprite(fr, DRONE_PEEK, 13, drone_y, drone_pal)
    if f in (112, 113, 198, 199, 200):
        rect(fr, 4, 6, 14, 6, C["cyan"], 255 if night else 180)


def scene_invasion(fr, f, night=False):
    rect(fr, 0, 15, W - 1, 15, C["green"] if night else C["fir2"], 255 if night else 90)
    sprite(fr, TOWER_TREE, 4, 2, TOWER_PAL)
    # Antenna spire & pulsing radio waves above the metal tree
    put(fr, 9, 1, C["gold"], 255)
    wave_phase = (f // 15) % 3
    if wave_phase >= 1:
        put(fr, 7, 1, C["green"], 255)
        put(fr, 11, 1, C["green"], 255)
    if wave_phase == 2:
        put(fr, 5, 0, C["green2"], 255)
        put(fr, 13, 0, C["green2"], 255)
    # Scanning red LED inside the tower
    scan_y = 5 + ((f // 10) % 5)
    put(fr, 9, scan_y, C["crimson"], 255)
    # Mini-drones patrolling x=0..15, y=14..15 (seam-safe: speed=18 over span=18)
    for base in (0, 9):
        x = move(base, 18, 18)
        if x <= 14:
            rect(fr, x, 14, x + 2, 15, C["steel"], 255)
            put(fr, x + 1, 14, C["crimson"], 255)
    draw_snowman(fr, 2, f, night=night)


def scene_crypt(fr, f, night=False):
    tick = f // 30
    show_pnp = (f // 25) % 2 == 0
    for col in range(0, 16, 4):
        for y in range(0, H, 5):
            if (show_pnp and y >= 10) or (not show_pnp and y == 0):
                continue
            if (col + y + f // 15) % 2 == 0:
                glyph = random.Random(col + y + tick).choice("01")
                word(fr, glyph, col, y, C["cyan"] if night else C["purple"], 255 if night else 130)
    sprite(fr, WIRE_TREE, 4, 2, WIRE_PAL)
    line(fr, 2, 0, 15, 15, C["red"], 255 if night else 220)
    line(fr, 15, 4, 4, 15, C["crimson"], 255 if night else 160)
    if show_pnp:
        word(fr, "P=NP", 1, 11, C["cyan"], 255)
    else:
        word(fr, "RSA0", 1, 0, C["purple"], 255)
    draw_snowman(fr, 3, f, night=night)


def scene_fin(fr, f, night=False):
    # Sleek crimson/amber circuit bus line at y=15
    rect(fr, 0, 15, W - 1, 15, C["crimson"], 255 if night else 180)
    phase_x = (f // 10) % 6
    for x in range(phase_x, W, 6):
        put(fr, x, 15, C["amber"], 255)
    # Left (x=2..16, y=1..14): HAL 9000 / AI Core + pulsing cyan/gold data lines
    core_pulse = (f // 15) % 2 == 0
    core_pal = dict(
        AI_CORE_PAL,
        a=C["amber"] if core_pulse else C["gold"],
        r=C["crimson"] if (f // 10) % 2 == 0 else C["red"],
    )
    sprite(fr, AI_CORE, 4, 2, core_pal)
    put(fr, 8, 6, C["white"], 255)
    tick = (f // 15) % 4
    for i, (px, py) in enumerate(((2, 5), (3, 5), (15, 5), (16, 5), (7, 1), (9, 1), (11, 1))):
        if (i + tick) % 2 == 0:
            put(fr, px, py, C["cyan"], 255)
    for i, (px, py) in enumerate(((2, 9), (3, 9), (15, 9), (16, 9), (7, 13), (9, 13), (11, 13))):
        if (i + tick) % 2 == 1:
            put(fr, px, py, C["gold"], 255)
    draw_snowman(fr, 4, f, night=night)


SCENES = {
    "noel": scene_noel, "anomalie": scene_anomalie, "invasion": scene_invasion,
    "crypt": scene_crypt, "fin": scene_fin,
}


# ---- overlays on top of the digits ------------------------------------------
def overlay_low(fr, f):
    if f in (60, 61, 62, 180, 181, 182):
        for i in range(7):
            x = random.Random(f * 17 + i).randrange(19, 54)
            y = random.Random(f * 31 + i).randrange(8, 16)
            put(fr, x, y, C["bone"], 140)


def overlay_high(fr, f):
    if f % 40 < 4:
        for row in (9, 12):
            rect(fr, 18, row, 55, row + 1, C["red"] if row == 9 else C["cyan"], 150)
    if f % 15 == 0:
        for i in range(10):
            rx = random.Random(f + i * 7).randrange(19, 54)
            ry = random.Random(f + i * 13).randrange(8, 16)
            put(fr, rx, ry, C["bone"], 170)


def fog_overlay(fr, f):
    """Grey fog banks drifting across the digits: the visible 'brouillard' of a
    subtle glitch minute. Soft alpha, wide banks, seamless over 300 frames."""
    for bank in range(3):
        y0 = 5 + bank * 4
        off = move(bank * 24 + 5, 6 + bank * 2, W + 24) - 12
        for i in range(14):
            x = (off + i) % W
            a = int(70 * math.sin(math.pi * i / 14.0))
            if a > 0:
                rect(fr, x, y0, x, y0 + 1, C["fog"], a)


# ---- one-shot events ---------------------------------------------------------
def event_robot(frames):
    for f in range(60):
        fr = blank()
        x = -14 + int((f / 59.0) * 86)
        palette = dict(ROBOT_PAL)
        if 20 <= f <= 35:
            palette["r"] = C["crimson"]
        sprite(fr, ROBOT, x, 3, palette)
        frames.append(fr)


def event_crack(frames):
    rng = random.Random(9)
    endpoints = [(rng.randrange(W), rng.randrange(H)) for _ in range(7)]
    for f in range(40):
        fr = blank()
        if f < 4:
            rect(fr, 0, 0, W - 1, H - 1, C["bone"], 90)
        reach = min(len(endpoints), 1 + f // 4)
        for ex, ey in endpoints[:reach]:
            line(fr, 36, 8, ex, ey, C["bone"], 230)
            line(fr, 36, 8, ex, ey, C["red"], 70)
        frames.append(fr)


def event_static(frames):
    for f in range(45):
        fr = blank()
        power = max(0.0, 1.0 - f / 45.0)
        for y in range(H):
            if noise(f, y, 0, 33) < power * 0.55:
                color = (C["bone"], C["red"], C["cyan"])[y % 3]
                rect(fr, 0, y, W - 1, y, color, int(200 * power))
        frames.append(fr)


def event_sleigh(frames):
    """Santa's sleigh chased by a laser-firing red drone across the top."""
    for f in range(60):
        fr = blank()
        sx = -26 + int((f / 59.0) * 100)
        sprite(fr, SLEIGH, sx, 3, SLEIGH_PAL)
        if f >= 18:
            dx = -14 + int(((f - 18) / 41.0) * 88)
            rect(fr, dx, 4, dx + 4, 6, C["steel"], 255)
            put(fr, dx + 3, 5, C["crimson"], 255)
            if f % 4 < 2 and dx + 5 < sx:
                line(fr, dx + 5, 5, min(W - 1, sx), 5, C["crimson"], 220)
        frames.append(fr)


def event_hal(frames):
    """Centered HAL 9000 glowing red lens opening smoothly, pulsing, and closing cleanly."""
    cx, cy = 36, 8
    max_r = 6.5
    for f in range(50):
        fr = blank()
        if f < 14:
            scale = math.sin((f + 1) / 14.0 * (math.pi / 2))
        elif f <= 35:
            scale = 1.0
        elif f < 49:
            scale = math.sin((49 - f) / 14.0 * (math.pi / 2))
        else:
            scale = 0.0
        r = max_r * scale
        if r >= 0.5:
            iris_pulse = 0.5 + 0.5 * math.sin(2 * math.pi * f / 12.0)
            core_r = max(0.0, (r - 1.6) * (0.35 + 0.25 * iris_pulse))
            for y in range(H):
                for x in range(W):
                    d = math.hypot(x - cx, y - cy)
                    if d <= r:
                        if d >= r - 1.3 and r >= 2.2:
                            col = C["metal"] if (x + y < cx + cy) else C["steel"]
                        elif d <= core_r:
                            col = C["amber"] if iris_pulse > 0.5 else C["red"]
                        elif d >= r - 2.1 and r >= 3.2:
                            col = C["dark_red"]
                        else:
                            col = C["crimson"]
                        put(fr, x, y, col, 255)
            if r >= 2.5:
                off = 2 if r >= 4.5 else 1
                put(fr, cx - off, cy - off, C["white"], 255)
        frames.append(fr)


def event_elves(frames):
    """Three elf-bots march along the bottom and glitch the last digit."""
    for f in range(60):
        fr = blank()
        lead = -12 + int((f / 59.0) * 86)
        for i in range(3):
            ex = lead - i * 6
            ey = 11 if (f // 4 + i) % 2 == 0 else 10
            sprite(fr, ELF_BOT, ex, ey, ELF_PAL)
        if 26 <= f <= 42:
            rect(fr, 45, 2, 53, 13, C["black"], 220)
            if f % 3 == 0:
                rect(fr, 45, 5 + (f % 6), 53, 6 + (f % 6), C["cyan"], 180)
        frames.append(fr)


def event_emp(frames):
    """Expanding cyan->red EMP ring from center, brief blackout, decaying static."""
    for f in range(50):
        fr = blank()
        if f < 20:
            rx = 2 + f * 2
            ry = 1 + (f * 8) // 20
            col = C["cyan"] if f < 10 else C["crimson"]
            for y in range(H):
                for x in range(W):
                    dist = ((x - 36) / max(1, rx)) ** 2 + ((y - 8) / max(1, ry)) ** 2
                    if 0.72 <= dist <= 1.25:
                        put(fr, x, y, col, 220)
        elif f < 26:
            fill(fr, C["black"], 235)
        else:
            power = max(0.0, 1.0 - (f - 26) / 24.0)
            for i in range(int(36 * power)):
                sx = int(noise(f, i, 1, 77) * W)
                sy = int(noise(f, i, 2, 91) * H)
                put(fr, sx, sy, C["cyan"] if i % 2 == 0 else C["bone"], int(230 * power))
        frames.append(fr)


def event_panic(frames):
    """Broken-Crypto Terminal Alert full-frame banner."""
    for f in range(45):
        fr = blank()
        fill(fr, (8, 22, 68, 255), 240 if f % 6 < 5 else 200)
        rect(fr, 0, 0, W - 1, 0, C["cyan"], 255)
        rect(fr, 0, H - 1, W - 1, H - 1, C["cyan"], 255)
        rect(fr, 0, 0, 0, H - 1, C["cyan"], 255)
        rect(fr, W - 1, 0, W - 1, H - 1, C["cyan"], 255)
        word(fr, "RSA-4096", 18, 2, C["star"], 255)
        show_broken = (f // 10) % 2 == 0
        word(fr, "BROKEN!!" if show_broken else "P=NP! OK", 18, 9,
             C["crimson"] if show_broken else C["amber"], 255)
        frames.append(fr)


def event_present(frames):
    """Booby-trapped red gift box pulses rapidly then explodes in sparks."""
    rng = random.Random(17)
    sparks = [(rng.uniform(0.5, 2.2), rng.uniform(-1.2, -0.3)) for _ in range(18)]
    for f in range(50):
        fr = blank()
        if f < 26:
            period = 8 if f < 12 else (4 if f < 20 else 2)
            flash = (f % period) < max(1, period // 2)
            col = C["star"] if flash else C["crimson"]
            rect(fr, 2, 14, 5, 15, col, 255)
            put(fr, 3, 13, C["amber"] if flash else C["red"], 255)
        else:
            age = f - 26
            alpha = max(0, 255 - age * 11)
            if age < 4:
                for dy in range(-3, 2):
                    for dx in range(-2, 6):
                        if dx * dx + dy * dy <= 16:
                            put(fr, 4 + dx, 14 + dy, C["star"] if age < 2 else C["gold"], 255)
            for idx, (vx, vy) in enumerate(sparks):
                px = int(4 + vx * age)
                py = int(14 + vy * age + 0.03 * age * age)
                col = C["crimson"] if idx % 3 == 0 else (C["ember"] if idx % 3 == 1 else C["gold"])
                put(fr, px, py, col, alpha)
        frames.append(fr)


def event_rudolph(frames):
    """Reindeer trots in, charges crimson nose, sweeps a laser beam, dashes off."""
    for f in range(55):
        fr = blank()
        if f < 18:
            rx = -8 + int((f / 17.0) * 20)
            ry = 9 if (f // 2) % 2 == 0 else 8
        elif f <= 42:
            rx, ry = 12, 9
        else:
            rx = 12 + int(((f - 42) / 12.0) * 62)
            ry = 9 if (f // 2) % 2 == 0 else 8
        sprite(fr, REINDEER, rx, ry, REINDEER_PAL)
        if 18 <= f <= 24:
            if f % 2 == 0:
                put(fr, 18, 11, C["star"], 255)
                put(fr, 19, 11, C["crimson"], 200)
        elif 25 <= f <= 40:
            put(fr, 18, 11, C["star"], 255)
            beam_end = min(W - 1, 20 + (f - 25) * 10)
            rect(fr, 19, 11, beam_end, 11, C["crimson"], 240)
            if f % 3 == 0:
                rect(fr, 19, 11, beam_end, 11, C["gold"], 120)
        frames.append(fr)


# ---- calm-Christmas one-shots (phase 0 pool) --------------------------------
def event_sleigh_cozy(frames):
    """Santa's sleigh and reindeer cross the top, no drone in pursuit."""
    for f in range(60):
        fr = blank()
        sx = -26 + int((f / 59.0) * 100)
        sprite(fr, SLEIGH, sx, 3, SLEIGH_PAL)
        frames.append(fr)


def event_star(frames):
    """A shooting star streaks across the upper sky, right to left."""
    for f in range(45):
        fr = blank()
        x = 70 - int((f / 44.0) * 95)
        y = 1 + (f * 6) // 44
        if 0 <= x < W:
            line(fr, x, y, min(W - 1, x + 7), max(0, y - 2), C["star"], 200)
            put(fr, x, y, C["white"], 255)
        frames.append(fr)


def event_gift(frames):
    """The gift at the tree's base twinkles softly; it never explodes."""
    for f in range(50):
        fr = blank()
        tw = 0.5 + 0.5 * math.sin(2 * math.pi * f / 12.0)
        rect(fr, 2, 14, 5, 15, C["crimson"], 255)
        put(fr, 3, 14, C["gold"], 255)
        put(fr, 4, 15, C["gold"], 255)
        if tw > 0.35:
            put(fr, 3, 13, C["star"], int(110 + 145 * tw))
        frames.append(fr)


def event_whales(frames):
    """A pod of container-whales (the agent swarm) crosses the top, left to
    right: a big one carrying two containers, two small ones following, each
    bobbing on its own phase, with a bubble from the blowhole every so often."""
    for f in range(60):
        fr = blank()
        lead = -15 + int((f / 59.0) * 105)
        for lag, rows, y0, ph in ((0, WHALE, 1, 0.0), (17, WHALE_SMALL, 3, 2.1), (30, WHALE_SMALL, 5, 4.2)):
            x = lead - lag
            y = y0 + int(round(math.sin(2 * math.pi * f / 30.0 + ph)))
            sprite(fr, rows, x, y, WHALE_PAL)
            # wake: two dim pixels behind the tail
            if 0 <= x + len(rows[0]) - 1 < W:
                put(fr, x + len(rows[0]) - 1, y + 3, C["ice"], 90)
            # blowhole bubble every 15 frames
            if f % 15 == (0 if lag == 0 else 7) and 0 <= x + 2 < W:
                put(fr, x + 2, y - 1, C["white"], 160)
        frames.append(fr)


def event_whale_cozy(frames):
    """One whale wearing a Santa hat swims across the top; calm, no containers."""
    for f in range(60):
        fr = blank()
        x = -15 + int((f / 59.0) * 105)
        y = 3 + int(round(math.sin(2 * math.pi * f / 30.0)))
        sprite(fr, WHALE_COZY, x, y, WHALE_PAL)
        if f % 15 == 0 and 0 <= x + 2 < W:
            put(fr, x + 2, y - 1, C["white"], 160)
        frames.append(fr)


def event_recognizer(frames):
    """Tron's Recognizer sweeps across the top right-to-left with a searchlight
    beam under its hull, pulsing amber."""
    for f in range(60):
        fr = blank()
        x = 75 - int((f / 59.0) * 95)
        y = 1 + int(round(math.sin(2 * math.pi * f / 30.0)))
        sprite(fr, RECOGNIZER, x, y, RECOGNIZER_PAL)
        cx = x + 7
        if 0 <= cx < W:
            for dy in range(1, 6):
                a = int((130 - dy * 22) * (0.75 + 0.25 * math.sin(2 * math.pi * f / 10.0)))
                if a > 0:
                    put(fr, cx, y + 5 + dy, C["amber"], a)
            put(fr, cx - 1, y + 10, C["amber"], 40)
            put(fr, cx + 1, y + 10, C["amber"], 40)
        frames.append(fr)


def event_cycle(frames):
    """A light cycle races left-to-right along the lower sky, leaving a neon
    cyan wall behind it that fades with distance."""
    for f in range(60):
        fr = blank()
        x = -4 + int((f / 59.0) * 84)
        y = 10
        sprite(fr, CYCLE, x, y, CYCLE_PAL)
        for age in range(30):
            wx = x - 3 - age
            if not (0 <= wx < W):
                continue
            a = 230 - age * 20
            if a > 0:
                line(fr, wx, y - 4, wx, y + 2, C["cyan"], a)
        frames.append(fr)


# ---- build / verify ----------------------------------------------------------
def frames_for(kind, frames=None, night=False):
    """Render `frames` (default: all FRAMES) of one loop."""
    global f_index
    out = []
    fn = (SKIES if kind.startswith("sky_") else SCENES)[kind.split("_", 1)[1]]
    for f in (range(FRAMES) if frames is None else frames):
        f_index = f % FRAMES
        fr = blank()
        fn(fr, f_index, night=night)
        out.append(fr)
    return out


ASSETS = {}
for _phase in SKIES:
    ASSETS[f"doom_sky_{_phase}.anim"] = ("loop", None)
    ASSETS[f"doom_scene_{_phase}.anim"] = ("loop", None)
    ASSETS[f"doom_night_sky_{_phase}.anim"] = ("loop", None)
    ASSETS[f"doom_night_scene_{_phase}.anim"] = ("loop", None)
ASSETS["doom_overlay_low.anim"] = ("loop", "overlay_low")
ASSETS["doom_overlay_high.anim"] = ("loop", "overlay_high")
ASSETS["doom_fog.anim"] = ("loop", "fog_overlay")
ASSETS["doom_robot.anim"] = ("event", event_robot)
ASSETS["doom_crack.anim"] = ("event", event_crack)
ASSETS["doom_static.anim"] = ("event", event_static)
ASSETS["doom_sleigh.anim"] = ("event", event_sleigh)
ASSETS["doom_sleigh_cozy.anim"] = ("event", event_sleigh_cozy)
ASSETS["doom_star.anim"] = ("event", event_star)
ASSETS["doom_gift.anim"] = ("event", event_gift)
ASSETS["doom_hal.anim"] = ("event", event_hal)
ASSETS["doom_elves.anim"] = ("event", event_elves)
ASSETS["doom_emp.anim"] = ("event", event_emp)
ASSETS["doom_panic.anim"] = ("event", event_panic)
ASSETS["doom_present.anim"] = ("event", event_present)
ASSETS["doom_rudolph.anim"] = ("event", event_rudolph)
ASSETS["doom_whales.anim"] = ("event", event_whales)
ASSETS["doom_whale_cozy.anim"] = ("event", event_whale_cozy)
ASSETS["doom_recognizer.anim"] = ("event", event_recognizer)
ASSETS["doom_cycle.anim"] = ("event", event_cycle)


def render(name, frames=None):
    """One asset's raw RGBA frames."""
    global f_index
    if name.startswith("doom_night_sky_"):
        return frames_for("sky_" + name[len("doom_night_sky_"):-5], frames, night=True)
    if name.startswith("doom_night_scene_"):
        return frames_for("scene_" + name[len("doom_night_scene_"):-5], frames, night=True)
    if name.startswith("doom_sky_"):
        return frames_for("sky_" + name[len("doom_sky_"):-5], frames, night=False)
    if name.startswith("doom_scene_"):
        return frames_for("scene_" + name[len("doom_scene_"):-5], frames, night=False)
    if name.startswith("doom_overlay_"):
        fn = overlay_low if name.endswith("low.anim") else overlay_high
        out = []
        for f in (range(FRAMES) if frames is None else frames):
            fr = blank()
            f_index = f % FRAMES
            fn(fr, f_index)
            out.append(fr)
        return out
    if name == "doom_fog.anim":
        out = []
        for f in (range(FRAMES) if frames is None else frames):
            fr = blank()
            f_index = f % FRAMES
            fog_overlay(fr, f_index)
            out.append(fr)
        return out
    out = []
    ASSETS[name][1](out)
    return out if frames is None else [out[f] for f in frames]


def build():
    OUT.mkdir(parents=True, exist_ok=True)
    for name in sorted(ASSETS):
        frames = render(name)
        write_anim(OUT / name, frames)
        print(f"{name}: {len(frames)} frames, {(OUT / name).stat().st_size} bytes")
    for stale in sorted(OUT.glob("doom_*.anim")):
        if stale.name not in ASSETS:
            stale.unlink()
            print(f"removed stale {stale.name}")
    return 0


def seam_check():
    bad = []
    for name in sorted(ASSETS):
        if ASSETS[name][0] != "loop":
            continue
        first = bytes(render(name, [0])[0])
        wrap = bytes(render(name, [FRAMES])[0])
        ok = first == wrap
        print(f"{name}: seamless={ok}")
        if not ok:
            bad.append(name)
    if bad:
        print("NOT SEAMLESS: " + ", ".join(bad), file=sys.stderr)
        return 1
    print(f"all {len([n for n in ASSETS if ASSETS[n][0] == 'loop'])} loops wrap at frame {FRAMES}")
    return 0


def check():
    bad = []
    for name in sorted(ASSETS):
        path = OUT / name
        if not path.exists():
            bad.append(f"{name}: missing")
            continue
        data = path.read_bytes()[:34]
        frames = int.from_bytes(data[30:34], "little")
        fps = data[16]
        expected = FRAMES if ASSETS[name][0] == "loop" else len(render(name))
        if data[:8] != MAGIC:
            bad.append(f"{name}: bad magic")
        if frames != expected or fps != FPS:
            bad.append(f"{name}: {frames} frames @ {fps} fps, expected {expected} @ {FPS}")
    for problem in bad:
        print(problem, file=sys.stderr)
    if bad:
        return 1
    print(f"{len(ASSETS)} assets: correct container, frame counts and fps")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--list", action="store_true", help="list the generated assets")
    parser.add_argument("--seam", action="store_true", help="verify the loops wrap at 300 frames")
    parser.add_argument("--check", action="store_true", help="verify generated files")
    args = parser.parse_args(argv)
    if args.list:
        for name in sorted(ASSETS):
            print(name)
        return 0
    if args.seam:
        return seam_check()
    if args.check:
        return check()
    return build()


if __name__ == "__main__":
    raise SystemExit(main())
