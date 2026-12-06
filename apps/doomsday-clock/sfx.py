#!/usr/bin/env python3
"""Sound effects for doomsday-clock, generated as BUSY Bar .snd assets (stdlib only).

A .snd is headerless mono 16-bit signed little-endian PCM at 44.1 kHz — no WAV
header, no ffmpeg. Every tone has a short attack and release so the sample
starts and ends at zero and does not click on the tiny speaker. The firmware
plays a file once and audio has no draw priority: a sound plays even while
another app holds the screen.

    python sfx.py --out cache
"""
import argparse
import array
import math
import sys
from pathlib import Path

RATE = 44100
AMPLITUDE = 0.28  # conservative: the bar's own volume control sets the real level
ATTACK_S = 0.005
RELEASE_S = 0.020

# name -> [(frequency Hz, duration s, start s, harmonic gain)]. The optional 4th
# value adds a second harmonic for a brighter / grittier timbre.
SOUNDS = {
    # soft two-tone chime: cozy events, calm/reset button feedback
    "chime": [(660.0, 0.10, 0.0), (880.0, 0.16, 0.12)],
    # descending 3-step buzz: dark glitch minutes and hijacked events
    "glitch": [(220.0, 0.07, 0.0, 0.7), (150.0, 0.07, 0.08, 0.7), (80.0, 0.12, 0.16, 0.9)],
    # short high zap + low echo: Tron recognizer / light cycle / whale pod
    "zap": [(1250.0, 0.05, 0.0, 0.8), (620.0, 0.09, 0.06, 0.5)],
    # double beep: trigger minutes (23:59, 11:11, ...)
    "alarm": [(988.0, 0.08, 0.0), (988.0, 0.08, 0.18)],
    # wheel toggle feedback
    "on": [(1250.0, 0.05, 0.0)],
    "off": [(520.0, 0.07, 0.0)],
}


def duration(name):
    """Total length of a pattern in seconds, including the gap after the last tone."""
    return max(start + length for _, length, start, *_ in SOUNDS[name]) + RELEASE_S


def samples(name):
    """The waveform as floats in [-AMPLITUDE, AMPLITUDE], deterministic and click-free."""
    total = int(round(duration(name) * RATE))
    out = [0.0] * total
    for freq, length, start, *rest in SOUNDS[name]:
        harmonic = rest[0] if rest else 0.0
        n = int(round(length * RATE))
        attack = max(1, int(ATTACK_S * RATE))
        release = max(1, int(RELEASE_S * RATE))
        first = int(round(start * RATE))
        for i in range(n):
            pos = first + i
            if pos >= total:
                break
            if i < attack:
                env = (i + 1) / attack
            elif i >= n - release:
                env = max(0.0, (n - i) / release)
            else:
                env = 1.0
            phase = 2 * math.pi * freq * i / RATE
            tone = math.sin(phase) + harmonic * math.sin(2 * phase)
            out[pos] += AMPLITUDE * env * tone / (1.0 + harmonic)
    return out


def to_snd(wave):
    """Floats -> headerless s16le bytes, the firmware's .snd format."""
    pcm = array.array("h", (max(-32768, min(32767, int(round(v * 32767)))) for v in wave))
    if sys.byteorder != "little":
        pcm.byteswap()
    return pcm.tobytes()


def write_all(outdir):
    """Write every sound once -> {name: local path}."""
    outdir = Path(outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    paths = {}
    for name in SOUNDS:
        path = outdir / f"{name}.snd"
        path.write_bytes(to_snd(samples(name)))
        paths[name] = path
    return paths


def main(argv=None):
    parser = argparse.ArgumentParser(prog="sfx")
    parser.add_argument("--out", default="cache", help="output directory (default: %(default)s)")
    args = parser.parse_args(argv)
    for name, path in write_all(args.out).items():
        print(f"{name}: {path.stat().st_size} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
