"""Read the outside weather from Home Assistant: one weather entity, one GET.

Stdlib only. The entity is read with GET /api/states/<entity_id> and the
long-lived token as a bearer header; nothing is cached or written to disk, and
no error message carries the token (URL, entity id and HTTP status only). URL,
token and entity come from the arguments first, then HA_URL / HA_TOKEN /
HA_WEATHER_ENTITY.

The state -> sky mapping lives here too, as a pure function, so the clock can
fall back to a random sky when the answer is missing or has no equivalent.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request

URL_ENV = "HA_URL"
TOKEN_ENV = "HA_TOKEN"
ENTITY_ENV = "HA_WEATHER_ENTITY"

# HA weather conditions -> sky name (a key of the app's WEATHERS). "cloudy" is
# overcast: there is no overcast sky on the bar and the mist one is kept for
# actual fog, so a starless clear night is the closest honest reading. Aurora is
# decorative and never comes from the weather; a state not listed here has no
# honest equivalent and the caller draws a random sky instead.
CONDITIONS = {
    "sunny": "claire",
    "clear-night": "claire",
    "partlycloudy": "claire",
    "windy": "claire",
    "windy-variant": "claire",
    "cloudy": "claire",
    "rainy": "pluie",
    "pouring": "pluie",
    "lightning": "pluie",
    "lightning-rainy": "pluie",
    "snowy": "neige",
    "snowy-rainy": "neige",
    "hail": "neige",
    "fog": "brouillard",
}

# Snow becomes a blizzard on strong wind or heavy precipitation. Wind is
# converted to km/h with the entity's own wind_speed_unit; precipitation is
# read in the entity's precipitation_unit. A missing unit is read as the
# metric default (km/h, mm).
WIND_KMH = {"km/h": 1.0, "m/s": 3.6, "mph": 1.609344, "kn": 1.852, "kt": 1.852}
PRECIP_MM = {"mm": 1.0, "cm": 10.0, "in": 25.4}
BLIZZARD_WIND_KMH = 40.0
BLIZZARD_PRECIP_MM = 2.0


class HAError(Exception):
    """HA is unreachable, refused, or did not answer with a weather state."""


TIMEOUT_S = 12.0   # HA's event loop can stall: a 5 s budget lost whole polls in prochain-ter


def _safe(url):
    """The URL without any user:password@ before it reaches a log line."""
    parts = urllib.parse.urlsplit(url)
    if not (parts.username or parts.password):
        return url
    host = parts.hostname or ""
    if parts.port:
        host += f":{parts.port}"
    return urllib.parse.urlunsplit((parts.scheme, host, parts.path, parts.query,
                                    parts.fragment))


def config(url=None, token=None, entity=None):
    """Resolve the connection; arguments win over the environment.

    -> {"url", "token", "entity"} or None when the URL or the token is missing.
    The entity is kept even when empty, because "--weather real without an
    entity" is a different, curable problem and gets its own message.
    """
    url = (url or os.environ.get(URL_ENV) or "").strip().rstrip("/")
    token = (token or os.environ.get(TOKEN_ENV) or "").strip()
    entity = (entity or os.environ.get(ENTITY_ENV) or "").strip() or None
    return {"url": url, "token": token, "entity": entity} if url and token else None


def weather_state(cfg, timeout=TIMEOUT_S):
    """GET the weather entity -> (state, attributes). Raises HAError on any failure."""
    entity = (cfg or {}).get("entity")
    if not entity:
        raise HAError("no weather entity configured")
    url = f"{cfg['url']}/api/states/{urllib.parse.quote(entity, safe='._-')}"
    request = urllib.request.Request(
        url, headers={"Authorization": "Bearer " + cfg["token"],
                      "Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as reply:
            payload = json.loads(reply.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:       # 401 token, 404 entity...
        raise HAError(f"HTTP {exc.code} for {entity}") from exc
    except (urllib.error.URLError, OSError) as exc:   # includes timeouts
        raise HAError(f"cannot reach {_safe(cfg['url'])}: {exc}") from exc
    except (ValueError, UnicodeDecodeError) as exc:   # not JSON
        raise HAError(f"bad answer for {entity}") from exc
    if not isinstance(payload, dict):
        raise HAError(f"unexpected payload for {entity}")
    attributes = payload.get("attributes")
    return payload.get("state"), attributes if isinstance(attributes, dict) else {}


def condition_sky(state, attributes=None):
    """HA weather state -> a sky name, or None when it has no honest equivalent.

    Snow splits into neige/blizzard on wind or heavy precipitation (unchanged).
    Any other state also becomes a blizzard when the wind alone reaches the
    threshold and HA reports no precipitation amount: wind-only is enough for
    the blizzard art by decision, while a measured rainfall stays pluie.
    """
    if not isinstance(state, str):
        return None
    attributes = attributes or {}
    sky = CONDITIONS.get(state.strip().lower())
    if sky is None:
        return None
    if sky == "neige":
        return "blizzard" if _blizzard(attributes) else "neige"
    wind = _wind_kmh(attributes)
    if (wind is not None and wind >= BLIZZARD_WIND_KMH
            and _number(attributes.get("precipitation")) is None):
        return "blizzard"
    return sky


def _number(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _wind_kmh(attributes):
    """wind_speed converted to km/h with the entity's own unit, or None."""
    wind = _number(attributes.get("wind_speed"))
    if wind is None:
        return None
    unit = str(attributes.get("wind_speed_unit") or "km/h").strip().lower()
    return wind * WIND_KMH.get(unit, 1.0)


def _blizzard(attributes):
    wind = _wind_kmh(attributes)
    if wind is not None and wind >= BLIZZARD_WIND_KMH:
        return True
    precip = _number(attributes.get("precipitation"))
    if precip is not None:
        unit = str(attributes.get("precipitation_unit") or "mm").strip().lower()
        if precip * PRECIP_MM.get(unit, 1.0) >= BLIZZARD_PRECIP_MM:
            return True
    return False
