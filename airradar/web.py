"""Settings page served by the radar itself: http://airradar.local/

Standard library only (http.server), so nothing extra to install on the Pi.
The page writes the config file; the main loop picks the new settings up
within one frame, so saving needs no restart.
"""
import html
import json
import logging
import re
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from . import airports

from . import __version__
from .config import MAX_PRESETS, normalize, save_config

log = logging.getLogger(__name__)
MAX_BODY = 16 * 1024

SOURCE_LABELS = {
    "adsbfi": "adsb.fi",
    "adsblol": "adsb.lol",
    "airplaneslive": "airplanes.live (now needs a paid plan)",
}


def local_ip():
    """The address other devices on the network reach us at (no traffic is sent)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.0.2.1", 9))
        return s.getsockname()[0]
    except OSError:
        return None
    finally:
        s.close()


def parse_location(text):
    """'52.3676, 4.9041' (as copied from a map) -> (lat, lon)."""
    nums = re.findall(r"[-+]?\d+(?:\.\d+)?", text or "")
    if len(nums) != 2:
        raise ValueError
    return float(nums[0]), float(nums[1])


def form_to_config(form, current):
    """Form fields -> (cfg, errors, raw values to show again on error)."""
    def one(name, default=""):
        return form.get(name, [default])[0].strip()

    errors = {}
    data = dict(current)
    raw = {"location": one("location"), "range_presets_km": one("range_presets_km")}
    try:
        data["latitude"], data["longitude"] = parse_location(raw["location"])
    except ValueError:
        errors["location"] = "enter latitude and longitude, e.g. 52.3676, 4.9041"
    try:
        presets = [float(p) for p in re.split(r"[\s,;]+", raw["range_presets_km"].replace("km", "")) if p]
        data["range_presets_km"] = presets
    except ValueError:
        errors["range_presets_km"] = "enter numbers separated by commas, e.g. 5, 10, 25, 50"
    for key in ("range_km", "poll_seconds", "fps", "vector_seconds", "details_seconds"):
        raw[key] = one(key)
        data[key] = raw[key]
    data["rotation"] = one("rotation", "0")
    data["source"] = one("source")
    data["fallback_source"] = one("fallback_source")
    for key in ("show_ground", "touch_swap_xy", "touch_invert_x", "touch_invert_y"):
        data[key] = one(key) == "on"
    cfg, errs = normalize(data)
    for key, msg in errs.items():
        errors["location" if key in ("latitude", "longitude") else key] = msg
    return cfg, errors, raw


def fmt(v):
    return f"{v:g}" if isinstance(v, float) else str(v)


CSS = """
:root{color-scheme:dark;--bg:#050d20;--card:#0b1a38;--line:#1d3a66;--text:#dbe6f2;--dim:#8ea4bd;
--accent:#2fbf6a;--warn:#ffc246;--bad:#ff6b5e}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--text);font:16px/1.45 system-ui,-apple-system,"Segoe UI",sans-serif}
main{max-width:560px;margin:0 auto;padding:20px 16px 48px}
h1{font-size:22px;margin:4px 0 2px}h1 span{color:var(--accent)}
.sub{color:var(--dim);margin:0 0 18px;font-size:14px}
section{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:14px 16px;margin:0 0 14px}
h2{font-size:15px;margin:0 0 10px;color:var(--dim);font-weight:600;text-transform:uppercase;letter-spacing:.04em}
label{display:block;margin:10px 0 4px;font-weight:600}
.hint{color:var(--dim);font-size:13px;font-weight:400;margin-top:3px}
input[type=text],input[type=number],select{width:100%;padding:9px 10px;border-radius:8px;border:1px solid var(--line);
background:#071329;color:var(--text);font:inherit}
input:focus,select:focus{outline:2px solid var(--accent);outline-offset:0}
.row{display:grid;grid-template-columns:1fr 1fr;gap:0 12px}
.check{display:flex;gap:10px;align-items:center;font-weight:400;margin:10px 0}
.check input{width:20px;height:20px;accent-color:var(--accent)}
.err{color:var(--bad);font-size:13px;margin-top:3px}
.banner{border-radius:10px;padding:10px 14px;margin:0 0 14px}
.ok{background:#0f3a24;border:1px solid var(--accent)}.bad{background:#3a1414;border:1px solid var(--bad)}
.stats{display:grid;grid-template-columns:auto 1fr;gap:4px 14px;font-size:15px;margin:0}
.stats dt{color:var(--dim)}.stats dd{margin:0}
button{width:100%;padding:12px;border:0;border-radius:10px;background:var(--accent);color:#03140a;
font:600 17px system-ui,sans-serif;cursor:pointer}
details summary{cursor:pointer;color:var(--dim)}
button.second{background:transparent;color:var(--text);border:1px solid var(--line);font-weight:600;margin-top:10px;padding:10px}
.results{list-style:none;margin:6px 0 0;padding:0}
.results li{padding:8px 10px;border:1px solid var(--line);border-radius:8px;margin:4px 0;cursor:pointer}
.results li:hover,.results li:focus{border-color:var(--accent);outline:none}
.results small{color:var(--dim)}
a{color:#7fc4ff}
footer{color:var(--dim);font-size:13px;text-align:center;margin-top:18px}
"""

JS = """
async function tick(){try{const r=await fetch('/status.json',{cache:'no-store'});const s=await r.json();
for(const k in s){const el=document.getElementById('st-'+k);if(el)el.textContent=s[k];}}catch(e){}}
setInterval(tick,2000);
function $(id){return document.getElementById(id);}
function setLoc(lat,lon,note){
 lat=Number(lat);lon=Number(lon);
 $('location').value=lat.toFixed(5)+', '+lon.toFixed(5);
 $('maplink').href='https://www.openstreetmap.org/?mlat='+lat.toFixed(5)+'&mlon='+lon.toFixed(5)+'#map=12/'+lat.toFixed(4)+'/'+lon.toFixed(4);
 $('locmsg').textContent=note+' Press Save to use it.';}
async function ipLocate(){
 /* Browsers only give precise location to https pages, and this page is plain http.
    Fall back to the approximate location of the internet connection (city level). */
 $('locmsg').textContent='Asking get.geojs.io for an approximate location...';
 try{const r=await fetch('https://get.geojs.io/v1/ip/geo.json');const g=await r.json();
  if(!g.latitude)throw 0;
  setLoc(g.latitude,g.longitude,'Approximate location of your internet connection'+(g.city?' ('+g.city+')':'')+
   ', can be several km off: check it on the map.');}
 catch(e){$('locmsg').textContent='Could not find your location. Paste coordinates from a map instead.';}}
function locate(){
 if(window.isSecureContext&&navigator.geolocation){
  $('locmsg').textContent='Asking this device for its location...';
  navigator.geolocation.getCurrentPosition(
   p=>setLoc(p.coords.latitude,p.coords.longitude,'Location of this device (within '+Math.round(p.coords.accuracy)+' m).'),
   ()=>ipLocate(),{enableHighAccuracy:true,timeout:15000});
 }else ipLocate();}
let apTimer=null;
function findAirport(){
 clearTimeout(apTimer);
 apTimer=setTimeout(async()=>{
  const q=$('apq').value.trim(),ul=$('aplist');
  if(q.length<2){ul.innerHTML='';return;}
  try{const r=await fetch('/airports?q='+encodeURIComponent(q));const list=await r.json();
   ul.innerHTML='';
   if(!list.length){ul.innerHTML='<li><small>No airport found</small></li>';return;}
   for(const a of list){
    const li=document.createElement('li');li.tabIndex=0;
    const code=a.code+(a.iata?' / '+a.iata:'');
    li.append(a.name+' ');const sm=document.createElement('small');
    sm.textContent=code+' \u00b7 '+[a.city,a.country].filter(Boolean).join(', ');li.append(sm);
    const pick=()=>{setLoc(a.lat,a.lon,a.name+' ('+code+').');ul.innerHTML='';$('apq').value='';};
    li.onclick=pick;li.onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();pick();}};
    ul.append(li);}
  }catch(e){}},250);}
"""


def render_page(cfg, status, errors=None, raw=None, saved=False):
    errors = errors or {}
    raw = raw or {}
    e = html.escape

    def val(key, default):
        return e(raw.get(key, default))

    def err(key):
        return f'<div class="err">{e(errors[key])}</div>' if key in errors else ""

    def number(key, label, hint, step="1", unit=""):
        return (f'<div><label for="{key}">{label}{unit}</label>'
                f'<input type="number" id="{key}" name="{key}" step="{step}" value="{val(key, fmt(cfg[key]))}">'
                f'<div class="hint">{hint}</div>{err(key)}</div>')

    def check(key, label):
        on = " checked" if cfg[key] else ""
        return f'<label class="check"><input type="checkbox" name="{key}"{on}> {label}</label>'

    def source_select(key, allow_none):
        opts = [("", "none")] if allow_none else []
        opts += list(SOURCE_LABELS.items())
        o = "".join(f'<option value="{k}"{" selected" if cfg[key] == k else ""}>{e(v)}</option>' for k, v in opts)
        return f'<select id="{key}" name="{key}">{o}</select>{err(key)}'

    location = val("location", f"{cfg['latitude']:.5f}, {cfg['longitude']:.5f}")
    presets = val("range_presets_km", ", ".join(fmt(p) for p in cfg["range_presets_km"]))
    range_opts = "".join(
        f'<option value="{fmt(p)}"{" selected" if p == cfg["range_km"] else ""}>{fmt(p)} km</option>'
        for p in cfg["range_presets_km"])
    rotation_opts = "".join(
        f'<option value="{d}"{" selected" if cfg["rotation"] == d else ""}>{label}</option>'
        for d, label in ((0, "No rotation"), (90, "90\u00b0 clockwise"), (180, "180\u00b0 (upside down)"),
                         (270, "270\u00b0 clockwise (90\u00b0 anticlockwise)")))
    osm = f"https://www.openstreetmap.org/?mlat={cfg['latitude']:.5f}&mlon={cfg['longitude']:.5f}#map=11/{cfg['latitude']:.4f}/{cfg['longitude']:.4f}"

    banner = ""
    if saved:
        banner = '<div class="banner ok">Saved. The radar uses the new settings now.</div>'
    elif errors:
        banner = '<div class="banner bad">Not saved: please fix the fields marked below.</div>'

    stats = "".join(f'<dt>{e(label)}</dt><dd id="st-{k}">{e(str(status.get(k, "")))}</dd>' for k, label in (
        ("source", "Data source"), ("data_age", "Last update"), ("aircraft", "Aircraft in range"),
        ("range", "Range"), ("fps", "Frame rate"), ("api", "API requests"), ("uptime", "Running for")))

    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Air Radar settings</title><style>{CSS}</style></head>
<body><main>
<h1>Air <span>Radar</span></h1>
<p class="sub">Settings for this radar. Changes apply as soon as you save and survive a reboot.</p>
{banner}
<section><h2>Now</h2><dl class="stats">{stats}</dl></section>
<form method="post" action="/">
<section><h2>Home location</h2>
<label for="location">Latitude, longitude</label>
<input type="text" id="location" name="location" value="{location}" inputmode="decimal" autocomplete="off">
<div class="hint">The centre of the radar. Paste coordinates copied from a map (in Google Maps: right-click
your home, click the numbers), pick an airport, or use your location. Then press Save.
<a id="maplink" href="{e(osm)}" target="_blank" rel="noopener">Show on a map</a></div>
{err("location")}
<div id="locmsg" class="hint" role="status"></div>
<button type="button" class="second" onclick="locate()">Use my location</button>
<label for="apq">Or find an airport</label>
<input type="text" id="apq" placeholder="Name, town, or code like EHAM / AMS" autocomplete="off" oninput="findAirport()">
<ul id="aplist" class="results"></ul>
</section>
<section><h2>Range</h2>
<label for="range_presets_km">Ranges a tap cycles through (km)</label>
<input type="text" id="range_presets_km" name="range_presets_km" value="{presets}">
<div class="hint">Up to {MAX_PRESETS}, separated by commas. Radius of the outer ring.</div>
{err("range_presets_km")}
<label for="range_km">Use now</label>
<select id="range_km" name="range_km">{range_opts}</select>
<div class="hint">After changing the list above, save once to pick from the new ranges.</div>
</section>
<section><h2>Data</h2>
<div class="row"><div><label for="source">Source</label>{source_select("source", False)}</div>
<div><label for="fallback_source">Backup</label>{source_select("fallback_source", True)}</div></div>
<div class="hint">The backup is used while the source fails; the source is retried every 2 minutes.</div>
{number("poll_seconds", "Update every", "Seconds between downloads: one request each time (two if the source fails and the backup is tried). adsb.fi allows at most 1 request per second; adsb.lol sets its limit by load. Changing the range never adds a request.", "1", " (s)")}
</section>
<section><h2>Display</h2>
{check("show_ground", "Show aircraft and vehicles on the ground")}
<div class="row">
{number("vector_seconds", "Speed line", "Where the aircraft will be in this many seconds; 0 hides it.", "5", " (s)")}
{number("details_seconds", "Details panel", "How long a tapped aircraft's details stay.", "1", " (s)")}
</div>
{number("fps", "Frame rate", "10 is smooth and leaves the Pi Zero W room to spare.", "1", " (fps)")}
<label for="rotation">Rotate display</label>
<select id="rotation" name="rotation">{rotation_opts}</select>
<div class="hint">Turns the picture clockwise so north is at the top of your case. Taps turn with it.</div>
{err("rotation")}
</section>
<section><details><summary>Touch calibration</summary>
<p class="hint">Only needed if taps land in the wrong place, for example when the display sits rotated in the case.</p>
{check("touch_swap_xy", "Swap X and Y")}
{check("touch_invert_x", "Mirror left and right")}
{check("touch_invert_y", "Mirror top and bottom")}
</details></section>
<button type="submit">Save</button>
</form>
<footer>PiZeroAirRadar {e(__version__)} &middot; aircraft data from adsb.fi / adsb.lol &middot;
airports from <a href="https://ourairports.com/data/" target="_blank" rel="noopener">OurAirports</a></footer>
</main><script>{JS}</script></body></html>"""


class WebServer:
    """Runs in a daemon thread. get_status() -> dict for the page; the main
    loop calls take_pending() each frame to receive saved settings."""

    def __init__(self, port, bind, config_path, cfg, get_status):
        self.port = port
        self.bind = bind
        self.config_path = config_path
        self.cfg = dict(cfg)
        self.get_status = get_status
        self._lock = threading.Lock()
        self._pending = None
        self.httpd = None

    def start(self):
        server = self

        class Handler(BaseHTTPRequestHandler):
            server_version = "AirRadar"
            sys_version = ""

            def log_message(self, fmt_, *args):
                log.debug("%s %s", self.address_string(), fmt_ % args)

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

            def do_GET(self):
                url = urlsplit(self.path)
                if url.path == "/":
                    saved = "saved=1" in (url.query or "")
                    self._send(200, render_page(server.current(), server.get_status(), saved=saved))
                elif url.path == "/status.json":
                    self._send(200, json.dumps(server.get_status()), "application/json")
                elif url.path == "/airports":
                    q = parse_qs(url.query or "").get("q", [""])[0][:60]
                    self._send(200, json.dumps(airports.search(q)), "application/json")
                elif url.path == "/config.json":
                    self._send(200, json.dumps(server.current(), indent=2), "application/json")
                else:
                    self._send(404, "Not found", "text/plain")

            do_HEAD = do_GET

            def do_POST(self):
                if urlsplit(self.path).path != "/":
                    return self._send(404, "Not found", "text/plain")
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
                cfg, errors, raw = form_to_config(form, server.current())
                if errors:
                    return self._send(400, render_page(server.current(), server.get_status(), errors, raw))
                try:
                    server.save(cfg)
                except OSError as e:
                    log.error("Cannot save settings: %s", e)
                    errors = {"location": f"could not write {server.config_path}: {e}"}
                    return self._send(500, render_page(server.current(), server.get_status(), errors, raw))
                self._send(303, "", headers=[("Location", "/?saved=1")])

        self.httpd = ThreadingHTTPServer((self.bind, self.port), Handler)
        self.httpd.daemon_threads = True
        threading.Thread(target=self.httpd.serve_forever, daemon=True, name="web").start()
        host = "localhost" if self.bind.startswith("127.") else (local_ip() or "this device")
        port = "" if self.port == 80 else f":{self.port}"
        log.info("Settings page: http://%s%s/", host, port)

    def current(self):
        with self._lock:
            return dict(self.cfg)

    def save(self, cfg):
        save_config(self.config_path, cfg)
        with self._lock:
            self.cfg = dict(cfg)
            self._pending = dict(cfg)
        log.info("Settings saved to %s", self.config_path)

    def take_pending(self):
        with self._lock:
            cfg, self._pending = self._pending, None
            return cfg

    def stop(self):
        if self.httpd:
            self.httpd.shutdown()
            self.httpd.server_close()

