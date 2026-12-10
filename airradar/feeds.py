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
import os
import random
import threading
import time
from collections import Counter, deque

from . import __version__
from .config import MAX_RANGE_KM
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
# adsb.fi and adsb.lol refuse a radius over 250 NM (HTTP 400 / 403); ranges
# above about 300 km ask for that much and are cut to it.
MAX_NM = 250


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


class DailyBudget:
    """Per-source daily request limits, kept across restarts.

    adsb.lol allows 500 requests a day per IP without a key, 1,000 with a free
    key (more for feeders); over that it answers 429 with Retry-After. We use
    at most 90% of it: a burst at the normal poll rate covers a short outage
    of the main source, after that requests are spread evenly over the day
    (a token bucket), and never more than that in any 24 hours.
    """

    RESERVE = 0.9      # use at most this part of the daily limit
    DAY = 86400.0

    def __init__(self):
        self.lock = threading.Lock()
        self.limits = {}       # source -> requests per day
        self.state = {}        # source -> {"times": [...], "tokens": float, "t": float, "blocked": float}
        self.path = None
        self.saved_at = 0.0
        self.dirty = False

    def load(self, path):
        self.path = path
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            with self.lock:
                self.state = {k: v for k, v in data.items() if isinstance(v, dict)}
        except (OSError, ValueError):
            pass

    def save(self, force=False):
        now = time.time()
        with self.lock:
            if not self.path or not self.dirty or (not force and now - self.saved_at < 60):
                return
            data = json.dumps(self.state)
            self.dirty = False
            self.saved_at = now
        try:
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(data)
            os.replace(tmp, self.path)
        except OSError as e:
            log.warning("Cannot save API budget to %s: %s", self.path, e)

    def set_limit(self, source, per_day):
        with self.lock:
            if per_day:
                self.limits[source] = int(per_day)
            else:
                self.limits.pop(source, None)

    def _st(self, source, now):
        st = self.state.setdefault(source, {"times": [], "tokens": None, "t": now, "blocked": 0.0})
        st["times"] = [t for t in st["times"] if now - t < self.DAY]
        cap = self._cap(source)
        burst = self._burst(cap)
        if st.get("tokens") is None:
            st["tokens"] = float(burst)
        st["tokens"] = min(float(burst), st["tokens"] + max(0.0, now - st.get("t", now)) * cap / self.DAY)
        st["t"] = now
        return st, cap

    def _cap(self, source):
        return max(1, int(self.limits[source] * self.RESERVE))

    @staticmethod
    def _burst(cap):
        return max(1, min(60, cap // 8))

    def wait(self, source, now=None):
        """Seconds until the next request to source is allowed; 0 = now."""
        now = time.time() if now is None else now
        with self.lock:
            if source not in self.limits:
                return 0.0
            st, cap = self._st(source, now)
            waits = [st.get("blocked", 0.0) - now]
            if len(st["times"]) >= cap:
                waits.append(st["times"][len(st["times"]) - cap] + self.DAY - now)
            if st["tokens"] < 1:
                waits.append((1 - st["tokens"]) * self.DAY / cap)
            return max(0.0, *waits)

    def record(self, source, now=None, retry_after=None):
        now = time.time() if now is None else now
        with self.lock:
            if source not in self.limits:
                return
            st, _ = self._st(source, now)
            st["times"].append(now)
            st["tokens"] -= 1
            if retry_after:
                st["blocked"] = now + retry_after
            self.dirty = True

    def used(self, source, now=None):
        """(requests in the last 24 h, our cap, the source's limit) or None without a limit."""
        now = time.time() if now is None else now
        with self.lock:
            if source not in self.limits:
                return None
            st, cap = self._st(source, now)
            return len(st["times"]), cap, self.limits[source]


BUDGET = DailyBudget()
ADSBLOL_FREE_PER_DAY = 500      # per IP, no key
ADSBLOL_KEY_PER_DAY = 1000      # free "adhoc" key; feeders get more: set adsblol_daily_limit


def adsblol_limit(cfg):
    if cfg.get("adsblol_daily_limit"):
        return int(cfg["adsblol_daily_limit"])
    return ADSBLOL_KEY_PER_DAY if cfg.get("adsblol_api_key") else ADSBLOL_FREE_PER_DAY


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
        self.radius_km = min(radius_km, MAX_RANGE_KM)
        self.status = Status(label)
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._aircraft = []
        self.version = 0

    def set_radius_km(self, km):
        # Used from the next scheduled poll: changing the range never causes
        # an extra API request.
        self.radius_km = min(km, MAX_RANGE_KM)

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

    def __init__(self, host, label, source=None, headers=None):
        self.host = host
        self.label = label
        self.source = source
        self.headers = headers or {}
        self.conn = None

    def get_json(self, path):
        ok = False
        self.retry_after = None
        try:
            data = self._get_json(path)
            ok = True
            return data
        finally:
            API.record(self.label, ok)
            if self.source:
                BUDGET.record(self.source, retry_after=self.retry_after)

    def _get_json(self, path):
        for attempt in (1, 2):
            if self.conn is None:
                self.conn = http.client.HTTPSConnection(self.host, timeout=10)
            try:
                self.conn.request("GET", path, headers={
                    "User-Agent": USER_AGENT,
                    "Accept": "application/json",
                    "Accept-Encoding": "gzip",
                    **self.headers,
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
            if resp.status == 429:
                try:
                    self.retry_after = min(86400.0, float(resp.getheader("Retry-After") or 600))
                except ValueError:
                    self.retry_after = 600.0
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
        key = cfg.get("adsblol_api_key") or ""
        self.http = {name: _Http(SOURCES[name][1], SOURCES[name][0], name,
                                 {"x-api-key": key} if name == "adsblol" and key else None)
                     for name in order}
        BUDGET.set_limit("adsblol", adsblol_limit(cfg))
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
            nm = min(MAX_NM, max(1, math.ceil(self.radius_km * FETCH_FACTOR / KM_PER_NM)))
            errors = []
            skipped = []    # sources left out to save their daily budget
            got = False
            for name in self._try_order():
                if API.last is not None and not self._wait_until(API.last + MIN_GAP_S):
                    BUDGET.save(force=True)
                    return
                label, _, template = SOURCES[name]
                wait = BUDGET.wait(name)
                if wait > 0:   # saving the daily budget: not even a request
                    n, cap, _ = BUDGET.used(name)
                    skipped.append(f"{label}: saving daily budget ({n}/{cap} used), next in {fmt_wait(wait)}")
                    continue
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
                got = True
                break
            if errors:
                log.warning("Fetch failed: %s", "; ".join(errors + skipped))
            if not got and (errors or skipped):
                self._fail((errors + skipped)[0] if errors else skipped[0])
            BUDGET.save()
            if not self._sleep(max(0.5, self.poll_s - (time.monotonic() - started))):
                break
        BUDGET.save(force=True)


def fmt_wait(s):
    return f"{int(s)} s" if s < 120 else (f"{int(s // 60)} min" if s < 7200 else f"{s / 3600:.1f} h")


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
