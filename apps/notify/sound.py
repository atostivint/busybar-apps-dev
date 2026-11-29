#!/usr/bin/env python3
"""Simple notification beeps, generated as BUSY Bar .snd assets with the stdlib only.

The firmware plays a file once, so a repeated beep is baked into the file (the PlayStation pattern
is the same short tone three times). A .snd is headerless mono 16-bit signed little-endian PCM at
44.1 kHz — no WAV header, no Pillow, no ffmpeg. Every tone has a short attack and release so the
sample starts and ends at zero and does not click on the tiny speaker.

    python sound.py --out cache
"""
import argparse
import array
import math
import sys
from pathlib import Path

RATE = 44100
AMPLITUDE = 0.28  # conservative: the bar's own volume control sets the real level
ATTACK_S = 0.005  # 5 ms up, 20 ms down: no click at either end
RELEASE_S = 0.020

# name -> (frequency Hz, duration s, start s, harmonic) beeps. The optional 4th value adds a second
# harmonic for a brighter, more piercing timbre; offsets leave a gap between repeats.
SOUNDS = {
    "generic": [(660.0, 0.09, 0.0)],
    "alert": [(988.0, 0.08, 0.0), (988.0, 0.08, 0.18)],
    "playstation": [(2400.0, 0.07, 0.0, 0.45)],  # one short strident beep, as on the console
}

# A notify kind -> one of SOUNDS. Alerts get the sharper double beep; the console gets its own.
KIND_SOUND = {
    "heatpump": "alert", "bc250": "alert",
    "playstation": "playstation",
}


def kind_sound(kind):
    """The beep name for a notify kind (any unknown kind gets the soft single beep)."""
    return KIND_SOUND.get(kind, "generic")


def duration(name):
    """Total length of a pattern in seconds, including the gaps after the last beep."""
    return max(start + length for _, length, start, *_ in SOUNDS[name])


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


def render(name):
    """The .snd bytes for one pattern."""
    return to_snd(samples(name))


def write_all(outdir):
    """Write every pattern -> {name: local path}."""
    out = Path(outdir)
    out.mkdir(parents=True, exist_ok=True)
    paths = {}
    for name in SOUNDS:
        path = out / f"notify-{name}.snd"
        path.write_bytes(render(name))
        paths[name] = str(path)
    return paths


def _cli():
    p = argparse.ArgumentParser(description="Write the notification beeps as .snd files")
    p.add_argument("--out", default="cache", help="output directory")
    a = p.parse_args()
    for name, path in write_all(a.out).items():
        print(f"{name}: {path}")


if __name__ == "__main__":
    _cli()
