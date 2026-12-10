"""Christmas Eve easter egg: on 24 December, from sunset until midnight (local
time of the Pi), a sleigh with callsign SANTA now and then flies through the
radar: in from the edge, across past home on a gentle curve, out the other side,
then a few minutes away. It behaves like any aircraft: label, speed vector,
trail, and tapping it opens its details.

No network and no extra requests: the path is a formula, the times come from a
sunset calculation for the home position. Turn it off with "santa": false.
"""
import datetime as dt
import math
import random

from .traffic import Aircraft

ALT_M = 1225             # 12-25
CHECK_EVERY_S = 30.0
NO_SUNSET_START_H = 21   # midnight sun (far south): start at 21:00
GAP_S = (240.0, 600.0)   # time between visits, random in this range
FORCED_GAP_S = (20.0, 40.0)   # --santa: come back soon, for testing
CROSS_S = 90.0           # aim to cross the radar in about this long...
SPEED_KMS = (0.2, 0.38)  # ...within these speeds (720 to 1370 km/h; trails drop faster jumps)
START = 1.6              # start and end this many ranges from home (past the rim dots)


def sunset_utc(year, month, day, lat, lon):
    """Sunset (sun 0.833 deg below the horizon) for that calendar date at that
    place, as an aware UTC datetime. NOAA's short formula, good to a minute or
    two. Returns "night" when the sun stays down all day, "day" when it stays up."""
    doy = dt.date(year, month, day).timetuple().tm_yday
    g = 2 * math.pi / 365 * (doy - 1)
    eqtime = 229.18 * (0.000075 + 0.001868 * math.cos(g) - 0.032077 * math.sin(g)
                       - 0.014615 * math.cos(2 * g) - 0.040849 * math.sin(2 * g))
    decl = (0.006918 - 0.399912 * math.cos(g) + 0.070257 * math.sin(g) - 0.006758 * math.cos(2 * g)
            + 0.000907 * math.sin(2 * g) - 0.002697 * math.cos(3 * g) + 0.00148 * math.sin(3 * g))
    phi = math.radians(lat)
    c = (math.cos(math.radians(90.833)) / (math.cos(phi) * math.cos(decl))
         - math.tan(phi) * math.tan(decl))
    if c > 1:
        return "night"
    if c < -1:
        return "day"
    ha = math.degrees(math.acos(c))
    minutes = 720 - 4 * (lon - ha) - eqtime
    return dt.datetime(year, month, day, tzinfo=dt.timezone.utc) + dt.timedelta(minutes=minutes)


def window(lat, lon, now=None):
    """(start, end) of tonight's flight as aware datetimes, or None when today is
    not 24 December (local time). End is local midnight."""
    now = now or dt.datetime.now().astimezone()
    if (now.month, now.day) != (12, 24):
        return None
    tz = now.tzinfo
    midnight = dt.datetime(now.year, 12, 25, tzinfo=tz)
    s = sunset_utc(now.year, 12, 24, lat, lon)
    if s == "night":
        start = dt.datetime(now.year, 12, 24, tzinfo=tz)
    elif s == "day":
        start = dt.datetime(now.year, 12, 24, NO_SUNSET_START_H, tzinfo=tz)
    else:
        start = s.astimezone(tz)
    return start, midnight


class Santa(Aircraft):
    """One pass: a straight line past home with a gentle bend, in km, fixed when
    the pass starts (a range change mid-pass does not move him, like real traffic)."""

    __slots__ = ("t0", "half_km", "speed_kms", "heading", "offset_km", "bend_km", "done")
    santa = True   # the renderer draws a sleigh for this one

    def __init__(self, range_km, now, rng=random):
        self.hex = "santa"
        self.callsign = "SANTA"
        self.reg = ""
        self.type = ""
        self.desc = "Sleigh, 9 reindeer"
        self.alt_m = ALT_M
        self.ground = False
        self.vrate_ms = 0.0
        self.squawk = ""
        self.src = "santa"
        self.kind = None
        self.anon = False
        self.t0 = now
        self.half_km = START * range_km
        self.speed_kms = min(max(2 * self.half_km / CROSS_S, SPEED_KMS[0]), SPEED_KMS[1])
        self.heading = rng.uniform(0.0, 360.0)
        self.offset_km = rng.uniform(-0.5, 0.5) * range_km    # miss home by up to half the range
        self.bend_km = rng.uniform(-0.25, 0.25) * range_km    # curve, either way
        self.done = False
        self.update(now)

    def _at(self, s):
        """Position (km east, north) at s km along the pass, s from -half to +half."""
        h = math.radians(self.heading)
        dx, dy = math.sin(h), math.cos(h)       # along track
        nx, ny = dy, -dx                        # to the right of it
        u = s / self.half_km
        side = self.offset_km + self.bend_km * (1 - u * u)
        return s * dx + side * nx, s * dy + side * ny

    def update(self, now):
        s = -self.half_km + self.speed_kms * (now - self.t0)
        if s >= self.half_km:
            self.done = True
            s = self.half_km
        x, y = self._at(s)
        x2, y2 = self._at(s + 0.01)
        self.vx = (x2 - x) / 0.01 * self.speed_kms   # km/s
        self.vy = (y2 - y) / 0.01 * self.speed_kms
        self.x = self.x0 = x
        self.y = self.y0 = y
        self.t_pos = now
        self.speed_kmh = math.hypot(self.vx, self.vy) * 3600.0
        self.track = math.degrees(math.atan2(self.vx, self.vy)) % 360.0
        self.dist = math.hypot(x, y)
        self.bearing = math.degrees(math.atan2(x, y)) % 360.0


class SantaWatch:
    """Decides, about twice a minute, whether it is Santa's evening, and sends
    him through now and then. force=True (--santa) flies him now, whatever the
    date, and brings him back after a short pause."""

    def __init__(self, force=False, rng=None):
        self.force = force
        self.rng = rng or random.Random()
        self.next_check = 0.0
        self.on = False
        self.sleigh = None
        self.next_visit = None   # monotonic time of the next pass

    def get(self, now, cfg, range_km):
        """The Santa aircraft to add to this frame, or None."""
        if now >= self.next_check:
            self.next_check = now + CHECK_EVERY_S
            on = self.force
            if not on and cfg.get("santa", True):
                w = window(cfg["latitude"], cfg["longitude"])
                on = w is not None and w[0] <= dt.datetime.now().astimezone() < w[1]
            if on and not self.on:
                self.next_visit = now   # first visit as soon as the evening starts
            self.on = on
        if not self.on:
            self.sleigh = None
            return None
        if self.sleigh is not None:
            self.sleigh.update(now)
            if self.sleigh.done:
                self.sleigh = None
                self.next_visit = now + self.rng.uniform(*(FORCED_GAP_S if self.force else GAP_S))
        if self.sleigh is None and now >= self.next_visit:
            self.sleigh = Santa(range_km, now, self.rng)
        return self.sleigh
