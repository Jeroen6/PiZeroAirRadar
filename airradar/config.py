"""Settings (read-only config file) and state (things the app changes, like range)."""
import json
import logging
import os
import sys

log = logging.getLogger(__name__)

DEFAULTS = {
    # Home location, decimal degrees. Default: Amsterdam.
    "latitude": 52.3676,
    "longitude": 4.9041,
    # Radius of the outer ring. Tapping the screen cycles through the presets.
    "range_km": 10,
    "range_presets_km": [5, 10, 25, 50],
    # Data: "adsbfi", "adsblol" or "airplaneslive". The fallback is used when
    # the primary fails, and the app retries the primary every 2 minutes.
    "source": "adsbfi",
    "fallback_source": "adsblol",
    "poll_seconds": 5,
    "show_ground": False,
    # Length of the speed vector: where the aircraft will be in this many seconds.
    "vector_seconds": 30,
    "fps": 10,
    "details_seconds": 10,
    # Only needed if touch turns out mirrored or rotated in the case.
    "touch_swap_xy": False,
    "touch_invert_x": False,
    "touch_invert_y": False,
}

SYSTEM_CONFIG = "/etc/pizeroairradar/config.json"
SYSTEM_STATE_DIR = "/var/lib/pizeroairradar"


def default_config_path():
    env = os.environ.get("AIRRADAR_CONFIG")
    if env:
        return env
    for path in (SYSTEM_CONFIG, "config.json"):
        if os.path.isfile(path):
            return path
    return None


def default_state_path():
    if sys.platform != "win32" and os.access(SYSTEM_STATE_DIR, os.W_OK):
        return os.path.join(SYSTEM_STATE_DIR, "state.json")
    return os.path.join(os.path.expanduser("~"), ".pizeroairradar-state.json")


def _read_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def load_config(path):
    cfg = dict(DEFAULTS)
    if path:
        try:
            data = _read_json(path)
        except (OSError, ValueError) as e:
            log.error("Cannot read config %s (%s); using defaults", path, e)
            data = {}
        for key, value in data.items():
            if key.startswith("_"):
                continue  # comments
            if key not in DEFAULTS:
                log.warning("Unknown config key %r ignored", key)
                continue
            cfg[key] = value
        log.info("Config: %s", path)
    else:
        log.info("No config file; using defaults (home = Amsterdam)")
    try:
        cfg["latitude"] = float(cfg["latitude"])
        cfg["longitude"] = float(cfg["longitude"])
        presets = sorted({float(p) for p in cfg["range_presets_km"] if float(p) > 0})
        cfg["range_presets_km"] = presets or DEFAULTS["range_presets_km"]
        cfg["range_km"] = float(cfg["range_km"])
        cfg["poll_seconds"] = max(2.0, float(cfg["poll_seconds"]))
        cfg["fps"] = max(1.0, float(cfg["fps"]))
    except (TypeError, ValueError) as e:
        log.error("Bad value in config (%s); using defaults", e)
        return dict(DEFAULTS)
    return cfg


class State:
    """Small JSON file for settings changed on the device (the chosen range)."""

    def __init__(self, path):
        self.path = path
        self.data = {}
        try:
            self.data = _read_json(path)
        except (OSError, ValueError):
            pass

    def get(self, key, default=None):
        return self.data.get(key, default)

    def set(self, key, value):
        self.data[key] = value
        tmp = self.path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.data, f)
            os.replace(tmp, self.path)
        except OSError as e:
            log.warning("Cannot save state to %s: %s", self.path, e)
