"""Small pieces of HTML that the settings form repeats: fields, toggles,
button rows. Every text that comes from the config or the visitor is escaped."""
from html import escape as e

from ..i18n import t
from .forms import fmt

SOURCES = ("adsbfi", "adsblol", "airplaneslive")


class Fields:
    """Builds form fields for cfg; after a failed save, shows what was typed
    (raw) and the error for each field."""

    def __init__(self, cfg, raw=None, errors=None):
        self.cfg = cfg
        self.raw = raw or {}
        self.errors = errors or {}

    def value(self, key, default):
        """Escaped value for a field: what was typed, else default."""
        return e(self.raw.get(key, default))

    def error(self, key):
        return f'<div class="err">{e(self.errors[key])}</div>' if key in self.errors else ""

    def number(self, key, step="1", unit=""):
        label = t("nf_" + key)
        return (f'<div class="field"><label for="{key}">{label}{unit}</label>'
                f'<input type="number" id="{key}" name="{key}" step="{step}" value="{self.value(key, fmt(self.cfg[key]))}">'
                f'{self.error(key)}</div>')

    def toggle(self, key):
        """ON / OFF pair for a True / False setting."""
        label = t("tg_" + key)
        on = "on" if self.cfg[key] else "off"
        return (f'<div class="toggle" role="radiogroup" aria-label="{e(label)}"><span class="label">{e(label)}</span>'
                f'{choice(key, (("on", t("on")), ("off", t("off"))), on)}</div>')

    def source_select(self, key, allow_none):
        keys = ([""] if allow_none else []) + list(SOURCES)
        opts = "".join(
            f'<option value="{k}"{" selected" if self.cfg[key] == k else ""}>{e(t("src_" + (k or "none")).upper())}</option>'
            for k in keys)
        return f'<select id="{key}" name="{key}">{opts}</select>{self.error(key)}'


def choice(name, options, current):
    """Buttons that act as one choice (radio inputs underneath). options: (value, label)."""
    return '<div class="seg">' + "".join(
        f'<label><input type="radio" name="{name}" value="{e(v)}"{" checked" if v == current else ""}'
        f'{" class=off" if v == "off" else ""}><span>{e(label)}</span></label>'
        for v, label in options) + "</div>"


def checkboxes(name, options, ticked):
    """One checkbox per (label, codes); ticked when any of its codes is in ticked."""
    return "".join(
        f'<label class="check"><input type="checkbox" name="{name}" value="{",".join(map(str, codes))}"'
        f'{" checked" if ticked.intersection(codes) else ""}> {e(label)}</label>'
        for label, codes in options)
