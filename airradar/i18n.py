"""Texts in the chosen language, for the settings page and the round screen.

Two places hold text:
- Short texts made in Python (banners, messages, labels, the round screen)
  go through t("key"). lang/en.py has the English for every key; lang/nl.py
  the Dutch. A key a language leaves out falls back to English.
- Longer texts of the settings page live in the HTML templates of
  airradar/web/templates/. The translated copies are in a subfolder named
  after the language (templates/nl/); a file without a copy there falls back
  to the English one.

The config option "language" picks the language; the main loop and the web
server call set_language() with it. Aviation terms (callsign, squawk, ICAO,
GND, track) stay English in every language.

To add a language: lang/<code>.py with TEXTS, templates/<code>/, and an entry
in LANGUAGES.
"""
from .lang import en, nl

# Code -> name in its own language, in the order the settings page shows them.
LANGUAGES = {"en": "ENGLISH", "nl": "NEDERLANDS"}
DEFAULT = "en"

TEXTS = {"en": en.TEXTS, "nl": nl.TEXTS}

_language = DEFAULT


def set_language(lang):
    """Called with the config's "language"; unknown languages fall back to English."""
    global _language
    _language = lang if lang in LANGUAGES else DEFAULT


def language():
    return _language


def t(key, /, **values):
    """The text for key in the current language (English if not translated),
    with {name} placeholders filled from values. Not HTML-escaped."""
    text = TEXTS[_language].get(key) or TEXTS[DEFAULT][key]
    return text.format(**values) if values else text


def texts(prefix):
    """All texts whose key starts with prefix, in the current language (for app.js)."""
    keys = [k for k in TEXTS[DEFAULT] if k.startswith(prefix)]
    return {k: t(k) for k in keys}
