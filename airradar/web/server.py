"""The web server: routes each request to a page, a JSON answer or a file.

Standard library only (http.server), so nothing extra to install on the Pi.
The page writes the config file; the main loop picks the new settings up
within one frame, so saving needs no restart.
"""
import json
import logging
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from .. import airports
from .. import i18n
from .. import update
from .. import wifi as wifi_mod
from ..config import save_config
from ..i18n import t
from . import forms
from .netinfo import local_ip
from .pages import render_page, render_wifi

log = logging.getLogger(__name__)
MAX_BODY = 16 * 1024

FONT_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "fonts")
FONTS = {"b612.ttf": "B612-Regular.ttf", "b612-bold.ttf": "B612-Bold.ttf", "b612-mono.ttf": "B612Mono-Regular.ttf"}
POST_PATHS = ("/", "/wifi", "/wifi/setup", "/update/check", "/update/install")


class Handler(BaseHTTPRequestHandler):
    """One request. self.radar is the WebServer (set on a subclass in WebServer.start)."""
    server_version = "AirRadar"
    sys_version = ""
    radar = None

    def log_message(self, fmt_, *args):
        log.debug("%s %s", self.address_string(), fmt_ % args)

    # --- Answers -------------------------------------------------------------
    def _send(self, code, body, ctype="text/html; charset=utf-8", headers=()):
        data = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        for k, v in headers:
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def _json(self, obj, **kw):
        self._send(200, json.dumps(obj, **kw), "application/json")

    def _not_found(self):
        self._send(404, "Not found", "text/plain")

    def _redirect(self, code, location):
        self._send(code, "", headers=[("Location", location)])

    def _send_file(self, path, ctype):
        try:
            with open(path, "rb") as f:
                data = f.read()
        except OSError:
            return self._not_found()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "max-age=604800")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    # --- Wi-Fi state ---------------------------------------------------------
    def _setup_mode(self):
        return self.radar.wifi is not None and self.radar.wifi.mode == "setup"

    def _current_wifi(self):
        return wifi_mod.current_wifi() if self.radar.wifi is not None else (None, None)

    def _page_wifi(self):
        return self._current_wifi() if self.radar.wifi is not None else None

    def _settings_page(self, code=200, **kw):
        radar = self.radar
        self._send(code, render_page(radar.current(), radar.get_status(), wifi=self._page_wifi(), **kw))

    # --- GET -----------------------------------------------------------------
    def do_GET(self):
        i18n.set_language(self.radar.current().get("language"))
        url = urlsplit(self.path)
        path = url.path
        if self._setup_mode():
            # Captive portal: every page a phone asks for leads to the Wi-Fi page.
            host = self.headers.get("Host", "").split(":")[0]
            if (path != "/wifi" and not path.startswith("/fonts/")) or host != wifi_mod.AP_IP:
                return self._redirect(302, f"http://{wifi_mod.AP_IP}/wifi")
        if path == "/wifi":
            self._send(200, render_wifi(self.radar.wifi, self._current_wifi()))
        elif path == "/":
            self._settings_page(saved="saved=1" in (url.query or ""))
        elif path.startswith("/fonts/") and path[7:] in FONTS:
            self._send_file(os.path.join(FONT_DIR, FONTS[path[7:]]), "font/ttf")
        elif path == "/status.json":
            self._json(self.radar.get_status())
        elif path == "/airports":
            self._json(airports.search(parse_qs(url.query or "").get("q", [""])[0][:60]))
        elif path == "/update.json":
            self._json(dict(update.last_status(), installed=update.version()))
        elif path == "/config.json":
            self._json(self.radar.public_config(), indent=2)
        else:
            self._not_found()

    do_HEAD = do_GET

    # --- POST ----------------------------------------------------------------
    def do_POST(self):
        i18n.set_language(self.radar.current().get("language"))
        path = urlsplit(self.path).path
        if path not in POST_PATHS:
            return self._not_found()
        # Refuse posts made by other web sites in the visitor's browser.
        origin = self.headers.get("Origin")
        if origin and origin != "null" and urlsplit(origin).netloc != self.headers.get("Host", ""):
            return self._send(403, "Forbidden", "text/plain")
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = -1
        if not 0 <= length <= MAX_BODY:
            return self._send(413, "Too large", "text/plain")
        form = parse_qs(self.rfile.read(length).decode("utf-8", "replace"), keep_blank_values=True)
        {"/": self._post_settings,
         "/wifi": self._post_wifi,
         "/wifi/setup": self._post_wifi_setup,
         "/update/check": self._post_update_check,
         "/update/install": self._post_update_install}[path](form)

    def _post_settings(self, form):
        radar = self.radar
        cfg, errors, raw = forms.form_to_config(form, radar.current())
        if errors:
            return self._settings_page(400, errors=errors, raw=raw)
        try:
            radar.save(cfg)
        except OSError as e:
            log.error("Cannot save settings: %s", e)
            errors = {"location": t("err_cannot_write", path=radar.config_path, error=e)}
            return self._settings_page(500, errors=errors, raw=raw, failed=True)
        self._redirect(303, "/?saved=1")

    def _post_update_check(self, form):
        self._json(update.check(forms.update_channel(form)))

    def _post_update_install(self, form):
        channel = forms.update_channel(form)
        cfg = self.radar.current()
        if channel and cfg.get("update_channel") != channel:
            cfg["update_channel"] = channel   # the updater service reads it from the config file
            try:
                self.radar.save(cfg)
            except OSError as e:
                return self._json({"error": t("err_save_channel", error=e)})
        err = update.start_install()
        self._json({"error": err} if err else {"started": True})

    def _post_wifi_setup(self, form):
        if self.radar.wifi is None:
            return self._not_found()
        self.radar.wifi.start_setup()
        self._send(200, render_wifi(None, (None, None), done=t("wifi_starting", ssid=wifi_mod.AP_SSID)))

    def _post_wifi(self, form):
        wifi = self.radar.wifi
        if not self._setup_mode():
            return self._send(409, render_wifi(wifi, self._current_wifi()))
        ssid, password, hidden, errors = forms.wifi_form(form)
        if errors:
            return self._send(400, render_wifi(wifi, (None, None), errors))
        wifi.join(ssid, password, hidden=hidden)
        self._send(200, render_wifi(wifi, (None, None), done=t("wifi_joining", ssid=ssid, ap=wifi_mod.AP_SSID)))


class WebServer:
    """Runs in a daemon thread. get_status() -> dict for the page; the main
    loop calls take_pending() each frame to receive saved settings."""

    def __init__(self, port, bind, config_path, cfg, get_status):
        self.port = port
        self.bind = bind
        self.config_path = config_path
        self.cfg = dict(cfg)
        self.get_status = get_status
        self.wifi = None           # WifiManager on the Pi
        self._lock = threading.Lock()
        self._pending = None
        self.httpd = None

    def start(self):
        handler = type("RadarHandler", (Handler,), {"radar": self})
        self.httpd = ThreadingHTTPServer((self.bind, self.port), handler)
        self.httpd.daemon_threads = True
        threading.Thread(target=self.httpd.serve_forever, daemon=True, name="web").start()
        host = "localhost" if self.bind.startswith("127.") else (local_ip() or "this device")
        port = "" if self.port == 80 else f":{self.port}"
        log.info("Settings page: http://%s%s/", host, port)

    def current(self):
        with self._lock:
            return dict(self.cfg)

    def public_config(self):
        """The settings for /config.json, with the API key hidden."""
        cfg = self.current()
        if cfg.get("adsblol_api_key"):
            cfg["adsblol_api_key"] = "(set, hidden)"
        return cfg

    def save(self, cfg):
        save_config(self.config_path, cfg)
        with self._lock:
            self.cfg = dict(cfg)
            self._pending = dict(cfg)
        log.info("Settings saved to %s", self.config_path)

    def sync(self, cfg):
        """Settings changed on the touchscreen: show them here, no re-apply."""
        with self._lock:
            self.cfg = dict(cfg)

    def take_pending(self):
        with self._lock:
            cfg, self._pending = self._pending, None
            return cfg

    def stop(self):
        if self.httpd:
            self.httpd.shutdown()
            self.httpd.server_close()
