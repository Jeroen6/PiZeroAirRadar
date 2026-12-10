"""HTML templates for the settings page, filled with string.Template.

The files are in templates/ next to this file: plain HTML with $name
placeholders ($$ for a literal dollar sign). Values are put in as given, so
the caller escapes them (html.escape) or passes ready-made HTML.

A translated template goes in templates/<language>/ and wins over the English
one (see i18n.py). Files are read once and kept in memory.
"""
import os
import string
import threading

from .. import i18n

TEMPLATE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "templates")

_cache = {}
_lock = threading.Lock()


def _path(name, lang):
    if lang != i18n.DEFAULT:
        p = os.path.join(TEMPLATE_DIR, lang, name)
        if os.path.isfile(p):
            return p
    return os.path.join(TEMPLATE_DIR, name)


def text(name):
    """A template file as text, for the current language. The one newline at
    the end of a file is not part of the template."""
    lang = i18n.language()
    with _lock:
        if (lang, name) not in _cache:
            with open(_path(name, lang), encoding="utf-8", newline="") as f:
                data = f.read()
            if name.endswith(".html") and data.endswith("\n"):
                data = data[:-1]
            _cache[(lang, name)] = data
        return _cache[(lang, name)]


def fill(name, **values):
    """Template name with its $placeholders filled. A missing value is an error."""
    return string.Template(text(name)).substitute(values)


def names():
    """All template files (English), for the self-check."""
    return sorted(n for n in os.listdir(TEMPLATE_DIR) if os.path.isfile(os.path.join(TEMPLATE_DIR, n)))
