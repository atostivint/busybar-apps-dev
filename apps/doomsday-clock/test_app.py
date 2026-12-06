"""Tests for doomsday-clock: haunted mode, corruption math, phase selection,
digit glitches, ghosting, scene z-order, back OLED, night mode, LED alerts,
HTTP retries and art.

Stdlib only and no bar: the HTTP transport is stubbed, generated art is checked
in memory, nothing is uploaded and no file in assets/ is touched.

    python -m unittest discover -s apps/doomsday-clock -p "test_*.py" -v
"""
from __future__ import annotations

import argparse
import random
import struct
import tempfile
import unittest
import urllib.error
from datetime import datetime
from pathlib import Path
from unittest import mock

import app
import gen_doomsday as gen


def http_error(code):
    return urllib.error.HTTPError("http://bar.test/asset", code, "probe", {}, None)


def instant(year=2026, month=12, day=25, hour=12, minute=0, second=0):
    return datetime(year, month, day, hour, minute, second)


class ParseOptions(unittest.TestCase):
    def test_color_gets_opaque_alpha(self):
        self.assertEqual(app.parse_color("FF3A2A"), "#FF3A2AFF")
        self.assertEqual(app.parse_color(" #ff3a2aff "), "#FF3A2AFF")

    def test_color_rejects_garbage(self):
        for value in ("FFF", "GGGGGG", "FF3A2AFF00", ""):
            with self.subTest(value=value):
                with self.assertRaises(argparse.ArgumentTypeError):
                    app.parse_color(value)

    def test_date_only_defaults_to_end_of_day(self):
        self.assertEqual(app.parse_instant("2026-12-31", 23, 59),
                         datetime(2026, 12, 31, 23, 59))

    def test_explicit_time_is_kept(self):
        self.assertEqual(app.parse_instant("2026-12-31T07:05", 23, 59),
                         datetime(2026, 12, 31, 7, 5))

    def test_bad_date_is_rejected(self):
        with self.assertRaises(argparse.ArgumentTypeError):
            app.parse_instant("not-a-date", 0, 0)

    def test_hhmm_validates_bounds(self):
        self.assertEqual(app.parse_hhmm("21:00"), 21 * 60)
        self.assertEqual(app.parse_hhmm("07:05"), 7 * 60 + 5)
        for bad in ("24:00", "12:60", "abc", "12"):
            with self.subTest(bad=bad):
                with self.assertRaises(argparse.ArgumentTypeError):
                    app.parse_hhmm(bad)

    def test_reset_button_defaults_to_timed_rewind(self):
        args = app.build_parser().parse_args([])
        self.assertEqual(args.reset_button, "start")
        self.assertEqual(args.reset_seconds, 300.0)
        args = app.build_parser().parse_args(["--reset-seconds", "60"])
        self.assertEqual(args.reset_seconds, 60.0)

    def test_bc250_defaults(self):
        args = app.build_parser().parse_args([])
        self.assertEqual(args.bc250_switch, "switch.bureau_alex_interrupteur_bc_250")
        self.assertEqual(args.bc250_watts, "sensor.bc_250_puissance_estimee")
        self.assertEqual(args.bc250_watts_min, 30.0)
        self.assertEqual(args.bc250_boost, 25.0)
        self.assertEqual(args.bc250_poll, 30.0)
        self.assertIsNone(args.ha_url)   # comes from $HA_URL at runtime, not --help
        self.assertIsNone(args.ha_token)

    def test_sound_defaults_to_wheel_toggle(self):
        args = app.build_parser().parse_args([])
        self.assertEqual(args.sound, "on")
        self.assertEqual(args.sound_button, "encoder")
        args = app.build_parser().parse_args(["--sound", "off", "--sound-button", "ok"])
        self.assertEqual(args.sound, "off")
        self.assertEqual(args.sound_button, "ok")


class NightWindow(unittest.TestCase):
    def test_wrap_around_window(self):
        self.assertTrue(app.is_night(instant(hour=21, minute=0), "auto", "21:00", "07:00"))
        self.assertTrue(app.is_night(instant(hour=23, minute=30), "auto", "21:00", "07:00"))
        self.assertTrue(app.is_night(instant(hour=6, minute=59), "auto", "21:00", "07:00"))
        self.assertFalse(app.is_night(instant(hour=7, minute=0), "auto", "21:00", "07:00"))
        self.assertFalse(app.is_night(instant(hour=14, minute=0), "auto", "21:00", "07:00"))

    def test_forced_modes(self):
        self.assertTrue(app.is_night(instant(hour=12, minute=0), "on"))
        self.assertFalse(app.is_night(instant(hour=2, minute=0), "off"))


class CorruptionLevel(unittest.TestCase):
    def setUp(self):
        self.start = instant(2026, 11, 15, 0, 0)
        self.end = instant(2026, 12, 31, 0, 0)

    def test_start_is_zero_and_doomsday_is_hundred(self):
        self.assertEqual(app.level_at(self.start, self.start, self.end, wobble=False), 0.0)
        self.assertEqual(app.level_at(self.end, self.start, self.end, wobble=False), 100.0)

    def test_midpoint_is_fifty(self):
        middle = self.start + (self.end - self.start) / 2
        self.assertAlmostEqual(app.level_at(middle, self.start, self.end, wobble=False), 50.0)

    def test_clamps_outside_the_window(self):
        self.assertEqual(app.level_at(instant(2026, 1, 1), self.start, self.end, wobble=False), 0.0)
        self.assertEqual(app.level_at(instant(2027, 1, 1), self.start, self.end, wobble=False), 100.0)

    def test_override_pins_the_level_without_jitter(self):
        self.assertEqual(app.level_at(instant(2026, 1, 1), self.start, self.end,
                                      override=73.5), 73.5)

    def test_wobble_is_bounded_and_reproducible(self):
        moment = instant(2026, 12, 1, 18, 34)
        base = app.level_at(moment, self.start, self.end, wobble=False)
        values = [app.level_at(moment, self.start, self.end) for _ in range(3)]
        self.assertEqual(values, [values[0]] * 3)
        self.assertTrue(all(abs(value - base) <= 4.0001 for value in values))

    def test_minute_seed_does_not_change_within_a_minute(self):
        a = instant(2026, 12, 1, 18, 34, 1)
        b = instant(2026, 12, 1, 18, 34, 59)
        c = instant(2026, 12, 1, 18, 35, 1)
        self.assertEqual(app.minute_seed(a), app.minute_seed(b))
        self.assertNotEqual(app.minute_seed(a), app.minute_seed(c))


class HauntedMode(unittest.TestCase):
    def test_chaos_off_always_returns_calm_christmas(self):
        moment = instant(2026, 12, 31, 23, 50)
        for seed in range(50):
            res = app.haunted_minute(moment, 100, False, chaos="off", seed=seed)
            self.assertEqual(res["visual_phase"], 0)
            self.assertFalse(res["weird"])
            self.assertEqual(res["text"], "23:50")
            self.assertIsNone(res["overlay"])

    def test_progress_32_stays_mostly_calm_with_both_subtle_and_dark_episodes(self):
        moment = instant(2026, 11, 29, 23, 15)
        results = [app.haunted_minute(moment, 32, False, chaos="total", seed=s)
                   for s in range(200)]
        calm = sum(1 for r in results if not r["weird"])
        subtle = sum(1 for r in results if r["weird"] and r["visual_phase"] == 0)
        dark = sum(1 for r in results if r["weird"] and r["visual_phase"] >= 1)
        self.assertGreaterEqual(calm, 110)
        self.assertLessEqual(calm, 175)
        self.assertGreater(subtle, 0)
        self.assertGreater(dark, 0)

    def test_higher_progress_produces_more_weird_minutes(self):
        moment = instant(2026, 12, 15, 12, 34)
        low_weird = sum(app.haunted_minute(moment, 5, False, "total", s)["weird"]
                        for s in range(400))
        high_weird = sum(app.haunted_minute(moment, 90, False, "total", s)["weird"]
                         for s in range(400))
        self.assertGreater(high_weird, low_weird)

    def test_subtle_weird_minutes_use_grey_fog_overlay(self):
        moment = instant(2026, 12, 5, 22, 0)
        saw = set()
        for seed in range(400):
            r = app.haunted_minute(moment, 40, False, "total", seed=seed)
            if r["weird"] and r["visual_phase"] == 0:
                saw.add(r["overlay"])
        self.assertTrue(saw)
        self.assertEqual(saw, {"doom_fog.anim"})

    def test_haunted_minute_is_deterministic(self):
        moment = instant(2026, 12, 15, 12, 34)
        a = app.haunted_minute(moment, 45, False, "total", seed=123)
        b = app.haunted_minute(moment, 45, False, "total", seed=123)
        self.assertEqual(a, b)

    def test_bitrot_and_hex_helpers(self):
        rng = random.Random(7)
        rotted = app.bitrot_text("12:34", rng, count=1)
        self.assertEqual(len(rotted), 5)
        self.assertEqual(rotted[2], ":")
        self.assertNotEqual(rotted, "12:34")
        self.assertEqual(app.hex_clock_text(instant(hour=23, minute=11)), "17:0B")


class Phases(unittest.TestCase):
    def test_edges_belong_to_the_next_phase(self):
        self.assertEqual([app.phase_at(v) for v in (0, 19.9, 20, 39.9, 40, 59.9, 60, 79.9, 80, 100)],
                         [0, 0, 1, 1, 2, 2, 3, 3, 4, 4])

    def test_every_phase_has_a_sky_and_a_scene(self):
        for level in (0, 25, 50, 75, 100):
            with self.subTest(level=level):
                stack = app.stack_for(level)
                self.assertEqual([eid for eid, _name, _x, _y in stack],
                                 ["sky", "scene", "overlay"])
                phase = app.PHASES[app.phase_at(level)]
                self.assertEqual(stack[0][1], f"doom_sky_{phase}.anim")
                self.assertEqual(stack[1][1], f"doom_scene_{phase}.anim")

                night_stack = app.stack_for(level, night=True)
                self.assertEqual(night_stack[0][1], f"doom_night_sky_{phase}.anim")
                self.assertEqual(night_stack[1][1], f"doom_night_scene_{phase}.anim")

    def test_the_overlay_changes_at_level_60(self):
        self.assertEqual(app.overlay_for(59.9), "doom_overlay_low.anim")
        self.assertEqual(app.overlay_for(60), "doom_overlay_high.anim")

    def test_colors_are_valid_rgba(self):
        for level in range(0, 101, 10):
            color = app.color_for(level)
            self.assertRegex(color, r"^#[0-9A-F]{8}$")

    def test_color_override_wins(self):
        self.assertEqual(app.color_for(100, "#123456FF"), "#123456FF")


class DigitChaos(unittest.TestCase):
    def test_clean_clock_everywhere_at_phase_zero(self):
        for seed in range(50):
            self.assertEqual(app.time_text(instant(2026, 12, 25, 12, 34), False, 10, "total", seed),
                             "12:34")

    def test_chaos_off_never_corrupts_even_at_the_end(self):
        for seed in range(50):
            self.assertEqual(app.time_text(instant(2026, 12, 25, 12, 34), False, 100, "off", seed),
                             "12:34")

    def test_hour12_keeps_the_clean_text(self):
        self.assertEqual(app.time_text(instant(2026, 12, 25, 0, 5), True, 0, "total", 1), "12:05")
        self.assertEqual(app.time_text(instant(2026, 12, 25, 13, 5), True, 0, "total", 1), "1:05")

    def test_some_corruption_happens_at_the_last_phase(self):
        seen = {app.time_text(instant(), False, 100, "total", seed) for seed in range(100)}
        self.assertTrue(seen & set(app.CORRUPT[4]))
        self.assertIn("12:00", seen)

    def test_separator_glitch_can_happen_in_phase_one_or_two(self):
        seen = {app.time_text(instant(2026, 12, 25, 12, 34), False, 30, "total", seed)
                for seed in range(100)}
        self.assertTrue("12!34" in seen or "12;34" in seen)

    def test_corruption_is_deterministic_per_minute(self):
        moment = instant(2026, 12, 25, 12, 34)
        first = app.time_text(moment, False, 70, "total", 42)
        self.assertEqual(app.time_text(moment, False, 70, "total", 42), first)

    def test_every_corrupt_string_is_ascii_and_fits(self):
        for phase, pool in enumerate(app.CORRUPT):
            for text in pool:
                with self.subTest(phase=phase, text=text):
                    self.assertTrue(text.isascii())
                    self.assertLessEqual(len(text), 6)

    def test_no_forbidden_horror_tokens_in_ai_reframe(self):
        forbidden = ("666", "KRAMP", "DOOM")
        all_texts = (
            [t for pool in app.CORRUPT for t in pool]
            + [t for pool in app.BACK_LOGS for t in pool]
            + list(app.SUBTLE_BACK_LOGS)
            + list(app.PHASE_NAMES)
        )
        for text in all_texts:
            upper = text.upper()
            for token in forbidden:
                self.assertNotIn(token, upper)

    def test_chaos_some_is_not_louder_than_total(self):
        hits = lambda mode: sum(
            app.time_text(instant(), False, 100, mode, s) != "12:00" for s in range(500))
        self.assertLessEqual(hits("some"), hits("total"))


class CornerLabel(unittest.TestCase):
    def test_christmas_countdown_transitions(self):
        christmas = app.christmas_for(instant(2026, 12, 31, 23, 59))
        self.assertEqual(christmas, datetime(2026, 12, 25, 0, 0))
        self.assertEqual(app.corner_text(instant(2026, 11, 30, 8), christmas), "D25")
        self.assertEqual(app.corner_text(instant(2026, 12, 24, 12, 0), christmas), "H12")
        self.assertEqual(app.corner_text(instant(2026, 12, 24, 23, 15), christmas), "M45")
        self.assertEqual(app.corner_text(instant(2026, 12, 25, 14, 0), christmas), "NOEL")
        self.assertEqual(app.corner_text(instant(2026, 12, 26, 9, 0), christmas), "N6")
        self.assertEqual(app.corner_text(instant(2026, 12, 31, 23, 59), christmas), "N1")
        self.assertEqual(app.corner_text(instant(2027, 1, 2, 0, 0), christmas), "2027")

    def test_corner_always_shows_christmas_countdown_and_never_defcon(self):
        end = instant(2026, 12, 31, 23, 59)
        even = instant(2026, 11, 30, 8, 0)
        odd = instant(2026, 11, 30, 8, 1)
        for mode in ("auto", "countdown"):
            for vp in (0, 1, 2, 3, 4):
                for weird in (False, True):
                    label = app.corner_for(odd, end, 95, mode, phase=vp, weird=weird)
                    self.assertEqual(label, "D25")
                    self.assertNotIn("DEFCON", label.upper())
                    self.assertFalse(label.upper().startswith("DF"))
        self.assertEqual(app.corner_for(even, end, 95, "auto", phase=4, weird=True), "D25")

    def test_corner_color_follows_weirdness_in_frame_elements(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in app.all_assets():
                (Path(tmp) / name).write_bytes(b"x" * 100)
            bar = mock.Mock()
            args = app.build_parser().parse_args(
                ["--mode", "haunted", "--chaos", "total", "--events", "off",
                 "--night", "off", "--calm-button", "off"])
            start = instant(2026, 11, 15, 0, 0)
            doomsday = instant(2026, 12, 31, 23, 59)
            for minute in range(0, 60, 7):
                moment = instant(2026, 12, 5, 22, minute)
                layers = app.Layers(bar, app.stack_for_phase(0), directory=Path(tmp))
                elements, _progress, _led = app.frame_elements(
                    layers, moment, args, start, doomsday)
                hm = app.haunted_minute(moment, app.level_at(moment, start, doomsday),
                                        False, "total")
                corner = next(e for e in elements if e["id"] == "corner")
                if hm["weird"] or hm["visual_phase"] > 0:
                    self.assertEqual(corner["color"], app.CORNER_ALERT,
                                     f"minute {minute}: {hm}")
                else:
                    self.assertEqual(corner["color"], app.CORNER_COLOR,
                                     f"minute {minute}: {hm}")
            # The OK calm override always gets the calm gold corner.
            layers = app.Layers(bar, app.stack_for_phase(0), directory=Path(tmp))
            moment = instant(2026, 12, 5, 22, 28)  # a phase_1 minute at this progress
            elements, _p, _l = app.frame_elements(layers, moment, args, start, doomsday,
                                                 calm_override=True)
            corner = next(e for e in elements if e["id"] == "corner")
            self.assertEqual(corner["color"], app.CORNER_COLOR)


class LedAndBackScreen(unittest.TestCase):
    def test_led_color_per_phase(self):
        self.assertIsNone(app.led_color_for(5, has_event=False))
        self.assertIsNone(app.led_color_for(5, has_event=True))
        self.assertIsNone(app.led_color_for(30, has_event=False))
        self.assertRegex(app.led_color_for(30, has_event=True), r"^#[0-9A-F]{8}$")
        self.assertRegex(app.led_color_for(50, has_event=True), r"^#[0-9A-F]{8}$")
        self.assertRegex(app.led_color_for(75, has_event=False), r"^#[0-9A-F]{8}$")
        self.assertEqual(app.led_color_for(95, has_event=False), "#FF2020FF")
        # Visual phase override for haunted outbursts
        self.assertEqual(app.led_color_for(10, has_event=False, phase=4), "#FF2020FF")

    def test_back_elements_schema(self):
        els = app.back_elements(instant(2026, 12, 4, 8, 0),
                                instant(2026, 12, 31, 23, 59), 50, "total")
        ids = [e["id"] for e in els]
        self.assertIn("back_title", ids)
        self.assertIn("back_bar_bg", ids)
        self.assertIn("back_bar_fg", ids)
        texts = [e["text"] for e in els if e["type"] == "text"]
        self.assertIn("SANTA.AI MONITOR", texts)
        for text in texts:
            self.assertNotIn("DEFCON", text.upper())
            self.assertNotRegex(text.upper(), r"\bDF\d")
        for el in els:
            self.assertEqual(el["display"], "back")
            if el["type"] == "text":
                self.assertTrue(el["text"].isascii())
                self.assertLessEqual(len(el["text"]), 26)
            elif el["type"] == "rectangle":
                self.assertEqual(el["fill"], "solid")
                self.assertEqual(el["border_width"], 0)
                self.assertNotIn("color", el)

        els_zero = app.back_elements(instant(2026, 12, 4, 8, 0),
                                     instant(2026, 12, 31, 23, 59), 0, "total")
        self.assertNotIn("back_bar_fg", [e["id"] for e in els_zero])


class SceneOrder(unittest.TestCase):
    def stack(self, level=50):
        return app.stack_for(level)

    def test_layers_then_corner_then_time_then_overlay(self):
        elements = app.scene({"sky", "scene", "overlay"}, "12:34", "D12", "#FFFFFFFF",
                             self.stack())
        self.assertEqual([e["id"] for e in elements],
                         ["sky", "scene", "corner", "time", "overlay"])

    def test_ghost_element_sits_right_before_time(self):
        elements = app.scene({"sky", "scene"}, "12:34", "D12", "#FFFFFFFF",
                             app.stack_for_phase(0), ghost="#00FFFFFF", dx=1, dy=-1)
        self.assertEqual([e["id"] for e in elements],
                         ["sky", "scene", "corner", "time_ghost", "time"])
        self.assertEqual(elements[3]["x"], app.TIME_X + 2)
        self.assertEqual(elements[3]["y"], app.TIME_Y - 1)
        self.assertEqual(elements[4]["x"], app.TIME_X + 1)
        self.assertEqual(elements[4]["y"], app.TIME_Y - 1)

    def test_animation_and_text_schema(self):
        elements = app.scene({"sky"}, "12:34", None, "#FFFFFFFF", self.stack())
        self.assertEqual(elements[0], {"id": "sky", "type": "animation",
                                       "path": "doom_sky_invasion.anim",
                                       "x": 0, "y": 0, "loop": True})
        self.assertEqual(elements[-1], {"id": "time", "type": "text", "text": "12:34",
                                        "font": "extra_large", "x": 36, "y": 8,
                                        "align": "center", "color": "#FFFFFFFF"})

    def test_missing_layers_keep_the_order(self):
        elements = app.scene({"scene"}, "12:34", None, "#FFFFFFFF", self.stack())
        self.assertEqual([e["id"] for e in elements], ["scene", "time"])

    def test_event_is_drawn_last_with_a_timeout(self):
        elements = app.scene({"sky", "overlay"}, "12:34", None, "#FFFFFFFF", self.stack(),
                             events=(("doom_robot.anim", 3.0),))
        self.assertEqual(elements[-1]["id"], "event")
        self.assertFalse(elements[-1]["loop"])
        self.assertEqual(elements[-1]["timeout"], 4.0)

    def test_corner_is_gold_by_default_and_alert_when_asked(self):
        elements = app.scene({"sky"}, "12:34", "D12", "#FFFFFFFF", self.stack())
        corner = next(e for e in elements if e["id"] == "corner")
        self.assertEqual(corner["color"], app.CORNER_COLOR)
        self.assertEqual(app.CORNER_COLOR, "#C9A063FF")  # the plain noel-clock gold
        elements = app.scene({"sky"}, "12:34", "D12", "#FFFFFFFF", self.stack(),
                             corner_color=app.CORNER_ALERT)
        corner = next(e for e in elements if e["id"] == "corner")
        self.assertEqual(corner["color"], app.CORNER_ALERT)


class BarClient(unittest.TestCase):
    def make_bar(self):
        return app.Bar("10.0.4.20", app.APP, priority=70)

    def test_host_gets_a_scheme(self):
        self.assertEqual(self.make_bar().base, "http://10.0.4.20")
        self.assertEqual(app.Bar("https://bar.test/", app.APP).base, "https://bar.test")

    def test_clear_ignores_transport_errors(self):
        bar = self.make_bar()
        with mock.patch.object(bar, "_request", side_effect=app.BarError("gone")):
            bar.clear()

    def test_clear_ids_sends_delete_with_element_ids(self):
        bar = self.make_bar()
        with mock.patch.object(bar, "_request") as req:
            bar.clear_ids(["time_ghost", "overlay"])
        req.assert_called_once_with(
            "/api/display/draw", "DELETE",
            body={"application_name": app.APP, "element_ids": ["time_ghost", "overlay"]},
        )

    def test_draw_maps_409_to_busy(self):
        bar = self.make_bar()
        with mock.patch.object(bar, "_request", side_effect=http_error(409)):
            self.assertEqual(bar.draw([]), "busy")

    def test_draw_maps_unreachable_to_offline(self):
        bar = self.make_bar()
        with mock.patch.object(bar, "_request", side_effect=app.BarError("gone")):
            self.assertEqual(bar.draw([]), "offline")

    def test_draw_raises_on_a_bad_payload(self):
        bar = self.make_bar()
        with mock.patch.object(bar, "_request", side_effect=http_error(400)):
            with self.assertRaises(app.BarError):
                bar.draw([])

    def test_draw_includes_led_color_when_set(self):
        bar = self.make_bar()
        with mock.patch.object(bar, "_request") as req:
            bar.draw([{"id": "x", "type": "text"}], led_color="#FF2020FF")
        self.assertEqual(req.call_args.kwargs["body"]["led_notification_color"], "#FF2020FF")
        with mock.patch.object(bar, "_request") as req:
            bar.draw([{"id": "x", "type": "text"}])
        self.assertNotIn("led_notification_color", req.call_args.kwargs["body"])

    def test_upload_retries_a_timeout_then_succeeds(self):
        bar = self.make_bar()
        calls = []
        def fake(*args, **kwargs):
            calls.append(args)
            if len(calls) == 1:
                raise http_error(408)
        with tempfile.TemporaryDirectory() as tmp:
            asset = Path(tmp) / "a.anim"
            asset.write_bytes(b"x" * 100)
            with mock.patch.object(bar, "_request", side_effect=fake), \
                 mock.patch("app.time.sleep"):
                bar.upload(asset, "a.anim")
        self.assertEqual(len(calls), 2)

    def test_upload_gives_up_after_four_transient_errors(self):
        bar = self.make_bar()
        with tempfile.TemporaryDirectory() as tmp:
            asset = Path(tmp) / "a.anim"
            asset.write_bytes(b"x" * 100)
            with mock.patch.object(bar, "_request", side_effect=http_error(508)), \
                 mock.patch("app.time.sleep"):
                with self.assertRaises(app.BarError):
                    bar.upload(asset, "a.anim")


class AssetUploader(unittest.TestCase):
    def setUp(self):
        self.bar = mock.Mock()
        self.bar.upload = mock.Mock()

    def test_missing_file_is_retried_not_fatal(self):
        stack = app.stack_for(50)
        layers = app.Layers(self.bar, stack, directory=Path("no-such-dir"))
        self.assertEqual(layers.ready_ids, set())
        self.assertEqual(self.bar.upload.call_count, 0)

    def test_uploaded_layers_keep_their_element_ids(self):
        with tempfile.TemporaryDirectory() as tmp:
            stack = app.stack_for(50)
            for _eid, name, _x, _y in stack:
                (Path(tmp) / name).write_bytes(b"x" * 100)
            layers = app.Layers(self.bar, stack, directory=Path(tmp))
            layers.sync(stack)
            self.assertEqual(layers.ready_ids, {"sky", "scene", "overlay"})
            self.assertEqual(self.bar.upload.call_count, 3)

    def test_a_swapped_phase_uploads_only_the_new_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("doom_sky_noel.anim", "doom_scene_noel.anim",
                         "doom_sky_fin.anim", "doom_scene_fin.anim",
                         "doom_overlay_low.anim", "doom_overlay_high.anim"):
                (Path(tmp) / name).write_bytes(b"x" * 100)
            layers = app.Layers(self.bar, app.stack_for(0), directory=Path(tmp))
            layers.sync(app.stack_for(0))
            self.assertEqual(self.bar.upload.call_count, 3)
            layers.sync(app.stack_for(100))
            self.assertEqual(self.bar.upload.call_count, 6)

    def test_bootstrap_is_skipped_when_art_is_present(self):
        with tempfile.TemporaryDirectory() as tmp:
            for _eid, name, _x, _y in app.stack_for(100):
                (Path(tmp) / name).write_bytes(b"x" * 100)
            self.assertFalse(app.bootstrap_assets(
                [name for _eid, name, _x, _y in app.stack_for(100)],
                assets=Path(tmp), runner=mock.Mock()))


class Events(unittest.TestCase):
    def test_no_due_when_disabled(self):
        events = app.Events((1, 2), enabled=False, clock=lambda: 0.0)
        self.assertIsNone(events.next_due())
        self.assertFalse(events.is_due(999))

    def test_due_and_rescheduled_per_phase(self):
        clock = mock.Mock(return_value=0.0)
        events = app.Events((5, 5), clock=clock, uniform=lambda _a, _b: 5.0,
                            choice=lambda seq: seq[0])
        self.assertEqual(events.next_due(), 5.0)
        clock.return_value = 5.1
        self.assertTrue(events.is_due())
        eid, name, duration = events.pick(10, now=5.1)
        self.assertEqual(eid, "sleigh_cozy")
        self.assertEqual(name, "doom_sleigh_cozy.anim")
        self.assertAlmostEqual(events.due_at, 5.1 + duration + 5.0)

    def test_new_events_are_registered_and_missile_replaced_by_hal(self):
        self.assertIn("present", app.EVENTS)
        self.assertIn("rudolph", app.EVENTS)
        self.assertIn("hal", app.EVENTS)
        self.assertEqual(app.EVENTS["hal"], ("doom_hal.anim", 2.5))
        self.assertNotIn("missile", app.EVENTS)
        self.assertNotIn("doom_missile.anim", app.all_assets())
        self.assertIn("doom_hal.anim", app.all_assets())
        self.assertIn("rudolph", app.PHASE_EVENTS[2])
        self.assertIn("hal", app.PHASE_EVENTS[1])

    def test_calm_phase_pool_is_cozy_only(self):
        # Phase 0 must not fire the hijacked sleigh or the booby-trapped present.
        self.assertEqual(set(app.PHASE_EVENTS[0]), {"sleigh_cozy", "star", "gift", "whale_cozy"})
        for eid in app.PHASE_EVENTS[0]:
            self.assertIn(app.EVENTS[eid][0], app.all_assets())
        self.assertNotIn("sleigh", app.PHASE_EVENTS[0])
        self.assertNotIn("present", app.PHASE_EVENTS[0])
        self.assertNotIn("whales", app.PHASE_EVENTS[0])
        # The creepy ones (incl. the container-whale pod) stay from phase 1 up.
        self.assertIn("sleigh", app.PHASE_EVENTS[1])
        self.assertIn("present", app.PHASE_EVENTS[1])
        for phase in (1, 2, 3, 4):
            self.assertIn("whales", app.PHASE_EVENTS[phase])

    def test_trigger_times_and_hourly_phase_two_plus(self):
        for hour, minute in ((23, 59), (0, 0), (11, 11), (22, 22)):
            self.assertIsNotNone(app.trigger_event_for(instant(hour=hour, minute=minute), 10))
        self.assertIsNone(app.trigger_event_for(instant(hour=14, minute=0), 10))
        self.assertIsNotNone(app.trigger_event_for(instant(hour=14, minute=0), 50))
        self.assertIsNone(app.trigger_event_for(instant(hour=14, minute=1), 90))


class Bc250Probe(unittest.TestCase):
    def _probe(self, switch_state, watts_state, **kw):
        states = {"switch.bc": {"state": switch_state},
                  "sensor.watts": {"state": watts_state}}
        calls = []

        def fake_ha_get(url, token, entity, timeout=5.0):
            calls.append(entity)
            return states.get(entity)

        with mock.patch("app.ha_get", side_effect=fake_ha_get):
            probe = app.Bc250Probe("http://ha", "tok", "switch.bc", "sensor.watts",
                                   kw.get("watts_min", 30.0), kw.get("poll_s", 30.0))
            first = probe.boost(1000.0, 25.0)
            second = probe.boost(1001.0, 25.0)  # within poll_s: cached, no new HA call
        return first, second, len(calls), probe

    def test_on_and_crunching_gives_boost(self):
        first, second, calls, _ = self._probe("on", "58")
        self.assertEqual(first, 25.0)
        self.assertEqual(second, 25.0)
        self.assertEqual(calls, 2)  # switch + watts polled once

    def test_on_but_idle_below_watts_min_gives_nothing(self):
        first, _, _, _ = self._probe("on", "12")
        self.assertEqual(first, 0.0)

    def test_off_gives_nothing(self):
        first, _, _, _ = self._probe("off", "200")
        self.assertEqual(first, 0.0)

    def test_unreadable_watts_falls_back_to_switch(self):
        first, _, _, _ = self._probe("on", None)
        self.assertEqual(first, 25.0)

    def test_disabled_without_url_or_token(self):
        probe = app.Bc250Probe("", "tok", "switch.bc")
        self.assertFalse(probe.enabled)
        self.assertEqual(probe.boost(0.0, 25.0), 0.0)

    def test_ha_get_returns_none_on_http_error(self):
        with mock.patch("urllib.request.urlopen", side_effect=urllib.error.HTTPError(
                "http://ha/api/states/x", 404, "nope", {}, None)):
            self.assertIsNone(app.ha_get("http://ha", "tok", "x"))
        self.assertIsNone(app.ha_get("", "tok", "x"))
        self.assertIsNone(app.ha_get("http://ha", "", "x"))


class FrameBoost(unittest.TestCase):
    def test_boost_adds_level_but_reset_still_wins(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in app.all_assets():
                (Path(tmp) / name).write_bytes(b"x" * 100)
            bar = mock.Mock()
            args = app.build_parser().parse_args([
                "--mode", "haunted", "--level", "50", "--chaos", "off",
                "--events", "off", "--night", "off", "--calm-button", "off",
            ])
            start = instant(2026, 11, 15, 0, 0)
            doomsday = instant(2026, 12, 31, 23, 59)
            moment = instant(2026, 12, 5, 12, 0)
            layers = app.Layers(bar, app.stack_for_phase(0), directory=Path(tmp))
            _e, progress, _l = app.frame_elements(
                layers, moment, args, start, doomsday, boost=25.0)
            self.assertEqual(progress, 75.0)
            _e, progress, _l = app.frame_elements(
                layers, moment, args, start, doomsday, reset=True, boost=25.0)
            self.assertEqual(progress, 0.0)


class Sfx(unittest.TestCase):
    def test_write_all_is_deterministic_and_s16le(self):
        import sfx
        with tempfile.TemporaryDirectory() as tmp:
            first = sfx.write_all(tmp)
            second = sfx.write_all(tmp)
            self.assertEqual(set(first), set(sfx.SOUNDS))
            for name, path in first.items():
                data = path.read_bytes()
                self.assertEqual(data, second[name].read_bytes())
                self.assertEqual(len(data), int(round(sfx.duration(name) * sfx.RATE)) * 2)
                self.assertEqual(len(data) % 2, 0)  # s16le

    def test_audio_play_never_raises(self):
        bar = mock.Mock()
        bar._request.side_effect = OSError("bar offline")
        self.assertFalse(app.audio_play(bar, "doomsday-chime.snd"))
        bar._request.side_effect = None
        self.assertTrue(app.audio_play(bar, "doomsday-chime.snd"))
        body = bar._request.call_args.kwargs["body"]
        self.assertEqual(body, {"application_name": "doomsday-clock",
                                "path": "doomsday-chime.snd"})

    def test_event_sound_map(self):
        self.assertEqual(app.EVENT_SOUND["whale_cozy"], "chime")
        self.assertEqual(app.EVENT_SOUND["recognizer"], "zap")
        self.assertEqual(app.EVENT_SOUND.get("hal", app.EVENT_SOUND_DEFAULT), "glitch")


class TronEvents(unittest.TestCase):
    def test_recognizer_and_cycle_in_escalating_pools(self):
        self.assertNotIn("recognizer", app.PHASE_EVENTS[0])
        self.assertNotIn("cycle", app.PHASE_EVENTS[0])
        for phase in (1, 2, 3, 4):
            self.assertIn("recognizer", app.PHASE_EVENTS[phase])
        for phase in (2, 3, 4):
            self.assertIn("cycle", app.PHASE_EVENTS[phase])
        self.assertEqual(app.EVENTS["recognizer"], ("doom_recognizer.anim", 3.0))
        self.assertEqual(app.EVENTS["cycle"], ("doom_cycle.anim", 3.0))

    def test_tron_sprites_are_rectangular_and_on_canvas(self):
        for rows in (gen.RECOGNIZER, gen.CYCLE):
            w = len(rows[0])
            self.assertTrue(all(len(r) == w for r in rows))
            self.assertLessEqual(w, gen.W)
            self.assertLessEqual(len(rows), gen.H)
        # the cycle event really leaves a wall: frame 40 has tall cyan-ish columns
        # (alpha-blended, so classify by hue: blue much stronger than red)
        frame = gen.render("doom_cycle.anim", [40])[0]
        cols = [x for x in range(gen.W)
                if sum(1 for y in range(gen.H)
                       if (lambda r, g, b: b >= 150 and b - r >= 60)(
                           *frame[(y * gen.W + x) * 4:(y * gen.W + x) * 4 + 3])) >= 5]
        self.assertTrue(cols, "no neon wall behind the light cycle")


class ButtonOverride(unittest.TestCase):
    @staticmethod
    def _pb_varint(value):
        out = bytearray()
        while True:
            b = value & 0x7F
            value >>= 7
            if value:
                out.append(b | 0x80)
            else:
                out.append(b)
                return bytes(out)

    @classmethod
    def _pb_field(cls, num, wire, data):
        tag = cls._pb_varint((num << 3) | wire)
        if wire == 0:
            return tag + cls._pb_varint(data)
        return tag + cls._pb_varint(len(data)) + data

    @classmethod
    def _state_button(cls, button, action):
        body = cls._pb_field(1, 0, button) + cls._pb_field(2, 0, action)
        input_ev = cls._pb_field(1, 2, body)
        update = cls._pb_field(11, 2, input_ev)
        return cls._pb_field(2, 2, update)

    @classmethod
    def _state_encoder(cls, delta):
        # encoder_event (3) {delta: sint32} -> zigzag on the wire
        zigzag = (delta << 1) ^ (delta >> 31) if delta >= 0 else ((-delta) << 1) - 1
        body = cls._pb_field(1, 0, zigzag & 0xFFFFFFFF)
        input_ev = cls._pb_field(3, 2, body)
        update = cls._pb_field(11, 2, input_ev)
        return cls._pb_field(2, 2, update)

    def test_parse_encoder_steps_sums_signed_deltas(self):
        payload = self._state_encoder(3) + self._state_encoder(-2) + self._state_button(0, 0)
        self.assertEqual(app.parse_encoder_steps(payload), 1)
        self.assertEqual(app.parse_encoder_steps(self._state_button(0, 0)), 0)
        # a wheel click is an OK button press, not an encoder step
        self.assertEqual(app.parse_button_press(self._state_encoder(1), "ok"), 0)

    def test_listener_accepts_encoder_as_button(self):
        with mock.patch("app.threading.Thread") as thread:
            listener = app.ButtonListener("http://bar.test", button="encoder")
        self.assertEqual(listener.button, "encoder")
        thread.assert_called_once()

    def test_parse_button_press_matches_ok_and_ignores_others_and_releases(self):
        ok_press = self._state_button(0, 0)
        ok_omitted = self._pb_field(2, 2, self._pb_field(11, 2, self._pb_field(1, 2, b"")))
        back_press = self._state_button(1, 0)
        start_press = self._state_button(2, 0)
        ok_release = self._state_button(0, 1)

        self.assertEqual(app.parse_button_press(ok_press, 0), 1)
        self.assertEqual(app.parse_button_press(ok_press, "ok"), 1)
        self.assertEqual(app.parse_button_press(ok_omitted, "ok"), 1)
        self.assertEqual(app.parse_button_press(back_press, 0), 0)
        self.assertEqual(app.parse_button_press(back_press, "back"), 1)
        self.assertEqual(app.parse_button_press(start_press, "ok"), 0)
        self.assertEqual(app.parse_button_press(ok_release, 0), 0)
        self.assertEqual(app.parse_button_press(ok_press + back_press + ok_release + ok_press, 0), 2)

    def test_calm_override_forces_noel_clean_frame_at_progress_100(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in app.all_assets():
                (Path(tmp) / name).write_bytes(b"x" * 100)
            bar = mock.Mock()
            layers = app.Layers(bar, app.stack_for_phase(4), directory=Path(tmp))
            args = app.build_parser().parse_args([
                "--mode", "haunted", "--level", "100", "--chaos", "total",
                "--events", "on", "--night", "off",
            ])
            start = instant(2026, 11, 15, 0, 0)
            doomsday = instant(2026, 12, 31, 23, 59)
            moment = instant(2026, 12, 24, 23, 15)
            elements, progress, led_color = app.frame_elements(
                layers, moment, args, start, doomsday,
                events=(("doom_hal.anim", 2.5),), calm_override=True,
            )

        self.assertEqual(progress, 100.0)
        self.assertIsNone(led_color)
        front = [e for e in elements if e.get("display", "front") == "front"]
        self.assertEqual([e["id"] for e in front], ["sky", "scene", "corner", "time"])
        self.assertEqual(front[0]["path"], "doom_sky_noel.anim")
        self.assertEqual(front[1]["path"], "doom_scene_noel.anim")
        self.assertEqual(front[2]["text"], "M45")
        self.assertEqual(front[3]["text"], "23:15")
        self.assertEqual(front[3]["color"], app.PHASE_COLORS[0])

        back_texts = [e["text"] for e in elements if e.get("display") == "back" and e["type"] == "text"]
        self.assertIn("SANTA.AI MONITOR", back_texts)
        self.assertIn("HUMAN OVERRIDE", back_texts)
        self.assertIn("OK: CLOCK RESTORED", back_texts)
        for t in back_texts:
            self.assertNotIn("DEFCON", t.upper())
            self.assertNotRegex(t.upper(), r"\bDF\d")

    def test_main_button_press_wakes_clears_event_and_draws_calm_noel(self):
        fake_bar = mock.Mock()
        fake_bar.draw.return_value = "ok"
        calm_listener = mock.Mock()
        reset_listener = mock.Mock()
        reset_listener.pressed.return_value = 0
        # 1st check (before first minute draw): 0 -> draws minute+trigger;
        # 2nd check (woken by button press mid-event): 1 -> wipes event and draws calm NOEL;
        # 3rd wait raises KeyboardInterrupt.
        calm_listener.pressed.side_effect = [0, 1]
        fake_event = mock.Mock()
        fake_event.wait.side_effect = [None, KeyboardInterrupt]
        with mock.patch("app.Bar", return_value=fake_bar), \
             mock.patch("app.bootstrap_assets"), \
             mock.patch("app.ButtonListener", side_effect=[calm_listener, reset_listener]), \
             mock.patch("app.threading.Event", return_value=fake_event), \
             mock.patch("app.trigger_event_for", return_value="hal"):
            code = app.main(["--host", "bar.test", "--level", "100", "--chaos", "total",
                             "--events", "on", "--night", "off", "--calm-button", "ok",
                             "--sound-button", "off"])
        self.assertEqual(code, 0)
        fake_bar.clear_ids.assert_called_once()
        cleared = fake_bar.clear_ids.call_args.args[0]
        self.assertIn("event", cleared)
        last_elements, last_kwargs = fake_bar.draw.call_args.args[0], fake_bar.draw.call_args.kwargs
        self.assertNotIn("led_notification_color", last_kwargs)
        self.assertIsNone(last_kwargs.get("led_color"))
        front_ids = [e["id"] for e in last_elements if e.get("display", "front") == "front"]
        self.assertEqual(front_ids, ["sky", "scene", "corner", "time"])
        self.assertEqual(last_elements[0]["path"], "doom_sky_noel.anim")
        back_texts = [e["text"] for e in last_elements if e.get("display") == "back" and e["type"] == "text"]
        self.assertIn("HUMAN OVERRIDE", back_texts)
        self.assertIn("OK: CLOCK RESTORED", back_texts)

    def test_reset_button_rewinds_doomsday_level_to_zero(self):
        fake_bar = mock.Mock()
        fake_bar.draw.return_value = "ok"
        reset_listener = mock.Mock()
        reset_listener.pressed.side_effect = [1, 0, 0]   # one press, then nothing
        fake_event = mock.Mock()
        fake_event.wait.side_effect = [None, None, KeyboardInterrupt]
        with mock.patch("app.Bar", return_value=fake_bar), \
             mock.patch("app.bootstrap_assets"), \
             mock.patch("app.ButtonListener", return_value=reset_listener), \
             mock.patch("app.threading.Event", return_value=fake_event):
            code = app.main(["--host", "bar.test", "--level", "100", "--chaos", "total",
                             "--events", "off", "--night", "off",
                             "--calm-button", "off", "--reset-button", "start", "--sound-button", "off"])
        self.assertEqual(code, 0)
        # The frame drawn right after the reset press is a clean level-0 NOEL frame
        # (timed rewind: it stays at 0 for --reset-seconds, then haunted resumes).
        elements, kwargs = fake_bar.draw.call_args.args[0], fake_bar.draw.call_args.kwargs
        front_ids = [e["id"] for e in elements if e.get("display", "front") == "front"]
        self.assertEqual(front_ids, ["sky", "scene", "corner", "time"])
        self.assertEqual(elements[0]["path"], "doom_sky_noel.anim")
        corner = next(e for e in elements if e["id"] == "corner")
        self.assertEqual(corner["color"], app.CORNER_COLOR)
        self.assertNotIn("led_notification_color", kwargs)
        back_texts = [e["text"] for e in elements if e.get("display") == "back" and e["type"] == "text"]
        self.assertIn("RESET", back_texts)
        self.assertIn("DOOMSDAY: 0% [MANUAL]", back_texts)

    def test_frame_elements_reset_forces_level_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in app.all_assets():
                (Path(tmp) / name).write_bytes(b"x" * 100)
            bar = mock.Mock()
            layers = app.Layers(bar, app.stack_for_phase(4), directory=Path(tmp))
            args = app.build_parser().parse_args([
                "--mode", "haunted", "--level", "100", "--chaos", "total",
                "--events", "off", "--night", "off", "--calm-button", "off",
            ])
            start = instant(2026, 11, 15, 0, 0)
            doomsday = instant(2026, 12, 31, 23, 59)
            moment = instant(2026, 12, 24, 23, 15)
            elements, progress, led_color = app.frame_elements(
                layers, moment, args, start, doomsday, reset=True)
        self.assertEqual(progress, 0.0)
        self.assertIsNone(led_color)
        front = [e for e in elements if e.get("display", "front") == "front"]
        self.assertEqual([e["id"] for e in front], ["sky", "scene", "corner", "time"])
        self.assertEqual(front[0]["path"], "doom_sky_noel.anim")
        back_texts = [e["text"] for e in elements if e.get("display") == "back" and e["type"] == "text"]
        self.assertIn("RESET", back_texts)


class DrawLoop(unittest.TestCase):
    def test_busy_is_retried_then_succeeds(self):
        bar = mock.Mock()
        bar.draw.side_effect = ["busy", "ok"]
        with mock.patch("app.time.sleep"), mock.patch("app.time.monotonic", side_effect=[0, 5, 10]):
            self.assertTrue(app.draw_scene(bar, [], patience=30))

    def test_gives_up_on_a_dead_bar_after_two_tries(self):
        bar = mock.Mock()
        bar.draw.return_value = "offline"
        with mock.patch("app.time.sleep"), mock.patch("app.time.monotonic", return_value=0):
            self.assertFalse(app.draw_scene(bar, []))


class Startup(unittest.TestCase):
    def test_first_draw_in_haunted_mode_with_calm_chaos_off(self):
        fake_bar = mock.Mock()
        fake_bar.draw.return_value = "ok"
        fake_event = mock.Mock()
        fake_event.wait.side_effect = KeyboardInterrupt
        with mock.patch("app.Bar", return_value=fake_bar), \
             mock.patch("app.bootstrap_assets"), \
             mock.patch("app.threading.Event", return_value=fake_event):
            code = app.main(["--host", "bar.test", "--level", "50", "--chaos", "off",
                             "--events", "off", "--night", "off", "--calm-button", "off",
                             "--reset-button", "off", "--sound-button", "off"])
        self.assertEqual(code, 0)
        elements = fake_bar.draw.call_args.args[0]
        front_ids = [e["id"] for e in elements if e.get("display", "front") == "front"]
        back_ids = [e["id"] for e in elements if e.get("display") == "back"]
        self.assertEqual(front_ids, ["sky", "scene", "corner", "time"])
        self.assertEqual(elements[0]["path"], "doom_sky_noel.anim")
        self.assertEqual(elements[1]["path"], "doom_scene_noel.anim")
        self.assertIn("back_title", back_ids)

    def test_first_draw_in_linear_mode(self):
        fake_bar = mock.Mock()
        fake_bar.draw.return_value = "ok"
        fake_event = mock.Mock()
        fake_event.wait.side_effect = KeyboardInterrupt
        with mock.patch("app.Bar", return_value=fake_bar), \
             mock.patch("app.bootstrap_assets"), \
             mock.patch("app.threading.Event", return_value=fake_event):
            code = app.main(["--host", "bar.test", "--mode", "linear",
                             "--level", "0", "--events", "off", "--night", "off",
                             "--calm-button", "off", "--reset-button", "off", "--sound-button", "off"])
        self.assertEqual(code, 0)
        self.assertEqual(fake_bar.clear.call_count, 2)  # at startup and on quit
        elements = fake_bar.draw.call_args.args[0]
        front_ids = [e["id"] for e in elements if e.get("display", "front") == "front"]
        back_ids = [e["id"] for e in elements if e.get("display") == "back"]
        self.assertEqual(front_ids, ["sky", "scene", "corner", "time", "overlay"])
        self.assertEqual(elements[0]["path"], "doom_sky_noel.anim")
        self.assertEqual(elements[1]["path"], "doom_scene_noel.anim")
        self.assertIn("back_title", back_ids)


class GeneratedArt(unittest.TestCase):
    def test_app_and_generator_agree_on_asset_names(self):
        expected = set(app.all_assets())
        self.assertEqual(expected, set(gen.ASSETS))
        self.assertIn("doom_hal.anim", gen.ASSETS)
        self.assertNotIn("doom_missile.anim", gen.ASSETS)
        for phase_pool in app.PHASE_EVENTS:
            for eid in phase_pool:
                self.assertIn(eid, app.EVENTS)
                self.assertIn(app.EVENTS[eid][0], gen.ASSETS)

    def test_loops_wrap_at_frame_300(self):
        for name in sorted(gen.ASSETS):
            if gen.ASSETS[name][0] != "loop":
                continue
            with self.subTest(asset=name):
                self.assertEqual(bytes(gen.render(name, [0])[0]),
                                 bytes(gen.render(name, [gen.FRAMES])[0]))

    def test_every_asset_is_72x16_rgba(self):
        for name in sorted(gen.ASSETS):
            with self.subTest(asset=name):
                frames = gen.render(name, [0])
                self.assertEqual(len(frames[0]), 72 * 16 * 4)

    def test_ground_is_an_organic_hill_not_a_sawtooth(self):
        tops = [gen.hill_top(x) for x in range(gen.W)]
        self.assertGreater(max(tops) - min(tops), 1)
        self.assertNotEqual(tops[:7], tops[7:14])  # no regular 7-px repeat

    def test_scene_ground_keeps_the_digit_band_clear(self):
        for name in ("doom_scene_noel.anim", "doom_night_scene_noel.anim",
                     "doom_scene_anomalie.anim", "doom_night_scene_anomalie.anim"):
            with self.subTest(asset=name):
                frame = gen.render(name, [0])[0]
                # y 0..12 must stay clear; the hill may start at y=13 there
                for y in range(0, 13):
                    for x in range(19, 54):
                        self.assertEqual(frame[(y * gen.W + x) * 4 + 3], 0,
                                         f"{name} pixel ({x},{y}) not transparent")

    def test_calm_sky_uses_drifting_bands_not_point_flakes(self):
        # The calm sky borrows the plain noel-clock model: soft drifting
        # snowdrift bands, no falling point flakes (dots on 72x16 read as
        # noise). Check the band painter directly (night paints opaque, so
        # exact colours): bands must exist but stay out of the digit band
        # (x 19..53) and the corner countdown (x 53..70, y<=5).
        snow_cols = {gen.C["snow"][:3], gen.C["snow_shadow"][:3]}
        fr = gen.blank()
        gen.snowdrift_bands(fr, 0, night=True)
        band_px = {(x, y) for y in range(gen.H) for x in range(gen.W)
                   if tuple(fr[(y * gen.W + x) * 4:(y * gen.W + x) * 4 + 3]) in snow_cols}
        self.assertTrue(band_px, "no snowdrift bands painted")
        for x, y in band_px:
            self.assertFalse(19 <= x <= 53, f"band pixel in digit band at ({x},{y})")
            self.assertFalse(53 <= x <= 70 and y <= 5, f"band pixel over corner at ({x},{y})")
        # ...and the rendered calm skies really contain bright band pixels on
        # the side strips (outside the digit band).
        for name in ("doom_sky_noel.anim", "doom_night_sky_noel.anim"):
            with self.subTest(asset=name):
                frame = gen.render(name, [0])[0]
                bright = sum(1 for y in range(12)
                             for x in list(range(0, 19)) + list(range(54, gen.W))
                             if sum(frame[(y * gen.W + x) * 4:(y * gen.W + x) * 4 + 3]) > 250)
                self.assertGreater(bright, 20, f"{name}: no drift bands in the side strips")

    def test_anomalie_sky_flickers_static_not_snow(self):
        # Weird minutes use TV-static noise, not falling flakes: no ice-blue
        # flake pixels, but bright noise pixels that change every frame.
        # (put() blends alpha over the opaque background, so classify by
        # brightness: static >= ~279, fog <= ~170, glitch bands < 250 off-band.)
        def bright_noise(frame):
            return {(x, y) for y in range(gen.H) for x in range(gen.W)
                    if sum(frame[(y * gen.W + x) * 4:(y * gen.W + x) * 4 + 3]) > 250}

        frames = {f: gen.render("doom_sky_anomalie.anim", [f])[0] for f in (0, 1, 150)}
        for f, frame in frames.items():
            with self.subTest(frame=f):
                for y in range(gen.H):
                    for x in range(gen.W):
                        r, g, b = frame[(y * gen.W + x) * 4:(y * gen.W + x) * 4 + 3]
                        self.assertFalse(b >= 140 and b - r >= 25,
                                         f"ice flake pixel in sky_anomalie frame {f} at ({x},{y})")
                self.assertTrue(bright_noise(frame), "no static noise pixels")
        self.assertNotEqual(bright_noise(frames[0]), bright_noise(frames[1]),
                            "static noise does not flicker between frames")

    def test_whale_event_is_a_moving_container_pod(self):
        # Sprites: rectangular rows, inside the 72x16 canvas.
        for rows in (gen.WHALE, gen.WHALE_SMALL, gen.WHALE_COZY):
            with self.subTest(sprite=len(rows)):
                w = len(rows[0])
                self.assertTrue(all(len(r) == w for r in rows))
                self.assertLessEqual(w, gen.W)
                self.assertLessEqual(len(rows), gen.H)
        docker = gen.C["docker"][:3]
        # The pod event moves and carries docker-blue whale pixels.
        f0 = gen.render("doom_whales.anim", [0])[0]
        f30 = gen.render("doom_whales.anim", [30])[0]
        self.assertNotEqual(bytes(f0), bytes(f30))
        self.assertTrue(any(tuple(f30[i:i + 3]) == docker
                            for i in range(0, len(f30), 4)))
        # The cozy variant is a single whale with a crimson Santa hat.
        cozy = gen.render("doom_whale_cozy.anim", [30])[0]
        self.assertTrue(any(tuple(cozy[i:i + 3]) == docker
                            for i in range(0, len(cozy), 4)))
        hat = gen.C["crimson"][:3]
        self.assertTrue(any(tuple(cozy[i:i + 3]) == hat
                            for i in range(0, len(cozy), 4)))

    def test_snowman_stands_on_the_snow_hill(self):
        # The snowman is drawn one row up (y=5..14) and the hill dips to y=15
        # under it (x 58..68), so its feet rest ON the snow crest instead of
        # sinking into it: y=14 is the snowman's own bottom row (bright snow,
        # not the shadow line), y=15 is the crest, and the hat at y=5 is clear.
        frame = gen.render("doom_scene_noel.anim", [0])[0]
        hat = frame[(5 * gen.W + 63) * 4:(5 * gen.W + 63) * 4 + 4]
        self.assertEqual(tuple(hat), (34, 38, 48, 255))  # coal hat visible at y=5
        for y, expected in ((14, (235, 245, 255, 255)), (15, (235, 245, 255, 255))):
            px = frame[(y * gen.W + 63) * 4:(y * gen.W + 63) * 4 + 4]
            self.assertEqual(tuple(px), expected,
                             f"snowman column x=63 y={y} unexpected pixel")

    def test_fog_overlay_is_grey_and_limited_to_fog_banks(self):
        for f in (0, 100, 200, 299):
            frame = gen.render("doom_fog.anim", [f])[0]
            for i in range(0, len(frame), 4):
                r, g, b, a = frame[i:i + 4]
                if a:
                    # grey fog: channels close together, no saturated glitch colour
                    self.assertLessEqual(max(r, g, b) - min(r, g, b), 30)
                    self.assertLessEqual(a, 70)

    def test_calm_night_snowman_wears_a_santa_hat_not_a_robot_helmet(self):
        frame = gen.render("doom_night_scene_noel.anim", [0])[0]
        # Hat row y=6, x=61..65: crimson Santa hat (R high, B low), not steel grey.
        idx = (6 * gen.W + 63) * 4
        r, g, b, a = frame[idx:idx + 4]
        self.assertEqual(a, 255)
        self.assertGreater(r, 200)
        self.assertLess(b, 80)
        # Day calm keeps the coal hat.
        frame = gen.render("doom_scene_noel.anim", [0])[0]
        r, g, b, a = frame[idx:idx + 4]
        self.assertLess(r, 80)
        self.assertLess(b, 80)

    def test_right_edge_gauge_is_removed(self):
        for name in ("doom_scene_noel.anim", "doom_scene_anomalie.anim",
                     "doom_night_scene_noel.anim", "doom_night_scene_anomalie.anim"):
            with self.subTest(asset=name):
                frame = gen.render(name, [0])[0]
                # y 6..11 must stay clear (the snow hill may own y>=12 there)
                for y in range(6, 12):
                    for x in (69, 70):
                        alpha = frame[(y * gen.W + x) * 4 + 3]
                        self.assertEqual(alpha, 0, f"{name} pixel ({x},{y}) not transparent")

    def test_night_assets_are_strictly_opaque(self):
        for name in sorted(gen.ASSETS):
            if not name.startswith("doom_night_"):
                continue
            with self.subTest(asset=name):
                frame = gen.render(name, [0])[0]
                alphas = {frame[i + 3] for i in range(0, len(frame), 4)}
                self.assertLessEqual(alphas, {0, 255})

    def test_color_channel_order_rgba_and_encoded_bgra(self):
        frame = gen.render("doom_scene_noel.anim", [0])[0]
        # Crimson gift at (2, 14) must have R > 200 and B < 80 in RGBA
        idx = (14 * gen.W + 2) * 4
        r, g, b, a = frame[idx:idx + 4]
        self.assertGreater(r, 200)
        self.assertLess(b, 80)
        self.assertEqual(a, 255)
        # And when written to .anim, frame 0 payload must be BGRA (B < 80, R > 200)
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "test.anim"
            gen.write_anim(out, [frame])
            raw = out.read_bytes()
            head_sz = struct.calcsize(gen.HEADER)
            sect_len = 12 + len(b"default\0")
            # Frame 0 header: <BHH (5 bytes), then raw 72*16*4 BGRA bytes
            payload_start = head_sz + sect_len + 5
            fb, fg, fr_, fa = raw[payload_start + idx:payload_start + idx + 4]
            self.assertLess(fb, 80)
            self.assertGreater(fr_, 200)
            self.assertEqual(fa, 255)


if __name__ == "__main__":
    unittest.main()
