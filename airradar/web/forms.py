"""Reading and checking what the settings page and the Wi-Fi page post.

The checks on the values themselves are in config.normalize(), shared with the
config file; this module turns form fields into config values and adds the
checks that only the page needs.
"""
import re

from .. import wifi as wifi_mod
from ..config import MAX_RANGE_KM, normalize
from ..i18n import t

# Fields that are typed as numbers on the page.
NUMBER_FIELDS = ("adsblol_daily_limit", "range_km", "poll_seconds", "fps", "vector_seconds",
                 "details_seconds", "trail_seconds")
# On / off toggles.
TOGGLE_FIELDS = ("ogn", "auto_update", "trails", "show_ground", "santa", "touch_swap_xy",
                 "touch_invert_x", "touch_invert_y")
UPDATE_CHANNELS = ("stable", "alpha")


def fmt(v):
    """A config value as shown in a form field: 10.0 -> "10"."""
    return f"{v:g}" if isinstance(v, float) else str(v)


def first(form, name, default=""):
    """The first value of a form field, as parse_qs gives them."""
    return form.get(name, [default])[0]


def parse_location(text):
    """'52.3676, 4.9041' (as copied from a map) -> (lat, lon)."""
    nums = re.findall(r"[-+]?\d+(?:\.\d+)?", text or "")
    if len(nums) != 2:
        raise ValueError
    return float(nums[0]), float(nums[1])


def parse_presets(text):
    """'5, 10, 25km' -> [5.0, 10.0, 25.0]."""
    return [float(p) for p in re.split(r"[\s,;]+", text.replace("km", "")) if p]


def parse_ogn_types(form):
    """Ticked boxes, each one or more type codes ("4,5") -> list of codes as text."""
    types = []
    for v in form.get("ogn_types", []):
        types += [c for c in v.split(",") if c.strip()]
    return types


def form_to_config(form, current):
    """Settings form fields -> (cfg, errors, raw values to show again on error)."""
    def one(name, default=""):
        return first(form, name, default).strip()

    errors = {}
    data = dict(current)
    raw = {"location": one("location"), "range_presets_km": one("range_presets_km"),
           "home_label": one("home_label")}
    data["home_label"] = raw["home_label"]
    try:
        data["latitude"], data["longitude"] = parse_location(raw["location"])
    except ValueError:
        errors["location"] = t("err_location")
    try:
        data["range_presets_km"] = parse_presets(raw["range_presets_km"])
        if any(p > MAX_RANGE_KM for p in data["range_presets_km"]):
            errors["range_presets_km"] = t("err_range_max", max=f"{MAX_RANGE_KM:g}")
    except ValueError:
        errors["range_presets_km"] = t("err_range_presets")
    data["adsblol_api_key"] = one("adsblol_api_key")
    raw["adsblol_api_key"] = data["adsblol_api_key"]
    for key in NUMBER_FIELDS:
        raw[key] = one(key, fmt(current.get(key, "")))
        data[key] = raw[key]
    data["rotation"] = one("rotation", "0")
    data["update_channel"] = one("update_channel", current.get("update_channel", "stable"))
    data["auto_update_every"] = one("auto_update_every", current.get("auto_update_every", "weekly"))
    data["language"] = one("language", current.get("language", "en"))
    data["source"] = one("source")
    data["fallback_source"] = one("fallback_source")
    data["ogn_types"] = parse_ogn_types(form)
    for key in TOGGLE_FIELDS:
        data[key] = one(key) == "on"
    cfg, errs = normalize(data)
    for key, msg in errs.items():
        errors["location" if key in ("latitude", "longitude") else key] = msg
    if cfg["ogn"] and not cfg["ogn_types"]:
        errors["ogn_types"] = t("err_ogn_types")
    return cfg, errors, raw


def update_channel(form):
    """The channel picked on the page (it counts at once, also before SAVE), or None."""
    channel = (form.get("channel") or [""])[0]
    return channel if channel in UPDATE_CHANNELS else None


def wifi_form(form):
    """Wi-Fi page -> (ssid, password, hidden, errors)."""
    ssid = first(form, "ssid_manual").strip() or first(form, "net")
    password = first(form, "password")
    errors = {}
    if not 1 <= len(ssid.encode("utf-8")) <= 32:
        errors["ssid"] = t("err_wifi_ssid")
    if not wifi_mod.valid_password(password):
        errors["password"] = t("err_wifi_password")
    return ssid, password, first(form, "hidden") == "on", errors
