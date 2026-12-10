"""Aircraft model: parse readsb-style JSON, place aircraft on a local km grid
around home, and dead-reckon them between polls."""
import math
from collections import deque

EARTH_KM = 6371.0
KT_TO_KMH = 1.852
FT_TO_M = 0.3048
FPM_TO_MS = 0.3048 / 60.0
MAX_EXTRAPOLATE_S = 60.0


class Home:
    def __init__(self, lat, lon):
        self.lat = lat
        self.lon = lon
        self._kx = math.radians(1.0) * EARTH_KM * math.cos(math.radians(lat))
        self._ky = math.radians(1.0) * EARTH_KM

    def to_xy(self, lat, lon):
        """Degrees to km east/north of home (good to well under 1% within 100 km)."""
        dlon = (lon - self.lon + 180.0) % 360.0 - 180.0
        return dlon * self._kx, (lat - self.lat) * self._ky

    def to_latlon(self, x, y):
        return self.lat + y / self._ky, self.lon + x / self._kx


class Aircraft:
    __slots__ = ("hex", "callsign", "reg", "type", "desc", "alt_m", "ground",
                 "speed_kmh", "track", "vrate_ms", "squawk", "x0", "y0", "vx", "vy",
                 "t_pos", "x", "y", "dist", "bearing", "src", "kind", "anon")

    def label(self):
        if self.anon:
            return ""    # OGN aircraft whose owner chose not to be identified
        return self.callsign or self.reg or self.hex.upper()

    def update(self, now):
        dt = min(max(now - self.t_pos, 0.0), MAX_EXTRAPOLATE_S)
        self.x = self.x0 + self.vx * dt
        self.y = self.y0 + self.vy * dt
        self.dist = math.hypot(self.x, self.y)
        self.bearing = math.degrees(math.atan2(self.x, self.y)) % 360.0


class Trails:
    """Recent positions of each aircraft, taken from the regular polls only
    (no extra API requests). Changes version when a new point is added."""

    def __init__(self, keep_s=120.0, max_points=60):
        self.keep_s = keep_s
        self.max_points = max_points
        self.points = {}   # hex -> deque of (t, x, y)
        self.version = 0

    def clear(self):
        self.points.clear()
        self.version += 1

    def update(self, aircraft):
        seen = set()
        for a in aircraft:
            seen.add(a.hex)
            dq = self.points.get(a.hex)
            if dq is None:
                dq = self.points[a.hex] = deque(maxlen=self.max_points)
            if dq:
                t, x, y = dq[-1]
                jump = math.hypot(a.x0 - x, a.y0 - y)
                if jump > 2.0 + 0.4 * max(0.0, a.t_pos - t):   # faster than any airliner: bad data
                    dq.clear()
            if not dq or (a.t_pos > dq[-1][0] and abs(dq[-1][1] - a.x0) + abs(dq[-1][2] - a.y0) > 0.03):
                dq.append((a.t_pos, a.x0, a.y0))
            while dq and a.t_pos - dq[0][0] > self.keep_s:
                dq.popleft()
        for h in [h for h in self.points if h not in seen]:
            del self.points[h]
        self.version += 1


def _num(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def parse(response, home, received_at):
    """readsb JSON ({"ac": [...]} or {"aircraft": [...]}) to a list of Aircraft.

    received_at is a time.monotonic() value; each position is aged by seen_pos.
    """
    rows = response.get("ac")
    if rows is None:
        rows = response.get("aircraft") or []
    out = []
    for r in rows:
        lat, lon = _num(r.get("lat")), _num(r.get("lon"))
        if lat is None or lon is None:
            continue
        a = Aircraft()
        a.hex = str(r.get("hex", "")).lstrip("~")
        a.callsign = str(r.get("flight") or "").strip()
        a.reg = str(r.get("r") or "").strip()
        a.type = str(r.get("t") or "").strip()
        a.desc = str(r.get("desc") or "").strip()
        a.ground = r.get("alt_baro") == "ground"
        # GNSS altitude when known: alt_baro is pressure altitude (1013 hPa), which
        # near the ground can be off by hundreds of metres, even below zero.
        alt = _num(r.get("alt_geom"))
        if alt is None:
            alt = _num(r.get("alt_baro"))
        a.alt_m = None if alt is None else alt * FT_TO_M
        gs = _num(r.get("gs"))
        a.speed_kmh = None if gs is None else gs * KT_TO_KMH
        track = _num(r.get("track"))
        if track is None:
            track = _num(r.get("true_heading"))
        a.track = track
        rate = _num(r.get("baro_rate"))
        if rate is None:
            rate = _num(r.get("geom_rate"))
        a.vrate_ms = None if rate is None else rate * FPM_TO_MS
        a.squawk = str(r.get("squawk") or "")
        a.src = r.get("_src") or "adsb"
        a.kind = r.get("_kind")          # OGN aircraft type (1 = glider), None for ADS-B
        a.anon = bool(r.get("_anon"))
        a.x0, a.y0 = home.to_xy(lat, lon)
        if a.speed_kmh and track is not None and not a.ground:
            v = a.speed_kmh / 3600.0
            a.vx = v * math.sin(math.radians(track))
            a.vy = v * math.cos(math.radians(track))
        else:
            a.vx = a.vy = 0.0
        a.t_pos = received_at - (_num(r.get("seen_pos")) or 0.0)
        a.update(received_at)
        out.append(a)
    return out
