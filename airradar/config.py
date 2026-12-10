"""Settings (read-only config file) and state (things the app changes, like range)."""
import json
import logging
import os
import sys

from .i18n import LANGUAGES, t

log = logging.getLogger(__name__)

DEFAULTS = {
    # Home location, decimal degrees. Default: Amsterdam.
    "latitude": 52.3676,
    "longitude": 4.9041,
    # Name shown with the home position, set when an airport is picked on the settings page.
    "home_label": "",
    # Radius of the outer ring. Tapping the screen cycles through the presets.
    "range_km": 10,
    "range_presets_km": [5, 10, 25, 50],
    # Data: "adsbfi", "adsblol" or "airplaneslive". The fallback is used when
    # the primary fails, and the app retries the primary every 2 minutes.
    "source": "adsbfi",
    "fallback_source": "adsblol",
    "poll_seconds": 5,
    # adsb.lol: optional free key (sent as x-api-key) raises its limit from 500 to
    # 1,000 requests a day. Daily limit 0 = 500 without key, 1,000 with key; set
    # it yourself for a feeder key (7,200). The radar uses at most 90% of it.
    "adsblol_api_key": "",
    "adsblol_daily_limit": 0,
    "show_ground": False,
    # Length of the speed vector: where the aircraft will be in this many seconds.
    "vector_seconds": 30,
    # Trails: the path of the last trail_seconds, from the regular polls.
    "trails": True,
    "trail_seconds": 120,
    "fps": 10,
    # Gliders and other light aircraft from the Open Glider Network (OGN), as a
    # second source next to ADS-B. Off by default. Types: OGN aircraft type
    # codes, 1 glider, 2 tow plane, 3 helicopter, 4 skydiver, 5 drop plane,
    # 6 hang glider, 7 paraglider, 8 light aircraft, 9 jet, 11 balloon,
    # 12 airship, 13 drone, 0/10/14 unknown. Pick them on the settings page.
    "ogn": False,
    "ogn_types": [1, 2],
    "details_seconds": 10,
    # Christmas Eve: on 24 December from sunset to midnight a sleigh called SANTA
    # flies through the radar (drawn locally, no extra requests).
    "santa": True,
    # Only needed if touch turns out mirrored or rotated in the case.
    "touch_swap_xy": False,
    "touch_invert_x": False,
    "touch_invert_y": False,
    # Turn the picture clockwise for a display mounted rotated in its case:
    # 0, 90, 180 or 270. Taps are turned with it.
    "rotation": 0,
    # Open the AirRadar-setup-XXXX Wi-Fi when there is no network after boot, or on
    # request from the quick menu or settings page (Pi with NetworkManager only).
    "wifi_setup": True,
    # Updates from GitHub (sudo airradar-update, or the settings page):
    # "stable" = newest release tag like v0.3.0, "alpha" = newest commit on main.
    "update_channel": "stable",
    # Check for (and install) a newer version by itself, at 03:00 local time,
    # "daily", "weekly" or "monthly". A check only lists GitHub's tags.
    "auto_update": False,
    "auto_update_every": "weekly",
    # Settings page: http://airradar.local/ (0 turns it off).
    "web_port": 80,
    # Language of the settings page and the round screen: "en" or "nl" (see i18n.py).
    "language": "en",
}

SOURCE_NAMES = ("adsbfi", "adsblol", "airplaneslive")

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


def writable_config_path(path):
    """Where the settings page saves: the loaded file, else the system or local one."""
    if path:
        return path
    if sys.platform != "win32" and os.access(os.path.dirname(SYSTEM_CONFIG), os.W_OK):
        return SYSTEM_CONFIG
    return "config.json"


# Limits, shared by the config file and the settings page.
LIMITS = {
    "latitude": (-90.0, 90.0),
    "longitude": (-180.0, 180.0),
    "poll_seconds": (2.0, 60.0),
    "fps": (1.0, 30.0),
    "vector_seconds": (0.0, 300.0),
    "details_seconds": (2.0, 120.0),
    "trail_seconds": (10.0, 900.0),
    "web_port": (0, 65535),
    "adsblol_daily_limit": (0, 1000000),
}
# Largest radar range. adsb.fi and adsb.lol answer up to 250 NM (463 km) and the
# radar fetches 1.5x its range; above about 100 km a single-core Pi Zero W gets
# busy and the screen crowded. OGN uses the same limit.
MAX_RANGE_KM = 100.0
RANGE_LIMITS = (0.5, MAX_RANGE_KM)
MAX_PRESETS = 8


def normalize(data):
    """Merge data over DEFAULTS and check it. Returns (cfg, errors); cfg is
    usable even when there are errors (bad values fall back to defaults)."""
    cfg = dict(DEFAULTS)
    errors = {}
    for key, value in data.items():
        if key.startswith("_"):
            continue  # comments
        if key not in DEFAULTS:
            log.warning("Unknown config key %r ignored", key)
            continue
        cfg[key] = value

    def bad(key, msg):
        errors[key] = msg
        cfg[key] = DEFAULTS[key]

    for key, (lo, hi) in LIMITS.items():
        try:
            v = float(cfg[key])
            if v != v or not lo <= v <= hi:
                raise ValueError
            cfg[key] = int(v) if key in ("web_port", "adsblol_daily_limit") else v
        except (TypeError, ValueError):
            bad(key, t("cfg_number", lo=f"{lo:g}", hi=f"{hi:g}"))
    try:
        presets = [round(float(p), 1) for p in cfg["range_presets_km"]]
        if any(p > MAX_RANGE_KM for p in presets):
            # An older config may have more: use the maximum instead of failing.
            log.warning("Range presets above %g km lowered to %g km", MAX_RANGE_KM, MAX_RANGE_KM)
            presets = [min(p, MAX_RANGE_KM) for p in presets]
        presets = sorted(set(presets))
        if not presets or len(presets) > MAX_PRESETS:
            raise ValueError
        if any(not RANGE_LIMITS[0] <= p <= RANGE_LIMITS[1] for p in presets):
            raise ValueError
        cfg["range_presets_km"] = presets
    except (TypeError, ValueError):
        bad("range_presets_km", t("cfg_presets", n=MAX_PRESETS, lo=f"{RANGE_LIMITS[0]:g}", hi=f"{RANGE_LIMITS[1]:g}"))
        cfg["range_presets_km"] = [float(p) for p in DEFAULTS["range_presets_km"]]
    try:
        cfg["range_km"] = float(cfg["range_km"])
    except (TypeError, ValueError):
        cfg["range_km"] = DEFAULTS["range_km"]
    if cfg["range_km"] not in cfg["range_presets_km"]:
        cfg["range_km"] = min(cfg["range_presets_km"], key=lambda p: abs(p - cfg["range_km"]))
    if cfg["source"] not in SOURCE_NAMES:
        bad("source", t("cfg_source"))
    if cfg["fallback_source"] not in SOURCE_NAMES + ("",):
        bad("fallback_source", t("cfg_source"))
    try:
        cfg["rotation"] = int(float(cfg["rotation"]))
        if cfg["rotation"] not in (0, 90, 180, 270):
            raise ValueError
    except (TypeError, ValueError):
        bad("rotation", t("cfg_rotation"))
    cfg["home_label"] = " ".join(str(cfg["home_label"] or "").split())[:60]
    key = str(cfg["adsblol_api_key"] or "").strip()
    if len(key) > 200 or any(c.isspace() or not c.isprintable() for c in key):
        bad("adsblol_api_key", t("cfg_api_key"))
    else:
        cfg["adsblol_api_key"] = key
    cfg["update_channel"] = {"release": "stable", "main": "alpha"}.get(cfg["update_channel"], cfg["update_channel"])
    if cfg["update_channel"] not in ("stable", "alpha"):
        bad("update_channel", t("cfg_channel"))
    if cfg["auto_update_every"] not in ("daily", "weekly", "monthly"):
        bad("auto_update_every", t("cfg_every"))
    if cfg["language"] not in LANGUAGES:
        bad("language", t("cfg_language", names=", ".join(LANGUAGES)))
    try:
        types = sorted({int(t) for t in cfg["ogn_types"]})
        if any(not 0 <= t <= 14 for t in types):
            raise ValueError
        cfg["ogn_types"] = types
    except (TypeError, ValueError):
        bad("ogn_types", t("cfg_ogn_types"))
    for key in ("ogn", "auto_update", "trails", "santa", "wifi_setup", "show_ground", "touch_swap_xy", "touch_invert_x", "touch_invert_y"):
        cfg[key] = bool(cfg[key])
    return cfg, errors


def load_config(path):
    data = {}
    if path:
        try:
            data = _read_json(path)
            log.info("Config: %s", path)
        except (OSError, ValueError) as e:
            log.error("Cannot read config %s (%s); using defaults", path, e)
    else:
        log.info("No config file; using defaults (home = Amsterdam)")
    cfg, errors = normalize(data)
    for key, msg in errors.items():
        log.error("Config %s: %s; using the default", key, msg)
    return cfg


def save_config(path, cfg):
    """Write cfg atomically, keeping any _comment keys already in the file."""
    out = {}
    try:
        out = {k: v for k, v in _read_json(path).items() if k.startswith("_")}
    except (OSError, ValueError):
        pass
    out.update({k: cfg[k] for k in DEFAULTS})
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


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
