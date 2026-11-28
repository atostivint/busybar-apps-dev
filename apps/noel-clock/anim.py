"""Minimal BUSY Bar HTTP client: wipe a frame, upload an .anim, post a scene.

Stdlib only (urllib). The bar keeps its frame per `application_name`, so every
request names the app; the manager forwards those to the actual device.
"""
from __future__ import annotations

import json
import struct
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

# The "bicycle1" animation container (same layout as tools/make_anim.py and the
# firmware's lib/anim_file): header, one section chunk, then the frames.
ANIM_MAGIC = b"bicycle1"
ANIM_HEADER = "<8s BBBB HHBB II II"
ANIM_BGRA8888 = 2

# The bar is a small embedded server. These codes mean "not now, ask again":
# 408 a large upload timed out, 508 the asset it is playing is briefly locked.
TRANSIENT = (408, 429, 500, 502, 503, 504, 508)
BUSY = 409              # another client holds the screen
ATTEMPTS = 4
UPLOAD_TIMEOUT = 45.0   # s, per attempt; empty-sky assets are a few hundred KB


class BarError(Exception):
    """The bar refused or could not be reached (never used for 409: see Bar.draw)."""


class Bar:
    def __init__(self, host, app, priority=50, timeout=5.0):
        host = host.strip().rstrip("/")
        if not host.startswith(("http://", "https://")):
            host = "http://" + host
        self.base = host
        self.app = app
        self.priority = priority
        self.timeout = timeout

    # -- transport ---------------------------------------------------------

    def _request(self, path, method="GET", body=None, raw=None, timeout=None):
        data = raw if raw is not None else (
            json.dumps(body).encode("utf-8") if body is not None else None)
        headers = {}
        if data is not None:
            headers["Content-Type"] = ("application/octet-stream" if raw is not None
                                       else "application/json")
        request = urllib.request.Request(self.base + path, data=data,
                                         method=method, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=timeout or self.timeout) as reply:
                return reply.read()
        except urllib.error.HTTPError:
            raise
        except (urllib.error.URLError, OSError) as exc:   # URLError, timeouts
            raise BarError(f"cannot reach {self.base}: {exc}") from exc

    # -- the three calls a clock needs -------------------------------------

    def clear(self):
        """Drop every element of this app. Best effort: the bar may be gone."""
        query = urllib.parse.urlencode({"application_name": self.app})
        try:
            self._request("/api/display/draw?" + query, "DELETE")
        except (BarError, urllib.error.HTTPError):
            pass

    def upload(self, path, name):
        """Send a local file to the bar under `name` (drawn back as that name)."""
        payload = Path(path).read_bytes()
        query = urllib.parse.urlencode({"application_name": self.app, "file": name})
        problem = ""
        for attempt in range(1, ATTEMPTS + 1):
            try:
                self._request("/api/assets/upload?" + query, "POST", raw=payload,
                              timeout=UPLOAD_TIMEOUT)
                return
            except urllib.error.HTTPError as exc:
                if exc.code not in TRANSIENT:
                    raise BarError(f"upload {name}: HTTP {exc.code}") from exc
                problem = f"HTTP {exc.code}"
            except BarError as exc:
                problem = str(exc)
            if attempt == ATTEMPTS:
                break
            print(f"upload {name}: {problem}, attempt {attempt + 1}", file=sys.stderr, flush=True)
            time.sleep(min(0.5 * attempt, 4.0))
        raise BarError(f"upload {name} gave up after {ATTEMPTS} attempts ({problem})")

    def draw(self, elements):
        """Replace this app's frame with `elements`, array order = bottom to top.

        Returns "ok", "busy" (409: another client owns the screen) or "offline".
        Any other HTTP failure raises BarError.
        """
        body = {"application_name": self.app, "priority": self.priority,
                "elements": elements}
        try:
            self._request("/api/display/draw", "POST", body=body)
        except urllib.error.HTTPError as exc:
            if exc.code == BUSY:
                return "busy"
            raise BarError(f"draw: HTTP {exc.code}") from exc
        except BarError:
            return "offline"
        return "ok"


# -- writing animations --------------------------------------------------------

def _bgra(frame):
    """RGBA bytes -> the file's BGRA; fully transparent pixels stay all zero."""
    out = bytearray(len(frame))
    for i in range(0, len(frame), 4):
        r, g, b, a = frame[i:i + 4]
        if a:
            out[i:i + 4] = bytes((b, g, r, a))
    return bytes(out)


def _encoded_frame(pixels, previous):
    """One frame: whole pixels for the first, else only the pixels that changed."""
    if previous is None:
        changed, mask_enc, mask_bits, mask_data = pixels, 1, 0, b""
    else:
        flags = [pixels[i:i + 4] != previous[i:i + 4]
                 for i in range(0, len(pixels), 4)]
        changed = b"".join(pixels[i * 4:i * 4 + 4]
                           for i, flag in enumerate(flags) if flag)
        if not any(flags):
            mask_enc, mask_bits, mask_data = 0, 0, b""
        elif all(flags):
            mask_enc, mask_bits, mask_data = 1, 0, b""
        else:
            bitmap = bytearray()
            for i in range(0, len(flags), 8):
                byte = 0
                for j, flag in enumerate(flags[i:i + 8]):
                    byte |= 0x80 >> j if flag else 0
                bitmap.append(byte)
            mask_enc, mask_bits, mask_data = 4, len(flags), bytes(bitmap)
    header = struct.pack("<BHH", mask_enc << 4, mask_bits, len(changed))
    return header + mask_data + changed, mask_bits, len(changed)


def write_anim(path, frames, width=72, height=16, fps=20):
    """Write a one-section "bicycle1" .anim from RGBA frames.

    The mandatory "default" section covers every frame (the firmware rejects a
    file without it). Later frames store only their changed pixels.
    """
    pixels = [_bgra(frame) for frame in frames]
    encoded, max_mask, max_pixels = [], 0, 0
    previous = None
    for frame in pixels:
        data, mask_bits, pixel_len = _encoded_frame(frame, previous)
        encoded.append(data)
        max_mask = max(max_mask, mask_bits)
        max_pixels = max(max_pixels, pixel_len)
        previous = frame

    name = b"default\0"
    section_length = 12 + len(name)
    offset = struct.calcsize(ANIM_HEADER) + section_length
    offsets = []
    for data in encoded:
        offsets.append(offset)
        offset += len(data)

    section_chunk = struct.pack("<III", 0, len(pixels) - 1, offsets[0]) + name
    frames_chunk = b"".join(encoded)
    header = struct.pack(ANIM_HEADER, ANIM_MAGIC, 0, width, height, ANIM_BGRA8888,
                         max_mask, max_pixels, fps, 0, len(section_chunk),
                         len(frames_chunk), 1, len(pixels))
    Path(path).write_bytes(header + section_chunk + frames_chunk)
