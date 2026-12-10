"""Texts of the settings page, ready for translation.

Two places hold text:
- Short texts made in Python (banners, error messages, labels) go through
  t("key"). TEXTS["en"] below has the English for every key.
- Longer texts live in the HTML templates of airradar/web/templates/. A
  translated copy goes in a subfolder named after the language, for example
  templates/nl/section_location.html; files that have no copy there fall back
  to the English one.

Only English exists now. To add Dutch later: add "nl" to LANGUAGES, a TEXTS["nl"]
dict (missing keys fall back to English) and templates/nl/. The config option
"language" picks the language.
"""

LANGUAGES = ("en",)
DEFAULT = "en"

_language = DEFAULT

TEXTS = {
    "en": {
        # Banners at the top of the settings page
        "banner_saved": "Saved. The radar uses the new settings now.",
        "banner_save_failed": "Not saved: the settings file could not be written.",
        "banner_check_fields": "Not saved: check the fields marked below.",
        # Form errors
        "err_location": "enter latitude and longitude, e.g. 52.3676, 4.9041",
        "err_range_presets": "enter numbers separated by commas, e.g. 5, 10, 25, 50",
        "err_ogn_types": "pick at least one kind of aircraft, or switch OGN off",
        "err_cannot_write": "could not write {path}: {error}",
        "err_wifi_ssid": "Pick a network or type its name.",
        "err_wifi_password": "A Wi-Fi password has 8 to 63 characters.",
        "err_save_channel": "could not save the channel: {error}",
        # Status box
        "st_source": "SOURCE",
        "st_data_age": "LAST UPD",
        "st_aircraft": "TFC IN RNG",
        "st_range": "RANGE",
        "st_fps": "FRAME RATE",
        "st_api": "API REQ",
        "st_budget": "ADSB.LOL 24H",
        "st_ogn": "OGN",
        "st_uptime": "RUNNING",
        "st_ip": "IP ADDR",
        "st_mac": "MAC ADDR",
        "health_waiting": "WAITING",
        "none": "none",
        # Buttons that act as one choice
        "on": "ON",
        "off": "OFF",
        "stable": "STABLE",
        "alpha": "ALPHA",
        "daily": "DAILY",
        "weekly": "WEEKLY",
        "monthly": "MONTHLY",
        # Toggles
        "tg_ogn": "OGN TRAFFIC",
        "tg_trails": "TRAILS",
        "tg_show_ground": "GND TRAFFIC",
        "tg_santa": "SANTA ON 24 DEC",
        "tg_touch_swap_xy": "SWAP X / Y",
        "tg_touch_invert_x": "MIRROR L / R",
        "tg_touch_invert_y": "MIRROR T / B",
        "tg_auto_update": "AUTO UPDATE",
        # Number fields
        "nf_poll_seconds": "Update every",
        "nf_adsblol_daily_limit": "adsb.lol limit",
        "nf_trail_seconds": "Trail length",
        "nf_vector_seconds": "Speed vector",
        "nf_details_seconds": "Details panel",
        "nf_fps": "Frame rate",
        # Data sources
        "src_none": "none",
        "src_adsbfi": "adsb.fi",
        "src_adsblol": "adsb.lol",
        "src_airplaneslive": "airplanes.live (now needs a paid plan)",
        # Software box
        "last_update_failed": "LAST UPDATE FAILED: {message}",
        # Wi-Fi
        "wifi_connected": "CONNECTED {signal}%",
        "wifi_none": "NO WI-FI",
        "wifi_not_connected": "NOT CONNECTED",
        "wifi_title": "Wi-Fi",
        "wifi_setup_title": "Wi-Fi setup",
        "wifi_starting": "Starting the setup network {ssid}. Follow the steps on the round screen.",
        "wifi_joining": ("Joining {ssid}. The round screen shows how it goes; if it fails, "
                         "the setup network {ap} comes back within a minute."),
        "wifi_open": "open",
        "wifi_no_networks": "No networks found. Type the name below.",
    },
}


def set_language(lang):
    """Called with the config's "language"; unknown languages fall back to English."""
    global _language
    _language = lang if lang in LANGUAGES else DEFAULT


def language():
    return _language


def t(key, **values):
    """The text for key in the current language (English if not translated),
    with {name} placeholders filled from values. Not HTML-escaped."""
    text = TEXTS.get(_language, {}).get(key) or TEXTS[DEFAULT][key]
    return text.format(**values) if values else text
