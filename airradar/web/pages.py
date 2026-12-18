"""The settings page and the Wi-Fi pages, one function per section.

Each function returns HTML: it works out the values and fills a template from
templates/. The HTTP side is in server.py.
"""
import json
from html import escape as e

from .. import i18n
from .. import ogn as ogn_mod
from .. import update
from .. import wifi as wifi_mod
from ..config import MAX_PRESETS, MAX_RANGE_KM
from ..feeds import adsblol_limit
from ..i18n import t
from . import templates
from .forms import fmt
from .netinfo import local_ip, mac_address, mdns_name
from .widgets import Fields, checkboxes, choice

# Status box: status key -> label key. The page's script updates these by id (st-<key>).
STATUS_ROWS = ("source", "data_age", "aircraft", "range", "fps", "api", "budget", "ogn", "uptime")


# --- Settings page ---------------------------------------------------------------
def render_page(cfg, status, errors=None, raw=None, saved=False, wifi=None, failed=False):
    """The settings page. errors/raw: after a failed save, the messages and what
    was typed. wifi: None where Wi-Fi setup isn't available (desktop), else (ssid, signal)."""
    f = Fields(cfg, raw, errors)
    return templates.fill(
        "settings.html",
        lang=i18n.language(),
        css=templates.text("style.css"),
        js=templates.text("app.js"),
        js_texts=js_texts(),
        health_level=e(status.get("health_level", "")),
        health=e(status.get("health", t("health_waiting"))),
        banner=banner(saved, failed, f.errors),
        stats=status_rows(status),
        location=section_location(f),
        range=section_range(f),
        data=section_data(f),
        ogn=section_ogn(f),
        display=section_display(f),
        wifi=section_wifi(wifi),
        software=section_software(f),
        version=e(update.version()),
    )


def js_texts():
    """Texts for app.js as a JavaScript object (safe inside <script>)."""
    texts = i18n.texts("js_")
    texts.update((c, t(c)) for c in ("stable", "alpha"))
    return json.dumps(texts, ensure_ascii=False).replace("</", "<\\/")


def banner(saved, failed, errors):
    if saved:
        return f'<div class="banner ok">{t("banner_saved")}</div>'
    if failed:
        return f'<div class="banner fail">{t("banner_save_failed")}</div>'
    if errors:
        return f'<div class="banner caution">{t("banner_check_fields")}</div>'
    return ""


def status_rows(status):
    level = status.get("health_level", "")
    rows = "".join(
        f'<dt>{e(t("st_" + k))}</dt><dd id="st-{k}"{" class=ok" if k == "data_age" and level == "ok" else ""}>'
        f'{e(str(status.get(k, "")))}</dd>' for k in STATUS_ROWS)
    return rows + (f'<dt>{t("st_ip")}</dt><dd>{e(local_ip() or t("none"))}</dd>'
                   f'<dt>{t("st_name")}</dt><dd>{e(mdns_name())}</dd>'
                   f'<dt>{t("st_mac")}</dt><dd>{e(mac_address())}</dd>')


def section_location(f):
    cfg = f.cfg
    label = f.raw.get("home_label", cfg["home_label"])
    lat, lon = cfg["latitude"], cfg["longitude"]
    return templates.fill(
        "section_location.html",
        location=f.value("location", f"{lat:.5f}, {lon:.5f}"),
        home_label=e(label),
        target="&#9670; " + e(label) if label else "",
        map_url=e(f"https://www.openstreetmap.org/?mlat={lat:.5f}&mlon={lon:.5f}#map=11/{lat:.4f}/{lon:.4f}"),
        error=f.error("location"),
    )


def section_range(f):
    presets = f.cfg["range_presets_km"]
    return templates.fill(
        "section_range.html",
        ranges=choice("range_km", [(fmt(p), fmt(p)) for p in presets], fmt(f.cfg["range_km"])),
        presets=f.value("range_presets_km", ", ".join(fmt(p) for p in presets)),
        max_presets=MAX_PRESETS,
        max_range=f"{MAX_RANGE_KM:g}",
        error=f.error("range_presets_km"),
    )


def section_data(f):
    cfg = f.cfg
    # Requests the backup may make: 90% of the adsb.lol daily limit, spread over a day.
    minutes = 86400 / max(1, int(adsblol_limit(cfg) * 0.9)) / 60
    return templates.fill(
        "section_data.html",
        source=f.source_select("source", False),
        fallback_source=f.source_select("fallback_source", True),
        poll_seconds=f.number("poll_seconds", "1", " (s)"),
        per_hour=f"{3600 / cfg['poll_seconds']:.0f}",
        api_key=f.value("adsblol_api_key", cfg["adsblol_api_key"]),
        api_key_error=f.error("adsblol_api_key"),
        adsblol_daily_limit=f.number("adsblol_daily_limit", "100", t("unit_day")),
        minutes=f"{minutes:.0f}",
    )


def section_ogn(f):
    # ogn-client is AGPL-3.0: it is not shipped with the radar, only installed when OGN is switched on.
    client = ogn_mod.client_version()
    return templates.fill(
        "section_ogn.html",
        toggle=f.toggle("ogn"),
        installed=f"ogn-client {e(client)}" if client else t("none"),
        types=checkboxes("ogn_types", [(t("ogn_t_" + "_".join(map(str, codes))), codes)
                                        for _, codes in ogn_mod.TYPE_CHOICES], set(f.cfg["ogn_types"])),
        error=f.error("ogn_types"),
    )


def section_display(f):
    return templates.fill(
        "section_display.html",
        trails=f.toggle("trails"),
        show_ground=f.toggle("show_ground"),
        santa=f.toggle("santa"),
        trail_seconds=f.number("trail_seconds", "10", " (s)"),
        vector_seconds=f.number("vector_seconds", "5", " (s)"),
        details_seconds=f.number("details_seconds", "1", " (s)"),
        fps=f.number("fps", "1", " (fps)"),
        language=choice("language", list(i18n.LANGUAGES.items()), f.cfg["language"]),
        rotation=choice("rotation", [(str(d), f"{d}°") for d in (0, 90, 180, 270)], str(f.cfg["rotation"])),
        rotation_error=f.error("rotation"),
        touch_swap_xy=f.toggle("touch_swap_xy"),
        touch_invert_x=f.toggle("touch_invert_x"),
        touch_invert_y=f.toggle("touch_invert_y"),
    )


def section_wifi(wifi):
    """wifi: None on a desktop, else (ssid, signal) of the current network."""
    if wifi is None:
        return templates.fill("section_wifi_unavailable.html")
    ssid, signal = wifi
    if ssid:
        now = (f'<span>{e(ssid)}</span><span class="ok" style="color:var(--green)">'
               f'{e(t("wifi_connected", signal=signal))}</span>')
    else:
        now = f'<span>{t("wifi_none")}</span><span style="color:var(--amber)">{t("wifi_not_connected")}</span>'
    return templates.fill("section_wifi.html", now=now, ap_ssid=e(wifi_mod.AP_SSID))


def section_software(f):
    if update.available():
        last = update.last_status()
        last_failed = ""
        if last.get("state") == "failed":
            msg = t("last_update_failed", message=last.get("message", ""))
            last_failed = f'<div class="hint caution-text">{e(msg)}</div>'
        upd = templates.fill("software_update.html", last_failed=last_failed)
    else:
        upd = templates.fill("software_update_unavailable.html")
    url = update.source_url()
    source = templates.fill("software_source.html", url=e(url), label=e(url.split("://", 1)[1])) if url else ""
    return templates.fill(
        "section_software.html",
        version=e(update.version()),
        update=upd,
        source=source,
        channel=choice("update_channel", [(c, t(c)) for c in ("stable", "alpha")], f.cfg["update_channel"]),
        auto_update=f.toggle("auto_update"),
        every=choice("auto_update_every", [(c, t(c)) for c in ("daily", "weekly", "monthly")],
                     f.cfg["auto_update_every"]),
    )


# --- Wi-Fi pages -----------------------------------------------------------------
def page(title, body):
    """A small page with the settings page look (used for Wi-Fi)."""
    return templates.fill("page.html", lang=i18n.language(), title=e(title), title_upper=e(title.upper()),
                          css=templates.text("style.css"), body=body)


def render_wifi(wifi, current, errors=None, done=None):
    """Wi-Fi page: in setup mode a network picker, otherwise the current network.
    wifi: the WifiManager (None on a desktop); current: (ssid, signal);
    done: message after a step was started."""
    if done:
        return page(t("wifi_title"), templates.fill("wifi_done.html", message=e(done)))
    if wifi is None:
        return page(t("wifi_title"), templates.fill("wifi_unavailable.html"))
    st = wifi.status()
    if st["mode"] != "setup":
        return page(t("wifi_title"), wifi_change(current))
    return page(t("wifi_setup_title"), wifi_setup(st, errors or {}))


def wifi_change(current):
    ssid, signal = current
    now = (templates.fill("wifi_change_now.html", ssid=e(ssid), signal=e(signal)) if ssid
           else templates.fill("wifi_change_none.html"))
    return templates.fill("wifi_change.html", now=now, ap_ssid=e(wifi_mod.AP_SSID))


def wifi_setup(st, errors):
    networks = "".join(
        f'<label class="check"><input type="radio" name="net" value="{e(n["ssid"])}"'
        f'{" checked" if i == 0 else ""}> {e(n["ssid"])} <small class="hint">{n["signal"]}%'
        f'{"" if n["secure"] else " &middot; " + t("wifi_open")}</small></label>'
        for i, n in enumerate(st["networks"][:20]))
    if not networks:
        networks = f'<p class="hint">{t("wifi_no_networks")}</p>'
    return templates.fill(
        "wifi_setup.html",
        message=f'<div class="banner caution">{e(st["message"])}</div>' if st["message"] else "",
        networks=networks,
        errors="".join(f'<div class="err">{e(v)}</div>' for v in errors.values()),
    )


def self_check():
    """Render every page once with the default settings: fails loudly when a
    template file is missing or has a placeholder without a value. Run by the
    updater before it installs a new version."""
    from ..config import normalize
    cfg, _ = normalize({})

    class Wifi:
        def __init__(self, mode):
            self.mode = mode

        def status(self):
            return {"mode": self.mode, "message": "x", "networks": [{"ssid": "x", "signal": 50, "secure": False}]}

    render_page(cfg, {}, errors={"location": "x"}, raw={}, wifi=("x", "50"))
    render_page(cfg, {}, wifi=None)
    render_wifi(Wifi("setup"), (None, None), errors={"ssid": "x"})
    render_wifi(Wifi("client"), ("x", "50"))
    render_wifi(Wifi("client"), (None, None))
    render_wifi(None, (None, None))
    render_wifi(None, (None, None), done="x")
    for name in templates.names():
        templates.text(name)
