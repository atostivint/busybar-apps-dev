#!/usr/bin/env python3
"""Noel Clock: the time in warm gold over a fir tree under a winter sky.

The BUSY Bar front display is 72x16 RGB LEDs. The scene is three looping .anim
files played by the bar's own firmware, uploaded once and stacked bottom to top:

    sky (weather)  ->  moon  ->  fir tree scene  ->  time (last = on top)

The sky and the moon are re-rolled every --reroll minutes (0 keeps them): only
the axes left on "random" change, a fixed --weather / --moon stays for the life
of the process. The look is evaluated at the minute boundary, right before the
full-scene redraw, so a reroll never costs a draw of its own.

Only the digits change otherwise. The bar needs the whole scene in one draw for
them to stay on top of the loops, so the app posts every element at each minute
change and does nothing in between; the loops run at 15 s, which divides 60 s,
so a minute redraw restarts them exactly on the minute.

    python app.py                        # bar over USB (10.0.4.20)
    python app.py --host 127.0.0.1:8321  # through busybar-manager
    python app.py --hour12 --color '#FFE2B0'
    python app.py --weather neige --moon full --reroll 0   # fixed scene

Stdlib only. Phase 4 added one-shot events; the free corner now follows the
calendar: the day count, NOEL, the count to the new year, then the year. --night
plays the night_* set.
"""
from __future__ import annotations

import argparse
import os
import random
import signal
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import anim
import glyphs
import ha

APP = "noel-clock"
ASSETS = Path(__file__).resolve().parent / "assets"

# Each map is the source of truth: the CLI choices come from its keys, the stack
# from its values. A later phase adds a sky, a moon or a scene with one line.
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

# Two fixed layers that sit above the scene and below the corner: a snow ground
# band and a garland strung across the scene.
GROUND = "noel_ground_snow.anim"
GARLAND = "noel_garland.anim"


DAY_PREFIX = "noel_"
NIGHT_PREFIX = "night_"


def asset(name, night=False):
    """The bar-side filename for one theme asset.

    tools/gen_noel.py names the night set by REPLACING the leading "noel_":
    noel_sky_neige.anim -> night_sky_neige.anim (not night_noel_*). A name that
    does not start with "noel_" just gets the prefix, so nothing silently maps
    to an empty name.
    """
    if not night:
        return name
    suffix = name[len(DAY_PREFIX):] if name.startswith(DAY_PREFIX) else name
    return NIGHT_PREFIX + suffix


def stack_for(style, weather, night=False):
    """The layer stack, bottom of the display first: (element id, .anim file, x, y).

    Every layer is a full-frame 72x16 asset, so they all sit at the origin. The
    moon layer was dropped: the scenes carry their own sky, and its asset only
    cost an upload.
    """
    return (
        ("sky", asset(WEATHERS[weather], night), 0, 0),
        ("scene", asset(STYLES[style], night), 0, 0),
        ("ground", asset(GROUND, night), 0, 0),
        ("garland", asset(GARLAND, night), 0, 0),
    )


STACK = stack_for("sapin", "neige")    # the default scene, and the helpers' default

# Lunar phase, estimated locally: the mean synodic month from one new moon to
# the next. The epoch is a known new moon; the mean drift is well under a day,
# which the three wide bins below absorb. No API, no table, stdlib only.
SYNODIC_MONTH = 29.530588853           # days
NEW_MOON_EPOCH = datetime(2000, 1, 6, 18, 14, tzinfo=timezone.utc)


def moon_age(moment):
    """Days since the last new moon, 0 <= age < SYNODIC_MONTH.

    A naive datetime is read in the machine's local time, exactly like
    `datetime.timestamp()`, so an aware and a naive input describe the same
    physical instant.
    """
    elapsed = moment.timestamp() - NEW_MOON_EPOCH.timestamp()
    return (elapsed / 86400.0) % SYNODIC_MONTH


def moon_sprite(age):
    """Snap a moon age to the three sprites the art has: full around mid-month,
    half around each quarter, crescent near a new or old moon (there is no
    dark-moon sprite, and a thin crescent is the least dishonest one)."""
    if abs(age - SYNODIC_MONTH / 2) <= SYNODIC_MONTH / 8:
        return "full"
    if (abs(age - SYNODIC_MONTH / 4) <= SYNODIC_MONTH / 8
            or abs(age - 3 * SYNODIC_MONTH / 4) <= SYNODIC_MONTH / 8):
        return "half"
    return "crescent"

TIME_FONT = "extra_large"
TIME_X, TIME_Y = 36, 8     # centre of the 72x16 display

MIN_ASSET = 64             # bytes; anything smaller is a file still being written
BUSY_WAIT = 10.0           # s between retries while another app holds the screen (409)
OFFLINE_WAIT = 2.0         # s before one more try at a bar that does not answer
OFFLINE_TRIES = 2          # then wait for the next minute: nothing changes sooner

# One-shot animations: element id -> (asset, length in seconds). Windows in
# seconds, drawn uniformly after each event; a max of 0 disables that event.
EVENTS = {
    "sleigh": ("noel_sleigh.anim", 3.0),
    "star": ("noel_shooting_star.anim", 3.0),
}
DEFAULT_WINDOWS = {"sleigh": (60.0, 180.0), "star": (20.0, 90.0)}

# Corner label: tiny text, right aligned at the last column. Measured from the
# bar's font atlas: tiny digits advance 4 px, 'N' and 'O' 5. "27" is 8 px
# (x 63..70), "6" is 4 px (x 67..70), "2027" 16 px (x 55..70), "NOEL" 18 px
# (x 53..70). The widest clock, extra_large "88:88" centred at 36, ends at
# x 52: nothing touches the digits. See TIME_RIGHT_EDGE.
COUNTDOWN_FONT = "tiny"
COUNTDOWN_X, COUNTDOWN_Y = 71, -1
TINY_ADVANCES = {"N": 5, "O": 5, "E": 4, "L": 4}
COUNTDOWN_ADVANCE = 4          # fallback: every other tiny glyph the corner uses
TIME_RIGHT_EDGE = 52           # rightmost lit column of extra_large "88:88"
COUNTDOWN_COLOR = "#C9A063FF"   # muted gold: present, never louder than the time


def parse_color(value):
    """#RRGGBB or #RRGGBBAA (the '#' optional) -> the bar's #RRGGBBAA form."""
    digits = value.strip().lstrip("#").upper()
    if len(digits) == 6:
        digits += "FF"
    if len(digits) != 8 or any(c not in "0123456789ABCDEF" for c in digits):
        raise argparse.ArgumentTypeError(f"expected RRGGBB or RRGGBBAA, got {value!r}")
    return "#" + digits


def parse_hhmm(value):
    """'HH:MM' -> minutes since midnight (the night window is stored that way)."""
    text = value.strip()
    try:
        hours, minutes = (int(part) for part in text.split(":"))
    except (ValueError, TypeError):
        raise argparse.ArgumentTypeError(f"expected HH:MM, got {value!r}") from None
    if not (0 <= hours <= 23 and 0 <= minutes <= 59):
        raise argparse.ArgumentTypeError(f"expected HH:MM, got {value!r}")
    return hours * 60 + minutes


def format_hhmm(minutes):
    """Minutes since midnight -> 'HH:MM' for a log line."""
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def night_at(moment):
    """The local wall-clock minutes the night decision is based on."""
    return moment.hour * 60 + moment.minute


def in_night_window(minutes, start, end):
    """True inside [start, end); a window that crosses midnight wraps. Equal ends
    never match, so --night-from 21:00 --night-to 21:00 means 'never'."""
    if start == end:
        return False
    if start < end:
        return start <= minutes < end
    return minutes >= start or minutes < end


def resolve_night(mode, start, end, moment):
    """True when the night_* art should be used at `moment` (local time).

    auto follows the --night-from/--night-to window; on/off are explicit, and
    true/false are accepted so the existing k3s variation keeps starting. This
    is read once at startup and once per minute tick, never between.
    """
    mode = str(mode).strip().lower()
    if mode in ("on", "true"):
        return True
    if mode in ("off", "false"):
        return False
    return in_night_window(night_at(moment), start, end)


def ha_entity(value=None):
    """The weather entity from the option or HA_WEATHER_ENTITY, or None.

    Kept apart from ha.config() so the name survives in the logs even when the
    URL and token are missing: the deployed k3s variation sets only the entity.
    """
    return (value or os.environ.get(ha.ENTITY_ENV) or "").strip() or None


def build_parser():
    parser = argparse.ArgumentParser(
        prog="noel-clock",
        description="Warm gold clock over a fir tree under one of six winter skies "
                    "on the BUSY Bar 72x16 display, with automatic day/night art.")
    parser.add_argument("--host", default="10.0.4.20",
                        help="bar address, or the manager's (default: %(default)s)")
    parser.add_argument("--priority", type=int, default=50,
                        help="draw priority; a higher value wins over another client "
                             "(default: %(default)s)")
    parser.add_argument("--color", type=parse_color, default=parse_color("#FFD27A"),
                        help="time colour, RRGGBB or RRGGBBAA (default: #FFD27AFF)")
    parser.add_argument("--hour12", action="store_true",
                        help="12-hour clock without a leading zero (7:05)")
    parser.add_argument("--night", nargs="?", const="on", default="auto",
                        type=lambda value: str(value).strip().lower(),
                        choices=["auto", "on", "off", "true", "false"],
                        help="night art: auto follows the window below; on/off force it; "
                             "a bare --night means on, true/false are legacy aliases "
                             "(default: %(default)s)")
    parser.add_argument("--night-from", type=parse_hhmm, default=parse_hhmm("21:00"),
                        metavar="HH:MM",
                        help="auto night window start, local time (default: 21:00)")
    parser.add_argument("--night-to", type=parse_hhmm, default=parse_hhmm("07:00"),
                        metavar="HH:MM",
                        help="auto night window end, local time (default: 07:00)")
    parser.add_argument("--style", default="sapin", choices=sorted(STYLES),
                        help="scene style; only the third layer changes "
                             "(default: %(default)s)")
    parser.add_argument("--weather", default="random",
                        choices=sorted(WEATHERS) + ["random", "real"],
                        help="sky, 'random' for a new draw at every reroll, or 'real' "
                             "to read it from Home Assistant (default: %(default)s)")
    parser.add_argument("--moon", default="random",
                        choices=sorted(MOONS) + ["random", "real"],
                        help="deprecated and ignored: the moon layer was removed; "
                             "accepted so existing variations still start")
    parser.add_argument("--reroll", type=float, default=60.0, metavar="MINUTES",
                        help="minutes between a new sky; 0 keeps it "
                             "for the whole run (default: %(default)s)")
    parser.add_argument("--ha-url", default=None,
                        help="Home Assistant base URL for --weather real, else $HA_URL")
    parser.add_argument("--ha-token", default=None,
                        help="Home Assistant long-lived token, else $HA_TOKEN; prefer the "
                             "environment, a flag stays visible in the process list")
    parser.add_argument("--ha-weather-entity", default=None, metavar="ENTITY",
                        help="weather entity for --weather real, e.g. weather.maison, "
                             "else $HA_WEATHER_ENTITY")
    parser.add_argument("--sleigh-min", type=float, default=60.0, metavar="S",
                        help="shortest wait between sleighs, seconds "
                             "(default: %(default)s)")
    parser.add_argument("--sleigh-max", type=float, default=180.0, metavar="S",
                        help="longest wait, seconds; 0 disables the sleigh "
                             "(default: %(default)s)")
    parser.add_argument("--star-min", type=float, default=20.0, metavar="S",
                        help="shortest wait between shooting stars, seconds "
                             "(default: %(default)s)")
    parser.add_argument("--star-max", type=float, default=90.0, metavar="S",
                        help="longest wait, seconds; 0 disables the star "
                             "(default: %(default)s)")
    return parser


def clock_text(moment, hour12):
    """Digits for the bar's bitmap font: ASCII only, no accented letters."""
    if hour12:
        return f"{moment.hour % 12 or 12}:{moment.minute:02d}"
    return f"{moment.hour:02d}:{moment.minute:02d}"


def time_element(text, color):
    # Last element of the scene: array order is z-order, and the digits have to
    # stay above the animations.
    return {"id": "time", "type": "text", "text": text, "font": TIME_FONT,
            "x": TIME_X, "y": TIME_Y, "align": "center", "color": color}


def scene(uploaded, text, color, stack=STACK, countdown=None):
    """Every element in one list, bottom to top, the time last. `uploaded` holds
    the element ids the bar already has: a missing layer is skipped, its place
    kept, because the stack order comes from `stack` and not from the set."""
    layers = [{"id": eid, "type": "animation", "path": name, "x": x, "y": y, "loop": True}
              for eid, name, x, y in stack if eid in uploaded]
    trailer = [countdown] if countdown else []
    return layers + trailer + [time_element(text, color)]


def corner_label(today):
    """The free-corner text for `today`, from the local date alone.

    Windows, all on the same date, and every label is just a number (or NOEL):
      * 24 November to 24 December: the day count, 31 down to 1;
      * 25 December: "NOEL";
      * 26 to 31 December: the days to 1 January, 6 down to 1;
      * 1 January to 23 November: the current year as "YYYY".
    There is no gap: every date falls in exactly one window, and nothing here
    needs a timer or a draw of its own.
    """
    day = today.date() if isinstance(today, datetime) else today
    days = (datetime(day.year, 12, 25).date() - day).days
    if 1 <= days <= 31:
        return str(days)
    if days == 0:
        return "NOEL"
    if -6 <= days <= -1:
        return str(days + 7)
    return str(day.year)


def countdown_element(today):
    """The corner element for today, or None if no window applies (never, today)."""
    text = corner_label(today)
    if text is None:
        return None
    return {"id": "xmas", "type": "text", "text": text, "font": COUNTDOWN_FONT,
            "x": COUNTDOWN_X, "y": COUNTDOWN_Y, "align": "top_right",
            "color": COUNTDOWN_COLOR}


def countdown_width(text):
    """Width in px of a corner label, from the measured tiny-font advances."""
    return sum(TINY_ADVANCES.get(char, COUNTDOWN_ADVANCE) for char in text)


class Look:
    """The weather and the moon on screen right now, and when to re-roll them.

    A mode is a fixed name, "random", or "real". "real" reads the HA weather
    entity for the sky and the local lunar age for the moon; an unavailable or
    unmappable sky falls back to a random one. HA is only asked from here, i.e.
    at startup and at reroll boundaries, never between minutes.
    """

    def __init__(self, style, weather, moon, reroll, clock=time.monotonic,
                 home=None, moon_at=datetime.now, night=False, entity=None):
        self.style = style
        self.every = max(0.0, float(reroll)) * 60.0
        self.clock = clock
        self.home = home            # ha.config() result, or None
        self.entity = entity        # weather entity name, kept for the logs
        self.moon_at = moon_at      # when the real phase is read
        self.night = night          # night_* art for every layer
        self._weather_mode = weather
        self._moon_mode = moon
        self.weather = self.choose_weather()
        self.moon = self.choose_moon()
        self.chosen_at = self.clock()

    @staticmethod
    def _say(message):
        print(message, file=sys.stderr, flush=True)

    def _entity_note(self):
        """' (entity=weather.x)', or '' when no entity is configured."""
        return f" (entity={self.entity})" if self.entity else ""

    def choose_weather(self):
        """A sky name for the current mode; 'real' never raises, it falls back."""
        mode = self._weather_mode
        if mode == "random":
            return random.choice(sorted(WEATHERS))
        if mode != "real":
            return mode
        if self.home is None:
            self._say("[err] weather=real but HA_URL/HA_TOKEN are not configured"
                      f"{self._entity_note()}: random sky instead")
            return random.choice(sorted(WEATHERS))
        if not self.home.get("entity"):
            self._say("[err] weather=real but no weather entity is configured"
                      f"{self._entity_note()}: random sky instead")
            return random.choice(sorted(WEATHERS))
        try:
            state, attributes = ha.weather_state(self.home)
        except ha.HAError as exc:
            self._say(f"[err] weather=real: {exc}{self._entity_note()}; "
                      "random sky instead")
            return random.choice(sorted(WEATHERS))
        sky = ha.condition_sky(state, attributes)
        if sky is None:
            self._say(f"[err] weather=real: HA state {state!r} has no sky"
                      f"{self._entity_note()}; random one instead")
            return random.choice(sorted(WEATHERS))
        return sky

    def choose_moon(self):
        """A moon name for the current mode; 'real' is computed from the clock."""
        mode = self._moon_mode
        if mode == "random":
            return random.choice(sorted(MOONS))
        if mode == "real":
            return moon_sprite(moon_age(self.moon_at()))
        return mode

    def due(self):
        """True when the countdown since the last choice has run out. --reroll 0
        means never, so `every` stays 0 and this is always False."""
        return self.every > 0 and self.clock() - self.chosen_at >= self.every

    def roll(self):
        """Choose again and restart the countdown; fixed modes keep their value."""
        self.weather = self.choose_weather()
        self.moon = self.choose_moon()
        self.chosen_at = self.clock()

    def stack(self):
        """The stack for the current choices; sky, scene, ground and garland keep
        their order. The moon is no longer drawn (--moon is accepted and ignored)."""
        return stack_for(self.style, self.weather, self.night)

    def use_night(self, night):
        """Switch the night set. Only called from the minute tick, so a day/night
        change never costs a draw of its own."""
        self.night = bool(night)


class Layers:
    """Uploads each .anim once and remembers which files the bar already has.

    Keyed by file name rather than element id: a reroll swaps "sky" for another
    sky, and the new file must go up while the two unchanged layers stay put.

    The assets are generated outside this app, so a file may simply not be
    there yet: that is not fatal, the time still shows. Every unuploaded layer
    is re-checked at the next minute, which also covers a generator that is
    still writing a file when the app starts.
    """

    def __init__(self, bar, stack=STACK):
        self.bar = bar
        self.stack = stack
        self.on_bar = set()     # .anim file names already uploaded
        self._noted = {}        # file name -> last complaint, to log it once

    @property
    def done(self):
        """Element ids whose file is on the bar, in stack order. The scene builder
        filters by id and takes the path from the current stack, so a re-rolled
        layer never keeps the previous file's path."""
        return {eid for eid, name, _x, _y in self.stack if name in self.on_bar}

    def _note(self, name, message):
        if self._noted.get(name) == message:
            return
        self._noted[name] = message
        if message:
            print(message, file=sys.stderr, flush=True)

    def _upload(self, name):
        """Put one asset on the bar if it is not there yet. -> True on success.

        A file the generator has not written (or is still writing) is not an
        error: it gets one log line and is retried on the next call.
        """
        if name in self.on_bar:
            return True
        path = ASSETS / name
        try:
            size = path.stat().st_size
        except OSError:
            self._note(name, f"waiting for assets/{name} (not on disk yet)")
            return False
        if size < MIN_ASSET:
            self._note(name, f"waiting for assets/{name} ({size} bytes, still being written)")
            return False
        try:
            self.bar.upload(path, name)
        except anim.BarError as exc:
            self._note(name, f"{name}: {exc}; trying again at the next minute")
            return False
        self.on_bar.add(name)
        self._note(name, None)
        print(f"uploaded {name} ({size} bytes)", flush=True)
        return True

    def ensure(self, name):
        """An asset outside the stack (an event animation). -> True when the bar has it."""
        return self._upload(name)

    def sync(self, stack=None):
        """Upload the missing layers of `stack` (the current one by default)."""
        if stack is not None:
            self.stack = stack
        for _eid, name, _x, _y in self.stack:
            self._upload(name)
        return self.done


def event_element(eid, night=False):
    """The one-shot animation element; appended after the time so it passes in front.

    `timeout` is the animation's own length plus a second of slack, so the bar
    drops the element on its own if the next full-scene draw is slow to come.
    """
    name, duration = EVENTS[eid]
    return {"id": eid, "type": "animation", "path": asset(name, night),
            "x": 0, "y": 0, "loop": False, "timeout": duration + 1.0}


class Events:
    """Occasional one-shot animations, scheduled by their wait windows.

    The windows are seconds (--sleigh-min/--sleigh-max, --star-min/--star-max);
    a max of 0 disables that event. The first wait is drawn at startup. After a
    fire the next due time is the end of the animation plus a fresh uniform
    wait, so the loop only ever wakes for an event or the next minute, and the
    two events never overlap.
    """

    def __init__(self, windows=None, clock=time.monotonic, uniform=random.uniform):
        self.clock = clock
        self.uniform = uniform
        self.windows = dict(DEFAULT_WINDOWS)
        if windows:
            self.windows.update(windows)
        self.due = {}
        for eid in EVENTS:
            if self._enabled(eid):
                self.due[eid] = self.clock() + self._wait(eid)

    def _enabled(self, eid):
        return max(0.0, float(self.windows[eid][1])) > 0

    def _wait(self, eid):
        low, high = (max(0.0, float(value)) for value in self.windows[eid])
        return self.uniform(low, max(low, high))

    def next_due(self):
        return min(self.due.values()) if self.due else None

    def ready(self, now=None):
        """Ids whose wait has run out (a small tolerance absorbs a late sleep)."""
        now = self.clock() if now is None else now
        return [eid for eid, at in self.due.items() if at <= now + 0.05]

    def after(self, eid, now=None):
        """Schedule the next occurrence once this animation has played out."""
        now = self.clock() if now is None else now
        _name, duration = EVENTS[eid]
        if self._enabled(eid):
            self.due[eid] = now + duration + self._wait(eid)
        else:
            self.due.pop(eid, None)


def required_assets(stack, night=False):
    """Every asset this configuration asks for: the stack layers and both events."""
    return ([name for _eid, name, _x, _y in stack]
            + [asset(name, night) for name, _duration in EVENTS.values()])


def _ready(path):
    try:
        return path.stat().st_size >= MIN_ASSET
    except OSError:
        return False


def bootstrap_assets(names, assets=ASSETS, runner=subprocess.run, report=print):
    """Generate the art once if this install is missing any of it. -> True if it ran.

    A flat k3s install carries only the app's own files, so assets/ can be
    absent: the vendored generator next to app.py rebuilds it, which keeps the
    library stamp honest (nothing is copied into the pod by hand). A failure is
    not fatal: the time still draws and every minute retries the missing layer.
    """
    assets = Path(assets)
    missing = [name for name in names if not _ready(assets / name)]
    if not missing:
        return False
    generator = Path(__file__).resolve().parent / "gen_noel.py"
    report(f"missing assets ({', '.join(sorted(missing))}): running {generator.name}")
    try:
        result = runner([sys.executable, str(generator)], cwd=str(generator.parent))
    except OSError as exc:
        report(f"{generator.name} could not start: {exc}; drawing without the art")
        return False
    if result.returncode != 0:
        report(f"{generator.name} failed (exit {result.returncode}); "
               "drawing without the art")
        return False
    report(f"{generator.name} done")
    return True


class Snowcaps:
    """White caps and icy frost drawn over the digits.

    Built from the embedded glyph masks (glyphs.py), never from /api/screen: one
    overlay animation per minute change, written under two alternating names
    (the bar locks the file it plays) and uploaded before the regular draw, so
    the overlay rides in that same full-scene draw.
    """

    def __init__(self, bar, directory=ASSETS):
        self.bar = bar
        self.directory = Path(directory)
        self.text = None
        self.element = None
        self._turn = 0

    def refresh(self, text):
        """The overlay element for `text`, or None if it could not be built."""
        if text == self.text:
            return self.element
        name = f"snowcaps_{self._turn % 2}.anim"
        self._turn += 1
        self.text = text
        self.element = None
        path = self.directory / name
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            anim.write_anim(path, glyphs.frames(text), glyphs.WIDTH,
                            glyphs.HEIGHT, glyphs.FPS)
            self.bar.upload(path, name)
        except (OSError, KeyError, anim.BarError) as exc:
            print(f"snowcaps: {exc}; overlay skipped this minute",
                  file=sys.stderr, flush=True)
            return None
        self.element = {"id": "snowcaps", "type": "animation", "path": name,
                        "x": 0, "y": 0, "loop": False}
        return self.element


def draw_scene(bar, uploaded, color, hour12, stack=STACK, patience=BUSY_WAIT * 3,
               countdown=None, overlay=None, extras=(), text=None):
    """Post the whole scene.

    A 409 means another app owns the screen: worth retrying for `patience`
    seconds, since it can hand the screen back at any moment. An unreachable
    bar is different (the manager restarting, the cable out): two quick tries,
    then wait for the next minute rather than sit here retrying a dead link.
    """
    give_up = time.monotonic() + patience
    offline = 0
    while True:
        try:
            element_text = text if text is not None else clock_text(datetime.now(), hour12)
            elements = scene(uploaded, element_text, color, stack, countdown)
            if overlay:
                elements.append(overlay)     # on the digits, under the events
            elements.extend(extras)
            state = bar.draw(elements)
        except anim.BarError as exc:
            print(f"draw failed: {exc}", file=sys.stderr, flush=True)
            return False
        if state == "ok":
            return True
        if state == "offline":
            offline += 1
            if offline >= OFFLINE_TRIES:
                print(f"bar unreachable at {bar.base}; retrying at the next minute",
                      file=sys.stderr, flush=True)
                return False
            print(f"bar unreachable; retrying in {OFFLINE_WAIT:.0f} s",
                  file=sys.stderr, flush=True)
            time.sleep(OFFLINE_WAIT)
            continue
        print(f"another app holds the screen (409); retrying in {BUSY_WAIT:.0f} s",
              file=sys.stderr, flush=True)
        if time.monotonic() + BUSY_WAIT > give_up:
            return False
        time.sleep(BUSY_WAIT)


def tick(bar, look, layers, color, hour12, today=None, night=False, caps=None):
    """One minute boundary: re-roll if due, upload whatever is new, draw once.

    The reroll is evaluated here, immediately before the redraw the minute costs
    anyway, so it can never post a draw of its own. The caps overlay is rebuilt
    here too and rides in the same draw.
    """
    if look.due():
        look.roll()
        print(f"reroll: weather={look.weather} moon={look.moon}", flush=True)
    layers.sync(look.stack())
    for name, _duration in EVENTS.values():
        layers.ensure(asset(name, night))   # a late event asset joins without a restart
    moment = datetime.now()
    text = clock_text(moment, hour12)
    countdown = countdown_element(today if today is not None else moment)
    overlay = caps.refresh(text) if caps else None
    draw_scene(bar, layers.done, color, hour12, stack=layers.stack,
               countdown=countdown, overlay=overlay, text=text)


def fire(bar, layers, eid, color, hour12, today=None, night=False, caps=None):
    """Draw the whole scene once with one one-shot animation on top. -> bool.

    The asset is uploaded at most once (ensure); a missing or half-written file
    skips the event instead of drawing a broken frame, and the schedule simply
    moves on. The current minute's caps overlay is reused, not rebuilt.
    """
    name, _duration = EVENTS[eid]
    if not layers.ensure(asset(name, night)):
        print(f"{eid}: assets/{asset(name, night)} is not ready, event skipped",
              file=sys.stderr, flush=True)
        return False
    moment = datetime.now()
    text = clock_text(moment, hour12)
    countdown = countdown_element(today if today is not None else moment)
    return draw_scene(bar, layers.done, color, hour12, stack=layers.stack,
                      countdown=countdown, overlay=(caps.element if caps else None),
                      extras=[event_element(eid, night)], text=text)


def startup_message(base, args, look, night):
    """The one startup line: names the HA entity when real weather is selected,
    and never a URL or a token."""
    parts = [f"noel-clock: host={base}",
             f"priority={args.priority}",
             f"style={args.style}",
             f"weather={look.weather} ({args.weather})"]
    if args.weather == "real" and look.entity:
        parts.append(f"ha_entity={look.entity}")
    parts += [f"reroll={args.reroll:g} min",
              f"night={args.night}->{'on' if night else 'off'}",
              f"({format_hhmm(args.night_from)}-{format_hhmm(args.night_to)})",
              f"time={'12h' if args.hour12 else '24h'}"]
    return " ".join(parts)


def seconds_to_next_minute():
    """Sleep length that lands a moment after the minute turns."""
    return max(0.2, 60.0 - (time.time() % 60.0) + 0.05)


def main(argv=None):
    args = build_parser().parse_args(argv)
    bar = anim.Bar(args.host, APP, priority=args.priority)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))

    entity = ha_entity(args.ha_weather_entity)
    home = ha.config(args.ha_url, args.ha_token, entity)
    night = resolve_night(args.night, args.night_from, args.night_to, datetime.now())
    look = Look(args.style, args.weather, args.moon, args.reroll,
                home=home, entity=entity, night=night)
    layers = Layers(bar, look.stack())
    caps = Snowcaps(bar)
    events = Events({"sleigh": (args.sleigh_min, args.sleigh_max),
                     "star": (args.star_min, args.star_max)})
    print(startup_message(bar.base, args, look, night), flush=True)
    try:
        # The manager hard-kills apps on Windows, so `finally` never runs there:
        # start every run by wiping whatever the previous one left on the bar.
        bar.clear()
        # A flat k3s install has no assets/: build them once, before the first draw.
        bootstrap_assets(required_assets(look.stack(), night))
        minute_at = time.monotonic()   # first pass draws at once: the bar is blank
        while True:
            now = time.monotonic()
            due = events.next_due()
            wake = minute_at if due is None else min(minute_at, due)
            if wake > now:
                time.sleep(wake - now)
            now = time.monotonic()
            if now >= minute_at - 0.001:
                resolved = resolve_night(args.night, args.night_from, args.night_to,
                                         datetime.now())
                if resolved != look.night:
                    look.use_night(resolved)
                    print(f"night: {args.night} -> {'on' if resolved else 'off'}",
                          flush=True)
                tick(bar, look, layers, args.color, args.hour12,
                     night=resolved, caps=caps)
                minute_at = time.monotonic() + seconds_to_next_minute()
                now = time.monotonic()
            for eid in events.ready(now):
                fire(bar, layers, eid, args.color, args.hour12,
                     night=look.night, caps=caps)
                events.after(eid, time.monotonic())
    except (KeyboardInterrupt, SystemExit):
        pass
    finally:
        bar.clear()


if __name__ == "__main__":
    main()
