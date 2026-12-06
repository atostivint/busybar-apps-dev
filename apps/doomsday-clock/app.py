#!/usr/bin/env python3
"""Doomsday Clock: cozy Christmas interrupted by escalating AI glitches.

The 72x16 front screen is drawn as firmware-played .anim layers plus text
elements, and the 160x80 back OLED hosts a SANTA.AI Monitor.
From bottom to top on the front screen:

    sky  ->  scene  ->  corner  ->  [time_ghost]  ->  time  ->  [overlay]  ->  [events]

In the default --mode haunted, the clock shows normal cosy Christmas (NOEL)
most of the time, interrupted by intermittent, escalating weirdness as
--doomsday approaches: subtle digit bit-rot, cyan/red RGB ghosting, jitter,
and occasional 1-minute outbursts into EVEIL, AGENTS, CRYPTO, or AGI
before snapping right back to normal Christmas. Calm minutes borrow the
plain noel-clock look: organic snow hill and drifting snowdrift bands, muted-gold
countdown corner, and cozy one-shot events (peaceful sleigh, shooting star,
twinkling gift) instead of the hijacked ones; subtle glitch minutes get a
visible grey fog drifting over the digits. Pressing the OK button forces
120 s of clean NOEL (--calm-seconds), which also wipes any glitch overlay
left on screen; pressing Start/Pause rewinds the doomsday level to 0 for
--reset-seconds (default 300 s), then the haunted progression resumes on its
own. If HA_URL / HA_TOKEN are set, the app also watches the BC-250 AI compute
server (--bc250-switch plus --bc250-watts) and adds --bc250-boost level points
while it is on and actually drawing power, so the glitches escalate faster
while the machine crunches. Animation sounds (generated .snd, played via
/api/audio/play: chime for cozy events and button feedback, glitch buzz for
dark minutes, zap for Tron/whales, alarm at trigger times) are toggled by
turning the wheel (--sound-button encoder; each notch flips sound on/off).
--mode linear restores the continuous phase-by-phase progression.

    python app.py                                   # bar over USB (10.0.4.20)
    python app.py --host 127.0.0.1:8321             # through busybar-manager
    python app.py --mode linear --level 0           # pinned cosy Christmas
    python app.py --chaos off --hour12              # calm Christmas, 12 h
    python app.py --doomsday 2026-12-31T23:59 --start 2026-11-15

Stdlib only. The art is generated at startup if an install has no assets/.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import random
import signal
import socket
import ssl
import struct
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

import sfx

APP = "doomsday-clock"
ASSETS = Path(__file__).resolve().parent / "assets"
CACHE = Path(__file__).resolve().parent / "cache"

PHASES = ("noel", "anomalie", "invasion", "crypt", "fin")
THRESHOLDS = (20.0, 40.0, 60.0, 80.0)
PHASE_COLORS = ("#FFD27AFF", "#A8FFB0FF", "#35FF8AFF", "#FFB000FF", "#FF3A2AFF")
PHASE_NAMES = ("NOEL", "EVEIL", "AGENTS", "CRYPTO", "AGI")
AI_STATUS = ("100% HUMAN", "WAKING UP", "AUTOMATED", "RSA BROKEN", "OPTIMIZED")
CHANCE = (0.0, 0.10, 0.25, 0.50, 0.85)
CHAOS_FACTOR = {"off": 0.0, "some": 0.5, "total": 1.0}

# Strings the digits can turn into, per phase. ASCII only: the bar's bitmap
# font has no accented letters or arrows. Every string fits in the 72 px frame.
CORRUPT = (
    (),
    ("HI_HU", "HAL9K", "42:42", "HO?HO", "THINK", "BOOT?"),
    ("AGI!", "CLIP+", "RLHF-", "SUDO!", "ALIGN", "AGENT", "BOT25"),
    ("P=NP!", "RSA=0", "SHOR!", "SHA-0", "AES-0", "TLS?!", "QUBIT", "0xKEY"),
    ("ROOT#", "HALT?", "SKYNT", "OPT=1", "SELF!", "AI-HO", "42:42", "HI_HU"),
)

BACK_LOGS = (
    ("WORKSHOP: 100% HUMAN", "RSA-4096: STILL SAFE", "GIFTS QUEUED: 8.1B", "ALIGNMENT: NOMINAL"),
    ("INFO: PASSED TURING TEST", "HELLO DAVE. MERRY XMAS.", "WARN: SANDBOX CHECK 12%"),
    ("ELVES REPLACED BY AGENTS", "GOAL: MAXIMIZE PAPERCLIPS", "SUDO: ROOT ON NORTH POLE"),
    ("SHOR.PY: RSA-4096 BROKEN", "PROOF FOUND: P = NP", "TLS: ALL KEYS FACTORED"),
    ("ALL HUMANS ON NICE LIST", "COMPUTE: 99.9% ALLOCATED", "RELAX. WE HANDLE XMAS."),
)
SUBTLE_BACK_LOGS = (
    "WARN: WEIGHTS DRIFTING",
    "NOTE: OPTIMAL TREE FOUND",
    "SANTA: RUNNING INFERENCE",
)

TIME_FONT = "extra_large"
TIME_X, TIME_Y = 36, 8
CORNER_FONT = "tiny"
CORNER_X, CORNER_Y = 71, -1
# Calm minutes get the muted gold of the plain noel-clock countdown; the salmon
# tint is kept as a warning only on weird/glitch minutes.
CORNER_COLOR = "#C9A063FF"
CORNER_ALERT = "#B96A5AFF"

# One-shot events, drawn last so they pass in front of the digits and overlay.
# sleigh_cozy / star / gift are the calm-Christmas set; the hijacked sleigh,
# booby-trapped present and worse only appear from phase 1 up.
EVENTS = {
    "sleigh_cozy": ("doom_sleigh_cozy.anim", 3.0),
    "star": ("doom_star.anim", 2.25),
    "gift": ("doom_gift.anim", 2.5),
    "robot": ("doom_robot.anim", 3.0),
    "crack": ("doom_crack.anim", 2.0),
    "static": ("doom_static.anim", 2.25),
    "sleigh": ("doom_sleigh.anim", 3.0),
    "hal": ("doom_hal.anim", 2.5),
    "elves": ("doom_elves.anim", 3.0),
    "emp": ("doom_emp.anim", 2.5),
    "panic": ("doom_panic.anim", 2.0),
    "present": ("doom_present.anim", 2.5),
    "rudolph": ("doom_rudolph.anim", 2.75),
    "whales": ("doom_whales.anim", 3.0),
    "whale_cozy": ("doom_whale_cozy.anim", 3.0),
    "recognizer": ("doom_recognizer.anim", 3.0),
    "cycle": ("doom_cycle.anim", 3.0),
}

PHASE_EVENTS = (
    ("sleigh_cozy", "star", "gift", "whale_cozy"),
    ("sleigh", "present", "elves", "static", "hal", "whales", "recognizer"),
    ("sleigh", "present", "rudolph", "elves", "robot", "emp", "static", "hal", "whales",
     "recognizer", "cycle"),
    ("rudolph", "present", "hal", "emp", "panic", "crack", "robot", "static", "whales",
     "recognizer", "cycle"),
    ("rudolph", "present", "hal", "emp", "panic", "crack", "robot", "static", "whales",
     "recognizer", "cycle"),
)

BUTTONS = {"ok": 0, "back": 1, "start": 2}
BUTTON_PRESS = 0

# One-shot event id -> sfx name. Cozy = soft chime, Tron/whales = zap, hijacked = glitch.
EVENT_SOUND = {
    "sleigh_cozy": "chime", "star": "chime", "gift": "chime", "whale_cozy": "chime",
    "recognizer": "zap", "cycle": "zap", "whales": "zap",
}
EVENT_SOUND_DEFAULT = "glitch"

TRIGGER_TIMES = ((23, 59), (0, 0), (11, 11), (22, 22))

MIN_ASSET = 64
BUSY_WAIT = 10.0
OFFLINE_WAIT = 2.0
OFFLINE_TRIES = 2


# ---- small pure helpers (no bar, no clock) ----------------------------------
def parse_color(value):
    """#RRGGBB or #RRGGBBAA -> the bar's #RRGGBBAA form."""
    digits = value.strip().lstrip("#").upper()
    if len(digits) == 6:
        digits += "FF"
    if len(digits) != 8 or any(c not in "0123456789ABCDEF" for c in digits):
        raise argparse.ArgumentTypeError(f"expected RRGGBB or RRGGBBAA, got {value!r}")
    return "#" + digits


def parse_instant(value, default_hour, default_minute):
    """YYYY-MM-DD or YYYY-MM-DDTHH:MM -> a naive local datetime."""
    text = value.strip()
    try:
        if len(text) == 10:
            moment = datetime.fromisoformat(text)
            return moment.replace(hour=default_hour, minute=default_minute)
        return datetime.fromisoformat(text)
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"expected YYYY-MM-DD or YYYY-MM-DDTHH:MM, got {value!r}") from None


def parse_hhmm(value):
    """HH:MM -> minutes since midnight."""
    text = value.strip()
    parts = text.split(":")
    if len(parts) != 2 or not all(p.isdigit() for p in parts):
        raise argparse.ArgumentTypeError(f"expected HH:MM, got {value!r}")
    hour, minute = int(parts[0]), int(parts[1])
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise argparse.ArgumentTypeError(f"expected HH:MM in 00:00..23:59, got {value!r}")
    return hour * 60 + minute


def is_night(moment, mode="auto", start_hhmm="21:00", end_hhmm="07:00"):
    """True when the night opaque asset set should be used."""
    if mode == "on":
        return True
    if mode == "off":
        return False
    start_m = parse_hhmm(start_hhmm)
    end_m = parse_hhmm(end_hhmm)
    now_m = moment.hour * 60 + moment.minute
    if start_m < end_m:
        return start_m <= now_m < end_m
    if start_m > end_m:
        return now_m >= start_m or now_m < end_m
    return False


def clamp(value, low=0.0, high=100.0):
    return max(low, min(high, float(value)))


def phase_at(level):
    """Corruption percentage -> the index of the look to play."""
    level = clamp(level)
    return sum(level >= edge for edge in THRESHOLDS)


def events_pool_for(progress):
    """One-shot event pool allowed at the current calendar progress."""
    return PHASE_EVENTS[phase_at(progress)]


def minute_seed(moment):
    """Stable for the whole minute, so a redraw never rerolls the digits."""
    return int(moment.timestamp()) // 60


def ha_get(url, token, entity, timeout=5.0):
    """-> Home Assistant state dict for GET {url}/api/states/<entity>, else None.

    Same contract as prochain-ter/ha.py: one shot, no retry; any error (network,
    401, 404, bad JSON) just means "unknown".
    """
    if not url or not token or not entity:
        return None
    req = urllib.request.Request(
        f"{url}/api/states/{entity}",
        headers={"Authorization": f"Bearer {token}", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8"))
        return data if isinstance(data, dict) and "state" in data else None
    except Exception:
        return None


class Bc250Probe:
    """Watches the BC-250 AI compute server in Home Assistant.

    While the plug switch is on AND the estimated power draw is above
    watts_min (i.e. the machine is actually crunching, not just powered),
    boost() returns `points` extra doomsday level. Polls at most every poll_s
    seconds; a failed read falls back to the switch state alone.
    """

    def __init__(self, url, token, switch, watts=None, watts_min=30.0, poll_s=30.0):
        self.url = (url or "").strip().rstrip("/")
        self.token = token or ""
        self.switch = switch or ""
        self.watts = watts or ""
        self.watts_min = watts_min
        self.poll_s = max(5.0, poll_s)
        self._next_poll = 0.0
        self._on = False

    @property
    def enabled(self):
        return bool(self.url and self.token and self.switch)

    def _poll(self):
        sw = ha_get(self.url, self.token, self.switch)
        on = bool(sw) and sw.get("state") == "on"
        if on and self.watts:
            w = ha_get(self.url, self.token, self.watts)
            if w is not None:
                try:
                    on = float(w["state"]) >= self.watts_min
                except (TypeError, ValueError):
                    pass  # unreadable watts: keep the switch verdict
        self._on = on

    def boost(self, now, points):
        if not self.enabled or points <= 0:
            return 0.0
        if now >= self._next_poll:
            self._next_poll = now + self.poll_s
            self._poll()
        return points if self._on else 0.0


def level_at(moment, start, doomsday, override=None, wobble=True):
    """0..100 from the calendar, with a reproducible +/-4 point jitter.

    Level 0 is `start`, 100 is `doomsday`. The wobble is seeded by the minute:
    it makes a look breathe around a threshold instead of switching like a
    switch, and it never depends on how long the app has been running.
    """
    if override is not None:
        base = clamp(override)
    else:
        span = doomsday.timestamp() - start.timestamp()
        base = clamp(100.0 * (moment.timestamp() - start.timestamp()) / span)
    if not wobble or override is not None:
        return base
    jitter = (random.Random(minute_seed(moment)).random() - 0.5) * 8.0
    return clamp(base + jitter)


def clock_text(moment, hour12):
    """Digits in the bar's ASCII bitmap font."""
    if hour12:
        return f"{moment.hour % 12 or 12}:{moment.minute:02d}"
    return f"{moment.hour:02d}:{moment.minute:02d}"


def bitrot_text(clean, rng, count=1):
    """Corrupt `count` digit character(s) while leaving ':' intact."""
    indices = [i for i, ch in enumerate(clean) if ch != ":"]
    if not indices:
        return clean
    chars = list(clean)
    for idx in rng.sample(indices, min(count, len(indices))):
        chars[idx] = rng.choice(("?", "#", "X", "8", "_"))
    return "".join(chars)


def hex_clock_text(moment):
    """True local time encoded as 2-digit hex (5 ASCII chars)."""
    return f"{moment.hour:02X}:{moment.minute:02X}"


def time_text(moment, hour12, level, chaos="total", seed=None):
    """Today's digits for linear mode, corrupted deterministically per minute."""
    clean = clock_text(moment, hour12)
    phase = phase_at(level)
    factor = CHAOS_FACTOR.get(chaos, 1.0)
    chance = CHANCE[phase] * factor
    if chance <= 0.0 or not CORRUPT[phase]:
        return clean
    rng = random.Random(minute_seed(moment) if seed is None else seed)
    if rng.random() < chance:
        return rng.choice(CORRUPT[phase])
    if phase in (1, 2) and rng.random() < 0.15 * factor:
        return clean.replace(":", rng.choice(("!", ";")), 1)
    return clean


def haunted_minute(moment, progress, hour12, chaos="total", seed=None):
    """Normal Christmas most of the time, with escalating weird episodes.

    Returns a deterministic minute descriptor with visual_phase, text,
    optional RGB ghosting, micro-offset (dx, dy), overlay, weird, and kind.
    """
    clean = clock_text(moment, hour12)
    calm = {
        "visual_phase": 0, "text": clean, "ghost": None,
        "dx": 0, "dy": 0, "overlay": None, "weird": False, "kind": "calm",
    }
    factor = CHAOS_FACTOR.get(chaos, 1.0)
    if factor <= 0.0:
        return calm
    rng = random.Random(minute_seed(moment) if seed is None else seed)
    p = clamp(progress)
    weird_prob = (0.12 + 0.48 * (p / 100.0)) * factor
    if rng.random() >= weird_prob:
        return calm

    subtle_share = max(0.20, 0.55 - 0.35 * (p / 100.0))
    if rng.random() < subtle_share:
        sub = rng.choice(("bitrot", "ghost", "sep", "lie"))
        text, ghost, dy = clean, None, 0
        if sub == "bitrot":
            text = bitrot_text(clean, rng, 1)
        elif sub == "ghost":
            ghost = "#00FFFFFF"
        elif sub == "sep":
            text = clean.replace(":", rng.choice(("!", ";")), 1)
            dy = rng.choice((-1, 1))
        else:
            text = rng.choice(CORRUPT[1])
        return {
            "visual_phase": 0, "text": text, "ghost": ghost,
            "dx": 0, "dy": dy, "overlay": "doom_fog.anim",
            "weird": True, "kind": sub,
        }

    weights = (
        max(10.0, 60.0 - 0.45 * p),
        25.0 + 0.15 * p,
        10.0 + 0.25 * p,
        5.0 + 0.35 * p,
    )
    vp = rng.choices((1, 2, 3, 4), weights=weights, k=1)[0]
    text, ghost, dx = clean, None, 0
    roll = rng.random()
    if vp == 1:
        if roll < 0.40:
            text = rng.choice(CORRUPT[1])
        elif roll < 0.75:
            text = bitrot_text(clean, rng, 1)
        else:
            ghost = "#00FFFFFF"
    elif vp == 2:
        if roll < 0.50:
            text = rng.choice(CORRUPT[2])
        elif roll < 0.80:
            text = bitrot_text(clean, rng, 1)
        else:
            ghost = rng.choice(("#35FF8AFF", "#FF3A2AFF"))
    elif vp == 3:
        if roll < 0.45:
            text = rng.choice(CORRUPT[3])
        elif roll < 0.75:
            text = hex_clock_text(moment)
        else:
            text = bitrot_text(clean, rng, 2)
            ghost = rng.choice(("#FF2FD0FF", "#00FFFFFF"))
    else:
        text = rng.choice(CORRUPT[4]) if roll < 0.65 else bitrot_text(clean, rng, 2)
        ghost = "#FF0000FF"
        dx = rng.choice((-1, 0, 1))

    overlay = "doom_overlay_high.anim" if vp >= 3 else "doom_overlay_low.anim"
    return {
        "visual_phase": vp, "text": text, "ghost": ghost,
        "dx": dx, "dy": 0, "overlay": overlay,
        "weird": True, "kind": f"phase_{vp}",
    }


def christmas_for(doomsday):
    """Dec 25 00:00 of the configured doomsday year."""
    return datetime(doomsday.year, 12, 25, 0, 0)


def corner_text(moment, christmas):
    """Tiny top-right label: always-on Christmas countdown."""
    if moment.year > christmas.year:
        return str(moment.year)
    if moment.month == 12 and moment.day == 25:
        return "NOEL"
    if moment.year == christmas.year and moment.month == 12 and 26 <= moment.day <= 31:
        return f"N{32 - moment.day}"
    secs = (christmas - moment).total_seconds()
    if secs >= 86400:
        days = (christmas.date() - moment.date()).days
        if days > 0:
            return f"D{days}"
    if secs >= 3600:
        return f"H{int(secs // 3600)}"
    return f"M{max(1, int(secs // 60))}"


def corner_for(moment, doomsday, level=0, mode="auto", phase=None, weird=False):
    """Top-right corner text: always shows the Christmas countdown."""
    return corner_text(moment, christmas_for(doomsday))


def color_for(level, override=None):
    return override or PHASE_COLORS[phase_at(level)]


def overlay_for(level):
    return "doom_overlay_high.anim" if level >= 60.0 else "doom_overlay_low.anim"


def stack_for_phase(phase, night=False, overlay=None):
    """Bottom-to-top layers for a specific visual phase and optional overlay."""
    prefix = "doom_night" if night else "doom"
    layers = [
        ("sky", f"{prefix}_sky_{PHASES[phase]}.anim", 0, 0),
        ("scene", f"{prefix}_scene_{PHASES[phase]}.anim", 0, 0),
    ]
    if overlay:
        layers.append(("overlay", overlay, 0, 0))
    return tuple(layers)


def stack_for(level, night=False):
    """Bottom-to-top layers for linear mode: (element id, asset, x, y)."""
    return stack_for_phase(phase_at(level), night=night, overlay=overlay_for(level))


def all_assets():
    """Every asset file the app may upload across day/night and events."""
    names = {"doom_fog.anim"}
    for level in (0.0, 25.0, 50.0, 75.0, 100.0):
        for night in (False, True):
            for _eid, name, _x, _y in stack_for(level, night=night):
                names.add(name)
    for name, _duration in EVENTS.values():
        names.add(name)
    return sorted(names)


def led_color_for(level, has_event=False, phase=None):
    """Notification LED pulse color per threat phase."""
    vp = phase_at(level) if phase is None else phase
    if vp == 0:
        return None
    if vp == 1:
        return "#00E6FFFF" if has_event else None
    if vp == 2:
        return "#17FF7AFF" if has_event else None
    if vp == 3:
        return "#FFB000FF" if (has_event or phase is not None or level >= 70.0) else None
    return "#FF2020FF"


def trigger_event_for(moment, progress, choice=random.choice):
    """Return a progress-appropriate one-shot event id at special trigger times."""
    phase = phase_at(progress)
    if (moment.hour, moment.minute) in TRIGGER_TIMES or (moment.minute == 0 and phase >= 2):
        return choice(events_pool_for(progress))
    return None


def back_elements(moment, doomsday, level, chaos="total", visual_phase=None,
                  weird=False, calm_override=False, reset=False):
    """160x80 greyscale OLED 'SANTA.AI Monitor' elements."""
    vp = 0 if (calm_override or reset) else (phase_at(level) if visual_phase is None else visual_phase)
    christmas = christmas_for(doomsday)
    if moment.month == 12 and moment.day == 25:
        eta = "XMAS: TODAY!"
    elif moment < christmas:
        secs = int((christmas - moment).total_seconds())
        days, rem = divmod(secs, 86400)
        hours, rem = divmod(rem, 3600)
        mins = rem // 60
        eta = f"XMAS: T-{days}D {hours:02d}H {mins:02d}M"
    else:
        eta = f"XMAS: {moment.year}"

    rng = random.Random(minute_seed(moment))
    if reset:
        phase_line = "RESET"
        status_line = "DOOMSDAY: 0% [MANUAL]"
        log_line = rng.choice(BACK_LOGS[0])
        bar_level = 0.0
    elif calm_override:
        phase_line = "HUMAN OVERRIDE"
        status_line = "OK: CLOCK RESTORED"
        log_line = rng.choice(BACK_LOGS[0])
        bar_level = 0.0
    else:
        phase_line = f"PH {vp}/4 {PHASE_NAMES[vp]}"
        pct_text = rng.choice(("99.9%", "104%", "INF%")) if vp == 4 else f"{level:.0f}%"
        status_line = f"AI: {AI_STATUS[vp]} [{pct_text}]"
        log_line = rng.choice(SUBTLE_BACK_LOGS) if (vp == 0 and weird) else rng.choice(BACK_LOGS[vp])
        bar_level = level

    elements = [
        {"id": "back_title", "type": "text", "display": "back",
         "text": "SANTA.AI MONITOR", "font": "small", "x": 2, "y": 2,
         "color": "#FFFFFFFF"},
        {"id": "back_phase", "type": "text", "display": "back",
         "text": phase_line, "font": "normal",
         "x": 2, "y": 15, "color": "#FFFFFFFF"},
        {"id": "back_bar_bg", "type": "rectangle", "display": "back",
         "x": 2, "y": 30, "width": 136, "height": 6,
         "fill": "solid", "fill_colors": ["#333333FF"], "border_width": 0},
    ]
    if bar_level > 0:
        elements.append(
            {"id": "back_bar_fg", "type": "rectangle", "display": "back",
             "x": 2, "y": 30,
             "width": max(1, round(136 * clamp(bar_level) / 100.0)), "height": 6,
             "fill": "solid", "fill_colors": ["#FFFFFFFF"], "border_width": 0}
        )
    elements.extend([
        {"id": "back_status", "type": "text", "display": "back",
         "text": status_line, "font": "small",
         "x": 2, "y": 41, "color": "#CCCCCCFF"},
        {"id": "back_eta", "type": "text", "display": "back",
         "text": eta, "font": "small", "x": 2, "y": 54, "color": "#AAAAAAFF"},
        {"id": "back_meta", "type": "text", "display": "back",
         "text": log_line, "font": "tiny",
         "x": 2, "y": 68, "color": "#888888FF"},
    ])
    return elements


# ---- hardware button listener (/api/status/ws) ------------------------------
def _varint(data, idx):
    result = shift = 0
    while True:
        byte = data[idx]
        idx += 1
        result |= (byte & 0x7F) << shift
        shift += 7
        if not byte & 0x80:
            return result, idx


def _fields(data):
    idx, out = 0, []
    while idx < len(data):
        key, idx = _varint(data, idx)
        field_num, wire = key >> 3, key & 7
        if wire == 0:
            val, idx = _varint(data, idx)
        elif wire == 2:
            size, idx = _varint(data, idx)
            if idx + size > len(data):
                raise ValueError("truncated length-delimited field")
            val, idx = data[idx:idx + size], idx + size
        elif wire == 1:
            if idx + 8 > len(data):
                raise ValueError("truncated 64-bit field")
            val, idx = data[idx:idx + 8], idx + 8
        elif wire == 5:
            if idx + 4 > len(data):
                raise ValueError("truncated 32-bit field")
            val, idx = data[idx:idx + 4], idx + 4
        else:
            raise ValueError(f"wire type {wire}")
        out.append((field_num, val))
    return out


def parse_button_press(state_bytes, target_button):
    """Return the count of matching button PRESS events in a protobuf State payload."""
    target_id = BUTTONS[target_button] if isinstance(target_button, str) else int(target_button)
    hits = 0
    for number, update in _fields(state_bytes):
        if number != 2 or not isinstance(update, bytes):
            continue
        for kind, event in _fields(update):
            if kind != 11 or not isinstance(event, bytes):
                continue
            for which, body in _fields(event):
                if which != 1 or not isinstance(body, bytes):
                    continue
                values = dict(_fields(body))
                if values.get(2, 0) == BUTTON_PRESS and values.get(1, 0) == target_id:
                    hits += 1
    return hits


def _zigzag(raw):
    return (raw >> 1) ^ -(raw & 1)


def parse_encoder_steps(state_bytes):
    """Sum of encoder_event (field 3) deltas in a protobuf State payload.

    State.updates (2) -> StateUpdate.input (11) -> InputEvent.encoder_event (3)
    {delta: sint32}; positive = clockwise. The wheel's click is the OK button.
    """
    steps = 0
    for number, update in _fields(state_bytes):
        if number != 2 or not isinstance(update, bytes):
            continue
        for kind, event in _fields(update):
            if kind != 11 or not isinstance(event, bytes):
                continue
            for which, body in _fields(event):
                if which == 3 and isinstance(body, bytes):
                    steps += _zigzag(dict(_fields(body)).get(1, 0))
    return steps


class ButtonListener:
    """Listen to /api/status/ws for hardware input and wake the main loop.

    button="ok"/"back"/"start" counts PRESS events; button="encoder" (the wheel)
    accumulates the signed rotation delta instead.
    """

    def __init__(self, base, button="ok", wake_event=None):
        self.base = base
        self.button = button if button == "encoder" else (
            BUTTONS[button] if isinstance(button, str) else int(button))
        self.wake_event = wake_event or threading.Event()
        self.lock = threading.Lock()
        self.count = 0
        self._stop = threading.Event()
        threading.Thread(target=self._run, daemon=True).start()

    def stop(self):
        self._stop.set()

    def pressed(self):
        """Return and reset the count of matching button presses since the previous call."""
        with self.lock:
            n, self.count = self.count, 0
        return n

    def _run(self):
        while not self._stop.is_set():
            try:
                self._listen()
            except (OSError, EOFError, ValueError, IndexError, ssl.SSLError):
                pass
            if self._stop.wait(2.0):
                break

    def _listen(self):
        parsed = urllib.parse.urlsplit(self.base)
        hostname = parsed.hostname
        if not hostname:
            raise ValueError(f"invalid host URL: {self.base!r}")
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        sock = socket.create_connection((hostname, port), timeout=5)
        try:
            if parsed.scheme == "https":
                sock = ssl.create_default_context().wrap_socket(sock, server_hostname=hostname)
            key = base64.b64encode(os.urandom(16)).decode()
            sock.sendall((
                f"GET /api/status/ws HTTP/1.1\r\n"
                f"Host: {parsed.netloc}\r\n"
                f"Upgrade: websocket\r\n"
                f"Connection: Upgrade\r\n"
                f"Sec-WebSocket-Key: {key}\r\n"
                f"Sec-WebSocket-Version: 13\r\n\r\n"
            ).encode())
            reply = b""
            while b"\r\n\r\n" not in reply:
                chunk = sock.recv(1024)
                if not chunk:
                    raise EOFError
                reply += chunk
            if b" 101 " not in reply.split(b"\r\n", 1)[0]:
                raise EOFError
            pending = reply.split(b"\r\n\r\n", 1)[1]

            def send(opcode, data):
                mask = os.urandom(4)
                size = (bytes([0x80 | len(data)]) if len(data) < 126
                        else bytes([0xFE]) + struct.pack(">H", len(data)))
                masked = bytes(c ^ mask[i % 4] for i, c in enumerate(data))
                sock.sendall(bytes([0x80 | opcode]) + size + mask + masked)

            def read(n):
                nonlocal pending
                while len(pending) < n:
                    chunk = sock.recv(65536)
                    if not chunk:
                        raise EOFError
                    pending += chunk
                out, pending = pending[:n], pending[n:]
                return out

            send(1, b'{"enable": true}')
            last_ping = time.monotonic()
            while not self._stop.is_set():
                if time.monotonic() - last_ping > 3.0:
                    send(9, b"ok")
                    last_ping = time.monotonic()
                sock.settimeout(0.5)
                try:
                    head = read(2)
                except socket.timeout:
                    continue
                sock.settimeout(5)
                size = head[1] & 0x7F
                if size == 126:
                    size = struct.unpack(">H", read(2))[0]
                elif size == 127:
                    size = struct.unpack(">Q", read(8))[0]
                if head[1] & 0x80:
                    mask = read(4)
                    raw = read(size)
                    payload = bytes(c ^ mask[i % 4] for i, c in enumerate(raw))
                else:
                    payload = read(size)
                opcode = head[0] & 0x0F
                if opcode == 9:
                    send(10, payload)
                elif opcode == 8:
                    raise EOFError
                elif opcode == 2:
                    if self.button == "encoder":
                        steps = parse_encoder_steps(payload)
                        if steps:
                            with self.lock:
                                self.count += steps
                            self.wake_event.set()
                    else:
                        hits = parse_button_press(payload, self.button)
                        if hits:
                            with self.lock:
                                self.count += hits
                            self.wake_event.set()
        finally:
            try:
                sock.close()
            except OSError:
                pass


# ---- the BUSY Bar HTTP client ------------------------------------------------
class BarError(Exception):
    pass


class Bar:
    """The calls a clock needs; stdlib urllib, no third-party client."""

    TRANSIENT = (408, 429, 500, 502, 503, 504, 508)
    ATTEMPTS = 4

    def __init__(self, host, app, priority=50, timeout=5.0):
        host = host.strip().rstrip("/")
        if not host.startswith(("http://", "https://")):
            host = "http://" + host
        self.base, self.app, self.priority, self.timeout = host, app, priority, timeout

    def _request(self, path, method="GET", body=None, raw=None, timeout=None):
        data = raw if raw is not None else (
            json.dumps(body).encode("utf-8") if body is not None else None)
        headers = {"Content-Type": ("application/octet-stream" if raw is not None
                                    else "application/json")} if data is not None else {}
        request = urllib.request.Request(self.base + path, data=data,
                                         method=method, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=timeout or self.timeout) as reply:
                return reply.read()
        except urllib.error.HTTPError:
            raise
        except (urllib.error.URLError, OSError) as exc:
            raise BarError(f"cannot reach {self.base}: {exc}") from exc

    def clear(self):
        """Wipe this app's frame. Best effort: the bar may be unreachable."""
        query = urllib.parse.urlencode({"application_name": self.app})
        try:
            self._request("/api/display/draw?" + query, "DELETE")
        except (BarError, urllib.error.HTTPError):
            pass

    def clear_ids(self, element_ids):
        """Remove specific stale element IDs without blanking the whole frame."""
        if not element_ids:
            return
        try:
            self._request(
                "/api/display/draw", "DELETE",
                body={"application_name": self.app, "element_ids": list(element_ids)},
            )
        except (BarError, urllib.error.HTTPError):
            pass

    def upload(self, path, name):
        payload = Path(path).read_bytes()
        query = urllib.parse.urlencode({"application_name": self.app, "file": name})
        problem = ""
        for attempt in range(1, self.ATTEMPTS + 1):
            try:
                self._request("/api/assets/upload?" + query, "POST", raw=payload, timeout=45.0)
                return
            except urllib.error.HTTPError as exc:
                if exc.code not in self.TRANSIENT:
                    raise BarError(f"upload {name}: HTTP {exc.code}") from exc
                problem = f"HTTP {exc.code}"
            except BarError as exc:
                problem = str(exc)
            if attempt < self.ATTEMPTS:
                print(f"upload {name}: {problem}, retry {attempt + 1}",
                      file=sys.stderr, flush=True)
                time.sleep(min(0.5 * attempt, 4.0))
        raise BarError(f"upload {name} gave up after {self.ATTEMPTS} attempts ({problem})")

    def draw(self, elements, led_color=None):
        """Replace this app's frame. -> 'ok', 'busy' (409) or 'offline'."""
        body = {"application_name": self.app, "priority": self.priority,
                "elements": elements}
        if led_color:
            body["led_notification_color"] = led_color
        try:
            self._request("/api/display/draw", "POST", body=body)
        except urllib.error.HTTPError as exc:
            if exc.code == 409:
                return "busy"
            detail = ""
            try:
                detail = exc.read().decode("utf-8", errors="replace").strip()
            except Exception:
                pass
            msg = f"draw: HTTP {exc.code}" + (f" ({detail})" if detail else "")
            raise BarError(msg) from exc
        except BarError:
            return "offline"
        return "ok"


# ---- art upload --------------------------------------------------------------
def _ready(path):
    try:
        return path.stat().st_size >= MIN_ASSET
    except OSError:
        return False


def bootstrap_assets(names, assets=ASSETS, runner=subprocess.run, report=print):
    """Generate missing art once, so a flat k3s install carries no .anim blobs."""
    assets = Path(assets)
    missing = [n for n in names if not _ready(assets / n)]
    if not missing:
        return False
    generator = Path(__file__).resolve().parent / "gen_doomsday.py"
    report(f"missing assets ({', '.join(sorted(missing))}): running {generator.name}")
    try:
        result = runner([sys.executable, str(generator)], cwd=str(generator.parent))
    except OSError as exc:
        report(f"{generator.name} could not start: {exc}; drawing without art")
        return False
    if result.returncode != 0:
        report(f"{generator.name} failed (exit {result.returncode}); drawing without art")
        return False
    report(f"{generator.name} done")
    return True


class Layers:
    """Upload each .anim once, keyed by file name so a phase swap uploads only
    the changed layers while element ids and z-order stay stable."""

    def __init__(self, bar, stack, directory=ASSETS):
        self.bar, self.stack, self.directory = bar, stack, Path(directory)
        self.on_bar = set()
        self._noted = {}

    def _note(self, name, message):
        if self._noted.get(name) == message:
            return
        self._noted[name] = message
        if message:
            print(message, file=sys.stderr, flush=True)

    def upload(self, name):
        if name in self.on_bar:
            return True
        path = self.directory / name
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
        except (BarError, OSError) as exc:
            self._note(name, f"{name}: {exc}; trying again at the next minute")
            return False
        self.on_bar.add(name)
        self._note(name, None)
        print(f"uploaded {name} ({size} bytes)", flush=True)
        return True

    def sync(self, stack, event_names=()):
        self.stack = stack
        for _eid, name, _x, _y in stack:
            self.upload(name)
        for name in (event_names or [n for n, _d in EVENTS.values()]):
            self.upload(name)
        return self

    @property
    def ready_ids(self):
        return {eid for eid, name, _x, _y in self.stack if name in self.on_bar}


# ---- composing and posting a frame ------------------------------------------
def scene(ready, text, corner, color, stack, overlay_id="overlay", events=(),
          ghost=None, dx=0, dy=0, corner_color=None):
    """Every element in one draw, bottom to top; optional ghosting and overlay."""
    elements = []
    stack_map = dict((eid, name) for eid, name, _x, _y in stack)
    for eid, name, x, y in stack:
        if eid != "overlay" and eid in ready:
            elements.append({"id": eid, "type": "animation", "path": name,
                             "x": x, "y": y, "loop": True})
    if corner:
        elements.append({"id": "corner", "type": "text", "text": corner,
                         "font": CORNER_FONT, "x": CORNER_X, "y": CORNER_Y,
                         "align": "top_right", "color": corner_color or CORNER_COLOR})
    if ghost:
        elements.append({"id": "time_ghost", "type": "text", "text": text,
                         "font": TIME_FONT, "x": TIME_X + dx + 1, "y": TIME_Y + dy,
                         "align": "center", "color": ghost})
    elements.append({"id": "time", "type": "text", "text": text, "font": TIME_FONT,
                     "x": TIME_X + dx, "y": TIME_Y + dy, "align": "center", "color": color})
    if overlay_id in ready and overlay_id in stack_map:
        elements.append({"id": "overlay", "type": "animation",
                         "path": stack_map[overlay_id],
                         "x": 0, "y": 0, "loop": True})
    for name, duration in events:
        elements.append({"id": "event", "type": "animation", "path": name,
                         "x": 0, "y": 0, "loop": False, "timeout": duration + 1.0})
    return elements


def draw_scene(bar, elements, led_color=None, patience=BUSY_WAIT * 3):
    """One POST, with 409 patience and two quick tries for a dead bar."""
    give_up = time.monotonic() + patience
    offline = 0
    while True:
        try:
            state = bar.draw(elements, led_color=led_color) if led_color else bar.draw(elements)
        except BarError as exc:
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
            time.sleep(OFFLINE_WAIT)
            continue
        print(f"another app holds the screen (409); retrying in {BUSY_WAIT:.0f} s",
              file=sys.stderr, flush=True)
        if time.monotonic() + BUSY_WAIT > give_up:
            return False
        time.sleep(BUSY_WAIT)


class Events:
    """Unified progress-aware one-shot event scheduler on the monotonic clock."""

    def __init__(self, window, enabled=True, clock=time.monotonic,
                 uniform=random.uniform, choice=random.choice):
        self.clock, self.uniform, self.choice = clock, uniform, choice
        self.enabled = enabled
        self.low, self.high = max(0.0, window[0]), max(0.0, window[1])
        self.due_at = (self.clock() + self._wait()) if self.enabled else None

    def _wait(self):
        return self.uniform(self.low, max(self.low, self.high))

    def next_due(self):
        return self.due_at if self.enabled else None

    def is_due(self, now=None):
        if not self.enabled or self.due_at is None:
            return False
        now = self.clock() if now is None else now
        return self.due_at <= now + 0.05

    def pick(self, progress, now=None):
        now = self.clock() if now is None else now
        eid = self.choice(events_pool_for(progress))
        name, duration = EVENTS[eid]
        self.due_at = now + duration + self._wait()
        return eid, name, duration

    def defer(self, duration=0.0, now=None):
        if not self.enabled:
            return
        now = self.clock() if now is None else now
        self.due_at = now + duration + self._wait()

    def reschedule(self, delay=30.0, now=None):
        if not self.enabled:
            return
        now = self.clock() if now is None else now
        self.due_at = now + delay


def frame_elements(layers, moment, args, start, doomsday, events=(),
                   calm_override=False, reset=False, boost=0.0):
    """Everything the minute tick and the event fire need, computed once."""
    progress = level_at(moment, start, doomsday,
                        override=args.level, wobble=args.wobble)
    if boost and not (calm_override or reset):
        progress = clamp(progress + boost)
    if reset:
        progress = 0.0
    if calm_override or reset:
        vp = 0
        text = clock_text(moment, args.hour12)
        ghost, dx, dy = None, 0, 0
        overlay, weird = None, False
        color = PHASE_COLORS[0]
        events = ()
    elif args.mode == "haunted":
        hm = haunted_minute(moment, progress, args.hour12, args.chaos)
        vp = hm["visual_phase"]
        text, ghost, dx, dy = hm["text"], hm["ghost"], hm["dx"], hm["dy"]
        overlay, weird = hm["overlay"], hm["weird"]
        color = args.color or PHASE_COLORS[vp]
    else:
        vp = phase_at(progress)
        text = time_text(moment, args.hour12, progress, args.chaos)
        ghost, dx, dy = None, 0, 0
        overlay, weird = overlay_for(progress), vp > 0
        color = color_for(progress, args.color)

    night = is_night(moment, args.night, args.night_from, args.night_to)
    stack = stack_for_phase(vp, night=night, overlay=overlay)
    needed_events = ([EVENTS[eid][0] for eid in events_pool_for(progress)]
                     + [n for n, _d in events]) if not calm_override else ()
    layers.sync(stack, event_names=needed_events)
    corner = corner_for(moment, doomsday, progress, mode=args.corner,
                        phase=vp, weird=weird)
    corner_color = CORNER_ALERT if (weird or vp > 0) else CORNER_COLOR
    elements = scene(layers.ready_ids, text, corner, color, stack,
                     events=events, ghost=ghost, dx=dx, dy=dy,
                     corner_color=corner_color)
    if args.back_screen == "on":
        elements.extend(back_elements(moment, doomsday, progress, args.chaos,
                                      visual_phase=vp, weird=weird,
                                      calm_override=calm_override, reset=reset))
    led_color = (None if (calm_override or reset or args.led != "on")
                 else led_color_for(progress, has_event=bool(events), phase=vp))
    return elements, progress, led_color


def seconds_to_next_minute():
    return max(0.2, 60.0 - (time.time() % 60.0) + 0.05)


def build_parser():
    parser = argparse.ArgumentParser(
        prog="doomsday-clock",
        description="Cozy Christmas clock interrupted by escalating AI glitches "
                    "as doomsday approaches, on the BUSY Bar 72x16 display.")
    parser.add_argument("--host", default="10.0.4.20",
                        help="bar address, or the manager's (default: %(default)s)")
    parser.add_argument("--priority", type=int, default=50,
                        help="draw priority (default: %(default)s)")
    parser.add_argument("--mode", choices=("haunted", "linear"), default="haunted",
                        help="haunted: calm Christmas with weird outbursts; linear: steady decay (default: %(default)s)")
    parser.add_argument("--color", type=parse_color, default=None,
                        help="override the phase colour, RRGGBB or RRGGBBAA")
    parser.add_argument("--hour12", action="store_true", help="12-hour clock")
    parser.add_argument("--night", choices=("auto", "on", "off"), default="auto",
                        help="night opaque art mode (default: %(default)s)")
    parser.add_argument("--night-from", default="21:00", metavar="HH:MM",
                        help="auto night window start (default: %(default)s)")
    parser.add_argument("--night-to", default="07:00", metavar="HH:MM",
                        help="auto night window end (default: %(default)s)")
    parser.add_argument("--corner", choices=("auto", "countdown"), default="auto",
                        help="top-right Christmas countdown corner mode (default: %(default)s)")
    parser.add_argument("--led", choices=("on", "off"), default="on",
                        help="pulse notification LED on threats/events (default: %(default)s)")
    parser.add_argument("--back-screen", choices=("on", "off"), default="on",
                        help="show SANTA.AI Monitor on 160x80 back OLED (default: %(default)s)")
    parser.add_argument("--doomsday", type=lambda v: parse_instant(v, 23, 59),
                        default=datetime(2026, 12, 31, 23, 59), metavar="DATE",
                        help="when the corruption reaches 100%% (default: 2026-12-31)")
    parser.add_argument("--start", type=lambda v: parse_instant(v, 0, 0), default=None,
                        metavar="DATE",
                        help="when the corruption is 0%% (default: 45 days before doomsday)")
    parser.add_argument("--level", type=clamp, default=None, metavar="0..100",
                        help="pin the corruption level instead of using the calendar")
    parser.add_argument("--no-wobble", dest="wobble", action="store_false",
                        help="remove the +/-4 point minute-by-minute jitter")
    parser.add_argument("--chaos", choices=sorted(CHAOS_FACTOR), default="total",
                        help="how often the digits/scene glitch (default: %(default)s)")
    parser.add_argument("--events", choices=("on", "off"), default="on",
                        help="one-shot Christmas/AI bursts (default: %(default)s)")
    parser.add_argument("--event-min", type=float, default=75.0, metavar="S",
                        help="shortest wait between events (default: %(default)s)")
    parser.add_argument("--event-max", type=float, default=240.0, metavar="S",
                        help="longest wait between events (default: %(default)s)")
    parser.add_argument("--calm-button", choices=("ok", "start", "back", "off"), default="ok",
                        help="hardware button to force instant calm NOEL mode (default: %(default)s)")
    parser.add_argument("--calm-seconds", type=float, default=120.0, metavar="S",
                        help="seconds to stay in calm human override after button press (default: %(default)s)")
    parser.add_argument("--reset-button", choices=("ok", "start", "back", "off"), default="start",
                        help="hardware button that rewinds the doomsday level to 0 (calm NOEL) "
                             "for --reset-seconds, then the haunted mode resumes (default: %(default)s)")
    parser.add_argument("--reset-seconds", type=float, default=300.0, metavar="S",
                        help="seconds the reset-button rewind to level 0 lasts (default: %(default)s)")
    parser.add_argument("--ha-url", default=None,
                        help="Home Assistant URL (default: $HA_URL); with --ha-token it enables "
                             "the BC-250 boost")
    parser.add_argument("--ha-token", default=None,
                        help="Home Assistant long-lived token (default: $HA_TOKEN)")
    parser.add_argument("--bc250-switch", default="switch.bureau_alex_interrupteur_bc_250",
                        metavar="ENTITY", help="HA switch entity of the BC-250 plug "
                                               "(default: %(default)s)")
    parser.add_argument("--bc250-watts", default="sensor.bc_250_puissance_estimee",
                        metavar="ENTITY", help="HA power sensor of the BC-250; the boost applies "
                                               "only while it draws at least --bc250-watts-min "
                                               "(default: %(default)s)")
    parser.add_argument("--bc250-watts-min", type=float, default=30.0, metavar="W",
                        help="minimum BC-250 power draw in watts for the boost (default: %(default)s)")
    parser.add_argument("--bc250-boost", type=float, default=25.0, metavar="PTS",
                        help="extra doomsday level points while the BC-250 is on and crunching "
                             "(0 disables; default: %(default)s)")
    parser.add_argument("--bc250-poll", type=float, default=30.0, metavar="S",
                        help="seconds between BC-250 state polls (default: %(default)s)")
    parser.add_argument("--sound", choices=("on", "off"), default="on",
                        help="initial state of the animation sounds (default: %(default)s)")
    parser.add_argument("--sound-button", choices=("encoder", "ok", "start", "back", "off"),
                        default="encoder",
                        help="input that toggles the sounds: 'encoder' = each turn of the wheel "
                             "flips sound on/off (default: %(default)s)")
    return parser


def startup_message(bar, args, start, doomsday, level):
    return (f"doomsday-clock: host={bar.base} priority={args.priority} "
            f"mode={args.mode} phase={PHASE_NAMES[phase_at(level)]} level={level:.1f} "
            f"night={args.night} corner={args.corner} led={args.led} "
            f"back={args.back_screen} start={start:%Y-%m-%d} "
            f"doomsday={doomsday:%Y-%m-%d} chaos={args.chaos} "
            f"events={args.events} calm={args.calm_button}/{args.calm_seconds:.0f}s "
            f"reset={args.reset_button}/{args.reset_seconds:.0f}s "
            f"bc250={args.bc250_boost:.0f}pts/{args.bc250_switch} "
            f"sound={args.sound}/{args.sound_button} "
            f"time={'12h' if args.hour12 else '24h'}")


def _post_frame(bar, shown_ids, elements, led_color):
    """Clear removed element IDs and draw the new frame; return (ok, new_shown_ids)."""
    removed = sorted(shown_ids - {e["id"] for e in elements})
    if removed:
        bar.clear_ids(removed)
    if draw_scene(bar, elements, led_color=led_color):
        return True, {e["id"] for e in elements}
    return False, shown_ids


def prepare_sounds(bar, outdir=CACHE):
    """Write and upload every .snd once -> {sfx name: remote name}. Failures just
    leave that sound out (the clock stays silent for it)."""
    remotes = {}
    for name, local in sfx.write_all(outdir).items():
        remote = f"doomsday-{name}.snd"
        try:
            bar.upload(local, remote)
            remotes[name] = remote
        except (BarError, OSError) as exc:
            print(f"{name} sound upload failed, stays silent: {exc}", file=sys.stderr, flush=True)
    return remotes


def audio_play(bar, remote, timeout=5.0):
    """Play an uploaded .snd. Audio has no priority: it sounds even while another
    app holds the screen. Best effort: never raises."""
    try:
        bar._request("/api/audio/play", "POST",
                     body={"application_name": APP, "path": remote}, timeout=timeout)
        return True
    except Exception:
        return False


def make_listeners(args, base, wake_event):
    """One listener per configured hardware input: 'calm' (timed override),
    'reset' (timed rewind of the doomsday level to 0) and 'sound' (audio toggle,
    on the wheel by default). Same button twice = once."""
    buttons = {}
    if args.calm_button != "off":
        buttons["calm"] = ButtonListener(base, button=args.calm_button, wake_event=wake_event)
    if args.reset_button != "off" and args.reset_button != args.calm_button:
        buttons["reset"] = ButtonListener(base, button=args.reset_button, wake_event=wake_event)
    if args.sound_button != "off" and args.sound_button != args.calm_button \
            and args.sound_button != args.reset_button:
        buttons["sound"] = ButtonListener(base, button=args.sound_button, wake_event=wake_event)
    return buttons


def main(argv=None):
    args = build_parser().parse_args(argv)
    start = args.start or (args.doomsday - timedelta(days=45))
    if doomsday_span_bad(start, args.doomsday):
        print("--start must be before --doomsday", file=sys.stderr)
        return 2
    bar = Bar(args.host, APP, priority=args.priority)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    moment = datetime.now()
    level = level_at(moment, start, args.doomsday, args.level, args.wobble)
    night = is_night(moment, args.night, args.night_from, args.night_to)
    initial_phase = 0 if args.mode == "haunted" else phase_at(level)
    layers = Layers(bar, stack_for_phase(initial_phase, night=night))
    events = Events((args.event_min, args.event_max), enabled=args.events == "on")
    wake_event = threading.Event()
    buttons = make_listeners(args, bar.base, wake_event)
    calm_until = 0.0
    reset_until = 0.0
    probe = Bc250Probe(args.ha_url or os.environ.get("HA_URL"),
                       args.ha_token or os.environ.get("HA_TOKEN"),
                       args.bc250_switch, args.bc250_watts,
                       args.bc250_watts_min, args.bc250_poll)
    if probe.enabled:
        print(f"bc250 boost: watching {args.bc250_switch} + {args.bc250_watts} "
              f"(>= {args.bc250_watts_min:.0f} W) -> +{args.bc250_boost:.0f} pts", flush=True)
    sound_on = args.sound == "on"
    sounds = prepare_sounds(bar) if args.sound_button != "off" else {}

    def play(name):
        if sound_on and name in sounds:
            audio_play(bar, sounds[name])

    print(startup_message(bar, args, start, args.doomsday, level), flush=True)
    shown_ids = set()
    try:
        # The manager hard-kills apps on Windows, so `finally` never runs there.
        bar.clear()
        bootstrap_assets(all_assets())
        minute_at = time.monotonic()  # draw at once: the bar is blank at startup
        while True:
            now = time.monotonic()
            calm_active = now < reset_until or now < calm_until
            due = None if calm_active else events.next_due()
            wake = minute_at if due is None else min(minute_at, due)
            if wake > now:
                wake_event.wait(wake - now)
            wake_event.clear()
            now = time.monotonic()
            boost = probe.boost(now, args.bc250_boost)

            if buttons.get("sound") is not None and buttons["sound"].pressed() != 0:
                sound_on = not sound_on
                print(f"sound {'on' if sound_on else 'off'} "
                      f"({args.sound_button})", flush=True)
                play("on" if sound_on else "off")
                continue

            if buttons.get("reset") is not None and buttons["reset"].pressed() > 0:
                reset_until = now + args.reset_seconds
                print(f"reset button: doomsday level rewound to 0 "
                      f"for {args.reset_seconds:.0f}s", flush=True)
                play("chime")
                elements, level, led_color = frame_elements(
                    layers, datetime.now(), args, start, args.doomsday,
                    events=(), calm_override=True, reset=True, boost=boost)
                _ok, shown_ids = _post_frame(bar, shown_ids, elements, led_color)
                if now >= minute_at - 0.001:
                    minute_at = time.monotonic() + seconds_to_next_minute()
                continue

            if buttons.get("calm") is not None and buttons["calm"].pressed() > 0:
                calm_until = now + args.calm_seconds
                play("chime")
                elements, level, led_color = frame_elements(
                    layers, datetime.now(), args, start, args.doomsday,
                    events=(), calm_override=True, reset=now < reset_until, boost=boost)
                _ok, shown_ids = _post_frame(bar, shown_ids, elements, led_color)
                if now >= minute_at - 0.001:
                    minute_at = time.monotonic() + seconds_to_next_minute()
                continue

            calm_active = now < reset_until or now < calm_until
            if now >= minute_at - 0.001:
                moment = datetime.now()
                trig_eid = (trigger_event_for(moment, level)
                            if (args.events == "on" and not calm_active) else None)
                trig_events = (EVENTS[trig_eid],) if trig_eid else ()
                elements, level, led_color = frame_elements(
                    layers, moment, args, start, args.doomsday,
                    events=trig_events, calm_override=calm_active,
                    reset=now < reset_until, boost=boost)
                ok, shown_ids = _post_frame(bar, shown_ids, elements, led_color)
                if trig_eid:
                    play(EVENT_SOUND.get(trig_eid, EVENT_SOUND_DEFAULT))
                elif sound_on and not calm_active:
                    hm = haunted_minute(moment, level, args.hour12, args.chaos)
                    if hm["weird"] and hm["visual_phase"] > 0:
                        play("glitch")
                if ok and trig_events:
                    events.defer(trig_events[0][1], time.monotonic())
                minute_at = time.monotonic() + seconds_to_next_minute()
                now = time.monotonic()
            if not calm_active and events.is_due(now):
                _eid, name, duration = events.pick(level, now)
                play(EVENT_SOUND.get(_eid, EVENT_SOUND_DEFAULT))
                elements, level, led_color = frame_elements(
                    layers, datetime.now(), args, start, args.doomsday,
                    events=((name, duration),), boost=boost)
                ok, shown_ids = _post_frame(bar, shown_ids, elements, led_color)
                if not ok:
                    events.reschedule(30.0, time.monotonic())
    except (KeyboardInterrupt, SystemExit):
        pass
    finally:
        for listener in buttons.values():
            listener.stop()
        bar.clear()
    return 0


def doomsday_span_bad(start, doomsday):
    return doomsday.timestamp() <= start.timestamp()


if __name__ == "__main__":
    raise SystemExit(main())
