"""Tests for noel-clock: colours, clock text, scene order, the minute sleep, the
bar client's retry and status mapping, and the asset uploader.

Stdlib only and no bar: the HTTP transport is stubbed, so nothing leaves this
process. Assets are written to a temporary directory, never to assets/.

    python -m unittest discover -s apps/noel-clock -p "test_*.py" -v
"""
import argparse
import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import anim
import app
import glyphs
import ha


def http_error(code):
    return urllib.error.HTTPError("http://bar.test/asset", code, "probe", {}, None)


def anim_header(path):
    """(frames, fps) from a BUSY Bar .anim "bicycle1" header.

    Layout from tools/make_anim.py: struct "<8s BBBB HHBB II II" — the 8-byte
    magic, then flags, width, height, colour mode, two 16-bit lengths, fps (byte
    16), pad, two chunk lengths, section count, and finally the frame count as
    the uint32 at bytes 30:34, little endian.
    """
    data = Path(path).read_bytes()[:34]
    if data[:8] != b"bicycle1":
        raise AssertionError(f"{path}: not a bicycle1 .anim (magic {data[:8]!r})")
    return int.from_bytes(data[30:34], "little"), data[16]


class ParseColor(unittest.TestCase):
    def test_six_digits_get_opaque_alpha(self):
        self.assertEqual(app.parse_color("FFD27A"), "#FFD27AFF")

    def test_hash_and_case_do_not_matter(self):
        self.assertEqual(app.parse_color("#ffd27a"), "#FFD27AFF")
        self.assertEqual(app.parse_color("  #FfD27aFF "), "#FFD27AFF")

    def test_rejects_bad_length_and_bad_digits(self):
        for value in ("FFD27", "GGGGGG", "FFD27AFF00", "#FF", ""):
            with self.subTest(value=value):
                with self.assertRaises(argparse.ArgumentTypeError):
                    app.parse_color(value)


class ClockText(unittest.TestCase):
    def at(self, hour, minute=5):
        return datetime(2026, 12, 25, hour, minute)

    def test_hour12_midnight_becomes_twelve(self):
        self.assertEqual(app.clock_text(self.at(0), True), "12:05")

    def test_hour12_drops_the_leading_zero(self):
        self.assertEqual(app.clock_text(self.at(13), True), "1:05")

    def test_24h_keeps_the_leading_zero(self):
        self.assertEqual(app.clock_text(self.at(0), False), "00:05")

    def test_midnight_exactly(self):
        self.assertEqual(app.clock_text(datetime(2026, 12, 25), True), "12:00")
        self.assertEqual(app.clock_text(datetime(2026, 12, 25), False), "00:00")


class Scene(unittest.TestCase):
    def test_time_is_the_last_element(self):
        elements = app.scene({"sky", "scene"}, "09:41", "#FFD27AFF")
        self.assertEqual([e["id"] for e in elements], ["sky", "scene", "time"])
        self.assertEqual(elements[-1]["type"], "text")
        self.assertEqual(elements[-1]["text"], "09:41")

    def test_animation_dict_is_exactly_the_bar_schema(self):
        elements = app.scene({"sky"}, "09:41", "#FFD27AFF")
        self.assertEqual(elements[0],
                         {"id": "sky", "type": "animation", "path": "noel_sky_neige.anim",
                          "x": 0, "y": 0, "loop": True})

    def test_a_missing_layer_is_skipped_without_reordering(self):
        # no sky uploaded: the scene stays below ground/garland, time stays last
        elements = app.scene({"scene", "ground"}, "09:41", "#FFD27AFF")
        self.assertEqual([e["id"] for e in elements], ["scene", "ground", "time"])

    def test_the_moon_layer_is_gone(self):
        self.assertEqual([eid for eid, _name, _x, _y in app.STACK],
                         ["sky", "scene", "ground", "garland"])
        self.assertNotIn("moon", [eid for eid, _name, _x, _y in app.STACK])

    def test_nothing_uploaded_leaves_the_time_alone(self):
        elements = app.scene(set(), "1:05", "#FFFFFFFF")
        self.assertEqual([e["id"] for e in elements], ["time"])
        self.assertEqual(elements[0]["text"], "1:05")

    def test_style_and_weather_choose_the_assets(self):
        self.assertEqual([(eid, name) for eid, name, _x, _y in app.stack_for("sapin", "neige")],
                         [("sky", "noel_sky_neige.anim"),
                          ("scene", "noel_scene_sapin.anim"),
                          ("ground", "noel_ground_snow.anim"),
                          ("garland", "noel_garland.anim")])
        self.assertEqual(app.STACK, app.stack_for("sapin", "neige"))

    def test_a_new_theme_needs_only_a_map_entry(self):
        app.WEATHERS["__probe__"] = "probe_sky.anim"
        try:
            elements = app.scene({"sky"}, "09:41", "#FFFFFFFF",
                                 stack=app.stack_for("sapin", "__probe__"))
        finally:
            del app.WEATHERS["__probe__"]
        self.assertEqual(elements[0]["path"], "probe_sky.anim")


class NextMinute(unittest.TestCase):
    def test_lands_just_after_the_minute(self):
        for now, expected in ((30.0, 30.05), (59.9, 0.2), (0.0, 60.05)):
            with self.subTest(now=now):
                with mock.patch("app.time.time", return_value=now):
                    self.assertAlmostEqual(app.seconds_to_next_minute(), expected, places=2)

    def test_never_zero_or_negative(self):
        for now in (0.0, 12.345, 30.0, 59.9, 59.99):
            with self.subTest(now=now):
                with mock.patch("app.time.time", return_value=now):
                    self.assertGreater(app.seconds_to_next_minute(), 0)


class FakeClock:
    def __init__(self, now=0.0):
        self.now = now

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class Look(unittest.TestCase):
    def test_random_axes_pick_from_their_own_pool(self):
        pools = []

        def pick(pool):
            pools.append(sorted(pool))
            return pool[0]

        with mock.patch("app.random.choice", side_effect=pick):
            look = app.Look("sapin", "random", "random", 60, clock=FakeClock())
        self.assertEqual(pools[0], sorted(app.WEATHERS))
        self.assertEqual(pools[1], sorted(app.MOONS))
        self.assertIn(look.weather, app.WEATHERS)
        self.assertIn(look.moon, app.MOONS)

    def test_fixed_choices_are_never_replaced(self):
        clock = FakeClock()
        with mock.patch("app.random.choice",
                        side_effect=AssertionError("a fixed axis was re-picked")):
            look = app.Look("sapin", "blizzard", "crescent", 60, clock=clock)
            clock.advance(3600)
            self.assertTrue(look.due())
            look.roll()
        self.assertEqual((look.weather, look.moon), ("blizzard", "crescent"))

    def test_reroll_zero_never_rolls(self):
        clock = FakeClock()
        with mock.patch("app.random.choice",
                        side_effect=AssertionError("picked with --reroll 0")):
            look = app.Look("sapin", "neige", "full", 0, clock=clock)
            clock.advance(10 * 24 * 3600)
            self.assertFalse(look.due())

    def test_due_fires_at_the_boundary_only(self):
        clock = FakeClock()
        with mock.patch("app.random.choice", side_effect=lambda pool: pool[0]):
            look = app.Look("sapin", "random", "random", 1.0, clock=clock)
            self.assertFalse(look.due())
            clock.advance(59.9)
            self.assertFalse(look.due())
            clock.advance(0.2)
            self.assertTrue(look.due())

    def test_stack_follows_the_choices_in_sky_scene_order(self):
        stack = app.Look("sapin", "aurore", "blue", 0, clock=FakeClock()).stack()
        self.assertEqual([(eid, name) for eid, name, _x, _y in stack],
                         [("sky", "noel_sky_aurore.anim"),
                          ("scene", "noel_scene_sapin.anim"),
                          ("ground", "noel_ground_snow.anim"),
                          ("garland", "noel_garland.anim")])
        ids = [e["id"] for e in app.scene({"sky", "scene", "ground", "garland"},
                                          "09:41", "#FFFFFFFF", stack)]
        self.assertEqual(ids, ["sky", "scene", "ground", "garland", "time"])

    def test_roll_restarts_the_countdown(self):
        clock = FakeClock()
        with mock.patch("app.random.choice", side_effect=lambda pool: pool[0]):
            look = app.Look("sapin", "random", "random", 1.0, clock=clock)
            clock.advance(60.1)
            self.assertTrue(look.due())
            look.roll()
            self.assertFalse(look.due(), "roll did not reset chosen_at")
            clock.advance(59.9)
            self.assertFalse(look.due())
            clock.advance(0.2)
            self.assertTrue(look.due())


class LookReal(unittest.TestCase):
    CFG = {"url": "http://ha.test", "token": "secret-token", "entity": "weather.maison"}

    def make(self, weather="real", moon="full", home=CFG, moon_at=None, reroll=0,
             entity=CFG["entity"]):
        return app.Look("sapin", weather, moon, reroll, clock=FakeClock(), home=home,
                        entity=entity,
                        moon_at=moon_at or (lambda: datetime(2024, 4, 8, 18, 21,
                                                             tzinfo=timezone.utc)))

    def test_real_weather_uses_the_ha_state_and_its_attributes(self):
        with mock.patch("app.ha.weather_state",
                        return_value=("snowy", {"wind_speed": 50,
                                                "wind_speed_unit": "km/h"})):
            self.assertEqual(self.make().weather, "blizzard")
        with mock.patch("app.ha.weather_state", return_value=("fog", {})):
            self.assertEqual(self.make().weather, "brouillard")

    def test_no_ha_config_falls_back_to_random(self):
        noise = io.StringIO()
        with mock.patch("app.random.choice", return_value="pluie"), \
             contextlib.redirect_stderr(noise):
            look = self.make(home=None, entity="weather.pirateweather")
        self.assertEqual(look.weather, "pluie")
        text = noise.getvalue()
        self.assertIn("[err]", text)
        self.assertIn("HA_URL/HA_TOKEN", text)
        self.assertIn("entity=weather.pirateweather", text)
        self.assertIn("random sky instead", text)

    def test_missing_entity_falls_back_and_names_the_problem(self):
        noise = io.StringIO()
        home = dict(self.CFG, entity=None)
        with mock.patch("app.random.choice", return_value="claire"), \
             contextlib.redirect_stderr(noise):
            look = self.make(home=home, entity=None)
        self.assertEqual(look.weather, "claire")
        self.assertIn("[err]", noise.getvalue())
        self.assertIn("no weather entity", noise.getvalue())
        self.assertNotIn("secret-token", noise.getvalue())

    def test_ha_failure_falls_back_without_leaking_the_token(self):
        noise = io.StringIO()
        with mock.patch("app.ha.weather_state",
                        side_effect=ha.HAError("HTTP 401 for weather.maison")), \
             mock.patch("app.random.choice", return_value="neige"), \
             contextlib.redirect_stderr(noise):
            look = self.make(entity="weather.pirateweather")
        self.assertEqual(look.weather, "neige")
        text = noise.getvalue()
        self.assertIn("[err]", text)
        self.assertIn("HTTP 401", text)
        self.assertIn("entity=weather.pirateweather", text)
        self.assertIn("random sky", text)
        self.assertNotIn("secret-token", text)

    def test_unmapped_state_falls_back_to_random(self):
        noise = io.StringIO()
        with mock.patch("app.ha.weather_state", return_value=("volcanic", {})), \
             mock.patch("app.random.choice", return_value="aurore"), \
             contextlib.redirect_stderr(noise):
            look = self.make()
        self.assertEqual(look.weather, "aurore")
        self.assertIn("volcanic", noise.getvalue())

    def test_real_weather_is_read_once_per_roll_not_per_second(self):
        clock = FakeClock()
        with mock.patch("app.ha.weather_state", return_value=("sunny", {})) as read:
            look = app.Look("sapin", "real", "full", 0.01, clock=clock, home=self.CFG)
            self.assertEqual(read.call_count, 1)
            self.assertFalse(look.due())
            clock.advance(1.0)
            self.assertTrue(look.due())
            look.roll()
            self.assertEqual(read.call_count, 2)
        self.assertEqual(look.weather, "claire")

    def test_real_moon_uses_the_local_phase(self):
        look = self.make(weather="neige", moon="real",
                         moon_at=lambda: datetime(2024, 4, 23, 23, 49,
                                                  tzinfo=timezone.utc))
        self.assertEqual(look.moon, "full")


class FakeLayers:
    def __init__(self, done=("sky", "scene", "ground", "garland")):
        self.done = set(done)
        self.stack = app.STACK
        self.synced = []
        self.ensured = []

    def sync(self, stack=None):
        self.synced.append(stack)
        if stack is not None:
            self.stack = stack
        return self.done

    def ensure(self, name):
        self.ensured.append(name)
        return True


class FakeCaps:
    def __init__(self):
        self.calls = []
        self.element = {"id": "snowcaps", "type": "animation",
                        "path": "snowcaps_0.anim", "x": 0, "y": 0, "loop": False}

    def refresh(self, text):
        self.calls.append(text)
        return self.element


class Tick(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock()
        self.layers = FakeLayers()
        self.bar = DrawBar(["ok"] * 10)

    def run_tick(self, look):
        draws = []
        with mock.patch("app.draw_scene",
                        side_effect=lambda *a, **k: draws.append(1) or True), \
             mock.patch("builtins.print"):
            app.tick(self.bar, look, self.layers, "#FFFFFFFF", False,
                     today=date(2026, 11, 28))
        return draws

    def test_a_reroll_happens_at_the_boundary_and_costs_no_extra_draw(self):
        picks = ["neige", "full", "blizzard", "crescent"]
        with mock.patch("app.random.choice", side_effect=picks):
            look = app.Look("sapin", "random", "random", 0.01, clock=self.clock)
            self.assertEqual((look.weather, look.moon), ("neige", "full"))
            self.assertEqual(len(self.run_tick(look)), 1)
            self.assertEqual((look.weather, look.moon), ("neige", "full"),
                             "rolled before the boundary")
            self.clock.advance(1.0)     # 0.01 min = 0.6 s
            self.assertEqual(len(self.run_tick(look)), 1)
        self.assertEqual((look.weather, look.moon), ("blizzard", "crescent"))
        self.assertEqual([name for _id, name, _x, _y in self.layers.stack],
                         ["noel_sky_blizzard.anim", "noel_scene_sapin.anim",
                          "noel_ground_snow.anim", "noel_garland.anim"])

    def test_reroll_zero_draws_once_a_minute_without_changing_the_look(self):
        with mock.patch("app.random.choice",
                        side_effect=AssertionError("picked with --reroll 0")):
            look = app.Look("sapin", "neige", "full", 0, clock=self.clock)
            for _ in range(3):
                self.clock.advance(61)
                self.assertEqual(len(self.run_tick(look)), 1)
        self.assertEqual((look.weather, look.moon), ("neige", "full"))

    def test_the_caps_ride_in_the_minute_draw(self):
        bar = Recorder()
        layers = FakeLayers()
        caps = FakeCaps()
        look = app.Look("sapin", "neige", "full", 0, clock=self.clock)
        with mock.patch("builtins.print"):
            app.tick(bar, look, layers, "#FFFFFFFF", False,
                     today=date(2026, 12, 24), caps=caps)
        self.assertEqual(len(bar.draws), 1, "the overlay cost an extra draw")
        self.assertEqual(len(caps.calls), 1)
        self.assertEqual([e["id"] for e in bar.draws[0]],
                         ["sky", "scene", "ground", "garland",
                          "xmas", "time", "snowcaps"])


class RerollFlip(unittest.TestCase):
    """A reroll flips the drawn sky path in the same single draw."""

    def test_a_reroll_flips_the_drawn_sky_path_in_one_shot(self):
        class Bar:
            def __init__(self):
                self.uploads = []
                self.draws = []

            def upload(self, path, name):
                self.uploads.append(name)

            def draw(self, elements):
                self.draws.append(elements)
                return "ok"

        with tempfile.TemporaryDirectory() as temporary:
            assets = Path(temporary)
            for name in ("noel_sky_neige.anim", "noel_sky_blizzard.anim",
                         "noel_scene_sapin.anim", "noel_ground_snow.anim",
                         "noel_garland.anim"):
                (assets / name).write_bytes(b"\0" * app.MIN_ASSET)
            clock = FakeClock()
            bar = Bar()
            with mock.patch.object(app, "ASSETS", assets), \
                 mock.patch("app.random.choice", side_effect=["neige", "blizzard"]), \
                 mock.patch("builtins.print"):
                layers = app.Layers(bar, app.stack_for("sapin", "neige"))
                look = app.Look("sapin", "random", "full", 0.01, clock=clock)
                self.assertEqual(look.weather, "neige")
                app.tick(bar, look, layers, "#FFFFFFFF", False, today=date(2026, 11, 28))
                clock.advance(1.0)      # past 0.01 min = 0.6 s
                app.tick(bar, look, layers, "#FFFFFFFF", False, today=date(2026, 11, 28))

        def sky_path(elements):
            return next(e["path"] for e in elements if e["id"] == "sky")

        self.assertEqual(len(bar.draws), 2, "the reroll cost more than the minute's draw")
        self.assertEqual([e["id"] for e in bar.draws[1]],
                         ["sky", "scene", "ground", "garland", "xmas", "time"])
        self.assertEqual(sky_path(bar.draws[0]), "noel_sky_neige.anim")
        self.assertEqual(sky_path(bar.draws[1]), "noel_sky_blizzard.anim")
        self.assertIn("noel_sky_blizzard.anim", bar.uploads)


class StubBar(anim.Bar):
    """A Bar whose transport is a queue: an exception to raise, or bytes to return."""

    def __init__(self, outcomes):
        super().__init__("127.0.0.1:9", "noel-clock")
        self.outcomes = list(outcomes)
        self.calls = []

    def _request(self, path, method="GET", body=None, raw=None, timeout=None):
        self.calls.append({"path": path, "method": method, "body": body})
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


class EventSchedule(unittest.TestCase):
    def build(self, windows=None, waits=(), clock=None):
        calls = []

        def uniform(low, high):
            calls.append((low, high))
            return waits.pop(0) if waits else low

        events = app.Events(windows, clock=clock or FakeClock(), uniform=uniform)
        return events, calls

    def test_first_waits_are_drawn_inside_their_windows(self):
        events, calls = self.build(waits=[100.0, 50.0])
        self.assertEqual(calls, [(60.0, 180.0), (20.0, 90.0)])
        self.assertEqual(events.due, {"sleigh": 100.0, "star": 50.0})
        self.assertEqual(events.next_due(), 50.0)

    def test_a_zero_max_disables_the_event(self):
        events, calls = self.build({"sleigh": (60.0, 0.0), "star": (20.0, 90.0)},
                                   waits=[50.0])
        self.assertNotIn("sleigh", events.due)
        self.assertEqual(calls, [(20.0, 90.0)])
        self.assertEqual(events.next_due(), 50.0)

    def test_ready_only_returns_what_is_due(self):
        clock = FakeClock()
        events, _calls = self.build(waits=[100.0, 50.0], clock=clock)
        clock.advance(49.0)
        self.assertEqual(events.ready(), [])
        clock.advance(1.0)
        self.assertEqual(events.ready(), ["star"])

    def test_after_waits_out_the_animation_then_draws_a_new_wait(self):
        clock = FakeClock()
        events, calls = self.build(waits=[100.0, 200.0, 70.0], clock=clock)
        clock.advance(100.0)
        self.assertEqual(events.ready(), ["sleigh"])
        events.after("sleigh")
        self.assertEqual(events.due["sleigh"], 100.0 + 3.0 + 70.0)
        self.assertEqual(calls[-1], (60.0, 180.0))
        self.assertEqual(events.ready(), [])


class Recorder:
    def __init__(self):
        self.draws = []

    def draw(self, elements):
        self.draws.append(elements)
        return "ok"


class FakeStackLayers:
    def __init__(self, has=True, done=("sky", "scene")):
        self.has = has
        self.ensured = []
        self.stack = app.STACK
        self.done = set(done)

    def sync(self, stack=None):
        if stack is not None:
            self.stack = stack
        return self.done

    def ensure(self, name):
        self.ensured.append(name)
        return self.has


class EventDraw(unittest.TestCase):
    def test_the_sleigh_is_drawn_last_on_top_with_loop_false(self):
        bar = Recorder()
        layers = FakeStackLayers()
        self.assertTrue(app.fire(bar, layers, "sleigh", "#FFFFFFFF", False,
                                 today=date(2026, 12, 26)))
        self.assertEqual(len(bar.draws), 1)
        self.assertEqual([e["id"] for e in bar.draws[0]],
                         ["sky", "scene", "xmas", "time", "sleigh"])
        self.assertEqual(bar.draws[0][-1],
                         {"id": "sleigh", "type": "animation",
                          "path": "noel_sleigh.anim", "x": 0, "y": 0,
                          "loop": False, "timeout": 4.0})
        self.assertEqual(layers.ensured, ["noel_sleigh.anim"])

    def test_the_star_uses_its_own_asset(self):
        bar = Recorder()
        self.assertTrue(app.fire(bar, FakeStackLayers(), "star", "#FFFFFFFF", False,
                                 today=date(2026, 12, 26)))
        self.assertEqual(bar.draws[0][-1]["path"], "noel_shooting_star.anim")
        self.assertEqual(bar.draws[0][-1]["timeout"], 4.0)

    def test_the_whole_scene_coexists_in_order(self):
        bar = Recorder()
        layers = FakeStackLayers()
        look = app.Look("sapin", "neige", "full", 0, clock=FakeClock())
        with mock.patch("builtins.print"):
            app.tick(bar, look, layers, "#FFFFFFFF", False, today=date(2026, 12, 24))
            app.fire(bar, layers, "sleigh", "#FFFFFFFF", False,
                     today=date(2026, 12, 24))
        self.assertEqual([e["id"] for e in bar.draws[-1]],
                         ["sky", "scene", "xmas", "time", "sleigh"])
        self.assertIs(bar.draws[-1][-1]["loop"], False)

    def test_ground_garland_caps_and_event_keep_the_full_order(self):
        bar = Recorder()
        layers = FakeStackLayers(done=("sky", "scene", "ground", "garland"))
        caps = SimpleNamespace(element={"id": "snowcaps", "type": "animation",
                                        "path": "snowcaps_0.anim",
                                        "x": 0, "y": 0, "loop": False})
        with mock.patch("builtins.print"):
            self.assertTrue(app.fire(bar, layers, "sleigh", "#FFFFFFFF", False,
                                     today=date(2026, 12, 24), caps=caps))
        self.assertEqual([e["id"] for e in bar.draws[-1]],
                         ["sky", "scene", "ground", "garland",
                          "xmas", "time", "snowcaps", "sleigh"])

    def test_a_missing_asset_skips_the_event_without_a_draw(self):
        bar = Recorder()
        self.assertFalse(app.fire(bar, FakeStackLayers(has=False), "star",
                                  "#FFFFFFFF", False, today=date(2026, 12, 26)))
        self.assertEqual(bar.draws, [])

    def test_minute_plus_one_event_is_exactly_two_draws(self):
        bar = Recorder()
        layers = FakeStackLayers()
        look = app.Look("sapin", "neige", "full", 0, clock=FakeClock())
        with mock.patch("builtins.print"):
            app.tick(bar, look, layers, "#FFFFFFFF", False, today=date(2026, 12, 26))
            app.fire(bar, layers, "sleigh", "#FFFFFFFF", False,
                     today=date(2026, 12, 26))
        self.assertEqual(len(bar.draws), 2)


class CornerLabel(unittest.TestCase):
    CASES = (
        (datetime(2026, 11, 23), "2026"),   # last day before the window
        (datetime(2026, 11, 24), "31"),     # window opens: 31 days to go
        (datetime(2026, 11, 28), "27"),
        (datetime(2026, 12, 24), "1"),
        (datetime(2026, 12, 25), "NOEL"),
        (datetime(2026, 12, 26), "6"),
        (datetime(2026, 12, 31), "1"),
        (datetime(2027, 1, 1), "2027"),
        (datetime(2027, 11, 24), "31"),     # the window reopens a year later
    )

    def test_every_boundary(self):
        for moment, expected in self.CASES:
            with self.subTest(date=moment.date()):
                self.assertEqual(app.corner_label(moment), expected)
                self.assertEqual(app.countdown_element(moment)["text"], expected)

    def test_the_element_keeps_its_id_font_anchor_and_colour(self):
        element = app.countdown_element(datetime(2026, 11, 28))
        self.assertEqual((element["id"], element["font"], element["x"],
                          element["y"], element["align"], element["color"]),
                         ("xmas", "tiny", 71, -1, "top_right", "#C9A063FF"))

    def test_no_label_carries_a_prefix(self):
        for moment, expected in self.CASES:
            with self.subTest(label=expected):
                self.assertNotIn("-", expected)
                self.assertFalse(expected.startswith(("J-", "N-")))

    def test_every_label_stays_in_the_free_corner(self):
        for moment, expected in self.CASES:
            width = app.countdown_width(expected)
            left = app.COUNTDOWN_X - width
            with self.subTest(label=expected):
                self.assertGreater(left, app.TIME_RIGHT_EDGE,
                                   "the corner would touch the widest clock")
                if expected.isdigit() and len(expected) <= 2:   # the day counts
                    self.assertIn(width, (4, 8))
                    self.assertEqual(left, 71 - width)
                    self.assertEqual(left + width - 1, 70)
                if len(expected) == 4 and expected.isdigit():   # the year
                    self.assertEqual(width, 16)
                    self.assertEqual(left, 55)
                    self.assertEqual(left + width - 1, 70)
                if expected == "NOEL":      # tiny N and O are 5 px wide
                    self.assertEqual(width, 18)
                    self.assertEqual(left, 53)

    def test_the_countdown_sits_before_the_time(self):
        element = app.countdown_element(datetime(2026, 11, 28))
        ids = [e["id"] for e in app.scene(set(), "09:41", "#FFD27AFF",
                                          countdown=element)]
        self.assertEqual(ids, ["xmas", "time"])


class EventDurations(unittest.TestCase):
    def test_the_hand_declared_durations_match_the_asset_headers(self):
        # The generated assets, not a copy of the arithmetic: a generator drift
        # in frame count (or fps) must fail here.
        for eid, (name, duration) in app.EVENTS.items():
            frames, fps = anim_header(app.ASSETS / name)
            with self.subTest(asset=name):
                self.assertGreater(frames, 0)
                self.assertEqual(fps, 20, "the art convention is 20 fps")
                self.assertAlmostEqual(duration, frames / fps)

    def test_the_element_timeout_has_one_second_of_slack(self):
        for eid, (_name, duration) in app.EVENTS.items():
            with self.subTest(eid=eid):
                self.assertAlmostEqual(app.event_element(eid)["timeout"],
                                       duration + 1.0)


class Styles(unittest.TestCase):
    def test_the_five_scenes_are_mapped_to_their_exact_files(self):
        self.assertEqual(app.STYLES, {
            "sapin": "noel_scene_sapin.anim",
            "chalet": "noel_scene_chalet.anim",
            "bonhomme": "noel_scene_bonhomme.anim",
            "village": "noel_scene_village.anim",
            "nouvelan": "noel_scene_nouvelan.anim",
        })

    def test_each_style_changes_only_the_scene_layer(self):
        for style, name in app.STYLES.items():
            with self.subTest(style=style):
                self.assertEqual([(eid, path) for eid, path, _x, _y
                                  in app.stack_for(style, "neige")],
                                 [("sky", "noel_sky_neige.anim"),
                                  ("scene", name),
                                  ("ground", "noel_ground_snow.anim"),
                                  ("garland", "noel_garland.anim")])

    def test_the_scene_id_keeps_its_place_whatever_the_style(self):
        ids = [e["id"] for e in app.scene({"sky", "scene"}, "09:41",
                                          "#FFD27AFF",
                                          stack=app.stack_for("village", "neige"))]
        self.assertEqual(ids, ["sky", "scene", "time"])


class Night(unittest.TestCase):
    def test_the_prefix_helper_replaces_the_day_prefix(self):
        self.assertEqual(app.asset("noel_moon_full.anim"), "noel_moon_full.anim")
        self.assertEqual(app.asset("noel_moon_full.anim", True),
                         "night_moon_full.anim")
        self.assertEqual(app.asset("other.anim", True), "night_other.anim")

    def test_every_map_value_has_a_night_twin(self):
        # The moon map is still around for the deprecated --moon, but no longer
        # drawn, so only the maps that reach the bar are checked here.
        for name in tuple(app.STYLES.values()) + tuple(app.WEATHERS.values()):
            with self.subTest(name=name):
                self.assertEqual(app.asset(name, True),
                                 "night_" + name[len("noel_"):])
                self.assertNotIn("night_noel_", app.asset(name, True))

    def test_the_night_stack_keeps_ids_and_order(self):
        day = app.stack_for("village", "aurore")
        night = app.stack_for("village", "aurore", night=True)
        self.assertEqual([eid for eid, *_ in night], [eid for eid, *_ in day])
        self.assertEqual([name for _id, name, _x, _y in night],
                         ["night_sky_aurore.anim",
                          "night_scene_village.anim",
                          "night_ground_snow.anim",
                          "night_garland.anim"])
        self.assertEqual([name for _id, name, _x, _y in day],
                         ["noel_sky_aurore.anim",
                          "noel_scene_village.anim", "noel_ground_snow.anim",
                          "noel_garland.anim"])

    def test_a_look_at_night_keeps_the_prefix_across_a_reroll(self):
        look = app.Look("sapin", "neige", "full", 0, clock=FakeClock(), night=True)
        self.assertTrue(all(name.startswith("night_")
                            for _id, name, _x, _y in look.stack()))
        look.roll()
        self.assertTrue(all(name.startswith("night_")
                            for _id, name, _x, _y in look.stack()))

    def test_the_event_element_follows_the_mode(self):
        self.assertEqual(app.event_element("sleigh")["path"], "noel_sleigh.anim")
        night = app.event_element("sleigh", night=True)
        self.assertEqual(night["path"], "night_sleigh.anim")
        self.assertEqual(night["timeout"], 4.0)
        self.assertIs(night["loop"], False)

    def test_a_night_event_is_drawn_and_prepared_from_the_night_set(self):
        bar = Recorder()
        layers = FakeStackLayers()
        self.assertTrue(app.fire(bar, layers, "star", "#FFFFFFFF", False,
                                 today=date(2026, 12, 26), night=True))
        self.assertEqual(bar.draws[0][-1]["path"], "night_shooting_star.anim")
        self.assertEqual(layers.ensured, ["night_shooting_star.anim"])

    def test_a_night_tick_prepares_the_night_event_assets(self):
        bar = Recorder()
        layers = FakeStackLayers()
        look = app.Look("sapin", "neige", "full", 0, clock=FakeClock(), night=True)
        with mock.patch("builtins.print"):
            app.tick(bar, look, layers, "#FFFFFFFF", False,
                     today=date(2026, 12, 26), night=True)
        self.assertEqual(layers.ensured, ["night_sleigh.anim",
                                          "night_shooting_star.anim"])
        self.assertTrue(all(element["path"].startswith("night_")
                            for element in bar.draws[0]
                            if element["type"] == "animation"))

    def test_every_night_file_the_app_asks_for_exists(self):
        # The regression for night_noel_*: derive every night name the bar can be
        # asked for and check the real asset, so a naming drift fails loudly.
        names = {app.asset(value, True)
                 for mapping in (app.STYLES, app.WEATHERS)
                 for value in mapping.values()}
        names |= {app.asset(app.GROUND, True), app.asset(app.GARLAND, True)}
        names |= {app.asset(value, True) for value, _duration in app.EVENTS.values()}
        self.assertEqual(len(names), 15)
        self.assertNotIn("night_moon_full.anim", names)   # the moon layer is gone
        for name in sorted(names):
            path = app.ASSETS / name
            with self.subTest(name=name):
                self.assertFalse(name.startswith("night_noel_"))
                self.assertTrue(path.exists(), f"{name} is missing from assets/")
                self.assertGreaterEqual(path.stat().st_size, app.MIN_ASSET)

    def test_the_dead_helper_is_gone(self):
        self.assertFalse(hasattr(app, "days_to_christmas"))

    def test_use_night_switches_the_stack(self):
        look = app.Look("sapin", "neige", "full", 0, clock=FakeClock())
        self.assertEqual(look.stack()[0][1], "noel_sky_neige.anim")
        look.use_night(True)
        self.assertEqual(look.stack()[0][1], "night_sky_neige.anim")
        look.use_night(False)
        self.assertEqual(look.stack()[0][1], "noel_sky_neige.anim")

    def test_required_assets_never_ask_for_a_moon(self):
        names = app.required_assets(app.stack_for("sapin", "neige"), night=True)
        self.assertEqual(len(names), 6)      # 4 layers + the 2 events
        self.assertFalse(any("moon" in name for name in names))


class NightMode(unittest.TestCase):
    def at(self, hour, minute=0):
        return datetime(2026, 12, 24, hour, minute)

    def test_auto_follows_the_wrapped_window(self):
        start, end = 21 * 60, 7 * 60
        self.assertFalse(app.resolve_night("auto", start, end, self.at(12, 0)))
        self.assertTrue(app.resolve_night("auto", start, end, self.at(21, 0)))
        self.assertTrue(app.resolve_night("auto", start, end, self.at(23, 59)))
        self.assertTrue(app.resolve_night("auto", start, end, self.at(0, 0)))
        self.assertTrue(app.resolve_night("auto", start, end, self.at(6, 59)))
        self.assertFalse(app.resolve_night("auto", start, end, self.at(7, 0)))

    def test_auto_follows_a_same_day_window(self):
        start, end = 20 * 60, 22 * 60
        self.assertFalse(app.resolve_night("auto", start, end, self.at(19, 59)))
        self.assertTrue(app.resolve_night("auto", start, end, self.at(20, 0)))
        self.assertFalse(app.resolve_night("auto", start, end, self.at(22, 0)))

    def test_equal_ends_never_match(self):
        self.assertFalse(app.in_night_window(21 * 60, 21 * 60, 21 * 60))

    def test_on_off_and_the_legacy_aliases_ignore_the_clock(self):
        for mode in ("on", "true", "ON", "True"):
            with self.subTest(mode=mode):
                self.assertTrue(app.resolve_night(mode, 0, 0, self.at(12)))
        for mode in ("off", "false", "OFF", "False"):
            with self.subTest(mode=mode):
                self.assertFalse(app.resolve_night(mode, 21 * 60, 7 * 60,
                                                   self.at(23)))

    def test_the_bare_legacy_flag_means_on(self):
        # The manager renders a `true` variation as the flag with no value.
        parser = app.build_parser()
        self.assertEqual(parser.parse_args([]).night, "auto")
        self.assertEqual(parser.parse_args(["--night"]).night, "on")
        self.assertEqual(parser.parse_args(["--night", "false"]).night, "false")
        self.assertEqual(parser.parse_args(["--night", "AUTO"]).night, "auto")

    def test_hhmm_parsing(self):
        self.assertEqual(app.parse_hhmm("21:00"), 21 * 60)
        self.assertEqual(app.parse_hhmm(" 07:05 "), 7 * 60 + 5)
        self.assertEqual(app.format_hhmm(7 * 60 + 5), "07:05")
        for bad in ("24:00", "7", "aa:bb", "12:60"):
            with self.subTest(bad=bad):
                with self.assertRaises(argparse.ArgumentTypeError):
                    app.parse_hhmm(bad)


class Glyphs(unittest.TestCase):
    def test_the_eleven_masks_are_present_and_sane(self):
        self.assertEqual(sorted(glyphs.GLYPHS), sorted("0123456789:"))
        for char, (advance, ox, oy, width, height, rows) in glyphs.GLYPHS.items():
            with self.subTest(char=char):
                self.assertGreater(advance, 0)
                self.assertGreater(width, 0)
                self.assertGreater(height, 0)
                self.assertEqual(len(rows), height)
                self.assertTrue(any(rows))
                self.assertLess(max(rows), 1 << width)
                self.assertGreaterEqual(ox, 0)
                self.assertGreaterEqual(oy, 0)

    def test_the_widest_time_lands_on_the_measured_band(self):
        lit = glyphs.layout("88:88")
        xs = [x for x, _y in lit]
        ys = [y for _x, y in lit]
        self.assertEqual((min(xs), max(xs)), (19, 52))
        self.assertEqual((min(ys), max(ys)), (3, 12))

    def test_the_measured_plus_one_shift(self):
        # The captured time was "23:30" (width 35): the model was 1 px left, so
        # every cap moves +1; an even width (32) is unaffected.
        self.assertEqual(glyphs.CAP_SHIFT_X, 1)
        self.assertEqual(glyphs.anchor_left(35), 19)
        self.assertEqual(glyphs.anchor_left(32), 20)
        caps, _frost = glyphs.caps_and_frost("23:30")
        self.assertEqual(min(x for x, _y in caps), 19)

    def test_frost_only_sits_under_a_cap_on_a_lit_pixel(self):
        caps, frost = glyphs.caps_and_frost("23:30")
        lit = glyphs.layout("23:30")
        self.assertTrue(frost)
        for x, y in frost:
            with self.subTest(pixel=(x, y)):
                self.assertIn((x, y), lit)
                self.assertIn((x, y - 1), caps)

    def test_caps_sit_on_the_top_column_of_lit_glyphs_only(self):
        caps, frost = glyphs.caps_and_frost("12:34")
        lit = glyphs.layout("12:34")
        self.assertTrue(caps)
        for x, y in caps:
            with self.subTest(pixel=(x, y)):
                self.assertIn((x, y), lit)
                self.assertEqual(y, min(py for px, py in lit if px == x))
                self.assertTrue(glyphs.BAND_X[0] <= x <= glyphs.BAND_X[1])
                self.assertTrue(glyphs.BAND_Y[0] <= y <= glyphs.BAND_Y[1])
        for x, y in frost:
            with self.subTest(pixel=(x, y)):
                self.assertIn((x, y), lit)
                self.assertTrue(glyphs.BAND_Y[0] <= y <= glyphs.BAND_Y[1])

    def test_the_overlay_is_transparent_outside_caps_and_frost(self):
        caps, frost = glyphs.caps_and_frost("12:34")
        frame = glyphs.frames("12:34", count=4)[0]
        self.assertEqual(len(frame), glyphs.WIDTH * glyphs.HEIGHT * 4)
        for y in range(glyphs.HEIGHT):
            for x in range(glyphs.WIDTH):
                alpha = frame[(y * glyphs.WIDTH + x) * 4 + 3]
                if (x, y) in caps:
                    self.assertEqual(alpha, 255)
                elif (x, y) in frost:
                    self.assertGreater(alpha, 0)
                else:
                    self.assertEqual(alpha, 0)

    def test_the_frost_shimmers(self):
        frames = glyphs.frames("12:34", count=8)
        x, y = next(iter(glyphs.caps_and_frost("12:34")[1]))
        index = (y * glyphs.WIDTH + x) * 4 + 3
        self.assertGreater(len({frame[index] for frame in frames}), 1)


class Bootstrap(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.assets = Path(temporary.name)
        self.reported = []

    def write(self, name, size=app.MIN_ASSET):
        (self.assets / name).write_bytes(b"\0" * size)

    def report(self, message):
        self.reported.append(message)

    def runner(self, calls, result=None, error=None):
        def run(args, cwd=None):
            calls.append((args, cwd))
            if error is not None:
                raise error
            return SimpleNamespace(returncode=0 if result is None else result)
        return run

    def test_everything_present_runs_nothing(self):
        self.write("noel_sky_neige.anim")
        calls = []
        self.assertFalse(app.bootstrap_assets(["noel_sky_neige.anim"],
                                              assets=self.assets,
                                              runner=self.runner(calls),
                                              report=self.report))
        self.assertEqual(calls, [])
        self.assertEqual(self.reported, [])

    def test_a_missing_asset_runs_the_vendored_generator_once(self):
        calls = []
        self.assertTrue(app.bootstrap_assets(["noel_ground_snow.anim"],
                                             assets=self.assets,
                                             runner=self.runner(calls),
                                             report=self.report))
        self.assertEqual(len(calls), 1)
        args, cwd = calls[0]
        self.assertEqual(args[0], sys.executable)
        self.assertTrue(args[1].endswith("gen_noel.py"))
        self.assertEqual(cwd, str(Path(app.__file__).resolve().parent))
        self.assertIn("running gen_noel.py", self.reported[0])

    def test_an_undersized_asset_counts_as_missing(self):
        self.write("noel_garland.anim", app.MIN_ASSET - 1)
        calls = []
        self.assertTrue(app.bootstrap_assets(["noel_garland.anim"],
                                             assets=self.assets,
                                             runner=self.runner(calls),
                                             report=self.report))
        self.assertEqual(len(calls), 1)

    def test_a_failed_generator_is_reported_not_raised(self):
        calls = []
        self.assertFalse(app.bootstrap_assets(["noel_sky_neige.anim"],
                                              assets=self.assets,
                                              runner=self.runner(calls, result=2),
                                              report=self.report))
        self.assertIn("failed (exit 2)", self.reported[-1])
        self.assertFalse(app.bootstrap_assets(["noel_sky_neige.anim"],
                                              assets=self.assets,
                                              runner=self.runner(calls, error=OSError("no")),
                                              report=self.report))
        self.assertIn("could not start", self.reported[-1])


class SnowcapsOverlay(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)

        class Bar:
            def __init__(self):
                self.uploaded = []

            def upload(self, path, name):
                self.uploaded.append(name)

        self.bar = Bar()

    def test_one_overlay_per_minute_under_alternating_names(self):
        caps = app.Snowcaps(self.bar, directory=self.directory)
        first = caps.refresh("12:34")
        self.assertEqual((first["id"], first["path"], first["loop"],
                          first["x"], first["y"]),
                         ("snowcaps", "snowcaps_0.anim", False, 0, 0))
        self.assertEqual(self.bar.uploaded, ["snowcaps_0.anim"])
        self.assertTrue((self.directory / "snowcaps_0.anim").exists())
        frames, fps = anim_header(self.directory / "snowcaps_0.anim")
        self.assertEqual(frames, glyphs.FRAMES)
        self.assertEqual(fps, glyphs.FPS)

        self.assertIs(caps.refresh("12:34"), first)
        self.assertEqual(self.bar.uploaded, ["snowcaps_0.anim"],
                         "the same minute regenerated the overlay")

        second = caps.refresh("12:35")
        self.assertEqual(second["path"], "snowcaps_1.anim")
        self.assertEqual(self.bar.uploaded, ["snowcaps_0.anim", "snowcaps_1.anim"])

    def test_a_failed_upload_skips_the_overlay_without_crashing(self):
        class Broken:
            def upload(self, path, name):
                raise anim.BarError("HTTP 508")

        caps = app.Snowcaps(Broken(), directory=self.directory)
        self.assertIsNone(caps.refresh("12:34"))
        self.assertIsNone(caps.element)


class Upload(unittest.TestCase):
    def setUp(self):
        self.path = Path(__file__)      # any local file with bytes will do

    def test_408_then_success_takes_two_attempts(self):
        bar = StubBar([http_error(408), b""])
        with mock.patch("anim.time.sleep") as sleep:
            bar.upload(self.path, "noel_sky_neige.anim")
        self.assertEqual(len(bar.calls), 2)
        sleep.assert_called_once()
        self.assertIn("file=noel_sky_neige.anim", bar.calls[0]["path"])
        self.assertEqual(bar.calls[0]["method"], "POST")

    def test_four_transient_failures_end_in_bar_error(self):
        bar = StubBar([http_error(408), http_error(503), http_error(508), http_error(429)])
        with mock.patch("anim.time.sleep"):
            with self.assertRaises(anim.BarError):
                bar.upload(self.path, "noel_scene_sapin.anim")
        self.assertEqual(len(bar.calls), anim.ATTEMPTS)

    def test_a_refusal_not_worth_retrying_stops_at_once(self):
        bar = StubBar([http_error(400)])
        with self.assertRaises(anim.BarError):
            bar.upload(self.path, "probe.anim")
        self.assertEqual(len(bar.calls), 1)


class Draw(unittest.TestCase):
    ELEMENT = {"id": "time", "type": "text", "text": "09:41"}

    def test_409_means_busy(self):
        self.assertEqual(StubBar([http_error(409)]).draw([self.ELEMENT]), "busy")

    def test_an_unreachable_bar_means_offline(self):
        with mock.patch("urllib.request.urlopen", side_effect=urllib.error.URLError("down")):
            self.assertEqual(anim.Bar("127.0.0.1:9", "noel-clock").draw([self.ELEMENT]),
                             "offline")

    def test_body_carries_app_priority_and_element_order(self):
        bar = StubBar([b""])
        self.assertEqual(bar.draw([self.ELEMENT]), "ok")
        body = bar.calls[0]["body"]
        self.assertEqual(body["application_name"], "noel-clock")
        self.assertEqual(body["priority"], 50)
        self.assertEqual(body["elements"], [self.ELEMENT])

    def test_another_http_failure_raises(self):
        with self.assertRaises(anim.BarError):
            StubBar([http_error(500)]).draw([self.ELEMENT])


class FakeBar:
    def __init__(self):
        self.uploaded = []

    def upload(self, path, name):
        self.uploaded.append(name)


class DrawBar:
    """Only what draw_scene touches: `base` for the log line, `draw` for the state."""

    base = "http://bar.test"

    def __init__(self, states):
        self.states = list(states)
        self.calls = 0

    def draw(self, elements):
        self.calls += 1
        return self.states.pop(0)


class DrawScene(unittest.TestCase):
    def test_an_offline_bar_gets_two_quick_tries_only(self):
        bar = DrawBar(["offline", "offline"])
        with mock.patch("sys.stderr"), mock.patch("app.time.sleep") as sleep:
            self.assertFalse(app.draw_scene(bar, set(), "#FFFFFFFF", False))
        self.assertEqual(bar.calls, app.OFFLINE_TRIES)
        sleep.assert_called_once_with(app.OFFLINE_WAIT)

    def test_a_busy_screen_is_retried_with_the_busy_wait(self):
        bar = DrawBar(["busy", "ok"])
        with mock.patch("sys.stderr"), mock.patch("app.time.sleep") as sleep:
            self.assertTrue(app.draw_scene(bar, set(), "#FFFFFFFF", False))
        self.assertEqual(bar.calls, 2)
        sleep.assert_called_once_with(app.BUSY_WAIT)


class LayersSync(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.assets = Path(temporary.name)
        patcher = mock.patch.object(app, "ASSETS", self.assets)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.bar = FakeBar()

    def write(self, name, size):
        (self.assets / name).write_bytes(b"\0" * size)

    def sync(self, layers, stack=None):
        with mock.patch("sys.stderr"):      # the notes are for the operator
            layers.sync(stack)

    def test_a_missing_file_is_skipped(self):
        layers = app.Layers(self.bar)
        self.sync(layers)
        self.assertEqual(self.bar.uploaded, [])
        self.assertEqual(layers.done, set())

    def test_an_undersized_file_is_still_being_written(self):
        self.write("noel_sky_neige.anim", app.MIN_ASSET - 1)
        self.sync(app.Layers(self.bar))
        self.assertEqual(self.bar.uploaded, [])

    def test_complete_files_upload_once_in_stack_order(self):
        for _eid, name, _x, _y in app.STACK:
            self.write(name, app.MIN_ASSET)
        layers = app.Layers(self.bar)
        self.sync(layers)
        self.assertEqual(self.bar.uploaded,
                         [name for _eid, name, _x, _y in app.STACK])
        self.assertEqual(len(layers.done), len(app.STACK))
        self.sync(layers)
        self.assertEqual(len(self.bar.uploaded), len(app.STACK),
                         "a layer already on the bar was uploaded again")

    def test_only_the_stack_that_was_given_is_synced(self):
        self.write("probe_sky.anim", app.MIN_ASSET)
        stack = (("sky", "probe_sky.anim", 0, 0),)
        layers = app.Layers(self.bar, stack)
        self.sync(layers)
        self.assertEqual(self.bar.uploaded, ["probe_sky.anim"])
        self.assertEqual(layers.done, {"sky"})

    def test_a_reroll_uploads_only_the_files_that_changed(self):
        for name in ("noel_sky_neige.anim", "noel_scene_sapin.anim",
                     "noel_ground_snow.anim", "noel_garland.anim",
                     "noel_sky_blizzard.anim"):
            self.write(name, app.MIN_ASSET)
        layers = app.Layers(self.bar, app.stack_for("sapin", "neige"))
        self.sync(layers)
        self.assertEqual(self.bar.uploaded,
                         ["noel_sky_neige.anim", "noel_scene_sapin.anim",
                          "noel_ground_snow.anim", "noel_garland.anim"])
        self.sync(layers, app.stack_for("sapin", "blizzard"))
        self.assertEqual(self.bar.uploaded[4:], ["noel_sky_blizzard.anim"])
        self.assertEqual(layers.done, {"sky", "scene", "ground", "garland"})


class Help(unittest.TestCase):
    def test_help_lists_every_choice_and_the_ha_options(self):
        parser = app.build_parser()
        options = {action.dest: action for action in parser._actions}
        self.assertEqual(options["weather"].choices,
                         sorted(app.WEATHERS) + ["random", "real"])
        self.assertEqual(options["moon"].choices,
                         sorted(app.MOONS) + ["random", "real"])
        self.assertEqual(options["weather"].default, "random")
        self.assertEqual(options["moon"].default, "random")
        self.assertEqual(options["reroll"].default, 60.0)
        self.assertEqual(options["style"].choices, sorted(app.STYLES))
        self.assertEqual(options["style"].default, "sapin")
        self.assertEqual(options["night"].default, "auto")
        self.assertEqual(options["night"].choices,
                         ["auto", "on", "off", "true", "false"])
        self.assertEqual(options["night_from"].default, 21 * 60)
        self.assertEqual(options["night_to"].default, 7 * 60)
        text = parser.format_help()
        for name in (tuple(app.STYLES) + tuple(app.WEATHERS) + tuple(app.MOONS)
                     + ("random", "real")):
            with self.subTest(name=name):
                self.assertIn(name, text)
        self.assertIn("--night", text)
        self.assertIn("--night-from", text)
        self.assertIn("--night-to", text)
        self.assertIn("deprecated", text)      # --moon is accepted but ignored
        self.assertIn("--ha-weather-entity", text)
        self.assertIn("--ha-url", text)
        self.assertIn("--ha-token", text)

    def test_help_never_shows_a_token_value(self):
        saved = os.environ.get("HA_TOKEN")
        os.environ["HA_TOKEN"] = "secret-token"
        try:
            text = app.build_parser().format_help()
        finally:
            os.environ.pop("HA_TOKEN", None)
            if saved is not None:
                os.environ["HA_TOKEN"] = saved
        self.assertNotIn("secret-token", text)
        self.assertNotIn("Bearer", text)


class HAMapping(unittest.TestCase):
    def test_each_weather_category(self):
        cases = {
            "sunny": "claire",
            "clear-night": "claire",
            "partlycloudy": "claire",
            "cloudy": "claire",        # overcast: documented choice, no overcast art
            "fog": "brouillard",
            "rainy": "pluie",
            "pouring": "pluie",
            "lightning": "pluie",
            "snowy": "neige",
            "snowy-rainy": "neige",
        }
        for state, sky in cases.items():
            with self.subTest(state=state):
                self.assertEqual(ha.condition_sky(state), sky)
                self.assertEqual(ha.condition_sky(state.upper(), None), sky)

    def test_snow_turns_into_a_blizzard_on_wind(self):
        self.assertEqual(ha.condition_sky("snowy", {"wind_speed": 10}), "neige")
        self.assertEqual(ha.condition_sky("snowy", {"wind_speed": 40}), "blizzard")
        self.assertEqual(ha.condition_sky(
            "snowy", {"wind_speed": 12, "wind_speed_unit": "m/s"}), "blizzard")
        self.assertEqual(ha.condition_sky(
            "snowy", {"wind_speed": 25, "wind_speed_unit": "mph"}), "blizzard")
        self.assertEqual(ha.condition_sky("snowy", {"wind_speed": "50"}), "blizzard")

    def test_snow_turns_into_a_blizzard_on_heavy_precipitation(self):
        self.assertEqual(ha.condition_sky("snowy", {"precipitation": 1}), "neige")
        self.assertEqual(ha.condition_sky(
            "snowy", {"precipitation": 3, "precipitation_unit": "mm"}), "blizzard")
        self.assertEqual(ha.condition_sky(
            "snowy", {"precipitation": 0.1, "precipitation_unit": "in"}), "blizzard")
        self.assertEqual(ha.condition_sky(
            "snowy", {"precipitation": 1, "precipitation_unit": "cm"}), "blizzard")

    def test_states_without_a_sky_are_none(self):
        for state in ("exceptional", "volcanic", "", None, 3):
            with self.subTest(state=state):
                self.assertIsNone(ha.condition_sky(state))

    def test_aurora_never_comes_from_the_weather(self):
        self.assertNotIn("aurore", set(ha.CONDITIONS.values()))

    def test_wind_alone_is_enough_for_a_blizzard(self):
        wind = {"wind_speed": 50, "wind_speed_unit": "km/h"}
        for state in ("sunny", "rainy", "cloudy", "windy"):
            with self.subTest(state=state):
                self.assertEqual(ha.condition_sky(state, wind), "blizzard")

    def test_a_measured_precipitation_keeps_the_rain(self):
        attrs = {"wind_speed": 50, "precipitation": 1.5,
                 "precipitation_unit": "mm"}
        self.assertEqual(ha.condition_sky("rainy", attrs), "pluie")
        self.assertEqual(ha.condition_sky("clear-night", attrs), "claire")

    def test_wind_below_the_threshold_changes_nothing(self):
        attrs = {"wind_speed": 10, "wind_speed_unit": "m/s"}   # 36 km/h
        self.assertEqual(ha.condition_sky("sunny", attrs), "claire")
        self.assertEqual(ha.condition_sky("rainy", attrs), "pluie")

    def test_snow_keeps_its_own_split(self):
        self.assertEqual(ha.condition_sky("snowy", {"wind_speed": 50}), "blizzard")
        self.assertEqual(ha.condition_sky("snowy", {"precipitation": 3}), "blizzard")
        self.assertEqual(ha.condition_sky("snowy", {}), "neige")


class HAConfig(unittest.TestCase):
    ENV = ("HA_URL", "HA_TOKEN", "HA_WEATHER_ENTITY")

    def setUp(self):
        self.saved = {key: os.environ.pop(key, None) for key in self.ENV}
        self.addCleanup(self._restore)

    def _restore(self):
        for key, value in self.saved.items():
            os.environ.pop(key, None)
            if value is not None:
                os.environ[key] = value

    def test_none_unless_url_and_token(self):
        self.assertIsNone(ha.config())
        os.environ["HA_URL"] = "http://ha.test/"
        self.assertIsNone(ha.config())
        os.environ["HA_TOKEN"] = " t "
        self.assertEqual(ha.config(), {"url": "http://ha.test", "token": "t",
                                       "entity": None})

    def test_arguments_win_and_the_entity_can_come_from_the_environment(self):
        os.environ["HA_WEATHER_ENTITY"] = "weather.env"
        self.assertEqual(ha.config("https://arg/", "token", None),
                         {"url": "https://arg", "token": "token",
                          "entity": "weather.env"})


class HAClient(unittest.TestCase):
    CFG = {"url": "http://ha.test", "token": "secret-token", "entity": "weather.maison"}

    def test_one_get_with_the_token_header(self):
        seen = {}

        class Reply:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def read(self):
                return json.dumps({"state": "snowy",
                                   "attributes": {"wind_speed": 50,
                                                  "wind_speed_unit": "km/h"}}).encode()

        def urlopen(request, timeout=None):
            seen["url"] = request.full_url
            seen["auth"] = request.get_header("Authorization")
            seen["timeout"] = timeout
            return Reply()

        with mock.patch("ha.urllib.request.urlopen", side_effect=urlopen):
            state, attributes = ha.weather_state(self.CFG)
        self.assertEqual(state, "snowy")
        self.assertEqual(attributes["wind_speed"], 50)
        self.assertEqual(seen["url"], "http://ha.test/api/states/weather.maison")
        self.assertEqual(seen["auth"], "Bearer secret-token")
        self.assertEqual(seen["timeout"], 12.0, "the repo convention is a 12 s HA read")

    def test_userinfo_is_stripped_from_error_messages(self):
        cfg = {"url": "http://user:pass@ha.test:8123", "token": "secret-token",
               "entity": "weather.maison"}
        with mock.patch("ha.urllib.request.urlopen",
                        side_effect=urllib.error.URLError("down")):
            with self.assertRaises(ha.HAError) as caught:
                ha.weather_state(cfg)
        message = str(caught.exception)
        self.assertNotIn("user:pass", message)
        self.assertNotIn("secret-token", message)
        self.assertIn("ha.test", message)

    def test_safe_drops_userinfo(self):
        self.assertEqual(ha._safe("http://u:p@h:8123/x?q=1"), "http://h:8123/x?q=1")
        self.assertEqual(ha._safe("http://h:8123"), "http://h:8123")

    def test_http_refusals_are_errors_without_the_token(self):
        for code in (401, 500):
            with self.subTest(code=code):
                error = urllib.error.HTTPError("http://ha.test", code, "probe", {}, None)
                with mock.patch("ha.urllib.request.urlopen", side_effect=error):
                    with self.assertRaises(ha.HAError) as caught:
                        ha.weather_state(self.CFG)
                self.assertIn(str(code), str(caught.exception))
                self.assertNotIn("secret-token", str(caught.exception))

    def test_unreachable_is_an_error_without_the_token(self):
        down = urllib.error.URLError("down")
        with mock.patch("ha.urllib.request.urlopen", side_effect=down):
            with self.assertRaises(ha.HAError) as caught:
                ha.weather_state(self.CFG)
        self.assertNotIn("secret-token", str(caught.exception))

    def test_no_entity_means_no_request(self):
        with mock.patch("ha.urllib.request.urlopen") as urlopen:
            with self.assertRaises(ha.HAError):
                ha.weather_state({"url": "http://ha.test", "token": "t", "entity": None})
        urlopen.assert_not_called()


class StartupLog(unittest.TestCase):
    def args(self, *argv):
        return app.build_parser().parse_args(list(argv))

    def look(self, weather="real", home=None, entity="weather.pirateweather"):
        noise = io.StringIO()
        with contextlib.redirect_stderr(noise):   # the fallback line is not under test here
            return app.Look("sapin", weather, "full", 0, clock=FakeClock(),
                            home=home, entity=entity)

    def test_real_weather_names_the_configured_entity(self):
        args = self.args("--weather", "real",
                         "--ha-weather-entity", "weather.pirateweather")
        message = app.startup_message("http://bar:8321", args, self.look(), night=False)
        self.assertIn("ha_entity=weather.pirateweather", message)
        self.assertIn("(real)", message)
        self.assertIn("night=auto->off", message)

    def test_the_entity_comes_from_the_option_or_the_environment(self):
        saved = os.environ.pop("HA_WEATHER_ENTITY", None)
        try:
            self.assertEqual(app.ha_entity("weather.arg"), "weather.arg")
            self.assertIsNone(app.ha_entity(None))
            os.environ["HA_WEATHER_ENTITY"] = "weather.env"
            self.assertEqual(app.ha_entity(None), "weather.env")
        finally:
            os.environ.pop("HA_WEATHER_ENTITY", None)
            if saved is not None:
                os.environ["HA_WEATHER_ENTITY"] = saved

    def test_random_weather_or_no_entity_prints_no_ha_entity(self):
        args = self.args("--weather", "random")
        message = app.startup_message("http://bar", args,
                                      self.look(weather="neige", entity="weather.x"),
                                      night=True)
        self.assertNotIn("ha_entity=", message)
        args = self.args("--weather", "real")
        message = app.startup_message("http://bar", args, self.look(entity=None),
                                      night=False)
        self.assertNotIn("ha_entity=", message)

    def test_the_message_never_carries_a_token_or_url(self):
        args = self.args("--weather", "real", "--ha-token", "secret-token")
        home = {"url": "http://u:p@ha.test", "token": "secret-token",
                "entity": "weather.pirateweather"}
        message = app.startup_message("http://bar", args,
                                      self.look(weather="neige", home=home),
                                      night=False)
        self.assertNotIn("secret-token", message)
        self.assertNotIn("u:p", message)
        self.assertNotIn("ha.test", message)


class MoonPhase(unittest.TestCase):
    def test_known_new_moon_is_a_crescent(self):
        moment = datetime(2024, 4, 8, 18, 21, tzinfo=timezone.utc)   # solar eclipse
        self.assertEqual(app.moon_sprite(app.moon_age(moment)), "crescent")

    def test_known_first_quarter_is_half(self):
        moment = datetime(2024, 4, 15, 19, 13, tzinfo=timezone.utc)
        self.assertEqual(app.moon_sprite(app.moon_age(moment)), "half")

    def test_known_full_moon_is_full(self):
        moment = datetime(2024, 4, 23, 23, 49, tzinfo=timezone.utc)
        self.assertEqual(app.moon_sprite(app.moon_age(moment)), "full")

    def test_the_epoch_is_a_new_moon(self):
        self.assertAlmostEqual(app.moon_age(app.NEW_MOON_EPOCH), 0.0, places=6)

    def test_every_age_gets_one_of_the_three_sprites(self):
        for age in (0.0, 1.0, 7.4, 14.8, 22.2, 28.5, 29.5):
            with self.subTest(age=age):
                self.assertIn(app.moon_sprite(age), ("full", "half", "crescent"))

    def test_no_age_ever_returns_the_decorative_blue_moon(self):
        age = 0.0
        while age < app.SYNODIC_MONTH:
            with self.subTest(age=round(age, 2)):
                self.assertNotIn("blue", app.moon_sprite(age))
            age += 0.25


if __name__ == "__main__":
    unittest.main()
