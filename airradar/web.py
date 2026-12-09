"""Settings page served by the radar itself: http://airradar.local/

Standard library only (http.server), so nothing extra to install on the Pi.
The page writes the config file; the main loop picks the new settings up
within one frame, so saving needs no restart.
"""
import html
import os
import json
import logging
import re
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from . import airports
from . import ogn as ogn_mod
from .feeds import adsblol_limit
from . import update
from . import wifi as wifi_mod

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


def mac_address():
    """MAC of the interface with the default route (Linux), else of any interface."""
    try:
        with open("/proc/net/route") as f:
            for line in f.readlines()[1:]:
                parts = line.split()
                if len(parts) > 2 and parts[1] == "00000000":
                    with open(f"/sys/class/net/{parts[0]}/address") as a:
                        return f"{a.read().strip()} ({parts[0]})"
    except OSError:
        pass
    import uuid
    n = uuid.getnode()
    return ":".join(f"{(n >> s) & 0xff:02x}" for s in range(40, -1, -8))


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
    raw = {"location": one("location"), "range_presets_km": one("range_presets_km"),
           "home_label": one("home_label")}
    data["home_label"] = raw["home_label"]
    try:
        data["latitude"], data["longitude"] = parse_location(raw["location"])
    except ValueError:
        errors["location"] = "enter latitude and longitude, e.g. 52.3676, 4.9041"
    try:
        presets = [float(p) for p in re.split(r"[\s,;]+", raw["range_presets_km"].replace("km", "")) if p]
        data["range_presets_km"] = presets
    except ValueError:
        errors["range_presets_km"] = "enter numbers separated by commas, e.g. 5, 10, 25, 50"
    data["adsblol_api_key"] = one("adsblol_api_key")
    raw["adsblol_api_key"] = data["adsblol_api_key"]
    for key in ("adsblol_daily_limit", "range_km", "poll_seconds", "fps", "vector_seconds", "details_seconds", "trail_seconds"):
        raw[key] = one(key, fmt(current.get(key, "")))
        data[key] = raw[key]
    data["rotation"] = one("rotation", "0")
    data["update_channel"] = one("update_channel", current.get("update_channel", "stable"))
    data["auto_update_every"] = one("auto_update_every", current.get("auto_update_every", "weekly"))
    data["source"] = one("source")
    data["fallback_source"] = one("fallback_source")
    types = []
    for v in form.get("ogn_types", []):
        types += [t for t in v.split(",") if t.strip()]
    data["ogn_types"] = types
    for key in ("ogn", "auto_update", "trails", "show_ground", "touch_swap_xy", "touch_invert_x", "touch_invert_y"):
        data[key] = one(key) == "on"
    cfg, errs = normalize(data)
    for key, msg in errs.items():
        errors["location" if key in ("latitude", "longitude") else key] = msg
    if cfg["ogn"] and not cfg["ogn_types"]:
        errors["ogn_types"] = "pick at least one kind of aircraft, or switch OGN off"
    return cfg, errors, raw


def fmt(v):
    return f"{v:g}" if isinstance(v, float) else str(v)


FONT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "fonts")
FONTS = {"b612.ttf": "B612-Regular.ttf", "b612-bold.ttf": "B612-Bold.ttf", "b612-mono.ttf": "B612Mono-Regular.ttf"}

# Glass-cockpit colours: white labels and values, cyan for what you can set,
# green for on / OK, magenta for the home target, amber for caution, red only
# for failures. Fonts are served by the radar itself (B612, SIL OFL), so the
# page looks the same on the setup Wi-Fi without internet.
CSS = """
@font-face{font-family:B612;src:url(/fonts/b612.ttf)}
@font-face{font-family:B612;font-weight:700;src:url(/fonts/b612-bold.ttf)}
@font-face{font-family:'B612 Mono';src:url(/fonts/b612-mono.ttf)}
:root{color-scheme:dark;--line:#3a3f45;--dim:#9aa3ad;--off:#6b737c;--white:#fff;--cyan:#00e5ff;--green:#33ff77;
--magenta:#ff4dff;--amber:#ffb000;--red:#ff3b30;--mono:'B612 Mono',ui-monospace,monospace}
*{box-sizing:border-box}
body{margin:0;background:#000;color:var(--white);font:15px/1.4 B612,system-ui,sans-serif}
main{max-width:560px;margin:0 auto;padding:20px 16px 40px;display:flex;flex-direction:column;gap:16px}
form{display:flex;flex-direction:column;gap:16px;margin:0}
header{display:flex;justify-content:space-between;align-items:flex-end;border-bottom:1px solid var(--line);padding-bottom:10px}
h1{margin:0;font-size:22px;letter-spacing:3px;font-weight:700}
.sub{font-size:12px;letter-spacing:2px;color:var(--dim)}
.badge{font:12px var(--mono);padding:3px 6px;border:1px solid var(--dim);color:var(--dim);text-transform:uppercase}
.ok{color:var(--green);border-color:var(--green)}.caution{color:var(--amber);border-color:var(--amber)}
.fail{color:var(--red);border-color:var(--red)}
section{border:1px solid var(--line);padding:12px;display:flex;flex-direction:column;gap:10px}
h2{margin:0;font-size:12px;letter-spacing:2px;color:var(--dim);font-weight:400}
label,.label{font-size:12px;letter-spacing:.5px;text-transform:uppercase}
.hint{color:var(--dim);font-size:12px;line-height:1.45}
input[type=text],input[type=number],input[type=password],select{width:100%;padding:10px;border:1px solid var(--line);
border-radius:0;background:#000;color:var(--cyan);font:16px var(--mono)}
input.big{font-size:18px;border-color:var(--cyan)}
input:focus,select:focus,button:focus-visible,.seg input:focus-visible+span{outline:2px solid var(--cyan);outline-offset:1px}
.field{display:flex;flex-direction:column;gap:4px;min-width:0}
.grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}
.stats{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1.4fr);gap:6px 12px;font:14px var(--mono);margin:0}
.stats dt{color:var(--dim)}.stats dd{margin:0;text-transform:uppercase;overflow-wrap:anywhere}
.stats dd.ok{color:var(--green)}
.target{display:flex;justify-content:space-between;gap:10px;font:13px var(--mono);text-transform:uppercase}
.target span{color:var(--magenta)}
a{color:var(--cyan)}a:hover{color:#7ff3ff}
button{min-height:44px;background:#000;color:var(--cyan);border:1px solid var(--cyan);border-radius:0;
font:14px B612,sans-serif;letter-spacing:1px;text-transform:uppercase;cursor:pointer}
button.caution{color:var(--amber);border-color:var(--amber)}
button.save{min-height:52px;background:var(--cyan);color:#000;border:0;font-weight:700;font-size:17px;letter-spacing:3px}
.results{list-style:none;margin:0;padding:0;border:1px solid var(--line)}
.results:empty{display:none}
.results li{min-height:44px;padding:8px 10px;border-bottom:1px solid var(--line);font:13px var(--mono);cursor:pointer}
.results li:last-child{border-bottom:0}
.results li:hover,.results li:focus{outline:1px solid var(--cyan);outline-offset:-1px}
.results small{color:var(--dim)}
.seg{display:grid;grid-template-columns:repeat(auto-fit,minmax(56px,1fr));gap:8px;font-family:var(--mono)}
.seg label{display:block;font:15px var(--mono);letter-spacing:0;text-transform:none}
.seg input{position:absolute;opacity:0;width:1px;height:1px}
.seg span{display:flex;min-height:44px;align-items:center;justify-content:center;border:1px solid var(--line);
color:var(--white);cursor:pointer;text-transform:uppercase}
.seg input:checked+span{border:2px solid var(--green);color:var(--green)}
.toggle{display:flex;justify-content:space-between;align-items:center;gap:10px}
.toggle>.label{font-size:15px;letter-spacing:0}
.toggle .seg{grid-template-columns:repeat(2,56px)}
.toggle .seg span{color:var(--off)}
.toggle .seg .off:checked+span{border-color:var(--white);color:var(--white)}
.err{color:var(--amber);font-size:12px;text-transform:uppercase}
.caution-text{color:var(--amber)}
.banner{padding:10px 12px;font-size:13px;text-transform:uppercase;letter-spacing:.5px;border:1px solid}
.banner.ok{color:var(--green)}.banner.caution{color:var(--amber)}.banner.fail{color:var(--red)}
.row{display:flex;justify-content:space-between;gap:10px;font:14px var(--mono);text-transform:uppercase}
.check{display:flex;gap:10px;align-items:center;min-height:44px;font:15px var(--mono);text-transform:none;letter-spacing:0;
border-bottom:1px solid #2b3036}
.check input{width:20px;height:20px;accent-color:var(--green)}
details summary{cursor:pointer;color:var(--dim);font-size:12px;letter-spacing:2px;min-height:24px}
details[open] summary{margin-bottom:10px}
footer{font-size:11px;color:var(--dim);text-align:center;text-transform:uppercase}
"""

JS = """
function $(id){return document.getElementById(id);}
async function tick(){try{const r=await fetch('/status.json',{cache:'no-store'});const s=await r.json();
for(const k in s){const el=$('st-'+k);if(el)el.textContent=s[k];}
if(s.health_level)$('st-health').className='badge '+s.health_level;
$('st-data_age').className=s.health_level==='ok'?'ok':'';}catch(e){}}
setInterval(tick,2000);
function setLoc(lat,lon,note,label){
 lat=Number(lat);lon=Number(lon);
 $('location').value=lat.toFixed(5)+', '+lon.toFixed(5);
 $('home_label').value=label||'';$('target').textContent=label?'\\u25c6 '+label:'';
 $('maplink').href='https://www.openstreetmap.org/?mlat='+lat.toFixed(5)+'&mlon='+lon.toFixed(5)+'#map=12/'+lat.toFixed(4)+'/'+lon.toFixed(4);
 $('locmsg').textContent=note+' Press Save to use it.';}
function typedLoc(){$('home_label').value='';$('target').textContent='';}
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
function updChannel(){const c=document.querySelector('input[name=update_channel]:checked');return c?c.value:'';}
async function post(url){const r=await fetch(url,{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},body:'channel='+encodeURIComponent(updChannel())});return r.json();}
async function checkUpdate(){
 $('updmsg').textContent='Checking GitHub...';$('updinst').hidden=true;
 try{const d=await post('/update/check');
  if(d.error){$('updmsg').textContent=d.error;$('updmsg').className='hint caution-text';return;}
  $('updmsg').className='hint';
  const ch=(d.channel||'').toUpperCase();
  $('updmsg').textContent=d.update?('NEW '+ch+': '+d.latest+' (running '+d.current+')'):('UP TO DATE ('+ch+'): '+d.current);
  if(d.update){$('updinst').hidden=false;$('updinst').textContent='INSTALL '+d.latest;}}
 catch(e){$('updmsg').textContent='Check failed.';}}
async function installUpdate(){
 if(!confirm('Install the update? The radar tests it, installs it and restarts (about 2 minutes).'))return;
 $('updinst').hidden=true;
 const d=await post('/update/install');
 if(d.error){$('updmsg').textContent=d.error;return;}
 $('updmsg').textContent='UPDATING: testing, installing, restarting. This page comes back by itself.';
 const t0=Date.now();
 const poll=setInterval(async()=>{try{const r=await fetch('/update.json',{cache:'no-store'});const u=await r.json();
  if(u.state&&u.state!=='running'&&u.time*1000>t0-5000){clearInterval(poll);
   $('updmsg').textContent=u.message.toUpperCase();$('st-version').textContent=u.version||'';}}catch(e){}},4000);}
let apTimer=null;
function findAirport(){
 clearTimeout(apTimer);
 apTimer=setTimeout(async()=>{
  const q=$('apq').value.trim(),ul=$('aplist');
  if(q.length<2){ul.innerHTML='';return;}
  try{const r=await fetch('/airports?q='+encodeURIComponent(q));const list=await r.json();
   ul.innerHTML='';
   if(!list.length){ul.innerHTML='<li><small>NO AIRPORT FOUND</small></li>';return;}
   for(const a of list){
    const li=document.createElement('li');li.tabIndex=0;
    const code=a.code+(a.iata?' / '+a.iata:'');
    li.append(code+'  '+a.name+' ');const sm=document.createElement('small');
    sm.textContent=[a.city,a.country].filter(Boolean).join(', ');li.append(sm);
    const pick=()=>{setLoc(a.lat,a.lon,a.name+' ('+code+').',(a.code+' '+a.name).toUpperCase());ul.innerHTML='';$('apq').value='';};
    li.onclick=pick;li.onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();pick();}};
    ul.append(li);}
  }catch(e){}},250);}
"""


def render_page(cfg, status, errors=None, raw=None, saved=False, wifi=None, failed=False):
    """wifi: None where Wi-Fi setup isn't available (desktop), else (ssid, signal)."""
    errors = errors or {}
    raw = raw or {}
    e = html.escape

    def val(key, default):
        return e(raw.get(key, default))

    def err(key):
        return f'<div class="err">{e(errors[key])}</div>' if key in errors else ""

    def number(key, label, step="1", unit=""):
        return (f'<div class="field"><label for="{key}">{label}{unit}</label>'
                f'<input type="number" id="{key}" name="{key}" step="{step}" value="{val(key, fmt(cfg[key]))}">'
                f'{err(key)}</div>')

    def seg(name, options, current):
        """Buttons that act as one choice (radio inputs underneath)."""
        return '<div class="seg">' + "".join(
            f'<label><input type="radio" name="{name}" value="{e(v)}"{" checked" if v == current else ""}'
            f'{" class=off" if v == "off" else ""}><span>{e(label)}</span></label>'
            for v, label in options) + "</div>"

    def toggle(key, label):
        on = "on" if cfg[key] else "off"
        return (f'<div class="toggle" role="radiogroup" aria-label="{e(label)}"><span class="label">{e(label)}</span>'
                f'{seg(key, (("on", "ON"), ("off", "OFF")), on)}</div>')

    def source_select(key, allow_none):
        opts = [("", "none")] if allow_none else []
        opts += list(SOURCE_LABELS.items())
        o = "".join(f'<option value="{k}"{" selected" if cfg[key] == k else ""}>{e(v.upper())}</option>' for k, v in opts)
        return f'<select id="{key}" name="{key}">{o}</select>{err(key)}'

    location = val("location", f"{cfg['latitude']:.5f}, {cfg['longitude']:.5f}")
    label = raw.get("home_label", cfg["home_label"])
    presets = val("range_presets_km", ", ".join(fmt(p) for p in cfg["range_presets_km"]))
    ranges = seg("range_km", [(fmt(p), fmt(p)) for p in cfg["range_presets_km"]], fmt(cfg["range_km"]))
    rotation = seg("rotation", [(str(d), f"{d}°") for d in (0, 90, 180, 270)], str(cfg["rotation"]))
    osm = f"https://www.openstreetmap.org/?mlat={cfg['latitude']:.5f}&mlon={cfg['longitude']:.5f}#map=11/{cfg['latitude']:.4f}/{cfg['longitude']:.4f}"
    per_hour = 3600 / cfg["poll_seconds"]

    banner = ""
    if saved:
        banner = '<div class="banner ok">Saved. The radar uses the new settings now.</div>'
    elif failed:
        banner = '<div class="banner fail">Not saved: the settings file could not be written.</div>'
    elif errors:
        banner = '<div class="banner caution">Not saved: check the fields marked below.</div>'

    channel = seg("update_channel", (("stable", "STABLE"), ("alpha", "ALPHA")), cfg["update_channel"])
    every = seg("auto_update_every", (("daily", "DAILY"), ("weekly", "WEEKLY"), ("monthly", "MONTHLY")),
                cfg["auto_update_every"])
    if update.available():
        last = update.last_status()
        note = ""
        if last.get("state") == "failed":
            note = f'<div class="hint caution-text">LAST UPDATE FAILED: {e(last.get("message", ""))}</div>'
        upd_html = f"""{note}<div id="updmsg" class="hint" role="status"></div>
<button type="button" onclick="checkUpdate()">Check for updates</button>
<button type="button" id="updinst" class="caution" hidden onclick="installUpdate()">Install</button>"""
    else:
        upd_html = ('<p class="hint">Updates from GitHub work on the radar when it was installed from a git '
                    'clone of the repository.</p>')
    level = status.get("health_level", "")
    stats = "".join(
        f'<dt>{e(lbl)}</dt><dd id="st-{k}"{" class=ok" if k == "data_age" and level == "ok" else ""}>'
        f'{e(str(status.get(k, "")))}</dd>' for k, lbl in (
            ("source", "SOURCE"), ("data_age", "LAST UPD"), ("aircraft", "TFC IN RNG"),
            ("range", "RANGE"), ("fps", "FRAME RATE"), ("api", "API REQ"), ("budget", "ADSB.LOL 24H"), ("ogn", "OGN"),
            ("uptime", "RUNNING")))
    stats += (f'<dt>IP ADDR</dt><dd>{e(local_ip() or "none")}</dd>'
              f'<dt>MAC ADDR</dt><dd>{e(mac_address())}</dd>')

    if wifi is None:
        wifi_html = '<p class="hint">Wi-Fi setup is only available on the radar itself.</p>'
    else:
        ssid, signal = wifi
        now = (f'<span>{e(ssid)}</span><span class="ok" style="color:var(--green)">CONNECTED {e(str(signal))}%</span>'
               if ssid else '<span>NO WI-FI</span><span style="color:var(--amber)">NOT CONNECTED</span>')
        wifi_html = f"""<div class="row">{now}</div>
<button type="submit" class="caution" formaction="/wifi/setup" formnovalidate
 onclick="return confirm('The radar leaves this network and opens its own Wi-Fi, {e(wifi_mod.AP_SSID)}. Continue?')">Start Wi-Fi setup</button>
<div class="hint" style="color:var(--amber)">CAUTION: THE RADAR LEAVES THIS NETWORK. The password and next steps
appear on the round screen; tap it to cancel. Also in the quick menu: hold a finger on the screen.</div>"""

    ogn_types = set(cfg["ogn_types"])
    ogn_checks = "".join(
        f'<label class="check"><input type="checkbox" name="ogn_types" value="{",".join(map(str, codes))}"'
        f'{" checked" if ogn_types.intersection(codes) else ""}> {e(label)}</label>'
        for label, codes in ogn_mod.TYPE_CHOICES)
    client = ogn_mod.client_version()
    # ogn-client is AGPL-3.0: it is not shipped with the radar, only installed when OGN is switched on.
    client_note = ('OGN beacons are decoded by <a href="https://github.com/glidernet/python-ogn-client" '
                   'target="_blank" rel="noopener">ogn-client</a>, licensed AGPL-3.0, so it is not included '
                   "with the radar: it is installed from PyPI (about 40 kB) when you switch OGN on and save. "
                   + (f"Installed: ogn-client {e(client)}." if client else "Not installed yet."))

    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Air Radar settings</title><style>{CSS}</style></head>
<body><main>
<header><div><h1>AIR RADAR</h1><div class="sub">SETTINGS</div></div>
<div id="st-health" class="badge {e(level)}">{e(status.get("health", "WAITING"))}</div></header>
{banner}
<section><h2>STATUS</h2><dl class="stats">{stats}</dl></section>
<form method="post" action="/">
<section><h2>HOME POSITION</h2>
<label for="location">Lat, lon</label>
<input type="text" class="big" id="location" name="location" value="{location}" inputmode="decimal"
 autocomplete="off" oninput="typedLoc()">
<input type="hidden" id="home_label" name="home_label" value="{e(label)}">
<div class="target"><span id="target">{"&#9670; " + e(label) if label else ""}</span>
<a id="maplink" href="{e(osm)}" target="_blank" rel="noopener">MAP</a></div>
{err("location")}
<div class="hint">The centre of the radar. Paste coordinates from a map (Google Maps: right-click your home,
click the numbers), pick an airport, or use your position. Then press Save.</div>
<div id="locmsg" class="hint" role="status"></div>
<button type="button" onclick="locate()">Use my position</button>
<label for="apq">Find airport</label>
<input type="text" id="apq" placeholder="NAME, TOWN, EHAM / AMS" autocomplete="off" oninput="findAirport()">
<ul id="aplist" class="results"></ul>
</section>
<section><h2>RANGE</h2>
<div class="label">In use (km)</div>
{ranges}
<label for="range_presets_km">Tap cycles through (km)</label>
<input type="text" id="range_presets_km" name="range_presets_km" value="{presets}">
<div class="hint">Up to {MAX_PRESETS}, separated by commas: radius of the outer ring. Save once to pick from a new list.</div>
{err("range_presets_km")}
</section>
<section><h2>DATA</h2>
<div class="grid"><div class="field"><label for="source">Source</label>{source_select("source", False)}</div>
<div class="field"><label for="fallback_source">Backup</label>{source_select("fallback_source", True)}</div>
{number("poll_seconds", "Update every", "1", " (s)")}
<div class="field hint" style="justify-content:flex-end">{per_hour:.0f} REQ/H NORMAL<br>ADSB.FI LIMIT 1 REQ/S</div></div>
<div class="hint">The backup is used while the source fails; the source is retried every 2 minutes.
Changing the range never adds a request.</div>
<div class="grid">
<div class="field"><label for="adsblol_api_key">adsb.lol key (optional)</label>
<input type="password" id="adsblol_api_key" name="adsblol_api_key" value="{val("adsblol_api_key", cfg["adsblol_api_key"])}"
 autocomplete="off" placeholder="NONE">{err("adsblol_api_key")}</div>
{number("adsblol_daily_limit", "adsb.lol limit", "100", " (/day)")}
</div>
<div class="hint">adsb.lol allows 500 requests a day without a key, 1,000 with a free key
(<a href="https://www.adsb.lol/docs" target="_blank" rel="noopener">adsb.lol docs</a>), more when you feed it.
Limit 0 = automatic (500, or 1,000 with a key). The radar uses at most 90% of it: at full speed for a short
outage of the main source, then about one request every {86400 / max(1, int(adsblol_limit(cfg) * 0.9)) / 60:.0f} min.
Status above shows what it has used.</div>
</section>
<section><h2>GLIDERS (OGN)</h2>
{toggle("ogn", "OGN TRAFFIC")}
<div class="hint">Gliders and other light aircraft from the
<a href="https://www.glidernet.org/" target="_blank" rel="noopener">Open Glider Network</a>, as a second
source next to ADS-B: most gliders carry FLARM and no transponder, so adsb.fi never sees them.
They show in yellow; gliders with a glider symbol and their climb rate. One open connection, no
requests counted against adsb.fi. {client_note}</div>
<div class="label">Show these OGN aircraft</div>
<div>{ogn_checks}</div>
{err("ogn_types")}
<div class="hint">Pilots' privacy choices are respected: aircraft that ask not to be tracked never show,
and aircraft that ask not to be identified (or are not in the OGN device database) show without a name.
An aircraft that also sends ADS-B shows once, from ADS-B.</div>
</section>
<section><h2>DISPLAY</h2>
{toggle("trails", "TRAILS")}
{toggle("show_ground", "GND TRAFFIC")}
<div class="grid">
{number("trail_seconds", "Trail length", "10", " (s)")}
{number("vector_seconds", "Speed vector", "5", " (s)")}
{number("details_seconds", "Details panel", "1", " (s)")}
{number("fps", "Frame rate", "1", " (fps)")}
</div>
<div class="hint">Speed vector: where the aircraft will be in that many seconds, 0 hides it.
Trails come from the regular downloads, no extra requests. 10 fps leaves the Pi Zero W room to spare.</div>
<div class="label">Rotate display (cw)</div>
{rotation}
{err("rotation")}
<div class="hint">Turns the picture so north is at the top of your case. Taps turn with it.</div>
<details><summary>TOUCH CALIBRATION</summary>
<div style="display:flex;flex-direction:column;gap:10px">
<p class="hint" style="margin:0">Only needed if taps land in the wrong place.</p>
{toggle("touch_swap_xy", "SWAP X / Y")}
{toggle("touch_invert_x", "MIRROR L / R")}
{toggle("touch_invert_y", "MIRROR T / B")}
</div></details>
</section>
<section><h2>WI-FI</h2>{wifi_html}</section>
<section><h2>SOFTWARE</h2>
<div class="row"><span>VERSION</span><span id="st-version">{e(update.version())}</span></div>
{upd_html}
<div class="label">Update channel</div>
{channel}
<div class="hint">Stable: released versions only (tags like v0.3.0). Alpha: every new commit on main, for a
test radar. Save after changing it.</div>
{toggle("auto_update", "AUTO UPDATE")}
<div class="label">Check</div>
{every}
<div class="hint">At 03:00 on that schedule the radar asks GitHub for its list of versions (a few kilobytes) and
only downloads and installs when there is a newer one. A version that fails its test or stops the radar
is rolled back. By hand over SSH: sudo airradar-update (--rollback to undo).</div>
</section>
<button type="submit" class="save">SAVE</button>
</form>
<footer>PiZeroAirRadar {e(update.version())} &middot; aircraft data adsb.fi / adsb.lol &middot;
gliders <a href="https://www.glidernet.org/ogn-data-usage" target="_blank" rel="noopener">OGN</a> (ODbL),
decoded by ogn-client (AGPL-3.0, installed on demand, not included) &middot;
airports <a href="https://ourairports.com/data/" target="_blank" rel="noopener">OurAirports</a> &middot; font B612</footer>
</main><script>{JS}</script></body></html>"""


def page_shell(title, body):
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(title)}</title><style>{CSS}</style></head>
<body><main>
<header><div><h1>AIR RADAR</h1><div class="sub">{html.escape(title.upper())}</div></div></header>
{body}
</main></body></html>"""


def render_wifi(wifi, current, errors=None, done=None):
    """Wi-Fi page: in setup mode a network picker, otherwise the current network."""
    e = html.escape
    errors = errors or {}
    if done:
        return page_shell("Wi-Fi", f'<div class="banner ok">{e(done)}</div>'
                          '<p class="sub">You can close this page. Your phone goes back to your own Wi-Fi '
                          "by itself; the settings page is then at <a href=\"http://airradar.local/\">"
                          "http://airradar.local/</a>.</p>")
    if wifi is None:
        return page_shell("Wi-Fi", '<p class="sub">Wi-Fi setup is only available on the Pi.</p>'
                          '<p><a href="/">Back to settings</a></p>')
    st = wifi.status()
    if st["mode"] != "setup":
        ssid, signal = current
        now = f"Connected to <b>{e(ssid)}</b> ({e(signal)}% signal)." if ssid else "Not connected to Wi-Fi."
        return page_shell("Wi-Fi", f"""<p class="sub">{now}</p>
<section><h2>CHANGE WI-FI</h2>
<p class="hint">The radar leaves this network and opens its own Wi-Fi, <b>{e(wifi_mod.AP_SSID)}</b>.
The password and the next steps appear on the round screen. Tap the screen to cancel.
You can also start it on the radar: hold a finger on the screen, then tap Wi-Fi setup.</p>
<form method="post" action="/wifi/setup"><button type="submit" class="caution" style="width:100%">Start Wi-Fi setup</button></form>
</section><p><a href="/">Back to settings</a></p>""")
    nets = st["networks"]
    items = "".join(
        f'<label class="check"><input type="radio" name="net" value="{e(n["ssid"])}"'
        f'{" checked" if i == 0 else ""}> {e(n["ssid"])} <small class="hint">{n["signal"]}%'
        f'{"" if n["secure"] else " &middot; open"}</small></label>'
        for i, n in enumerate(nets[:20]))
    if not items:
        items = '<p class="hint">No networks found. Type the name below.</p>'
    msg = f'<div class="banner caution">{e(st["message"])}</div>' if st["message"] else ""
    err = "".join(f'<div class="err">{e(v)}</div>' for v in errors.values())
    return page_shell("Wi-Fi setup", f"""<p class="sub">Choose the Wi-Fi the radar should use.</p>{msg}
<form method="post" action="/wifi">
<section><h2>NETWORKS</h2>{items}
<label for="ssid_manual">Or type a network name</label>
<input type="text" id="ssid_manual" name="ssid_manual" maxlength="32" autocomplete="off">
<label class="check" style="border:0"><input type="checkbox" name="hidden"> This network is hidden</label>
</section>
<section><h2>PASSWORD</h2>
<input type="password" id="password" name="password" maxlength="63" autocomplete="off">
<label class="check" style="border:0"><input type="checkbox" onclick="password.type=this.checked?'text':'password'"> Show password</label>
<div class="hint">Leave empty for an open network.</div>{err}
</section>
<button type="submit" class="save">JOIN</button>
</form>""")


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

            def _setup_mode(self):
                return server.wifi is not None and server.wifi.mode == "setup"

            def _current_wifi(self):
                return wifi_mod.current_wifi() if server.wifi is not None else (None, None)

            def _page_wifi(self):
                return self._current_wifi() if server.wifi is not None else None

            def _send_file(self, path, ctype):
                try:
                    with open(path, "rb") as f:
                        data = f.read()
                except OSError:
                    return self._send(404, "Not found", "text/plain")
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "max-age=604800")
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(data)

            def do_GET(self):
                url = urlsplit(self.path)
                if self._setup_mode():
                    # Captive portal: every page a phone asks for leads to the Wi-Fi page.
                    host = self.headers.get("Host", "").split(":")[0]
                    if (url.path != "/wifi" and not url.path.startswith("/fonts/")) or host != wifi_mod.AP_IP:
                        return self._send(302, "", headers=[("Location", f"http://{wifi_mod.AP_IP}/wifi")])
                if url.path == "/wifi":
                    self._send(200, render_wifi(server.wifi, self._current_wifi()))
                elif url.path == "/":
                    saved = "saved=1" in (url.query or "")
                    self._send(200, render_page(server.current(), server.get_status(), saved=saved,
                                                wifi=self._page_wifi()))
                elif url.path.startswith("/fonts/") and url.path[7:] in FONTS:
                    self._send_file(os.path.join(FONT_DIR, FONTS[url.path[7:]]), "font/ttf")
                elif url.path == "/status.json":
                    self._send(200, json.dumps(server.get_status()), "application/json")
                elif url.path == "/airports":
                    q = parse_qs(url.query or "").get("q", [""])[0][:60]
                    self._send(200, json.dumps(airports.search(q)), "application/json")
                elif url.path == "/update.json":
                    self._send(200, json.dumps(dict(update.last_status(), installed=update.version())),
                               "application/json")
                elif url.path == "/config.json":
                    cfg = server.current()
                    if cfg.get("adsblol_api_key"):
                        cfg["adsblol_api_key"] = "(set, hidden)"
                    self._send(200, json.dumps(cfg, indent=2), "application/json")
                else:
                    self._send(404, "Not found", "text/plain")

            do_HEAD = do_GET

            def do_POST(self):
                path = urlsplit(self.path).path
                if path not in ("/", "/wifi", "/wifi/setup", "/update/check", "/update/install"):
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
                # The channel picked on the page counts at once, also before SAVE.
                channel = (form.get("channel") or [""])[0]
                if channel not in ("stable", "alpha"):
                    channel = None
                if path == "/update/check":
                    return self._send(200, json.dumps(update.check(channel)), "application/json")
                if path == "/update/install":
                    cfg = server.current()
                    if channel and cfg.get("update_channel") != channel:
                        cfg["update_channel"] = channel   # the updater service reads it from the config file
                        try:
                            server.save(cfg)
                        except OSError as e:
                            return self._send(200, json.dumps({"error": f"could not save the channel: {e}"}),
                                              "application/json")
                    err = update.start_install()
                    return self._send(200, json.dumps({"error": err} if err else {"started": True}),
                                      "application/json")
                if path == "/wifi/setup":
                    if server.wifi is None:
                        return self._send(404, "Not found", "text/plain")
                    server.wifi.start_setup()
                    return self._send(200, render_wifi(None, (None, None), done=(
                        f"Starting the setup network {wifi_mod.AP_SSID}. Follow the steps on the round screen.")))
                if path == "/wifi":
                    return self._post_wifi(form)
                cfg, errors, raw = form_to_config(form, server.current())
                if errors:
                    return self._send(400, render_page(server.current(), server.get_status(), errors, raw,
                                                       wifi=self._page_wifi()))
                try:
                    server.save(cfg)
                except OSError as e:
                    log.error("Cannot save settings: %s", e)
                    errors = {"location": f"could not write {server.config_path}: {e}"}
                    return self._send(500, render_page(server.current(), server.get_status(), errors, raw,
                                                       wifi=self._page_wifi(), failed=True))
                self._send(303, "", headers=[("Location", "/?saved=1")])

            def _post_wifi(self, form):
                if not self._setup_mode():
                    return self._send(409, render_wifi(server.wifi, self._current_wifi()))
                def one(name):
                    return form.get(name, [""])[0]
                ssid = one("ssid_manual").strip() or one("net")
                password = one("password")
                errors = {}
                if not 1 <= len(ssid.encode("utf-8")) <= 32:
                    errors["ssid"] = "Pick a network or type its name."
                if not wifi_mod.valid_password(password):
                    errors["password"] = "A Wi-Fi password has 8 to 63 characters."
                if errors:
                    return self._send(400, render_wifi(server.wifi, (None, None), errors))
                server.wifi.join(ssid, password, hidden=one("hidden") == "on")
                self._send(200, render_wifi(server.wifi, (None, None), done=(
                    f"Joining {ssid}. The round screen shows how it goes; if it fails, "
                    f"the setup network {wifi_mod.AP_SSID} comes back within a minute.")))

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

