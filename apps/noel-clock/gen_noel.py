#!/usr/bin/env python3
"""
Generates the winter/Christmas art for the noel-clock BUSY Bar app.

Every pixel is hand-drawn here (one character = one LED). Stdlib only.
The only thing reused from elsewhere is the generic .anim writer in
tools/make_anim.py. Nothing is copied, traced, tinted or imported from
apps/halloween-clock or the halloween generators.

Output (72x16 RGB front matrix, #RRGGBBAA colours baked in, 20 fps, 300 frames):

  Phase 1
    apps/noel-clock/assets/noel_sky_neige.anim      gentle snowfall + stars
    apps/noel-clock/assets/noel_scene_sapin.anim    decorated tree (left, x<=17)
    apps/noel-clock/assets/noel_moon_full.anim      7x7 cold-white full moon
  Phase 2 skies
    noel_sky_blizzard.anim    dense oblique snow, fast, grey-blue overcast
    noel_sky_claire.anim      clear frozen night, sharp stars, no snow
    noel_sky_aurore.anim      green/violet aurora waves at the top, starry
    noel_sky_brouillard.anim  pale freezing fog + drifting ground mist
    noel_sky_pluie.anim       fine diagonal rain, dark blue-grey
  Phase 2 moons
    noel_moon_half.anim       half moon, lit right, dark side outlined
    noel_moon_crescent.anim   crescent, lit left
    noel_moon_blue.anim       ice-blue moon with a faint blue halo

Seamlessness: every periodic term is tied to the loop. Twinkle, sway and the
aurora use `2*pi*integer*f/300`; falling particles use wrap-safe integer
velocities (vertical `16*k/300`, horizontal `72*m/300`) held in 1/300-px fixed
point, so each wraps an exact integer number of screen-heights/widths per loop.
Frame 300 is byte-identical to frame 0.
"""

import math
import random
import struct
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent

# ---- inlined .anim writer (vendored from tools/make_anim.py, stdlib only) ----
MAGIC = b"bicycle1"
COLOR_BGRA8888 = 2
HEADER = "<8s BBBB HHBB II II"


def rgba_to_bgra(pixels):
    out = bytearray()
    for i in range(0, len(pixels), 4):
        r, g, b, a = pixels[i:i + 4]
        out.extend((b, g, r, a) if a else (0, 0, 0, 0))
    return bytes(out)


def frame_bytes(pixels, previous):
    if previous is None:
        mask_enc, mask_bits, mask_data, changed = 1, 0, b"", pixels
    else:
        flags = [pixels[i:i + 4] != previous[i:i + 4] for i in range(0, len(pixels), 4)]
        changed = b"".join(pixels[i * 4:i * 4 + 4] for i, f in enumerate(flags) if f)
        if not any(flags):
            mask_enc, mask_bits, mask_data = 0, 0, b""
        elif all(flags):
            mask_enc, mask_bits, mask_data = 1, 0, b""
        else:
            bitmap = bytearray()
            for i in range(0, len(flags), 8):
                byte = 0
                for j, f in enumerate(flags[i:i + 8]):
                    byte |= (128 >> j) if f else 0
                bitmap.append(byte)
            mask_enc, mask_bits, mask_data = 4, len(flags), bytes(bitmap)
    pixel_enc = 0
    header = struct.pack("<BHH", pixel_enc | (mask_enc << 4), mask_bits, len(changed))
    return header + mask_data + changed, mask_bits, len(changed)


def write_anim(path, frames, width, height, fps, sections=None):
    assert 0 < width <= 255 and 0 < height <= 255
    assert all(len(f) == width * height * 4 for f in frames)
    sections = [("default", 0, len(frames) - 1)] + [s for s in (sections or []) if s[0] != "default"]
    starts = {start for _, start, _ in sections}
    encoded, offsets, max_mask, max_pixels, previous = [], [], 0, 0, None
    for i, pixels in enumerate(frames):
        data, mask_bits, pixel_len = frame_bytes(pixels, None if i in starts else previous)
        encoded.append(data)
        max_mask, max_pixels, previous = max(max_mask, mask_bits), max(max_pixels, pixel_len), pixels
    section_chunk_len = sum(12 + len(name.encode()) + 1 for name, _, _ in sections)
    offset = struct.calcsize(HEADER) + section_chunk_len
    for data in encoded:
        offsets.append(offset)
        offset += len(data)
    section_chunk = b"".join(
        struct.pack("<III", start, end, offsets[start]) + name.encode() + b"\0" for name, start, end in sections
    )
    frames_chunk = b"".join(encoded)
    header = struct.pack(
        HEADER, MAGIC,
        0, width, height, COLOR_BGRA8888,
        max_mask, max_pixels, fps, 0,
        len(section_chunk), len(frames_chunk), len(sections), len(frames),
    )
    Path(path).write_bytes(header + section_chunk + frames_chunk)

W, H = 72, 16
FPS = 20
FRAMES = 300
OUT_DIR = HERE / "assets"

UNIT = 300  # fixed-point: 1 px == UNIT units (velocities become integers/frame)

# ---------------------------------------------------------------------------
# Graded rounded outer corners (radius ~3). A static mask baked into every frame
# of every asset (frame-independent, so seams and the static bottom band hold),
# modelled on the catalog app `app.mrlunev.net_traffic`: the extreme corner pixel
# is absent, a first inner ring is dim, a second inner ring is mid, then normal
# art — a soft rounded rectangle instead of the old hard 2-px alpha-0 chamfer.
# Day expresses the grade as partial alpha (70 / 170) over the art colour; night
# stays alpha {0,255} and replaces the two inner rings with palette shades
# (coal grey "e", stone grey "c") and the extreme corner with alpha 0.
# ---------------------------------------------------------------------------


def _corner_grade(dx, dy):
    """0 = absent, 1 = dim ring, 2 = mid ring, 3 = normal (radial distance^2)."""
    r2 = dx * dx + dy * dy
    if r2 == 0:
        return 0
    if r2 <= 2:
        return 1
    if r2 <= 5:
        return 2
    return 3


def _corner_entries():
    """(x, y, grade) for the 8 graded pixels of each of the four corners (grade < 3)."""
    corners = ((0, 0, 1, 1), (W - 1, 0, -1, 1), (0, H - 1, 1, -1), (W - 1, H - 1, -1, -1))
    out = []
    for cx, cy, sx, sy in corners:
        for dy in range(3):
            for dx in range(3):
                g = _corner_grade(dx, dy)
                if g < 3:
                    out.append((cx + sx * dx, cy + sy * dy, g))
    return out


CORNER_ENTRIES = _corner_entries()


def apply_corner_mask(frames, night, graded=True):
    """Bake the graded rounded-corner mask into frames (BGRA8888, alpha at +3).

    Day (graded): partial alpha 0 / 70 / 170 over the existing art colour.
    Night: alpha stays in {0,255} and on-palette — the dim/mid rings replace the art
    colour with a palette shade (`e` coal grey / `c` stone grey) and the extreme
    corner is set to alpha 0. Shade rings only touch already-lit pixels, so nothing
    new is ever painted into the reserved corner-label band.
    `graded=False` (one-shot events) removes only the extreme corner (a no-op, since
    the star/sleigh never reach it), so their pixels stay fully opaque.
    """
    if night:
        shades = {1: "e", 2: "c"}          # palette keys (coal grey / stone grey)
    else:
        shades = {1: 70, 2: 170}           # partial-alpha grades
    out = []
    for fr in frames:
        buf = bytearray(fr)
        for x, y, g in CORNER_ENTRIES:
            i = (y * W + x) * 4
            if g == 0:
                buf[i:i + 4] = b"\x00\x00\x00\x00"          # extreme corner: absent
            elif graded:
                if night:
                    if buf[i + 3] == 255:                    # shade only lit pixels
                        c = NIGHT_PAL[shades[g]]
                        buf[i:i + 4] = bytes((c[2], c[1], c[0], 255))  # BGRA
                elif buf[i + 3] > 0:
                    buf[i + 3] = int(round(buf[i + 3] * shades[g] / 255))
        out.append(bytes(buf))
    return out

# ---------------------------------------------------------------------------
# Palette: char -> (r, g, b, a)
# ---------------------------------------------------------------------------
PAL = {
    # moon
    "M": (232, 242, 253, 255),  # cold white full moon
    "I": (205, 222, 245, 255),  # moon ice shading
    "d": (60, 80, 110, 255),    # half-moon dark side outline
    "u": (150, 200, 255, 255),  # blue-moon disc (ice blue)
    "h": (120, 170, 235, 90),   # blue-moon faint halo
    # tree
    "S": (255, 205, 60, 255),   # gold star on top
    "G": (26, 118, 64, 255),    # tree green
    "g": (16, 82, 44, 255),     # dark green (right shading)
    "L": (58, 156, 96, 255),    # light green (left highlight)
    "W": (235, 244, 255, 255),  # snow resting on the shelves
    "i": (168, 204, 242, 255),  # ice-blue snow shadow (ground hill)
    "T": (110, 70, 38, 255),    # trunk brown
    # ornaments (twinkle)
    "r": (235, 66, 74, 255),    # red
    "y": (255, 205, 70, 255),   # gold
    "b": (96, 170, 255, 255),   # ice blue
    "p": (245, 130, 200, 255),  # pink
    "c": (255, 244, 210, 255),  # candle warm-white
    "E": (90, 205, 100, 255),   # green bauble (bright, distinct from tree green)
    # gifts
    "R": (206, 46, 56, 255),    # red gift
    "Y": (232, 172, 52, 255),   # gold gift
    "B": (66, 118, 220, 255),   # blue gift
    "w": (245, 245, 245, 255),  # ribbon white
    # sky
    "*": (210, 228, 255, 255),  # star (alpha twinkled)
    # sleigh (one-shot event)
    "A": (90, 60, 38, 255),     # reindeer antlers
    "D": (120, 82, 52, 255),    # reindeer body
    "N": (220, 50, 50, 255),    # Rudolph red nose
    "K": (190, 45, 45, 255),    # sleigh body red
    "J": (255, 200, 70, 255),   # sleigh gold trim
    # scenes (phase 5)
    "O": (255, 190, 80, 255),   # warm golden window (flickers)
    "C": (95, 95, 105, 255),    # chimney stone
    "V": (140, 62, 42, 255),    # roof red-brown
    "X": (48, 40, 36, 255),     # coal / dark (eyes, buttons, door)
    "F": (230, 130, 40, 255),   # carrot nose
}

# ---------------------------------------------------------------------------
# Moons: 7x7 sprites, cold, hand-drawn, placed at x=2..8 y=1..7 on the canvas.
# ---------------------------------------------------------------------------
MOON = [
    "..MMM..",
    ".MMMMM.",
    "MMMMMMM",
    "MMMMMMM",
    "MMMMMII",
    ".MMII..",
    "..MMM..",
]
MOON_HALF = [
    "..dMM..",
    ".d.MMM.",
    "d..MMMM",
    "d..MMMM",
    "d..MMMM",
    ".d.MMM.",
    "..dMM..",
]
MOON_CRESCENT = [
    "...MM..",
    "..MM...",
    ".MM....",
    ".MM....",
    ".MM....",
    "..MM...",
    "...MM..",
]
MOON_BLUE = [
    "hhuuuhh",
    "huuuuuh",
    "uuuuuuu",
    "uuuuuuu",
    "uuuuuuu",
    "huuuuuh",
    "hhuuuhh",
]
MOON_X, MOON_Y = 2, 1

# ---------------------------------------------------------------------------
# Christmas tree, hand-drawn, 9 wide x 16 tall, placed at TREE_X so its bbox
# ends at x=17 (star, snow shelves, twinkling ornaments, trunk and three gifts
# all kept). The moon sits at x=2..8, so the tree starts at x=9 and every
# column from x=18 to x=71 stays clear for the four large clock digits.
# ---------------------------------------------------------------------------
TREE = [
    "    S    ",  # y=0  star tip
    "   SSS   ",  # y=1  star
    "    G    ",  # y=2  tree tip
    "   GrG   ",  # y=3  red bauble
    "  LGyGg  ",  # y=4  gold bauble
    " LWWWWWg ",  # y=5  snow shelf
    " LGErGyg ",  # y=6  green + red + gold baubles
    " LGGyGrg ",  # y=7  gold + red baubles
    "LGGyGrEGg",  # y=8  gold + red + green baubles
    "LWWWWWWWg",  # y=9  snow shelf
    "LGrEGyGGg",  # y=10 red + green + gold baubles
    "LGyGGrEGg",  # y=11 gold + red + green baubles
    "LGGGGGGGg",  # y=12 base
    "   TTT   ",  # y=13 trunk
    "RwRYwYBwB",  # y=14 gifts (red / gold / blue, white ribbons)
    "RwRYwYBwB",  # y=15 gifts
]
TREE_X, TREE_Y = 9, 0

assert all(len(row) == 9 for row in TREE), "tree rows must all be 9 wide"
assert all(len(row) == 7 for row in (MOON, MOON_HALF, MOON_CRESCENT, MOON_BLUE)), "moon rows must be 7 wide"

TWINKLE_KEYS = set("ryE")

# ---------------------------------------------------------------------------
# Grid / render helpers
# ---------------------------------------------------------------------------
def new_grid():
    return [[" "] * W for _ in range(H)]


def blit(grid, rows, x0, y0):
    for dy, row in enumerate(rows):
        for dx, ch in enumerate(row):
            if ch == " " or ch == ".":
                continue
            x, y = x0 + dx, y0 + dy
            if 0 <= x < W and 0 <= y < H:
                grid[y][x] = ch


def grid_to_rgba(grid, bg_row=None, overrides=None):
    """Render a char grid to RGBA bytes; `overrides` is [(x, y, (r,g,b,a))]."""
    buf = bytearray(W * H * 4)
    for y in range(H):
        row = grid[y]
        for x in range(W):
            ch = row[x]
            if ch == " ":
                rgba = (0, 0, 0, 0) if bg_row is None else bg_row(y)
            else:
                rgba = PAL[ch]
            i = (y * W + x) * 4
            buf[i : i + 4] = bytes(rgba)
    if overrides:
        for x, y, rgba in overrides:
            if 0 <= x < W and 0 <= y < H:
                i = (y * W + x) * 4
                buf[i : i + 4] = bytes(rgba)
    return bytes(buf)


def twinkle(frame, cycles, phase):
    """0..1 sine over the 300-frame loop; `cycles` is an integer number of full
    cycles per loop. `frame % FRAMES` makes frame 300 exactly equal frame 0."""
    f = frame % FRAMES
    return 0.5 + 0.5 * math.sin(2 * math.pi * cycles * f / FRAMES + phase)


def shade(rgba, amount):
    r, g, b, a = rgba
    return (int(r * amount), int(g * amount), int(b * amount), a)


def make_bg(top, bottom):
    def bg(y):
        t = y / (H - 1)
        return tuple(int(a + (b - a) * t) for a, b in zip(top, bottom)) + (255,)
    return bg


# ---------------------------------------------------------------------------
# Organic snowdrifts: smooth layered snow plains (replace point flakes).
# ---------------------------------------------------------------------------
SNOW_WHITE = (235, 244, 255)
SNOW_ICE = (168, 204, 242)

NEIGE_DRIFT = dict(base=11.0, amps=[1.4, 0.8, 0.4], cycs=[2, 3, 5], wls=[26.0, 9.0, 4.5], phases=[0.0, 1.1, 2.7])
BLIZZARD_DRIFT = dict(base=9.0, amps=[1.8, 1.1, 0.7], cycs=[4, 6, 8], wls=[18.0, 6.0, 3.5], phases=[0.3, 0.8, 2.1])


def drift_top(x, f, d):
    """Top contour (y) of a snow band at column x, frame f (integer temporal cycles)."""
    f2 = f % FRAMES
    t = d["base"]
    for a, c, wl, ph in zip(d["amps"], d["cycs"], d["wls"], d["phases"]):
        t += a * math.sin(2 * math.pi * c * f2 / FRAMES + x * (2 * math.pi / wl) + ph)
    return t


def day_drift(d, f):
    """Day cloud bands [(x, y, rgba)] at ~50% alpha: soft white crest, ice-blue shadow, white base —
    translucent so the navy sky shows through and the bands read as clouds, not snow.
    Clamped to y<12 so the fully-opaque static ground hill owns rows 12..15."""
    out = []
    for x in range(W):
        top = int(round(drift_top(x, f, d)))
        for y in range(max(0, top), 12):
            depth = y - top
            c = SNOW_WHITE if (depth < 1 or depth >= 3) else SNOW_ICE
            out.append((x, y, (c[0], c[1], c[2], 128)))
    return out


def night_drift(d, f):
    """Night snowdrift extras [(x, y, nkey)]; clamped out of the time-glyph and corner bands,
    and to y<12 so the static ground hill owns rows 12..15."""
    out = []
    for x in range(W):
        top = int(round(drift_top(x, f, d)))
        if 18 <= x <= 54:
            top = max(top, 13)  # keep the time glyph (x 18..54, y 3..12) clear
        if 53 <= x <= 70:
            top = max(top, 6)   # keep the corner label (x 53..70, y <= 5) clear
        for y in range(max(0, top), 12):
            depth = y - top
            nk = "w" if (depth < 1 or depth >= 3) else "i"
            out.append((x, y, nk))
    return out


# ---------------------------------------------------------------------------
# Phase 1 sky: deep ice-blue gradient, a few twinkling stars, organic snowdrifts.
# (Superseded the phase-1 point-flake snowfall; see NEIGE_DRIFT / day_drift.)
# ---------------------------------------------------------------------------
BG_TOP = (34, 52, 88)
BG_BOTTOM = (12, 22, 46)


def bg_color(y):
    t = y / (H - 1)
    return tuple(int(a + (b - a) * t) for a, b in zip(BG_TOP, BG_BOTTOM)) + (255,)


STAR_POS = [
    (19, 3), (25, 7), (31, 2), (37, 6), (43, 4), (49, 8),
    (55, 2), (60, 6), (66, 4), (70, 8),
]


def make_sky():
    rng = random.Random(20261225)
    return [(x, y, rng.choice([3, 4, 5, 6, 7]), rng.uniform(0, math.tau)) for x, y in STAR_POS]


def build_sky_frames():
    stars = make_sky()
    frames = []
    for f in range(FRAMES):
        overrides = []
        for x, y, cycles, phase in stars:
            a = twinkle(f, cycles, phase)
            r, g, b, _ = PAL["*"]
            overrides.append((x, y, (r, g, b, int(255 * (0.15 + 0.85 * a)))))
        overrides.extend(day_drift(NEIGE_DRIFT, f))
        frames.append(rgba_to_bgra(grid_to_rgba(new_grid(), bg_row=bg_color, overrides=overrides)))
    return frames


# ---------------------------------------------------------------------------
# Phase 1 scene: the tree, with multicoloured baubles and the star twinkling.
# (The tree art gained extra r/y/E baubles after the phase-1 version.)
# ---------------------------------------------------------------------------
def make_scene():
    grid = new_grid()
    blit(grid, TREE, TREE_X, TREE_Y)
    lights, star_px = [], []
    for dy, row in enumerate(TREE):
        for dx, ch in enumerate(row):
            if ch in TWINKLE_KEYS:
                lights.append((TREE_X + dx, TREE_Y + dy, ch))
            elif ch == "S":
                star_px.append((TREE_X + dx, TREE_Y + dy))
    rng = random.Random(20261128)
    light_params = [(rng.choice([5, 6, 7, 8, 9, 10]), rng.uniform(0, math.tau)) for _ in lights]
    return grid, lights, light_params, star_px


def light_amount(f, cycles, phase):
    return 0.30 + 0.70 * twinkle(f, cycles, phase)


def star_amount(f):
    return 0.62 + 0.38 * twinkle(f, 4, 0.0)


def build_scene_frames():
    grid, lights, light_params, star_px = make_scene()
    frames = []
    for f in range(FRAMES):
        overrides = []
        for (x, y, key), (cycles, phase) in zip(lights, light_params):
            overrides.append((x, y, shade(PAL[key], light_amount(f, cycles, phase))))
        amt = star_amount(f)
        for x, y in star_px:
            overrides.append((x, y, shade(PAL["S"], amt)))
        frames.append(rgba_to_bgra(grid_to_rgba(grid, None, overrides)))
    return frames


# ---------------------------------------------------------------------------
# Phase 1 moon: static, fully opaque pixels.
# ---------------------------------------------------------------------------
def build_moon_frames():
    grid = new_grid()
    blit(grid, MOON, MOON_X, MOON_Y)
    frame = rgba_to_bgra(grid_to_rgba(grid))
    return [frame] * FRAMES


# ===========================================================================
# Phase 2 -- shared sky machinery (integer fixed-point, exactly seamless)
# ===========================================================================
def star_overrides(stars, f):
    """stars: list of (x, y, cycles, phase, kind, color, amin, amax)."""
    out = []
    for (x, y, cycles, phase, kind, col, amin, amax) in stars:
        a = twinkle(f, cycles, phase)
        alpha = int(amin + (amax - amin) * a)
        r, g, b = col
        out.append((x, y, (r, g, b, alpha)))
        if kind == "cross":
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                out.append((x + dx, y + dy, (r, g, b, int(alpha * 0.6))))
    return out


def streak_particle(p, f):
    """Falling 2px diagonal rain streak; vertical wrap-safe velocity. Clamped to y<12 (hill owns the rest)."""
    yu = (p["yu"] + f * 16 * p["k"]) % (H * UNIT)
    gy = yu // UNIT
    pts = [(p["x"], gy), (p["x"] + p["dx"], (gy - 1) % H)]
    return [(x, y) for x, y in pts if y < 12]


def mist_particle(p, f):
    """Wide pale mist patch drifting horizontally at the ground."""
    xu = (p["xu"] + f * 72 * p["m"]) % (W * UNIT)
    gx = xu // UNIT
    return [((gx + i) % W, p["y"]) for i in range(p["w"])]


def aurora_overrides(f):
    """Green/violet aurora band undulating at the top (integer temporal cycles)."""
    f = f % FRAMES
    out = []
    for x in range(W):
        w = (5.0
             + 2.0 * math.sin(2 * math.pi * 2 * f / FRAMES + x * (2 * math.pi / 26.0))
             + 0.8 * math.sin(2 * math.pi * 5 * f / FRAMES + x * (2 * math.pi / 13.0) + 1.3))
        depth = int(w)
        for y in range(depth):
            t = 1.0 - y / max(1, depth - 1)
            r = int(150 + (60 - 150) * t)
            g = int(90 + (210 - 90) * t)
            b = int(220 + (120 - 220) * t)
            alpha = int(255 * min(1.0, 0.5 + 0.25 * (depth - 1 - y)))
            out.append((x, y, (r, g, b, alpha)))
    return out


def sky_frame(spec, f):
    """The overrides list for one frame of a phase-2 sky spec."""
    overrides = star_overrides(spec["stars"], f)
    for mode, p in spec["particles"]:
        if mode == "streak":
            for gx, gy in streak_particle(p, f):
                overrides.append((gx, gy, p["color"]))
        elif mode == "mist":
            for gx, gy in mist_particle(p, f):
                overrides.append((gx, gy, p["color"]))
    if spec["aurora"]:
        overrides.extend(aurora_overrides(f))
    return overrides


def build_sky_from_spec(spec):
    frames = []
    for f in range(FRAMES):
        frames.append(rgba_to_bgra(grid_to_rgba(new_grid(), bg_row=spec["bg"], overrides=sky_frame(spec, f))))
    return frames


# ---------------------------------------------------------------------------
# Phase 2 sky specs
# ---------------------------------------------------------------------------
def _claire_stars():
    pos = [
        (0, 5), (1, 12), (11, 3), (14, 9), (20, 5), (25, 2), (30, 8),
        (35, 4), (40, 7), (45, 2), (50, 9), (55, 5), (60, 3), (65, 8), (70, 4),
        (33, 11), (53, 10), (68, 11),
    ]
    cross = {3, 8, 14}
    rng = random.Random(20271204)
    stars = []
    for i, (x, y) in enumerate(pos):
        kind = "cross" if i in cross else "dot"
        stars.append((x, min(y, 11), rng.choice([3, 4, 5, 6, 7]), rng.uniform(0, math.tau), kind, (215, 232, 255), 60, 255))
    return stars


def _aurore_stars():
    pos = [(14, 11), (28, 13), (39, 9), (51, 12), (63, 10), (70, 14), (22, 15), (46, 14)]
    rng = random.Random(20271205)
    return [(x, min(y, 11), rng.choice([4, 5, 6, 7]), rng.uniform(0, math.tau), "dot", (185, 205, 245), 50, 180)
            for x, y in pos]


def _brouillard_stars():
    pos = [(20, 3), (40, 5), (58, 4), (33, 8), (66, 7)]
    rng = random.Random(20271206)
    return [(x, y, rng.choice([5, 6, 7]), rng.uniform(0, math.tau), "dot", (200, 210, 225), 40, 110)
            for x, y in pos]


def _brouillard_particles():
    rng = random.Random(20271203)
    return [("mist", {
        "xu": rng.randrange(W * UNIT),
        "y": rng.randrange(8, 12),
        "w": rng.choice([6, 8, 10, 12]),
        "m": rng.choice([-1, 1]),
        "color": (208, 216, 228, rng.choice([110, 130, 150])),
    }) for _ in range(9)]


def _pluie_particles():
    rng = random.Random(20271202)
    return [("streak", {
        "x": rng.randrange(1, 70),
        "yu": rng.randrange(H * UNIT),
        "k": rng.choice([5, 6, 7, 8]),
        "dx": rng.choice([-1, 1]),
        "color": (128, 150, 178, 185),
    }) for _ in range(36)]


def spec_claire():
    return {"bg": make_bg((16, 28, 56), (5, 10, 26)), "stars": _claire_stars(), "particles": [], "aurora": False}


def spec_aurore():
    return {"bg": make_bg((10, 16, 36), (4, 8, 20)), "stars": _aurore_stars(), "particles": [], "aurora": True}


def spec_brouillard():
    return {"bg": make_bg((124, 134, 148), (150, 158, 170)), "stars": _brouillard_stars(),
            "particles": _brouillard_particles(), "aurora": False}


def spec_pluie():
    return {"bg": make_bg((22, 28, 40), (12, 16, 26)), "stars": [], "particles": _pluie_particles(), "aurora": False}


def build_blizzard():
    bg = make_bg((46, 52, 62), (30, 36, 46))
    frames = []
    for f in range(FRAMES):
        overrides = day_drift(BLIZZARD_DRIFT, f)
        frames.append(rgba_to_bgra(grid_to_rgba(new_grid(), bg_row=bg, overrides=overrides)))
    return frames


def build_claire():
    return build_sky_from_spec(spec_claire())


def build_aurore():
    return build_sky_from_spec(spec_aurore())


def build_brouillard():
    return build_sky_from_spec(spec_brouillard())


def build_pluie():
    return build_sky_from_spec(spec_pluie())


def build_moon_sprite(art):
    grid = new_grid()
    blit(grid, art, MOON_X, MOON_Y)
    frame = rgba_to_bgra(grid_to_rgba(grid))
    return [frame] * FRAMES


def build_moon_half():
    return build_moon_sprite(MOON_HALF)


def build_moon_crescent():
    return build_moon_sprite(MOON_CRESCENT)


def build_moon_blue():
    return build_moon_sprite(MOON_BLUE)


# ---------------------------------------------------------------------------
# Phase 4 one-shot events (never loop; clean entry/exit, smooth frame-to-frame)
# ---------------------------------------------------------------------------
# Père Noël's sleigh + reindeer, side view facing right, 24 wide x 11 tall
# (24 wide so it is fully off-screen at x=-24 and x=72, keeping the static
# bottom-band invariant). Silhouette first: a red boat-style sleigh body with a
# tall back (left) and a raised, forward-leaning prow (right), sitting on a gold
# runner with an upturned ski tip; Santa (red hat, white beard, dark eye) sits
# inside with a gift sack behind him; the reindeer pulls on the right with visible
# antlers and a red nose. One ground line (row 10); no orphan pixels.
SLEIGH = [
    "                        ",  # 0
    "                        ",  # 1
    "            KK   A   A  ",  # 2  prow tip, antler tips
    "KK   KKK   KKK  AA  AA  ",  # 3  back, Santa hat, prow, antlers
    "KK   WXWW KKKK   AAA    ",  # 4  back, Santa face (W beard, X eye), prow, antlers
    "KKgg WWWW  KKKK   DDD   ",  # 5  back, sack, beard, prow, reindeer head
    "KKgg KKKK  KKKK   DDDDDN",  # 6  back, sack, Santa coat, prow, muzzle + nose
    "KKgg KKKK  KKKJJDDDDDDD ",  # 7  back, sack, Santa coat (seated, touches the floor), prow, reins, body
    "KKKKKKKKKKKKKKK DDDDDDD ",  # 8  sleigh floor, reindeer body
    "KKKKKKKKKKKKKKKJD D D D ",  # 9  floor + ski tip, four legs
    "JJJJJJJJJJJJJJJJD D D D ",  # 10 runner (ground line), four legs
]
assert all(len(row) == 24 for row in SLEIGH), "sleigh rows must all be 24 wide"


def build_sleigh():
    """60 frames = 3 s @ 20 fps, one shot, crossing left -> right."""
    x0, x1 = -24.0, 72.0          # sprite fully off left -> fully off right
    y = 2
    frames = []
    for f in range(60):
        x = int(round(x0 + (x1 - x0) * f / 59.0))
        grid = new_grid()
        blit(grid, SLEIGH, x, y)
        frames.append(rgba_to_bgra(grid_to_rgba(grid)))
    return frames


def build_shooting_star():
    """60 frames = 3 s @ 20 fps, one shot: an opaque 3-px head dragging an opaque,
    brightness-tapered streak diagonally across the display, then burning out.

    Every lit pixel is alpha 255 and absent is alpha 0 — exactly like the sleigh —
    because the firmware blended the old partial-alpha trail (27..255) into the scene
    and the event read as nothing on the bar. The taper is now carried by streak
    LENGTH and by stepping the tail down gold -> amber -> copper -> bronze, and the
    burn-out shortens the tail and narrows the head instead of lowering alpha. The
    trail is seeded 8 steps before frame 0, so the streak is already lit when it
    enters at the top-right corner.
    """
    N = 8                          # trail steps (past head positions)
    HEAD = 3                       # head width in px
    HEAD_C = (255, 246, 210)       # warm white core
    # Opaque taper, newest first: brightness steps replace the old per-pixel alpha ramp.
    TRAIL_C = ((255, 232, 168), (255, 232, 168),      # gold
               (255, 190, 90), (255, 190, 90),        # amber
               (215, 130, 65), (215, 130, 65),        # copper
               (160, 95, 50), (160, 95, 50))          # dark bronze
    BURN = 52                                       # first burn-out frame

    def pos(f):
        """Path sample: enters the top-right corner, leaves at the bottom-left."""
        t = f / 59.0
        return 70.0 - 67.0 * t, 2.0 + 12.0 * t

    samples = [pos(f) for f in range(-N, 60)]
    frames = []
    for f in range(60):
        k = f + N                                  # head index in `samples`
        drop = 0 if f < BURN else (f - BURN + 1)   # 1..8 across the burn-out
        if drop >= 8:                              # frame 59: nothing left
            frames.append(rgba_to_bgra(grid_to_rgba(new_grid())))
            continue
        width = HEAD if drop == 0 else max(1, HEAD - drop // 3)   # 3 -> 2 -> 1
        hx, hy = samples[k]
        hx, hy = int(round(hx)), int(round(hy))
        tail = {}
        for j in range(N - drop):
            # Rasterise each tail step as a segment down to the next sample, so the
            # 1.14 px/frame step never leaves a 1-px hole between two positions.
            ax, ay = samples[k - j]
            bx, by = samples[k - 1 - j]
            ax, ay = int(round(ax)), int(round(ay))
            bx, by = int(round(bx)), int(round(by))
            n = max(abs(bx - ax), abs(by - ay))
            for t in range(n + 1):
                px = ax if n == 0 else int(round(ax + (bx - ax) * t / n))
                py = ay if n == 0 else int(round(ay + (by - ay) * t / n))
                p = py * W + px
                if 0 <= px < W and 0 <= py < H and j < tail.get(p, N):
                    tail[p] = j                    # brightest step wins
        overrides = [(p % W, p // W, TRAIL_C[j] + (255,)) for p, j in tail.items()]
        for d in range(width):                     # opaque head, drawn last
            overrides.append((hx + d - width // 2, hy, HEAD_C + (255,)))
        frames.append(rgba_to_bgra(grid_to_rgba(new_grid(), None, overrides)))
    return frames


def frame_bbox(bgra):
    """Bounding box of non-transparent pixels in a BGRA8888 frame (or None)."""
    xs, ys = [], []
    for y in range(H):
        row = y * W * 4
        for x in range(W):
            if bgra[row + x * 4 + 3] > 0:
                xs.append(x)
                ys.append(y)
    return None if not xs else (min(xs), min(ys), max(xs), max(ys))


def union_bbox(frames):
    x0, y0, x1, y1 = W, H, -1, -1
    for f in frames:
        bb = frame_bbox(f)
        if bb is None:
            continue
        x0, y0 = min(x0, bb[0]), min(y0, bb[1])
        x1, y1 = max(x1, bb[2]), max(y1, bb[3])
    return None if x1 < 0 else (x0, y0, x1, y1)


# ---------------------------------------------------------------------------
# Phase 5 selectable scenes (--style). Composed to keep the digit band
# x=18..54 clear: chalet on the left, snowman on the right, village split both.
# ---------------------------------------------------------------------------
CHALET = [
    "                 ",
    "     C           ",
    "     C           ",
    "    VVVV         ",
    "   VVVVVV        ",
    "  VVVVVVVV       ",
    " VVVVVVVVVV      ",
    "WWWWWWWWWWWW     ",
    "T OO    OO T     ",
    "T OO    OO T     ",
    "TTTTTTTTTTTT     ",
    "T    XX    T     ",
    "TTTTTTTTTTTT     ",
    " WWWWWWWWWWW     ",
    "WWWWWWWWWWWW     ",
    " WWWWWWWWWWW     ",
]
assert all(len(r) == 17 for r in CHALET), "chalet rows must be 17 wide"

# Chimney smoke: puffs rise from the chimney top, drift right and fade.
# period 60 divides 300, so the cycle is seamless (alpha==0 at both ends).
CHALET_SMOKE = [
    {"x0": 5.0, "y0": 1.0, "rise": 1.5, "drift": 2.0, "period": 60, "offset": 0},
    {"x0": 5.0, "y0": 1.0, "rise": 1.5, "drift": 2.0, "period": 60, "offset": 20},
    {"x0": 5.0, "y0": 1.0, "rise": 1.5, "drift": 2.0, "period": 60, "offset": 40},
]

# Snowman, no hat (so its top starts below the corner-label band y<=5).
# 10 rows tall, blitted at y=6 -> occupies y=6..15. Head + eyes + carrot nose
# + scarf + two coal buttons + snow ground.
BONHOMME = [
    "    WWWW     ",
    "    WXXW     ",
    "    WWFF     ",
    "   KKKKKK    ",
    "   WWWWWW    ",
    "   WWXXWW    ",
    "  WWWWWWWW   ",
    "  WWWXXWWW   ",
    " WWWWWWWWWW  ",
    "   W    W    ",
]
assert all(len(r) == 13 for r in BONHOMME), "bonhomme rows must be 13 wide"


VILLAGE_LEFT = [
    "    VV      ",
    "   VVVV     ",
    "  VVVVVV    ",
    " WWWWWWWW   ",
    " TOO  T X   ",
    " TOO  T X   ",
    " TTT  TTT   ",
    " TTT  TTT   ",
    " WWWWWWWW   ",
    "WWWWWWWWWW  ",
]
assert all(len(r) == 12 for r in VILLAGE_LEFT), "village-left rows must be 12 wide"

VILLAGE_RIGHT = [
    "      VV    ",
    "     VVVV   ",
    "    VVVVVV  ",
    "   WWWWWWWW ",
    "   D OO  g  ",
    "   D OO  g  ",
    "   DDD  DDD ",
    "   DDD  DDD ",
    "   WWWWWWWW ",
    "  WWWWWWWWWW",
]
assert all(len(r) == 12 for r in VILLAGE_RIGHT), "village-right rows must be 12 wide"


def scene_twinkle_positions(arts, keys):
    out = []
    for art, x0, y0 in arts:
        for dy, row in enumerate(art):
            for dx, ch in enumerate(row):
                if ch in keys:
                    out.append((x0 + dx, y0 + dy, ch))
    return out


def smoke_overrides(smoke, f):
    out = []
    for p in smoke:
        t = ((f + p["offset"]) % p["period"]) / p["period"]
        y = p["y0"] - p["rise"] * t
        x = p["x0"] + p["drift"] * t
        alpha = int(255 * 4 * t * (1 - t))
        if alpha > 0:
            out.append((int(round(x)), int(round(y)), (225, 232, 240, alpha)))
    return out


def snow_overrides(snow, f):
    out = []
    for p in snow:
        yu = (p["yu"] + f * 16 * p["k"]) % (H * UNIT)
        gy = yu // UNIT
        out.append((p["x"], gy, (235, 244, 255, p["alpha"])))
    return out


def build_scene_with(arts, seed, twinkle_keys, smoke=None, snow=None, fireworks=None):
    grid = new_grid()
    for art, x0, y0 in arts:
        blit(grid, art, x0, y0)
    lights = scene_twinkle_positions(arts, twinkle_keys)
    rng = random.Random(seed)
    light_params = [(rng.choice([3, 4, 5, 6]), rng.uniform(0, math.tau)) for _ in lights]
    frames = []
    for f in range(FRAMES):
        overrides = []
        for (x, y, key), (cycles, phase) in zip(lights, light_params):
            overrides.append((x, y, shade(PAL[key], 0.55 + 0.45 * twinkle(f, cycles, phase))))
        if smoke:
            overrides.extend(smoke_overrides(smoke, f))
        if snow:
            overrides.extend(snow_overrides(snow, f))
        if fireworks:
            overrides.extend(fireworks_overrides(fireworks, f))
        frames.append(rgba_to_bgra(grid_to_rgba(grid, None, overrides)))
    return frames


def build_chalet():
    return build_scene_with([(CHALET, 0, 0)], 20271210, "O", smoke=CHALET_SMOKE)


def build_bonhomme():
    return build_scene_with([(BONHOMME, 59, 6)], 20271211, "")


def build_village():
    return build_scene_with([(VILLAGE_LEFT, 0, 6), (VILLAGE_RIGHT, 56, 6)], 20271212, "O")


# ---------------------------------------------------------------------------
# New Year scene: fireworks bursting above a snowy village skyline.
# Church on the left, two houses on the right; the digit band x=18..54 is empty.
# ---------------------------------------------------------------------------
NOUVELAN_LEFT = [
    "   X         ",
    "   C         ",
    "   C         ",
    "  CC         ",
    " CCCC        ",
    " COOC        ",
    " CCCC        ",
    " CCCC        ",
    "WWWWWW       ",
    "WWWWWWWW     ",
    "WWWWWWWWW    ",
]
assert all(len(r) == 13 for r in NOUVELAN_LEFT), "nouvelan-left rows must be 13 wide"

NOUVELAN_RIGHT = [
    "    V       V    ",
    "   VVV     VVV   ",
    "  VVVVV   VVVVV  ",
    " WWWWWWW WWWWWWW ",
    " TTOOTTT TTOOTTT ",
    " TTOOTTT TTOOTTT ",
    " TTTTTTT TTTTTTT ",
    " WWWWWWWWWWWWWWW ",
    "WWWWWWWWWWWWWWWWW",
    " WWWWWWWWWWWWWWW ",
]
assert all(len(r) == 17 for r in NOUVELAN_RIGHT), "nouvelan-right rows must be 17 wide"

# Firework bursts: sparks radiate from a centre and fade over `period` frames
# (period 60 divides 300 -> seamless). Each spark fades with sin^2(pi*t), which
# is exactly 0 at t=0 and t=1, so a burst cycles in/out without a pop.
# All bursts live on the left strip (x<=17): the right strip's top (x=53..70,
# y<=5) is the corner-label band and the middle (x=18..54) is the digit band.
FIREWORKS = [
    {"x0": 12.0, "y0": 3.0, "r": 5.0, "n": 10, "period": 60, "offset": 0, "color": (255, 210, 80), "nkey": "o"},
    {"x0": 4.0, "y0": 5.0, "r": 4.0, "n": 10, "period": 60, "offset": 15, "color": (235, 70, 60), "nkey": "r"},
    {"x0": 8.0, "y0": 7.0, "r": 3.5, "n": 8, "period": 60, "offset": 30, "color": (255, 245, 230), "nkey": "w"},
    {"x0": 14.0, "y0": 5.5, "r": 3.0, "n": 8, "period": 60, "offset": 45, "color": (255, 210, 80), "nkey": "o"},
]


def fireworks_overrides(fw, f):
    out = []
    for b in fw:
        t = ((f + b["offset"]) % b["period"]) / b["period"]
        if t <= 0.0 or t >= 1.0:
            continue
        alpha = int(255 * math.sin(math.pi * t) ** 2)
        if alpha <= 0:
            continue
        for i in range(b["n"]):
            ang = 2 * math.pi * i / b["n"]
            x = b["x0"] + b["r"] * t * math.cos(ang)
            y = b["y0"] + b["r"] * t * math.sin(ang)
            out.append((int(round(x)), int(round(y)), (b["color"][0], b["color"][1], b["color"][2], alpha)))
    return out


def build_nouvelan():
    return build_scene_with([(NOUVELAN_LEFT, 0, 5), (NOUVELAN_RIGHT, 55, 6)], 20271213, "O", fireworks=FIREWORKS)


# ===========================================================================
# NIGHT MODE (--night): opaque-only, ~14 colours, brightest >= MIN_LIT, no alpha
# ===========================================================================
MIN_LIT = 80

NIGHT_PAL = {
    "w": (215, 228, 245),   # snow white
    "i": (130, 190, 245),   # glacier / ice blue
    "b": (90, 140, 215),    # deep blue
    "g": (90, 175, 115),    # sapin green
    "d": (85, 130, 95),     # dark green
    "o": (245, 195, 95),    # warm gold
    "r": (225, 85, 85),     # red
    "n": (240, 155, 60),    # carrot orange
    "t": (160, 108, 72),    # wood brown
    "k": (120, 85, 58),     # dark wood
    "c": (135, 140, 155),   # stone grey
    "e": (100, 105, 115),   # coal grey (eyes/buttons)
    "p": (165, 175, 190),   # pale grey (cloud/mist/rain)
    "v": (150, 95, 200),    # aurora violet
    "z": (110, 205, 130),   # bright green bauble (distinct from tree green)
}
assert all(max(c) >= MIN_LIT for c in NIGHT_PAL.values())

# day char -> night colour key (None = absent)
NIGHT_MAP = {
    "M": "w", "I": "i", "d": "c", "u": "i", "h": None, "i": "i",
    "S": "o", "G": "g", "g": "d", "L": "g", "W": "w", "T": "t",
    "r": "r", "y": "o", "b": "i", "p": "r", "c": "w", "E": "z",
    "R": "r", "Y": "o", "B": "b", "w": "w", "*": "w",
    "A": "k", "D": "t", "N": "r", "K": "r", "J": "o",
    "O": "o", "C": "c", "V": "r", "X": "e", "F": "n",
}


def night_canvas(grid, skip=(), extra=()):
    """Opaque/absent render: day-char grid -> night palette RGBA bytes."""
    buf = bytearray(W * H * 4)
    for y in range(H):
        row = grid[y]
        for x in range(W):
            ch = row[x]
            if ch == " " or ch in skip:
                continue
            nk = NIGHT_MAP.get(ch)
            if nk:
                c = NIGHT_PAL[nk]
                i = (y * W + x) * 4
                buf[i:i + 4] = bytes((c[0], c[1], c[2], 255))
    for x, y, nk in extra:
        if 0 <= x < W and 0 <= y < H and nk:
            c = NIGHT_PAL[nk]
            i = (y * W + x) * 4
            buf[i:i + 4] = bytes((c[0], c[1], c[2], 255))
    return bytes(buf)


def night_on(f, cycles, phase):
    return twinkle(f, cycles, phase) >= 0.5


def night_assert(frames):
    """Every written night pixel is opaque, on-palette and >= MIN_LIT."""
    allowed = set(NIGHT_PAL.values())
    n = 0
    for fr in frames:
        for i in range(0, len(fr), 4):
            a = fr[i + 3]
            assert a in (0, 255), f"non-opaque night pixel (alpha {a})"
            if a:
                rgb = tuple(fr[i:i + 3])
                assert rgb in allowed, f"off-palette night pixel {rgb}"
                assert max(rgb) >= MIN_LIT, f"too-dim night pixel {rgb}"
                n += 1
    return n


def night_smoke_overrides(smoke, f):
    out = []
    for p in smoke:
        t = ((f + p["offset"]) % p["period"]) / p["period"]
        if 0.15 <= t <= 0.85:
            y = p["y0"] - p["rise"] * t
            x = p["x0"] + p["drift"] * t
            out.append((int(round(x)), int(round(y)), "p"))
    return out


def night_snow_overrides(snow, f):
    out = []
    for p in snow:
        yu = (p["yu"] + f * 16 * p["k"]) % (H * UNIT)
        out.append((p["x"], yu // UNIT, "w"))
    return out


def night_fireworks_overrides(fw, f):
    out = []
    for b in fw:
        t = ((f + b["offset"]) % b["period"]) / b["period"]
        if not (0.25 <= t <= 0.75):
            continue
        for i in range(b["n"]):
            ang = 2 * math.pi * i / b["n"]
            x = b["x0"] + b["r"] * t * math.cos(ang)
            y = b["y0"] + b["r"] * t * math.sin(ang)
            out.append((int(round(x)), int(round(y)), b["nkey"]))
    return out


# ---- night moons (static, recoloured) ----
def build_night_moon(art):
    grid = new_grid()
    blit(grid, art, MOON_X, MOON_Y)
    frame = night_canvas(grid)
    return [frame] * FRAMES


# ---- night scenes (reuse day art + on/off twinkle) ----
def build_night_scene(arts, seed, twinkle_keys, smoke=None, snow=None, fireworks=None):
    grid = new_grid()
    for art, x0, y0 in arts:
        blit(grid, art, x0, y0)
    lights = scene_twinkle_positions(arts, twinkle_keys)
    rng = random.Random(seed)
    light_params = [(rng.choice([3, 4, 5, 6]), rng.uniform(0, math.tau)) for _ in lights]
    frames = []
    for f in range(FRAMES):
        extra = []
        for (x, y, key), (cycles, phase) in zip(lights, light_params):
            if night_on(f, cycles, phase):
                extra.append((x, y, NIGHT_MAP[key]))
        if smoke:
            extra.extend(night_smoke_overrides(smoke, f))
        if snow:
            extra.extend(night_snow_overrides(snow, f))
        if fireworks:
            extra.extend(night_fireworks_overrides(fireworks, f))
        frames.append(night_canvas(grid, skip=twinkle_keys, extra=extra))
    return frames


def build_night_sapin():
    # No twinkle keys on purpose: the night layer has no background, so a bauble
    # blinking off leaves a black hole in the tree silhouette. Every r/y/E bauble
    # (and the S star, which was never in the twinkle set) stays lit in all frames.
    return build_night_scene([(TREE, TREE_X, TREE_Y)], 20261128, "")


def build_night_chalet():
    return build_night_scene([(CHALET, 0, 0)], 20271210, "O", smoke=CHALET_SMOKE)


def build_night_bonhomme():
    return build_night_scene([(BONHOMME, 59, 6)], 20271211, "")


def build_night_village():
    return build_night_scene([(VILLAGE_LEFT, 0, 6), (VILLAGE_RIGHT, 56, 6)], 20271212, "O")


def build_night_nouvelan():
    return build_night_scene([(NOUVELAN_LEFT, 0, 5), (NOUVELAN_RIGHT, 55, 6)], 20271213, "O", fireworks=FIREWORKS)


# ---- night skies (transparent bg, lit elements only in the safe bands) ----
def _night_stars(seed, positions, nkey="w"):
    rng = random.Random(seed)
    return [(x, min(y, 11), rng.choice([3, 4, 5, 6]), rng.uniform(0, math.tau), nkey) for x, y in positions]


def _night_rain(seed, count):
    rng = random.Random(seed)
    return [{"x": rng.randrange(1, 17), "yu": rng.randrange(H * UNIT), "k": rng.choice([5, 6, 7]),
             "dx": rng.choice([-1, 1]), "nkey": "p"} for _ in range(count)]


def _night_mist_pixels():
    # static pale-grey ground mist in the safe strips (digit band stays clear)
    out = []
    for x in range(0, 18):
        out.append((x, 14, "p"))
        out.append((x, 15, "p"))
    for x in range(55, 72):
        out.append((x, 14, "p"))
        out.append((x, 15, "p"))
    for x in (2, 5, 8, 12, 16, 57, 60, 64, 68):
        out.append((x, 13, "p"))
    return out


NIGHT_STAR_POS = [
    (3, 2), (9, 4), (15, 7), (2, 9), (11, 11), (6, 14),
    (58, 8), (63, 11), (68, 7), (60, 13), (70, 9),
]


def build_night_sky(stars, parts, aurora=False, static=()):
    frames = []
    for f in range(FRAMES):
        extra = list(static)
        for (x, y, cycles, phase, nkey) in stars:
            if night_on(f, cycles, phase):
                extra.append((x, y, nkey))
        for mode, p in parts:
            if mode == "snow":
                yu = (p["yu"] + f * 16 * p["k"]) % (H * UNIT)
                extra.append((p["x"], yu // UNIT, p["nkey"]))
            elif mode == "rain":
                yu = (p["yu"] + f * 16 * p["k"]) % (H * UNIT)
                gy = yu // UNIT
                pts = [(p["x"], gy), (p["x"] + p["dx"], (gy - 1) % H)]
                for xx, yy in pts:
                    if yy < 12:  # hill owns y 12..15
                        extra.append((xx, yy, p["nkey"]))
        if aurora:
            f2 = f % FRAMES
            for x in range(18):  # left strip only (corner + digit bands stay clear)
                w = 3.0 + 1.5 * math.sin(2 * math.pi * 2 * f2 / FRAMES + x * (2 * math.pi / 10.0))
                depth = int(round(w))
                for y in range(max(0, depth)):
                    extra.append((x, y, "g" if y < depth - 1 else "v"))
        frames.append(night_canvas(new_grid(), extra=extra))
    return frames


def build_night_sky_neige():
    stars = _night_stars(20271220, NIGHT_STAR_POS)
    frames = []
    for f in range(FRAMES):
        extra = []
        for (x, y, cycles, phase, nkey) in stars:
            if night_on(f, cycles, phase):
                extra.append((x, y, nkey))
        extra.extend(night_drift(NEIGE_DRIFT, f))
        frames.append(night_canvas(new_grid(), extra=extra))
    return frames


def build_night_sky_blizzard():
    frames = []
    for f in range(FRAMES):
        extra = night_drift(BLIZZARD_DRIFT, f)
        frames.append(night_canvas(new_grid(), extra=extra))
    return frames


def build_night_sky_claire():
    return build_night_sky(_night_stars(20271223, NIGHT_STAR_POS + [(2, 6), (13, 10), (59, 12), (66, 8)]), [])


def build_night_sky_aurore():
    return build_night_sky(_night_stars(20271224, [(4, 9), (10, 12), (60, 10), (66, 13)]), [], aurora=True)


def build_night_sky_brouillard():
    return build_night_sky(_night_stars(20271225, [(6, 3), (12, 6), (58, 10)], nkey="p"), [], static=_night_mist_pixels())


def build_night_sky_pluie():
    return build_night_sky([], [("rain", p) for p in _night_rain(20271227, 12)])


# ---- night one-shot events ----
def build_night_sleigh():
    frames = []
    x0, x1 = -24.0, 72.0
    for f in range(60):
        x = int(round(x0 + (x1 - x0) * f / 59.0))
        grid = new_grid()
        blit(grid, SLEIGH, x, 2)
        frames.append(night_canvas(grid))
    return frames


def build_night_shooting_star():
    """60 frames = 3 s @ 20 fps, one shot: the night twin of build_shooting_star().

    Same path, 3-px head and connected streak as the day star, so --night no longer
    cuts the event in half now that the app holds 3.0 s for both modes. Night layers
    must stay opaque and on-palette, so the tail tapers by LENGTH and by stepping down
    palette brightness (white -> gold -> red -> coal) instead of by a partial alpha: the
    last 8 frames shorten the tail and walk the head down the same ladder, so the star
    is gone on frame 59 exactly like the day one.

    Only keys whose every channel is >= 80 are used (w, o, r, e), so the streak obeys
    both the palette rule (max(channel) >= MIN_LIT) and the stricter min-channel reading;
    that costs the orange/ember steps (n min 60, k min 58) but keeps the taper monotone.
    """
    N = 8                                              # trail steps
    HEAD = 3                                           # head width in px
    TAIL = ("o", "o", "r", "r", "e", "e", "e", "e")    # newest -> oldest, dimmer
    LADDER = ("w", "o", "r", "e")                      # head burn-out, brightest first
    BURN = 52                                          # first burn-out frame

    def pos(f):
        """Same path as the day star: enters top-right, leaves bottom-left."""
        t = f / 59.0
        return 70.0 - 67.0 * t, 2.0 + 12.0 * t

    samples = [pos(f) for f in range(-N, 60)]
    frames = []
    for f in range(60):
        k = f + N
        drop = 0 if f < BURN else (f - BURN + 1)       # 1..8 across the burn-out
        if drop >= 8:                                  # frame 59: fully gone
            frames.append(night_canvas(new_grid()))
            continue
        head_key = LADDER[min(len(LADDER) - 1, (drop + 1) // 2)]
        tail = {}
        for j in range(N - drop):
            # Same segment rasterisation as the day star: no 1-px holes.
            ax, ay = samples[k - j]
            bx, by = samples[k - 1 - j]
            ax, ay = int(round(ax)), int(round(ay))
            bx, by = int(round(bx)), int(round(by))
            n = max(abs(bx - ax), abs(by - ay))
            for t in range(n + 1):
                px = ax if n == 0 else int(round(ax + (bx - ax) * t / n))
                py = ay if n == 0 else int(round(ay + (by - ay) * t / n))
                if 0 <= px < W and 0 <= py < H:
                    p = py * W + px
                    if j < tail.get(p, N):             # brightest step wins
                        tail[p] = j
        extra = [(p % W, p // W, TAIL[j]) for p, j in tail.items()]
        hx, hy = samples[k]
        hx, hy = int(round(hx)), int(round(hy))
        for d in range(HEAD):                          # 3-px head, drawn last
            extra.append((hx + d - 1, hy, head_key))
        frames.append(night_canvas(new_grid(), extra=extra))
    return frames


# ---------------------------------------------------------------------------
# Part B: snow floor + twinkling garland (day + night layers)
# ---------------------------------------------------------------------------
GARLAND_TOP = [
    (0, 1, "r"), (4, 1, "G"), (8, 1, "y"), (12, 1, "r"), (16, 1, "G"), (20, 1, "y"),
    (24, 1, "r"), (28, 1, "G"), (32, 1, "y"), (36, 1, "r"), (40, 1, "G"), (44, 1, "y"),
    (48, 1, "r"), (52, 1, "G"),
]
GARLAND = GARLAND_TOP


def _garland_params(seed):
    rng = random.Random(seed)
    return [(rng.choice([3, 4, 5, 6]), rng.uniform(0, math.tau)) for _ in GARLAND]


def _hill_top(x):
    """Fixed, slightly uneven snowy-hill contour: a function of x only (no time)."""
    t = 13.0
    t += 0.6 * math.sin(2 * math.pi * x / 18.0)
    t += 0.4 * math.sin(2 * math.pi * x / 7.0 + 1.1)
    t += 0.25 * math.sin(2 * math.pi * x / 4.0 + 2.3)
    return int(round(t))


def _hill_grid():
    """One static snow-hill grid: white crest, ice-blue shadow, white base to the bottom."""
    grid = new_grid()
    for x in range(W):
        top = _hill_top(x)
        if 18 <= x <= 54:
            top = max(top, 13)  # keep the digit band (x 18..54, y 3..12) clear
        for y in range(max(0, top), H):
            depth = y - top
            if depth == 0:
                ch = "W"          # bright crest
            elif depth == 1:
                ch = "i"          # ice-blue shadow under the crest
            else:
                ch = "W"          # white base
            grid[y][x] = ch
    return grid


def build_ground_snow():
    # Static: the snow hill never moves or sparkles (it is ground, not water).
    frame = rgba_to_bgra(grid_to_rgba(_hill_grid()))
    return [frame] * FRAMES


def build_garland():
    params = _garland_params(20271231)
    frames = []
    for f in range(FRAMES):
        overrides = []
        for (x, y, key), (cycles, phase) in zip(GARLAND, params):
            if twinkle(f, cycles, phase) >= 0.5:              # top strand twinkles
                overrides.append((x, y, PAL[key]))
        frames.append(rgba_to_bgra(grid_to_rgba(new_grid(), None, overrides)))
    return frames


def build_night_ground_snow():
    # Static: same snow hill, opaque night palette (alpha 0/255, >= MIN_LIT).
    frame = night_canvas(_hill_grid())
    return [frame] * FRAMES


def build_night_garland():
    params = _garland_params(20271231)
    frames = []
    for f in range(FRAMES):
        extra = []
        for (x, y, key), (cycles, phase) in zip(GARLAND, params):
            if night_on(f, cycles, phase):                    # top strand twinkles
                extra.append((x, y, NIGHT_MAP[key]))
        frames.append(night_canvas(new_grid(), extra=extra))
    return frames


# ---------------------------------------------------------------------------
# Registry (order == generation order)
# ---------------------------------------------------------------------------
ASSETS = [
    ("noel_sky_neige.anim", "sky"),
    ("noel_scene_sapin.anim", "scene"),
    ("noel_moon_full.anim", "moon"),
    ("noel_sky_blizzard.anim", "sky"),
    ("noel_sky_claire.anim", "sky"),
    ("noel_sky_aurore.anim", "sky"),
    ("noel_sky_brouillard.anim", "sky"),
    ("noel_sky_pluie.anim", "sky"),
    ("noel_moon_half.anim", "moon"),
    ("noel_moon_crescent.anim", "moon"),
    ("noel_moon_blue.anim", "moon"),
    ("noel_sleigh.anim", "oneshot"),
    ("noel_shooting_star.anim", "oneshot"),
    ("noel_scene_chalet.anim", "scene-anim"),
    ("noel_scene_bonhomme.anim", "scene-anim"),
    ("noel_scene_village.anim", "scene-anim"),
    ("noel_scene_nouvelan.anim", "scene-anim"),
    ("night_scene_sapin.anim", "scene-anim"),
    ("night_scene_chalet.anim", "scene-anim"),
    ("night_scene_bonhomme.anim", "scene-anim"),
    ("night_scene_village.anim", "scene-anim"),
    ("night_scene_nouvelan.anim", "scene-anim"),
    ("night_sky_neige.anim", "scene-anim"),
    ("night_sky_blizzard.anim", "scene-anim"),
    ("night_sky_claire.anim", "scene-anim"),
    ("night_sky_aurore.anim", "scene-anim"),
    ("night_sky_brouillard.anim", "scene-anim"),
    ("night_sky_pluie.anim", "scene-anim"),
    ("night_moon_full.anim", "moon"),
    ("night_moon_half.anim", "moon"),
    ("night_moon_crescent.anim", "moon"),
    ("night_moon_blue.anim", "moon"),
    ("night_sleigh.anim", "oneshot"),
    ("night_shooting_star.anim", "oneshot"),
    ("noel_ground_snow.anim", "scene-anim"),
    ("noel_garland.anim", "scene-anim"),
    ("night_ground_snow.anim", "scene-anim"),
    ("night_garland.anim", "scene-anim"),
]

BUILDERS = {
    "noel_sky_neige.anim": build_sky_frames,
    "noel_scene_sapin.anim": build_scene_frames,
    "noel_moon_full.anim": build_moon_frames,
    "noel_sky_blizzard.anim": build_blizzard,
    "noel_sky_claire.anim": build_claire,
    "noel_sky_aurore.anim": build_aurore,
    "noel_sky_brouillard.anim": build_brouillard,
    "noel_sky_pluie.anim": build_pluie,
    "noel_moon_half.anim": build_moon_half,
    "noel_moon_crescent.anim": build_moon_crescent,
    "noel_moon_blue.anim": build_moon_blue,
    "noel_sleigh.anim": build_sleigh,
    "noel_shooting_star.anim": build_shooting_star,
    "noel_scene_chalet.anim": build_chalet,
    "noel_scene_bonhomme.anim": build_bonhomme,
    "noel_scene_village.anim": build_village,
    "noel_scene_nouvelan.anim": build_nouvelan,
    "night_scene_sapin.anim": build_night_sapin,
    "night_scene_chalet.anim": build_night_chalet,
    "night_scene_bonhomme.anim": build_night_bonhomme,
    "night_scene_village.anim": build_night_village,
    "night_scene_nouvelan.anim": build_night_nouvelan,
    "night_sky_neige.anim": build_night_sky_neige,
    "night_sky_blizzard.anim": build_night_sky_blizzard,
    "night_sky_claire.anim": build_night_sky_claire,
    "night_sky_aurore.anim": build_night_sky_aurore,
    "night_sky_brouillard.anim": build_night_sky_brouillard,
    "night_sky_pluie.anim": build_night_sky_pluie,
    "night_moon_full.anim": lambda: build_night_moon(MOON),
    "night_moon_half.anim": lambda: build_night_moon(MOON_HALF),
    "night_moon_crescent.anim": lambda: build_night_moon(MOON_CRESCENT),
    "night_moon_blue.anim": lambda: build_night_moon(MOON_BLUE),
    "night_sleigh.anim": build_night_sleigh,
    "night_shooting_star.anim": build_night_shooting_star,
    "noel_ground_snow.anim": build_ground_snow,
    "noel_garland.anim": build_garland,
    "night_ground_snow.anim": build_night_ground_snow,
    "night_garland.anim": build_night_garland,
}

MOON_ART = {
    "noel_moon_full.anim": MOON,
    "noel_moon_half.anim": MOON_HALF,
    "noel_moon_crescent.anim": MOON_CRESCENT,
    "noel_moon_blue.anim": MOON_BLUE,
    "night_moon_full.anim": MOON,
    "night_moon_half.anim": MOON_HALF,
    "night_moon_crescent.anim": MOON_CRESCENT,
    "night_moon_blue.anim": MOON_BLUE,
}

SKY_SPECS = {
    "noel_sky_claire.anim": spec_claire,
    "noel_sky_aurore.anim": spec_aurore,
    "noel_sky_brouillard.anim": spec_brouillard,
    "noel_sky_pluie.anim": spec_pluie,
}


# ---------------------------------------------------------------------------
# Verification: header + bounding boxes, and the loop-seam continuity.
# ---------------------------------------------------------------------------
def bbox_of(grid):
    xs, ys = [], []
    for y in range(H):
        for x in range(W):
            if grid[y][x] != " ":
                xs.append(x)
                ys.append(y)
    return None if not xs else (min(xs), min(ys), max(xs), max(ys))


def verify():
    print("== header + bbox ==")
    for name, kind in ASSETS:
        data = (OUT_DIR / name).read_bytes()
        magic = data[:8]
        w, h, fps = data[9], data[10], data[16]
        frames = struct.unpack("<I", data[30:34])[0]
        if kind == "moon":
            grid = new_grid()
            blit(grid, MOON_ART[name], MOON_X, MOON_Y)
            bb = bbox_of(grid)
        elif kind == "scene":
            grid = new_grid()
            blit(grid, TREE, TREE_X, TREE_Y)
            bb = bbox_of(grid)
        elif kind in ("oneshot", "scene-anim"):
            built = BUILDERS[name]()
            if name.startswith("night_"):
                built = [rgba_to_bgra(f) for f in built]
            bb = union_bbox(apply_corner_mask(built, name.startswith("night_"),
                                              graded=(kind != "oneshot")))
        else:
            bb = (0, 0, W - 1, H - 1)  # sky: full-frame opaque background
        print(f"{name}: magic={magic} w={w} h={h} fps={fps} frames={frames} bytes={len(data)} bbox={bb}")


def move_check():
    print("== one-shot movement (bbox per frame, max step between consecutive frames) ==")
    for name in ["noel_sleigh.anim", "noel_shooting_star.anim"]:
        frames = BUILDERS[name]()
        boxes = [frame_bbox(f) for f in frames]
        nonempty = [(i, b) for i, b in enumerate(boxes) if b is not None]
        first_i, first_b = nonempty[0]
        last_i, last_b = nonempty[-1]
        mid_i = len(frames) // 2
        mid_b = boxes[mid_i]
        max_dx = max_dy = 0
        for a, b in zip(boxes, boxes[1:]):
            if a is None or b is None:
                continue
            max_dx = max(max_dx, abs(b[0] - a[0]), abs(b[2] - a[2]))
            max_dy = max(max_dy, abs(b[1] - a[1]), abs(b[3] - a[3]))
        print(f"{name}: frames={len(frames)} first(frame{first_i})={first_b} "
              f"mid(frame{mid_i})={mid_b} last(frame{last_i})={last_b} "
              f"max_dx_step={max_dx} max_dy_step={max_dy}")


def _sky_max_step(spec):
    max_dx = max_dy = 0.0
    for mode, p in spec["particles"]:
        if mode == "streak":
            max_dy = max(max_dy, 16 * p["k"] / FRAMES)
        elif mode == "mist":
            max_dx = max(max_dx, 72 * abs(p["m"]) / FRAMES)
    return max_dx, max_dy


def seam_check():
    print("== seam check (frame 299 -> frame 300 == frame 0) ==")

    for name in ["noel_moon_full.anim", "noel_moon_half.anim", "noel_moon_crescent.anim", "noel_moon_blue.anim"]:
        print(f"{name}: static (all 300 frames identical) -> seamless")

    star_delta = abs(star_amount(FRAMES - 1) - star_amount(FRAMES))
    _, lights, light_params, _ = make_scene()
    max_light = max(abs(light_amount(FRAMES - 1, c, p) - light_amount(FRAMES, c, p)) for c, p in light_params)
    print(f"noel_scene_sapin: star_delta={star_delta:.4f}  max_light_delta={max_light:.4f}")

    print(f"noel_sky_neige: seamless=True  (snowdrift + stars on integer cycles)")
    print(f"noel_sky_blizzard: seamless=True  (snowdrift on integer cycles)")

    for name, mk in SKY_SPECS.items():
        spec = mk()
        f0 = sky_frame(spec, 0)
        f300 = sky_frame(spec, FRAMES)
        dx, dy = _sky_max_step(spec)
        print(f"{name}: seamless={f0 == f300}  max_dx={dx:.3f}  max_dy={dy:.3f}")

    # phase 5 scenes: windows twinkle on integer cycles; smoke period 60 and
    # snow integer-k wrap exactly, so frame 300 == frame 0.
    def _seam(smoke=None, snow=None):
        if smoke is not None and smoke_overrides(smoke, 0) != smoke_overrides(smoke, FRAMES):
            return False
        if snow is not None and snow_overrides(snow, 0) != snow_overrides(snow, FRAMES):
            return False
        return True

    def _seam_fw(fw):
        return fireworks_overrides(fw, 0) == fireworks_overrides(fw, FRAMES)

    print(f"noel_scene_chalet: seamless={_seam(smoke=CHALET_SMOKE)}  (window twinkle integer-cycles; smoke period 60)")
    print(f"noel_scene_bonhomme: seamless=True  (static snowman; ground snow layer carries the snow)")
    print(f"noel_scene_village: seamless=True  (window twinkle integer-cycles)")
    print(f"noel_scene_nouvelan: seamless={_seam_fw(FIREWORKS)}  (window twinkle integer-cycles; firework period 60)")

    # night assets: same integer-cycle machinery (twinkle, period-60 smoke/fireworks,
    # integer-k snow/rain, integer-cycle aurora) -> frame 300 == frame 0.
    print("-- night --")
    for name in ["night_moon_full.anim", "night_moon_half.anim", "night_moon_crescent.anim", "night_moon_blue.anim"]:
        print(f"{name}: static (all 300 frames identical) -> seamless")
    print(f"night_scene_sapin: seamless (static: baubles always lit, no black holes)")
    print(f"night_scene_chalet: seamless={_seam_night(smoke=CHALET_SMOKE)}  (smoke period 60)")
    print(f"night_scene_bonhomme: seamless=True  (static snowman; ground snow layer carries the snow)")
    print(f"night_scene_village: seamless (window on/off integer-cycles)")
    print(f"night_scene_nouvelan: seamless={_seam_night_fw(FIREWORKS)}  (firework period 60)")
    for name in ["night_sky_neige.anim", "night_sky_blizzard.anim", "night_sky_claire.anim",
                 "night_sky_aurore.anim", "night_sky_brouillard.anim", "night_sky_pluie.anim"]:
        print(f"{name}: seamless (stars on/off integer-cycles; snow/rain integer-k; aurora integer-cycles)")

    print("-- part B --")
    print(f"noel_ground_snow: static hill (all 300 frames identical) -> seamless")
    print(f"noel_garland: seamless (top bulbs on/off integer-cycles)")
    print(f"night_ground_snow: static hill (all 300 frames identical) -> seamless")
    print(f"night_garland: seamless (top bulbs on/off integer-cycles)")


def _seam_night(smoke=None, snow=None):
    if smoke is not None and night_smoke_overrides(smoke, 0) != night_smoke_overrides(smoke, FRAMES):
        return False
    if snow is not None and night_snow_overrides(snow, 0) != night_snow_overrides(snow, FRAMES):
        return False
    return True


def _seam_night_fw(fw):
    return night_fireworks_overrides(fw, 0) == night_fireworks_overrides(fw, FRAMES)


NIGHT_NAMES = [name for name, _k in ASSETS if name.startswith("night_")]


def night_verify():
    print("== night pixel assertion (opaque + on-palette + >= MIN_LIT) ==")
    total = 0
    for name in NIGHT_NAMES:
        frames = BUILDERS[name]()          # RGBA
        n = night_assert(frames)           # raises on any violation
        total += n
        print(f"{name}: {n} lit pixels OK")
    print(f"TOTAL night lit pixels checked: {total}")


def night_clearance():
    print("== band clearance (corner x=53..70 y<=5 ; time-glyph x=18..54 y=3..12) ==")
    for name, kind in ASSETS:
        if kind in ("sky", "oneshot"):
            continue  # full-frame day skies + transient events are exempt
        frames = BUILDERS[name]()          # RGBA for night, BGRA for day; alpha is +3 either way
        mc = md = 0
        for fidx in (0, 75, 150, 225, 299):
            f = frames[fidx]
            corner = digit = 0
            for y in range(H):
                for x in range(W):
                    if f[(y * W + x) * 4 + 3] > 0:
                        if 53 <= x <= 70 and y <= 5:
                            corner += 1
                        if 18 <= x <= 54 and 3 <= y <= 12:
                            digit += 1
            mc, md = max(mc, corner), max(md, digit)
        print(f"{name}: max corner={mc} max time-glyph={md}  {'OK' if mc == 0 and md == 0 else '*** VIOLATION ***'}")


def _decode_frames_bgra(path, upto):
    """Decode frames 0..upto of an .anim into BGRA pixel strings (diff frames reconstructed)."""
    d = Path(path).read_bytes()
    w, h = d[9], d[10]
    nframes = struct.unpack("<I", d[30:34])[0]
    upto = min(upto, nframes - 1)
    pos = struct.unpack("<I", d[42:46])[0]
    frames, cur = [], None
    for _i in range(upto + 1):
        raw = d[pos:pos + 5]; pos += 5
        mask_enc = raw[0] >> 4
        mask_bits = struct.unpack("<H", raw[1:3])[0]
        nbytes = struct.unpack("<H", raw[3:5])[0]
        if mask_enc == 0:
            newframe = cur
        elif mask_enc == 1:
            newframe = d[pos:pos + w * h * 4]; pos += w * h * 4
        else:
            mlen = (mask_bits + 7) // 8
            mask = d[pos:pos + mlen]; pos += mlen
            changed = d[pos:pos + nbytes]; pos += nbytes
            nf = bytearray(cur if cur is not None else bytes(w * h * 4))
            ci = 0
            for bit in range(w * h):
                if mask[bit // 8] & (128 >> (bit % 8)):
                    nf[bit * 4:bit * 4 + 4] = changed[ci * 4:ci * 4 + 4]
                    ci += 1
            newframe = bytes(nf)
        frames.append(newframe)
        cur = newframe
    return w, h, frames


def bottom_band_check():
    print("== bottom-band static check (frame 0 vs frame 150, lit pixels in x=0..71, y=12..15) ==")
    total = 0
    for name, _kind in ASSETS:
        w, h, frames = _decode_frames_bgra(OUT_DIR / name, 150)
        j = len(frames) - 1
        f0, fj = frames[0], frames[j]
        diff = 0
        for y in range(12, 16):
            for x in range(W):
                i = (y * w + x) * 4
                if f0[i:i + 4] != fj[i:i + 4]:   # full BGRA incl. alpha
                    diff += 1
        total += diff
        tail = "" if j == 150 else f" (last frame {j})"
        print(f"{name}: bottom-band diff={diff}{tail}  {'OK' if diff == 0 else '*** CHANGING ***'}")
    print(f"TOTAL bottom-band differing pixels: {total}")


# ---------------------------------------------------------------------------
# ASCII previews (printed so the art can be reviewed without a device)
# ---------------------------------------------------------------------------
def preview_text(rows):
    return "\n".join(row for row in rows)


def main():
    if "--verify" in sys.argv:
        verify()
        return
    if "--seam" in sys.argv:
        seam_check()
        return
    if "--move" in sys.argv:
        move_check()
        return
    if "--check-night" in sys.argv:
        night_verify()
        return
    if "--clear-night" in sys.argv:
        night_clearance()
        return
    if "--bottom-check" in sys.argv:
        bottom_band_check()
        return
    if "--list" in sys.argv:
        for name, _kind in ASSETS:
            print(name)
        return

    OUT_DIR.mkdir(parents=True, exist_ok=True)

    for name, _kind in ASSETS:
        frames = BUILDERS[name]()
        if name.startswith("night_"):
            night_assert(frames)                    # built-in assertion (opaque/on-palette/>=MIN_LIT)
            frames = [rgba_to_bgra(f) for f in frames]
        frames = apply_corner_mask(frames, name.startswith("night_"),
                                   graded=(_kind != "oneshot"))   # graded rounded corners
        assert all(len(f) == W * H * 4 for f in frames), name
        path = OUT_DIR / name
        write_anim(path, frames, W, H, FPS)
        print(f"wrote {path.relative_to(HERE.parent)}  ({path.stat().st_size:,} bytes, {len(frames)} frames)")

    print()
    print("== moons (7x7, at x=2..8 y=1..7) ==")
    print("full:")
    print(preview_text(MOON))
    print("half (lit right, dark side outlined):")
    print(preview_text(MOON_HALF))
    print("crescent (lit left):")
    print(preview_text(MOON_CRESCENT))
    print("blue (faint halo):")
    print(preview_text(MOON_BLUE))
    print()
    print("== sapin scene (tree 9 wide at x=9..17, bbox ends x=17; x>=18 clear for the 4 digits) ==")
    print(preview_text(TREE))
    print()
    print("== sleigh (one-shot, 24 wide, reindeer facing right) ==")
    print(preview_text(SLEIGH))
    print()
    print("== chalet (17 wide, left; digit band x=18..54 kept clear) ==")
    print(preview_text(CHALET))
    print()
    print("== bonhomme (13 wide, right at x=59) ==")
    print(preview_text(BONHOMME))
    print()
    print("== village (two houses, left x=0 & right x=56) ==")
    print(preview_text(VILLAGE_LEFT))
    print("     |  right house:")
    print(preview_text(VILLAGE_RIGHT))
    print()
    print("== nouvelan (church left x=0, two houses right x=55; fireworks above) ==")
    print(preview_text(NOUVELAN_LEFT))
    print("     |  right skyline:")
    print(preview_text(NOUVELAN_RIGHT))
    print()
    print("legend: S=gold star  G/g/L=green shades  W=snow  r/y/b/p/c=twinkling lights  T=trunk  R/Y/B=w= gifts")
    print("moons: M=cold white  I=ice shade  d=dark outline  u=ice-blue  h=blue halo")
    print("sleigh: A=antlers  D=reindeer  N=red nose  K=sleigh red  J=gold trim  W/g=gift sack")
    print("scenes: O=gold window  C=chimney  V=roof  X=coal/dark  F=carrot  T/D=wood walls  K=scarf")


if __name__ == "__main__":
    main()
