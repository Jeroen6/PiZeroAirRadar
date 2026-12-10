"""OGN source: parser, aircraft types, privacy rules, merging with ADS-B.

    py -m unittest discover -s tests       (needs ogn-client: py -m airradar.ogn --install)
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from airradar import ogn  # noqa: E402
from airradar.traffic import Home, parse  # noqa: E402

HOME = Home(52.0, 5.0)
NOW = 1000.0


def ddb(entries):
    db = ogn.DeviceDB(path=os.devnull)
    db.devices = dict(entries)
    return db


@unittest.skipIf(ogn.load_parser() is None, "ogn-client not installed (py -m airradar.ogn --install)")
class OgnTest(unittest.TestCase):
    def feed(self, types=(1, 2), entries=()):
        f = ogn.OgnFeed(HOME, 10, types, ddb=ddb(entries))
        f._parse_line = ogn.load_parser()
        return f

    def line(self, addr="DD1234", kind=1, **kw):
        lat, lon = HOME.to_latlon(2.0, 3.0)
        return ogn.aprs_line(addr, kind, lat, lon, 90, 95, 1200, 1.5, **kw)

    def shown(self, f):
        f.publish(NOW)
        return f.get()[1]

    def test_parses_position_climb_and_track(self):
        f = self.feed(entries={"F:DD1234": ("D-1234", "XY", "LS-4", True, True)})
        self.assertTrue(f.handle(self.line(), NOW))
        (a,) = self.shown(f)
        self.assertEqual((a.src, a.kind, a.label(), a.reg, a.desc), ("ogn", 1, "XY", "D-1234", "LS-4"))
        self.assertAlmostEqual(a.x0, 2.0, delta=0.05)
        self.assertAlmostEqual(a.y0, 3.0, delta=0.05)
        self.assertAlmostEqual(a.alt_m, 1200, delta=1)
        self.assertAlmostEqual(a.vrate_ms, 1.5, delta=0.1)
        self.assertAlmostEqual(a.speed_kmh, 95, delta=2)
        self.assertEqual(round(a.track), 90)
        self.assertFalse(a.ground)

    def test_real_beacon(self):
        f = self.feed()
        line = ("FLRDDA5BA>OGFLR,qAS,LFMX:/160829h4415.41N/00600.03E'342/049/A=005524 !W26! "
                "id06DDA5BA -454fpm -1.1rot 8.8dB 0e +51.2kHz gps4x5")
        self.assertTrue(f.handle(line, NOW))
        (a,) = self.shown(f)
        self.assertEqual(a.hex, "f-dda5ba")
        self.assertTrue(a.anon)     # not in the DDB: no name
        self.assertEqual(a.label(), "")

    def test_type_filter(self):
        f = self.feed(types=(1,))
        self.assertFalse(f.handle(self.line(kind=7), NOW))      # paraglider not picked
        self.assertTrue(f.handle(self.line(addr="DD0001", kind=1), NOW))

    def test_no_tracking_and_stealth_bits_hide(self):
        f = self.feed()
        self.assertFalse(f.handle(self.line(notrack=True), NOW))
        self.assertFalse(f.handle(self.line(stealth=True), NOW))
        self.assertEqual(self.shown(f), [])
        self.assertEqual(f.dropped, 2)

    def test_ddb_not_tracked_hides(self):
        f = self.feed(entries={"F:DD1234": ("D-1234", "XY", "LS-4", False, True)})
        self.assertFalse(f.handle(self.line(), NOW))

    def test_ddb_not_identified_shows_without_name(self):
        f = self.feed(entries={"F:DD1234": ("D-1234", "XY", "LS-4", True, False)})
        self.assertTrue(f.handle(self.line(), NOW))
        (a,) = self.shown(f)
        self.assertEqual((a.label(), a.reg, a.callsign), ("", "", ""))

    def test_ddb_key_uses_address_type(self):
        # Same id, but registered as an OGN tracker, not a FLARM: no match.
        f = self.feed(entries={"O:DD1234": ("D-1234", "XY", "LS-4", False, False)})
        self.assertTrue(f.handle(self.line(), NOW))

    def test_slow_counts_as_ground(self):
        f = self.feed()
        lat, lon = HOME.to_latlon(1, 1)
        f.handle(ogn.aprs_line("DD1234", 1, lat, lon, 0, 0, 10, 0), NOW)
        (a,) = self.shown(f)
        self.assertTrue(a.ground)

    def test_forgets_old_positions(self):
        f = self.feed()
        f.handle(self.line(), NOW)
        f.publish(NOW + ogn.KEEP_S + 1)
        self.assertEqual(f.get()[1], [])

    def test_icao_duplicate_shows_once_from_adsb(self):
        class Fixed:
            status = None

            def __init__(self, aircraft):
                self.aircraft = aircraft

            def get(self):
                return 1, self.aircraft
        adsb = parse({"ac": [{"hex": "484b2c", "lat": 52.01, "lon": 5.01, "flight": "PHABC"}]}, HOME, NOW)
        f = self.feed(types=(8,))
        lat, lon = HOME.to_latlon(1, 1)
        f.handle(ogn.aprs_line("484B2C", 8, lat, lon, 90, 150, 600, 0, address_type=1), NOW)
        f.handle(ogn.aprs_line("DD0002", 8, lat, lon, 90, 150, 600, 0), NOW)
        f.publish(NOW)
        merged = ogn.MergedFeed(Fixed(adsb), f).get()[1]
        self.assertEqual(sorted((a.hex, a.src) for a in merged), [("484b2c", "adsb"), ("f-dd0002", "ogn")])

    def test_demo_never_shows_no_track_gliders(self):
        demo = ogn.OgnDemo(HOME, 10, 12)
        f = ogn.OgnFeed(HOME, 10, ogn.VALID_TYPES, ddb=demo.ddb)
        f._parse_line = ogn.load_parser()
        for line in demo.lines(NOW):
            f.handle(line, NOW)
        shown = {a.hex for a in self.shown(f)}
        hidden = {f"f-{p['addr'].lower()}" for p in demo.planes if p["notrack"]}
        self.assertTrue(shown)
        self.assertFalse(shown & hidden)

    def test_ddb_compact(self):
        raw = {"devices": [{"device_type": "F", "device_id": "dd1234", "aircraft_model": "LS-4",
                            "registration": "D-1234", "cn": "XY", "tracked": "Y", "identified": "N"}]}
        self.assertEqual(ogn.DeviceDB.compact(raw), {"F:DD1234": ("D-1234", "XY", "LS-4", True, False)})


if __name__ == "__main__":
    unittest.main()
