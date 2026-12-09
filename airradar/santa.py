"""Christmas Eve easter egg: on 24 December, from sunset until midnight (local
time of the Pi), a sleigh with callsign SANTA flies a lazy figure eight through
the radar. It is drawn like any aircraft, so tapping it opens its details.

No network and no extra requests: the path is a formula, the times come from a
sunset calculation for the home position. Turn it off with "santa": false.
"""
import datetime as dt
import math

from .traffic import Aircraft

PERIOD_S = 150.0     # one figure eight
ALT_M = 1225         # 12-25
CHECK_EVERY_S = 30.0
NO_SUNSET_START_H = 21   # midnight sun (far south): start at 21:00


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
    """A synthetic aircraft on a figure eight scaled to the current range."""

    __slots__ = ("range_km", "t0")
    santa = True   # the renderer draws a sleigh for this one

    def __init__(self, range_km, now):
        self.hex = "santa"
        self.callsign = "SANTA"
        self.reg = ""
        self.type = ""
        self.desc = "Sleigh, 9 reindeer"
        self.alt_m = ALT_M
        self.ground = False
        self.vrate_ms = 0.0
        self.squawk = ""
        self.range_km = range_km
        self.t0 = now
        self.t_pos = now
        self.x0 = self.y0 = 0.0
        self.update(now)

    def update(self, now):
        w = 2 * math.pi / PERIOD_S
        p = w * (now - self.t0)
        ax, ay = 0.62 * self.range_km, 0.40 * self.range_km
        self.x = ax * math.sin(p)
        self.y = ay * math.sin(2 * p)
        self.vx = ax * w * math.cos(p)            # km/s
        self.vy = 2 * ay * w * math.cos(2 * p)
        self.x0, self.y0, self.t_pos = self.x, self.y, now
        self.speed_kmh = math.hypot(self.vx, self.vy) * 3600.0
        self.track = math.degrees(math.atan2(self.vx, self.vy)) % 360.0
        self.dist = math.hypot(self.x, self.y)
        self.bearing = math.degrees(math.atan2(self.x, self.y)) % 360.0


class SantaWatch:
    """Decides, about twice a minute, whether Santa is flying, and keeps the
    sleigh. force=True (--santa) flies him now, whatever the date."""

    def __init__(self, force=False):
        self.force = force
        self.next_check = 0.0
        self.on = False
        self.sleigh = None

    def get(self, now, cfg, range_km):
        """The Santa aircraft to add to this frame, or None."""
        if now >= self.next_check:
            self.next_check = now + CHECK_EVERY_S
            on = self.force
            if not on and cfg.get("santa", True):
                w = window(cfg["latitude"], cfg["longitude"])
                on = w is not None and w[0] <= dt.datetime.now().astimezone() < w[1]
            self.on = on
        if not self.on:
            self.sleigh = None
            return None
        if self.sleigh is None:
            self.sleigh = Santa(range_km, now)
        self.sleigh.range_km = range_km
        return self.sleigh
