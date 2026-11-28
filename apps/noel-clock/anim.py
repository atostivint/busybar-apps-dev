"""Minimal BUSY Bar HTTP client: wipe a frame, upload an .anim, post a scene.

Stdlib only (urllib). The bar keeps its frame per `application_name`, so every
request names the app; the manager forwards those to the actual device.
"""
from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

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
