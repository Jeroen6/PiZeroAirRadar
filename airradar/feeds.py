"""Aircraft data sources. Each feed runs in a background thread and hands the
main loop parsed Aircraft lists through get().

LiveFeed   online ADS-B API (adsb.fi, adsb.lol, airplanes.live) with fallback
ReplayFeed a saved API response (.json) or a recording made with --record (.jsonl)
DemoFeed   synthetic traffic, for testing and frame-rate measurements
"""
import gzip
import http.client
import json
import logging
import math
import random
import threading
import time
from collections import Counter, deque

from . import __version__
from .traffic import parse

log = logging.getLogger(__name__)

SOURCES = {
    # name: (label shown on screen, host, path template; radius in nautical miles)
    "adsbfi": ("adsb.fi", "opendata.adsb.fi", "/api/v3/lat/{lat:.4f}/lon/{lon:.4f}/dist/{nm}"),
    "adsblol": ("adsb.lol", "api.adsb.lol", "/v2/point/{lat:.4f}/{lon:.4f}/{nm}"),
    "airplaneslive": ("airplanes.live", "api.airplanes.live", "/v2/point/{lat:.4f}/{lon:.4f}/{nm}"),
}
USER_AGENT = f"PiZeroAirRadar/{__version__} (personal hobby display)"
PRIMARY_RETRY_S = 120.0
# adsb.fi allows 1 request/s on its public endpoints; never go faster than this
# between any two requests, whatever the settings.
MIN_GAP_S = 1.1
# Fetch a bit beyond the outer ring so aircraft about to enter show on the rim.
FETCH_FACTOR = 1.5
KM_PER_NM = 1.852


class ApiCounter:
    """Every request to an online API, counted for the whole process (it
    survives feed restarts when settings change), and the pacing between them."""

    def __init__(self):
        self.lock = threading.Lock()
        self.recent = deque()          # monotonic times of requests in the last hour
        self.by_source = Counter()
        self.errors = 0
        self.total = 0
        self.last = None               # monotonic time of the last request
        self.last_cycle = None         # ... and of the last scheduled poll

    def record(self, label, ok):
        now = time.monotonic()
        with self.lock:
            self.total += 1
            self.by_source[label] += 1
            if not ok:
                self.errors += 1
            self.recent.append(now)
            self.last = now

    def last_hour(self, now=None):
        now = time.monotonic() if now is None else now
        with self.lock:
            while self.recent and now - self.recent[0] > 3600:
                self.recent.popleft()
            return len(self.recent)

    def summary(self):
        n = self.last_hour()
        with self.lock:
            per = ", ".join(f"{k} {v}" for k, v in self.by_source.most_common())
            return {"last_hour": n, "total": self.total, "errors": self.errors, "by_source": per}


API = ApiCounter()


class Status:
    def __init__(self, label):
        self.label = label          # data credit shown on screen
        self.last_ok = None         # time.monotonic() of the last good poll
        self.error = ""
        self.started = time.monotonic()

    def age(self, now):
        return None if self.last_ok is None else now - self.last_ok


class _Feed(threading.Thread):
    def __init__(self, home, radius_km, label):
        super().__init__(daemon=True)
        self.home = home
        self.radius_km = radius_km
        self.status = Status(label)
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._aircraft = []
        self.version = 0

    def set_radius_km(self, km):
        # Used from the next scheduled poll: changing the range never causes
        # an extra API request.
        self.radius_km = km

    def stop(self):
        self._stop.set()
        self._wake.set()

    def get(self):
        with self._lock:
            return self.version, self._aircraft

    def _publish(self, response, received_at, label=None):
        aircraft = parse(response, self.home, received_at)
        with self._lock:
            self._aircraft = aircraft
            self.version += 1
            self.status.last_ok = received_at
            self.status.error = ""
            if label:
                self.status.label = label

    def _fail(self, message):
        with self._lock:
            self.status.error = message

    def _sleep(self, seconds):
        self._wake.wait(seconds)
        self._wake.clear()
        return not self._stop.is_set()


class _Http:
    """One kept-alive HTTPS connection per host: a new TLS handshake every
    5 s costs a single-core Pi Zero noticeable CPU."""

    def __init__(self, host, label):
        self.host = host
        self.label = label
        self.conn = None

    def get_json(self, path):
        ok = False
        try:
            data = self._get_json(path)
            ok = True
            return data
        finally:
            API.record(self.label, ok)

    def _get_json(self, path):
        for attempt in (1, 2):
            if self.conn is None:
                self.conn = http.client.HTTPSConnection(self.host, timeout=10)
            try:
                self.conn.request("GET", path, headers={
                    "User-Agent": USER_AGENT,
                    "Accept": "application/json",
                    "Accept-Encoding": "gzip",
                })
                resp = self.conn.getresponse()
                body = resp.read()
            except (OSError, http.client.HTTPException):
                self.close()
                if attempt == 2:
                    raise
                continue  # stale keep-alive connection: retry once on a fresh one
            if resp.getheader("Content-Encoding") == "gzip":
                body = gzip.decompress(body)
            if resp.status != 200:
                snippet = body[:80].decode("utf-8", "replace").strip()
                raise RuntimeError(f"HTTP {resp.status} {snippet}")
            if resp.getheader("Connection", "").lower() == "close":
                self.close()
            return json.loads(body)

    def close(self):
        if self.conn is not None:
            self.conn.close()
            self.conn = None


class LiveFeed(_Feed):
    def __init__(self, home, radius_km, cfg, record_path=None):
        order = []
        for name in (cfg["source"], cfg["fallback_source"]):
            if name in SOURCES and name not in order:
                order.append(name)
            elif name and name not in SOURCES:
                log.error("Unknown source %r; choose from %s", name, ", ".join(SOURCES))
        if not order:
            order = ["adsbfi"]
        super().__init__(home, radius_km, SOURCES[order[0]][0])
        self.order = order
        self.poll_s = cfg["poll_seconds"]
        self.http = {name: _Http(SOURCES[name][1], SOURCES[name][0]) for name in order}
        self.primary_failed_at = None
        self.record = open(record_path, "a", encoding="utf-8") if record_path else None

    def _try_order(self):
        primary_down = (self.primary_failed_at is not None
                        and time.monotonic() - self.primary_failed_at < PRIMARY_RETRY_S)
        return self.order[1:] + self.order[:1] if primary_down and len(self.order) > 1 else self.order

    def _wait_until(self, t):
        delay = t - time.monotonic()
        return delay <= 0 or self._sleep(delay)

    def run(self):
        while not self._stop.is_set():
            # Keep the poll interval even across feed restarts (new settings).
            if API.last_cycle is not None and not self._wait_until(API.last_cycle + self.poll_s):
                break
            started = API.last_cycle = time.monotonic()
            nm = max(1, math.ceil(self.radius_km * FETCH_FACTOR / KM_PER_NM))
            errors = []
            for name in self._try_order():
                if API.last is not None and not self._wait_until(API.last + MIN_GAP_S):
                    return
                label, _, template = SOURCES[name]
                path = template.format(lat=self.home.lat, lon=self.home.lon, nm=nm)
                try:
                    data = self.http[name].get_json(path)
                except Exception as e:  # network, HTTP, JSON: all mean "try the next one"
                    errors.append(f"{label}: {e}")
                    if name == self.order[0]:
                        self.primary_failed_at = time.monotonic()
                    continue
                if name == self.order[0]:
                    self.primary_failed_at = None
                self._publish(data, time.monotonic(), label)
                if self.record:
                    self.record.write(json.dumps({"t": time.time(), "data": data}) + "\n")
                    self.record.flush()
                break
            if errors:
                log.warning("Fetch failed: %s", "; ".join(errors))
                if len(errors) == len(self.order):
                    self._fail(errors[0])
            if not self._sleep(max(0.5, self.poll_s - (time.monotonic() - started))):
                break


class ReplayFeed(_Feed):
    def __init__(self, home, radius_km, path):
        super().__init__(home, radius_km, "replay")
        with open(path, encoding="utf-8") as f:
            text = f.read()
        if path.endswith(".jsonl"):
            self.frames = [json.loads(line) for line in text.splitlines() if line.strip()]
        else:
            self.frames = [{"t": 0, "data": json.loads(text)}]

    def run(self):
        while not self._stop.is_set():
            if len(self.frames) == 1:
                # One snapshot: re-anchor it every minute so the traffic stays in view.
                self._publish(self.frames[0]["data"], time.monotonic())
                if not self._sleep(60):
                    return
                continue
            t_first = self.frames[0]["t"]
            start = time.monotonic()
            for fr in self.frames:
                delay = (fr["t"] - t_first) - (time.monotonic() - start)
                if delay > 0 and not self._sleep(delay):
                    return
                self._publish(fr["data"], time.monotonic())


class DemoFeed(_Feed):
    """Random traffic: n aircraft crossing the radar at airliner speeds."""

    TYPES = ["B738", "A320", "A20N", "E295", "B77W", "A388", "DH8D", "C172", "B744", "A359"]
    AIRLINES = ["KLM", "TRA", "EZY", "RYR", "DLH", "BAW", "AFR", "UAE", "KLC", "TFL"]

    def __init__(self, home, radius_km, count, poll_s=5.0, seed=1):
        super().__init__(home, radius_km, "demo")
        self.rng = random.Random(seed)
        self.poll_s = poll_s
        self.spawned = 0
        self.planes = [self._spawn(i, anywhere=True) for i in range(count)]
        self.t = time.monotonic()

    def _spawn(self, i, anywhere=False):
        rng, r = self.rng, self.radius_km
        if anywhere:
            d, b = r * 1.2 * math.sqrt(rng.random()), rng.uniform(0, 2 * math.pi)
            x, y = d * math.sin(b), d * math.cos(b)
            track = rng.uniform(0, 360)
        else:  # enter from the edge, heading roughly across
            b = rng.uniform(0, 2 * math.pi)
            x, y = r * 1.4 * math.sin(b), r * 1.4 * math.cos(b)
            track = (math.degrees(b) + 180 + rng.uniform(-40, 40)) % 360
        speed = rng.uniform(220, 880)
        self.spawned += 1
        return {
            "hex": f"{0x480000 + self.spawned * 7919 % 0xFFFF:06x}",
            "flight": f"{rng.choice(self.AIRLINES)}{rng.randint(10, 9999)}",
            "r": f"PH-{''.join(rng.choice('ABCDEFGHKLMNPRSTVWXYZ') for _ in range(3))}",
            "t": rng.choice(self.TYPES),
            "alt": rng.randrange(300, 12000, 25),
            "rate": rng.choice([0, 0, 0, -800, 1200, 2000, -1500]),
            "x": x, "y": y, "track": track, "gs": speed / 1.852,
        }

    def run(self):
        while not self._stop.is_set():
            now = time.monotonic()
            dt, self.t = now - self.t, now
            rows = []
            for i, p in enumerate(self.planes):
                v = p["gs"] * 1.852 / 3600.0
                p["x"] += v * dt * math.sin(math.radians(p["track"]))
                p["y"] += v * dt * math.cos(math.radians(p["track"]))
                if math.hypot(p["x"], p["y"]) > self.radius_km * 1.5:
                    p = self.planes[i] = self._spawn(i)
                lat, lon = self.home.to_latlon(p["x"], p["y"])
                rows.append({"hex": p["hex"], "flight": p["flight"], "r": p["r"], "t": p["t"],
                             "alt_baro": p["alt"], "gs": p["gs"], "track": p["track"],
                             "baro_rate": p["rate"], "squawk": "1000",
                             "lat": lat, "lon": lon, "seen_pos": 0.0})
            self._publish({"ac": rows}, now)
            if not self._sleep(self.poll_s):
                return
