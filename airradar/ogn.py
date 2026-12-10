"""Gliders and other light aircraft from the Open Glider Network (OGN).

Most gliders carry FLARM and no ADS-B transponder, so the ADS-B sites never
see them. OGN's volunteer receivers pick up FLARM and OGN trackers and stream
the positions over APRS: one long-lived TCP connection to aprs.glidernet.org
with a range filter around home, read-only login, no account needed.

Lines are parsed by the ogn-client Python package (AGPL-3.0). It is not part
of this repository: the radar downloads it from PyPI the first time OGN is
switched on, into its own data folder, and checks it against a pinned hash.
Without it the radar works as before, only without OGN.

Privacy (https://www.glidernet.org/ogn-data-usage, data under ODbL):
  - beacons with the no-tracking or stealth bit are dropped
  - aircraft marked tracked=N in the OGN device database (DDB) are dropped
  - aircraft marked identified=N, or not in the DDB, show no name: only the
    symbol, altitude and climb
  - nothing is kept: positions are dropped 60 s after the last beacon

    py -m airradar.ogn --install     download ogn-client now
    py -m airradar.ogn --check       show what is installed
"""
import hashlib
import io
import json
import logging
import math
import os
import random
import shutil
import socket
import sys
import threading
import time
import urllib.request
import zipfile

from . import __version__
from .config import MAX_RANGE_KM, SYSTEM_STATE_DIR
from .feeds import API, Status
from .i18n import t as tr
from .traffic import FPM_TO_MS, FT_TO_M, KT_TO_KMH, parse

log = logging.getLogger(__name__)

APRS_HOST = "aprs.glidernet.org"
APRS_PORT = 14580                 # port for client-defined filters
DDB_URL = "https://ddb.glidernet.org/download/?j=1"
DDB_MAX_AGE_S = 86400.0           # download the device database once a day
# ogn-client 1.3.0 is the newest pure-Python release. 2.x parses with a Rust
# extension (ogn-parser) that has no build for the Pi Zero W's ARMv6 CPU.
CLIENT_VERSION = "1.3.0"
CLIENT_WHEEL = "ogn_client-1.3.0-py3-none-any.whl"
CLIENT_SHA256 = "5107a81c2584452a7805310593fd38e6ed13d2d9a7fafb16189086fa773e1f1b"
INSTALL_RETRY_S = 3600.0

KEEP_S = 60.0          # forget an aircraft this long after its last beacon
PUBLISH_S = 3.0        # hand the main loop a new list this often (trails redraw on each)
SILENT_S = 60.0        # reconnect when the server sends nothing for this long
KEEPALIVE_S = 240.0
GROUND_KMH = 20.0      # slower than this counts as on the ground (OGN has no ground flag)
FETCH_FACTOR = 1.5     # same margin as the ADS-B feeds: aircraft about to enter show on the rim

# OGN aircraft type (from the beacon's id field) -> name.
TYPES = {
    0: "unknown", 1: "glider", 2: "tow plane", 3: "helicopter", 4: "skydiver",
    5: "drop plane", 6: "hang glider", 7: "paraglider", 8: "light aircraft",
    9: "jet / turboprop", 10: "unknown", 11: "balloon", 12: "airship", 13: "drone",
    14: "unknown", 15: "obstacle",
}
# What the settings page offers: (label, codes). Obstacles are never shown.
TYPE_CHOICES = [
    ("Gliders and motor gliders", (1,)),
    ("Tow planes", (2,)),
    ("Light aircraft (piston)", (8,)),
    ("Jets and turboprops", (9,)),
    ("Helicopters", (3,)),
    ("Hang gliders", (6,)),
    ("Paragliders", (7,)),
    ("Skydivers and drop planes", (4, 5)),
    ("Balloons and airships", (11, 12)),
    ("Drones", (13,)),
    ("Unknown type", (0, 10, 14)),
]
VALID_TYPES = sorted({c for _, codes in TYPE_CHOICES for c in codes})
DEFAULT_TYPES = [1, 2]
ADDRESS_TYPES = {1: "I", 2: "F", 3: "O"}     # beacon address type -> DDB device_type (0 = random)


# --- ogn-client, installed on demand ---------------------------------------------
def data_dir():
    if sys.platform != "win32" and os.access(SYSTEM_STATE_DIR, os.W_OK):
        return SYSTEM_STATE_DIR
    d = os.path.join(os.path.expanduser("~"), ".pizeroairradar")
    os.makedirs(d, exist_ok=True)
    return d


def lib_dir():
    return os.path.join(data_dir(), "pylib")


_parser = None
_parser_lock = threading.Lock()


def load_parser():
    """ogn.parser.parse, or None when ogn-client is not installed."""
    global _parser
    with _parser_lock:
        if _parser is None:
            lib = lib_dir()
            if os.path.isdir(lib) and lib not in sys.path:
                sys.path.append(lib)     # an ogn-client installed by hand comes first
            try:
                from ogn.parser import parse as ogn_parse
            except ImportError:
                return None
            _parser = ogn_parse
        return _parser


def client_version():
    if load_parser() is None:
        return None
    try:
        from importlib.metadata import version
        return version("ogn-client")
    except Exception:
        return "installed"


def install(timeout=60):
    """Download ogn-client from PyPI into lib_dir(). Raises on any failure."""
    ok = False
    try:
        meta_url = f"https://pypi.org/pypi/ogn-client/{CLIENT_VERSION}/json"
        req = urllib.request.Request(meta_url, headers={"User-Agent": f"PiZeroAirRadar/{__version__}"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            meta = json.load(r)
        url = next(u["url"] for u in meta["urls"] if u["filename"] == CLIENT_WHEEL)
        with urllib.request.urlopen(url, timeout=timeout) as r:
            data = r.read()
        if hashlib.sha256(data).hexdigest() != CLIENT_SHA256:
            raise RuntimeError("ogn-client download does not match its known hash")
        lib = lib_dir()
        tmp = lib + ".new"
        shutil.rmtree(tmp, ignore_errors=True)
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            for name in z.namelist():
                if name.startswith(("/", "\\")) or ".." in name.split("/"):
                    raise RuntimeError(f"unsafe path in wheel: {name}")
            z.extractall(tmp)
        shutil.rmtree(lib, ignore_errors=True)
        os.replace(tmp, lib)
        ok = True
        log.info("Installed ogn-client %s in %s", CLIENT_VERSION, lib)
    finally:
        API.record("PyPI", ok)
    return load_parser() is not None


# --- device database (privacy flags, registration, competition number) ---------
class DeviceDB:
    """The OGN DDB, cut down to what the radar uses, cached on disk for a day.
    lookup() -> (registration, competition number, model, tracked, identified) or None."""

    def __init__(self, path=None):
        self.path = path or os.path.join(data_dir(), "ogn-ddb.json")
        self.devices = {}
        self.loaded_at = 0.0     # time.time() of the download
        self.lock = threading.Lock()

    def load_cache(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
            self._set({k: tuple(v) for k, v in data["d"].items()}, float(data["t"]))
            log.info("OGN device database: %d devices from cache", len(self.devices))
        except (OSError, ValueError, KeyError, TypeError):
            pass

    def _set(self, devices, t):
        with self.lock:
            self.devices = devices
            self.loaded_at = t

    def age(self):
        return time.time() - self.loaded_at

    @staticmethod
    def compact(raw):
        out = {}
        for d in raw.get("devices", []):
            try:
                key = f"{d['device_type']}:{d['device_id'].upper()}"
                out[key] = (d.get("registration") or "", d.get("cn") or "", d.get("aircraft_model") or "",
                            d.get("tracked") == "Y", d.get("identified") == "Y")
            except (KeyError, AttributeError):
                continue
        return out

    def download(self, timeout=60):
        ok = False
        try:
            req = urllib.request.Request(DDB_URL, headers={"User-Agent": f"PiZeroAirRadar/{__version__}"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                devices = self.compact(json.load(r))
            if not devices:
                raise RuntimeError("empty device database")
            ok = True
        finally:
            API.record("OGN DDB", ok)
        now = time.time()
        self._set(devices, now)
        tmp = self.path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"t": now, "d": devices}, f, separators=(",", ":"))
            os.replace(tmp, self.path)
        except OSError as e:
            log.warning("Cannot save the OGN device database to %s: %s", self.path, e)
        log.info("OGN device database: %d devices downloaded", len(devices))

    def lookup(self, address_type, address):
        kind = ADDRESS_TYPES.get(address_type)
        if kind is None:
            return None
        with self.lock:
            return self.devices.get(f"{kind}:{address}")


def privacy(msg, ddb):
    """(show, ddb entry to name it by or None) for one parsed beacon."""
    if msg.get("no-tracking") or msg.get("stealth"):
        return False, None
    entry = ddb.lookup(msg.get("address_type"), msg.get("address", "").upper()) if ddb else None
    if entry is None:
        return True, None          # not in the DDB: may be shown, never named
    _, _, _, tracked, identified = entry
    if not tracked:
        return False, None
    return True, (entry if identified else None)


def to_row(msg, entry, received_at):
    """A parsed beacon as a readsb-style row, so traffic.parse() handles it."""
    address = msg["address"].upper()
    at = msg.get("address_type")
    speed = msg.get("ground_speed")
    alt = msg.get("altitude")
    climb = msg.get("climb_rate")
    reg, cn, model = (entry[0], entry[1], entry[2]) if entry else ("", "", "")
    kind = msg.get("aircraft_type") or 0
    row = {
        # ICAO addresses use the plain hex, so the same aircraft from ADS-B matches.
        "hex": address.lower() if at == 1 else f"{ADDRESS_TYPES.get(at, 'R').lower()}-{address.lower()}",
        "flight": cn, "r": reg, "desc": model or (tr(f"ogn_k_{kind}") if kind in TYPES else "").capitalize(),
        "lat": msg["latitude"], "lon": msg["longitude"],
        "alt_geom": None if alt is None else alt / FT_TO_M,
        "gs": None if speed is None else speed / KT_TO_KMH,
        "track": msg.get("track"),
        "baro_rate": None if climb is None else climb / FPM_TO_MS,
        "_src": "ogn", "_kind": kind, "_anon": entry is None,
        "_rx": received_at,
    }
    if speed is not None and speed < GROUND_KMH:
        row["alt_baro"] = "ground"
    return row


# --- the feed ----------------------------------------------------------------------
class OgnFeed(threading.Thread):
    """Reader thread for the OGN APRS stream (or a replay / demo of it).
    get() -> (version, [Aircraft]) like the ADS-B feeds."""

    def __init__(self, home, radius_km, types, record_path=None, replay_path=None, demo=0, ddb=None):
        super().__init__(daemon=True, name="ogn")
        self.home = home
        self.radius_km = min(radius_km, MAX_RANGE_KM)
        self.types = set(types)
        self.status = Status("OGN")
        self.state = "starting"          # shown on the settings page
        self.record = open(record_path, "a", encoding="utf-8") if record_path else None
        self.replay_path = replay_path
        self.demo = OgnDemo(home, radius_km, demo) if demo else None
        self.ddb = ddb if ddb is not None else (self.demo.ddb if self.demo else DeviceDB())
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._rows = {}                  # hex -> row
        self._aircraft = []
        self.version = 0
        self._filter_sent = None
        self.dropped = 0                 # beacons hidden for privacy (for tests and the log)
        self._parse_line = None

    def set_radius_km(self, km):
        self.radius_km = min(km, MAX_RANGE_KM)   # sent to the server as a new filter, no reconnect

    def set_types(self, types):
        self.types = set(types)

    def stop(self):
        self._stop.set()

    def get(self):
        with self._lock:
            return self.version, self._aircraft

    def count(self):
        with self._lock:
            return len(self._aircraft)

    # -- lines ------------------------------------------------------------------
    def handle(self, line, now=None):
        """One APRS line. Returns True when it added or moved an aircraft."""
        now = time.monotonic() if now is None else now
        if not line or line[0] == "#" or ">OGNSDR" in line[:20]:
            return False                 # server comments, receiver beacons
        try:
            msg = self._parse_line(line)
        except Exception:
            return False
        if not msg.get("aprs_type", "").startswith("position") or "address" not in msg:
            return False
        if msg.get("latitude") is None or msg.get("longitude") is None:
            return False
        kind = msg.get("aircraft_type") or 0
        if kind not in self.types:
            return False
        show, entry = privacy(msg, self.ddb)
        if not show:
            self.dropped += 1
            return False
        row = to_row(msg, entry, now)
        with self._lock:
            self._rows[row["hex"]] = row
        return True

    def publish(self, now=None):
        now = time.monotonic() if now is None else now
        with self._lock:
            for k in [k for k, r in self._rows.items() if now - r["_rx"] > KEEP_S]:
                del self._rows[k]
            rows = []
            for r in self._rows.values():
                if (r.get("_kind") or 0) in self.types:
                    rows.append(dict(r, seen_pos=now - r["_rx"]))
        aircraft = parse({"ac": rows}, self.home, now)
        with self._lock:
            self._aircraft = aircraft
            self.version += 1

    # -- thread -------------------------------------------------------------------
    def run(self):
        self._parse_line = load_parser()
        while self._parse_line is None and not self._stop.is_set():
            self.state = "installing ogn-client"
            self.status.error = "installing ogn-client"
            try:
                install()
                self._parse_line = load_parser()
            except Exception as e:
                log.warning("Cannot install ogn-client: %s", e)
                self.state = f"ogn-client not installed ({e}); retrying in 1 h"
                self.status.error = "ogn-client not installed"
                if self._stop.wait(INSTALL_RETRY_S):
                    return
        if self._stop.is_set():
            return
        self.status.error = ""
        if self.demo is None and self.replay_path is None:
            threading.Thread(target=self._ddb_loop, daemon=True, name="ogn-ddb").start()
        try:
            if self.demo is not None:
                self._run_demo()
            elif self.replay_path:
                self._run_replay()
            else:
                self._run_live()
        finally:
            if self.record:
                self.record.close()

    def _ddb_loop(self):
        self.ddb.load_cache()
        while not self._stop.is_set():
            if self.ddb.age() >= DDB_MAX_AGE_S:
                try:
                    self.ddb.download()
                except Exception as e:
                    log.warning("OGN device database download failed: %s", e)
                    if self._stop.wait(3600):
                        return
                    continue
            if self._stop.wait(max(60.0, DDB_MAX_AGE_S - self.ddb.age())):
                return

    def _filter(self):
        km = max(1, math.ceil(self.radius_km * FETCH_FACTOR))
        return f"r/{self.home.lat:.4f}/{self.home.lon:.4f}/{km}"

    def _run_live(self):
        backoff = 5.0
        while not self._stop.is_set():
            self.state = f"connecting to {APRS_HOST}"
            try:
                self._session()
                backoff = 5.0
            except (OSError, ConnectionError) as e:
                self.status.error = str(e)[:80]
                log.warning("OGN: %s; reconnecting in %.0f s", e, backoff)
            if self._stop.is_set():
                return
            self.state = f"disconnected, retrying in {backoff:.0f} s"
            if self._stop.wait(backoff):
                return
            backoff = min(300.0, backoff * 2)

    def _session(self):
        ok = False
        try:
            sock = socket.create_connection((APRS_HOST, APRS_PORT), timeout=15)
            ok = True
        finally:
            API.record("OGN", ok)
        try:
            sock.settimeout(1.0)
            flt = self._filter()
            sock.sendall(f"user N0CALL pass -1 vers PiZeroAirRadar {__version__} filter {flt}\n".encode())
            self._filter_sent = flt
            log.info("OGN: connected to %s, filter %s", APRS_HOST, flt)
            self.state = "connected"
            buf = b""
            last_rx = last_tx = next_pub = time.monotonic()
            while not self._stop.is_set():
                now = time.monotonic()
                try:
                    chunk = sock.recv(8192)
                    if not chunk:
                        raise ConnectionError("server closed the connection")
                    last_rx = now
                    buf += chunk
                    *lines, buf = buf.split(b"\n")
                    for raw in lines:
                        line = raw.decode("utf-8", "replace").strip()
                        if self.record and line:
                            self.record.write(f"{time.time():.2f}\t{line}\n")
                        self.handle(line, now)
                    self.status.last_ok = now
                    self.status.error = ""
                except socket.timeout:
                    pass
                if now - last_rx > SILENT_S:
                    raise ConnectionError(f"no data from OGN for {SILENT_S:.0f} s")
                flt = self._filter()
                if flt != self._filter_sent:
                    sock.sendall(f"#filter {flt}\n".encode())
                    self._filter_sent = flt
                    last_tx = now
                    log.info("OGN: filter %s", flt)
                if now - last_tx > KEEPALIVE_S:
                    sock.sendall(b"#keepalive\n")
                    last_tx = now
                if now >= next_pub:
                    next_pub = now + PUBLISH_S
                    self.publish(now)
                    if self.record:
                        self.record.flush()
        finally:
            sock.close()

    def _run_replay(self):
        """Lines saved with --ogn-record (time TAB line), in real time, looped."""
        with open(self.replay_path, encoding="utf-8") as f:
            frames = []
            for raw in f:
                t, _, line = raw.rstrip("\n").partition("\t")
                try:
                    frames.append((float(t), line))
                except ValueError:
                    frames.append((frames[-1][0] if frames else 0.0, raw.strip()))
        if not frames:
            self.state = "replay file is empty"
            return
        self.state = f"replaying {os.path.basename(self.replay_path)}"
        while not self._stop.is_set():
            start, t0 = time.monotonic(), frames[0][0]
            next_pub = start
            for t, line in frames:
                delay = (t - t0) - (time.monotonic() - start)
                if delay > 0 and self._stop.wait(delay):
                    return
                now = time.monotonic()
                self.handle(line, now)
                self.status.last_ok = now
                if now >= next_pub:
                    next_pub = now + PUBLISH_S
                    self.publish(now)

    def _run_demo(self):
        self.state = f"demo, {self.demo.n} aircraft"
        while not self._stop.is_set():
            now = time.monotonic()
            for line in self.demo.lines(now):
                self.handle(line, now)
            self.status.last_ok = now
            self.publish(now)
            if self._stop.wait(PUBLISH_S):
                return


class MergedFeed:
    """An ADS-B feed plus the OGN feed, used by the main loop like one feed.
    An OGN aircraft with an ICAO address that ADS-B also reports is the same
    aircraft (FLARM and a transponder): it is shown once, from ADS-B."""

    def __init__(self, main, ogn):
        self.main = main
        self.ogn = ogn
        self.status = main.status
        self._key = None
        self._merged = []

    def start(self):
        self.main.start()
        self.ogn.start()

    def stop(self):
        self.main.stop()
        self.ogn.stop()

    def set_radius_km(self, km):
        self.main.set_radius_km(km)
        self.ogn.set_radius_km(km)

    def get(self):
        v1, a1 = self.main.get()
        v2, a2 = self.ogn.get()
        key = (v1, v2)
        if key != self._key:
            seen = {a.hex for a in a1}
            self._merged = a1 + [a for a in a2 if a.hex not in seen]
            self._key = key
        return key, self._merged


# --- synthetic OGN traffic (winter testing) ------------------------------------------
class OgnDemo:
    """Gliders circling in thermals around home, as real APRS lines, so the demo
    goes through the same parser, type filter and privacy rules as live data.
    Every fourth glider sets the no-tracking bit: it must never show."""

    def __init__(self, home, radius_km, n, seed=2):
        self.home = home
        self.n = n
        rng = self.rng = random.Random(seed)
        self.ddb = DeviceDB(path=os.devnull)
        self.planes = []
        thermals = [(rng.uniform(-0.6, 0.6) * radius_km, rng.uniform(-0.6, 0.6) * radius_km) for _ in range(3)]
        for i in range(n):
            addr = f"DE{0xA000 + i:04X}"
            kind = 2 if i % 7 == 6 else (7 if i % 9 == 8 else 1)      # a tow plane, a paraglider
            tx, ty = thermals[i % len(thermals)]
            self.planes.append({
                "addr": addr, "kind": kind, "notrack": i % 4 == 3,
                "cx": tx + rng.uniform(-0.3, 0.3), "cy": ty + rng.uniform(-0.3, 0.3),
                "r": rng.uniform(0.08, 0.15), "phase": rng.uniform(0, 2 * math.pi),
                "dir": rng.choice((-1, 1)), "alt": rng.uniform(600, 1800), "climb": rng.uniform(-0.5, 3.0),
                "ang": math.radians(60 + 40 * (i % 3)),
                "kmh": 160.0 if kind == 2 else (35.0 if kind == 7 else rng.uniform(80, 100)),
            })
            if i % 3 != 2:     # two in three are in the (fake) DDB with a name; some ask not to be identified
                self.ddb.devices[f"F:{addr}"] = (f"PH-{1000 + i}", f"D{i + 1}", "LS-4" if kind == 1 else "Robin DR400",
                                                 True, i % 5 != 4)
        self.t0 = time.monotonic()

    def lines(self, now):
        dt = now - self.t0
        out = []
        for p in self.planes:
            if p["kind"] == 2:     # tow plane: straight across
                ang = p["ang"]
                d = (dt * p["kmh"] / 3600.0) % 20.0 - 10.0
                x, y = d * math.sin(ang), d * math.cos(ang)
                track = math.degrees(ang) % 360
                climb = 2.5
            else:
                w = p["dir"] * p["kmh"] / 3600.0 / p["r"]               # rad/s on the circle
                a = p["phase"] + w * dt
                x, y = p["cx"] + p["r"] * math.cos(a), p["cy"] + p["r"] * math.sin(a)
                # moving along the circle: direction of the derivative
                track = (math.degrees(math.atan2(-math.sin(a) * w, math.cos(a) * w))) % 360
                climb = p["climb"]
            alt = p["alt"] + climb * (dt % 600)
            lat, lon = self.home.to_latlon(x, y)
            out.append(aprs_line(p["addr"], p["kind"], lat, lon, track, p["kmh"], alt, climb,
                                 notrack=p["notrack"]))
        return out


def aprs_line(addr, kind, lat, lon, track, kmh, alt_m, climb_ms, notrack=False, stealth=False, address_type=2):
    """An OGN FLARM position beacon as the APRS servers send it."""
    def dm(v, deg_w, pos, neg):
        a = abs(v)
        d = int(a)
        m = (a - d) * 60
        return f"{d:0{deg_w}d}{m:05.2f}{pos if v >= 0 else neg}"
    details = (stealth << 7) | (notrack << 6) | ((kind & 15) << 2) | address_type
    hhmmss = time.strftime("%H%M%S", time.gmtime())
    alt_ft = max(0, round(alt_m / FT_TO_M))
    return (f"FLR{addr}>OGFLR,qAS,Demo:/{hhmmss}h{dm(lat, 2, 'N', 'S')}/{dm(lon, 3, 'E', 'W')}'"
            f"{round(track) % 360:03d}/{round(kmh / KT_TO_KMH):03d}/A={alt_ft:06d} "
            f"!W00! id{details:02X}{addr} {round(climb_ms / FPM_TO_MS):+04d}fpm +0.0rot 10.0dB 0e +0.0kHz")


def main(argv=None):
    import argparse
    p = argparse.ArgumentParser(prog="airradar.ogn", description="OGN support for the radar.")
    p.add_argument("--install", action="store_true", help=f"download ogn-client {CLIENT_VERSION} from PyPI")
    p.add_argument("--check", action="store_true", help="show whether ogn-client is installed")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    if args.install:
        install()
    v = client_version()
    print(f"ogn-client: {v or 'not installed'} (folder {lib_dir()})")
    return 0 if v or not args.install else 1


if __name__ == "__main__":
    sys.exit(main())
