"""The bar's extra_large digit masks, embedded so the app can frost its own digits.

Source (read at build time, not at runtime): the font atlas shipped with the
firmware, busybar-manager/web/public/fonts/font-atlas.json, laid out with the
rasterizer semantics of busybar-emulator/web/src/lib/emu/atlas.js:

  * a glyph is placed at pen + ox, its rows start at oy + (firmware ascent -
    atlas ascent); extra_large has firmware ascent 12 and line height 14, the
    atlas copy ascends 10, so the shift is 2;
  * text width is max(pen, pen + ox + w), height the firmware line height;
  * align "center" puts the text at x - round(width / 2), y - round(height / 2);
  * row bits are MSB-first: bit (w - 1 - rx) lights column rx.

Each glyph is (advance, ox, oy, w, h, row bitmasks), the masks re-aligned to w
bits (the atlas stores each row MSB-first in a whole byte). Only what the clock
can draw is here: 0-9 and the colon.
"""
from __future__ import annotations

import math

FONT = "extra_large"
LINE_HEIGHT = 14          # firmware line height
ASCENT = 12               # firmware ascent
ATLAS_ASCENT = 10         # ascent of the baked atlas copy
DY = ASCENT - ATLAS_ASCENT
CENTER_X, CENTER_Y = 36, 8
WIDTH, HEIGHT = 72, 16

GLYPHS = {
    "0": (8, 0, 0, 7, 10, (0x3E, 0x7F, 0x63, 0x63, 0x63, 0x63, 0x63, 0x63, 0x7F, 0x3E)),
    "1": (5, 0, 0, 4, 10, (0x6, 0xE, 0xE, 0x6, 0x6, 0x6, 0x6, 0x6, 0xF, 0xF)),
    "2": (8, 0, 0, 7, 10, (0x3E, 0x7F, 0x63, 0x07, 0x0E, 0x1C, 0x38, 0x70, 0x7F, 0x7F)),
    "3": (8, 0, 0, 7, 10, (0x3E, 0x7F, 0x63, 0x03, 0x0E, 0x0F, 0x03, 0x63, 0x7F, 0x3E)),
    "4": (8, 0, 0, 7, 10, (0x1E, 0x3E, 0x36, 0x76, 0x66, 0x66, 0x66, 0x7F, 0x7F, 0x06)),
    "5": (8, 0, 0, 7, 10, (0x7F, 0x7F, 0x60, 0x60, 0x7E, 0x7F, 0x03, 0x63, 0x7F, 0x3E)),
    "6": (8, 0, 0, 7, 10, (0x3E, 0x7F, 0x63, 0x60, 0x7E, 0x7F, 0x63, 0x63, 0x7F, 0x3E)),
    "7": (8, 0, 0, 7, 10, (0x7F, 0x7F, 0x03, 0x06, 0x0E, 0x0C, 0x18, 0x18, 0x18, 0x18)),
    "8": (8, 0, 0, 7, 10, (0x3E, 0x7F, 0x63, 0x63, 0x3E, 0x7F, 0x63, 0x63, 0x7F, 0x3E)),
    "9": (8, 0, 0, 7, 10, (0x3E, 0x7F, 0x63, 0x63, 0x7F, 0x3F, 0x03, 0x63, 0x7F, 0x3E)),
    ":": (3, 0, 2, 2, 6, (0x3, 0x3, 0x0, 0x0, 0x3, 0x3)),
}

# The clock's own band, from earlier measurements: the widest time, "88:88",
# spans x 18..51 (the raster is 35 wide, ending at the last advance), the digits
# y 3..12. The frost never leaves it, so it cannot reach the corner at x 55..71.
BAND_X = (18, 54)
BAND_Y = (3, 12)

CAP_COLOUR = (255, 255, 255, 255)   # bright white: readable at minimum brightness
FROST_COLOUR = (159, 220, 255)      # icy blue tint
FRAMES = 24                          # 1.2 s at 20 fps, then the last frame holds
FPS = 20


# Empirical horizontal correction, measured on the bar: for "23:30" (width 35)
# the firmware digits sit 1 px right of the atlas-derived model — five frost
# pixels landed on empty space at x 18/26/37/45/34, and OCR confidence went
# 0.489 -> 0.826 once the glyph model was shifted +1. The firmware anchors text
# at x - width // 2 (truncation); the model used round-half-up, which is exactly
# 1 px left on odd widths and identical on even ones. This moves the cap/frost
# overlay only: the time element is drawn by the firmware and stays untouched.
CAP_SHIFT_X = 1


def anchor_left(width, x=CENTER_X):
    """Firmware text anchor: round-half-up, plus CAP_SHIFT_X on odd widths."""
    return x - (width + 1) // 2 + (CAP_SHIFT_X if width % 2 else 0)


def layout(text, x=CENTER_X, y=CENTER_Y):
    """Pixels lit by `text` in the bar's extra_large font, as a set of (x, y)."""
    pen = 0
    max_right = 0
    placed = []
    for char in text:
        advance, ox, oy, width, height, rows = GLYPHS[char]
        placed.append((pen, ox, oy, width, rows))
        max_right = max(max_right, pen + ox + width)
        pen += advance
    width = max(1, max(pen, max_right))
    left = anchor_left(width, x)
    top = y - (LINE_HEIGHT + 1) // 2
    lit = set()
    for pen_x, ox, oy, glyph_w, rows in placed:
        for ry, bits in enumerate(rows):
            py = top + oy + DY + ry
            if not 0 <= py < HEIGHT:
                continue
            for rx in range(glyph_w):
                if (bits >> (glyph_w - 1 - rx)) & 1:
                    px = left + pen_x + ox + rx
                    if 0 <= px < WIDTH:
                        lit.add((px, py))
    return lit


def caps_and_frost(text):
    """(caps, frost) pixel sets for the digits of `text`, both inside the band.

    The cap is the topmost lit pixel of each glyph column: the firmware draws
    the digits from y 3, so a pixel above that would leave the band the corner
    was measured against. The frost is the next row down, only where the glyph
    is actually lit AND directly under a cap, so no frost pixel can sit off the
    glyph on empty background (the stray-pixel bug).
    """
    lit = {(x, y) for x, y in layout(text)
           if BAND_X[0] <= x <= BAND_X[1] and BAND_Y[0] <= y <= BAND_Y[1]}
    tops = {}
    for x, y in lit:
        tops[x] = min(y, tops.get(x, y))
    caps = {(x, y) for x, y in tops.items()}
    frost = {(x, y + 1) for x, y in tops.items()
             if (x, y) in caps and (x, y + 1) in lit}
    return caps, frost


def _put(pixels, x, y, r, g, b, a):
    i = (y * WIDTH + x) * 4
    pixels[i:i + 4] = bytes((r, g, b, a))


def frames(text, count=FRAMES):
    """RGBA frames (72x16) of the overlay: white caps, frost breathing under them.

    Transparent everywhere else, so it can be drawn straight over the time
    element. The alpha ramp goes 90 -> 190 -> 90 across the loop.
    """
    caps, frost = caps_and_frost(text)
    out = []
    for frame in range(count):
        level = (1.0 - math.cos(2.0 * math.pi * frame / count)) / 2.0
        alpha = round(90 + 100 * level)
        pixels = bytearray(WIDTH * HEIGHT * 4)
        for x, y in caps:
            _put(pixels, x, y, *CAP_COLOUR)
        for x, y in frost:
            r, g, b = FROST_COLOUR
            _put(pixels, x, y, r, g, b, alpha)
        out.append(bytes(pixels))
    return out
