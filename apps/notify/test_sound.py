"""Tests for sound.py: the raw .snd bytes, the click-free envelope and the repeated PS beep.

Stdlib only, no bar and no speaker.

    cd apps/notify && python -m unittest -v test_sound
"""
import struct
import tempfile
import unittest
from pathlib import Path

import sound


class Patterns(unittest.TestCase):
    def test_kind_sound(self):
        self.assertEqual(sound.kind_sound("playstation"), "playstation")
        self.assertEqual(sound.kind_sound("heatpump"), "alert")
        self.assertEqual(sound.kind_sound("bc250"), "alert")
        self.assertEqual(sound.kind_sound("person"), "generic")
        self.assertEqual(sound.kind_sound("unknown"), "generic")

    def test_every_pattern_is_defined(self):
        for name in sound.SOUNDS:
            self.assertGreater(len(sound.render(name)), 0, name)

    def test_raw_pcm_is_headerless_mono_s16le_44100(self):
        for name in sound.SOUNDS:
            data = sound.render(name)
            self.assertEqual(len(data) % 2, 0, name)  # 16-bit samples
            self.assertEqual(len(data) // 2, int(round(sound.duration(name) * sound.RATE)), name)
            values = struct.unpack(f"<{len(data) // 2}h", data)
            self.assertLessEqual(max(abs(v) for v in values),
                                 int(sound.AMPLITUDE * 32767) + 1, name)  # no clipping


class Envelope(unittest.TestCase):
    def test_starts_and_ends_at_zero(self):
        """A tone that starts mid-wave clicks on the tiny speaker."""
        for name in sound.SOUNDS:
            wave = sound.samples(name)
            self.assertLess(abs(wave[0]), 0.01, name)
            self.assertLess(abs(wave[-1]), 0.01, name)

    def test_deterministic(self):
        for name in sound.SOUNDS:
            self.assertEqual(sound.render(name), sound.render(name), name)

    def test_beep_counts(self):
        """Merge the sine's own zero crossings; a gap of >5 ms starts a new beep."""
        def beeps(name):
            count, in_beep, gap = 0, False, 0
            for value in sound.samples(name):
                if abs(value) > 0.01:
                    if not in_beep:
                        count += 1
                        in_beep = True
                    gap = 0
                elif in_beep:
                    gap += 1
                    if gap >= int(0.005 * sound.RATE):
                        in_beep = False
            return count

        self.assertEqual(beeps("generic"), 1)
        self.assertEqual(beeps("alert"), 2)
        self.assertEqual(beeps("playstation"), 1)

    def test_ps_beep_is_one_short_strident_tone(self):
        """The console's beep: one high, bright 70 ms burst — not a tune."""
        self.assertLess(sound.duration("playstation"), 0.15)
        spec = sound.SOUNDS["playstation"]
        self.assertEqual(len(spec), 1)
        self.assertGreaterEqual(spec[0][0], 2000.0)  # piercing rather than soft
        self.assertGreater(spec[0][3], 0.0)  # second harmonic makes it strident


class WriteAll(unittest.TestCase):
    def test_writes_every_beep(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = sound.write_all(tmp)
            self.assertEqual(set(paths), set(sound.SOUNDS))
            for name, path in paths.items():
                self.assertEqual(Path(path).name, f"notify-{name}.snd")
                self.assertEqual(Path(path).read_bytes(), sound.render(name))


if __name__ == "__main__":
    unittest.main()
