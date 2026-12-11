"""PiZeroAirRadar main loop.

On the Pi (run by airradar.service):   python3 -m airradar
On a PC, in a 480x480 window:          py -m airradar --desktop
Synthetic traffic, measure frame rate: python3 -m airradar --demo 30 --benchmark 30
Synthetic gliders (OGN) on a PC:        py -m airradar --demo 10 --ogn-demo 12
"""
import argparse
import logging
import os
import signal
import sys
import time

os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import pygame  # noqa: E402,F401  (import early so the env vars above apply)

from . import i18n, update  # noqa: E402
from .i18n import t  # noqa: E402
from .web import local_ip, settings_url  # noqa: E402
from .wifi import qr_matrix as wifi_qr_matrix  # noqa: E402
from .config import (MAX_RANGE_KM, State, default_config_path, default_state_path, load_config,  # noqa: E402
                     save_config, writable_config_path)
from .display import Rotator, merge_bands  # noqa: E402
from .feeds import API, BUDGET, DemoFeed, LiveFeed, ReplayFeed, adsblol_limit, fmt_wait  # noqa: E402
from .render import R_FACE, R_RING, Menu, Renderer, home_edge_text  # noqa: E402
from .santa import SantaWatch  # noqa: E402
from .traffic import Home, Trails  # noqa: E402

log = logging.getLogger("airradar")
STATS_EVERY_S = 60.0
DROP_STALE_S = 90.0  # stop showing aircraft when the data is this old


def parse_args(argv):
    p = argparse.ArgumentParser(prog="airradar", description="Round radar display of nearby aircraft.")
    p.add_argument("--config", help="config JSON (default: /etc/pizeroairradar/config.json or ./config.json)")
    p.add_argument("--state", help="where the chosen range is saved")
    out = p.add_mutually_exclusive_group()
    out.add_argument("--desktop", action="store_true", help="show in a window (default on Windows and macOS)")
    out.add_argument("--headless", action="store_true", help="draw without showing anything (benchmarks)")
    p.add_argument("--fb", default="/dev/fb0", help="framebuffer device (default /dev/fb0)")
    src = p.add_mutually_exclusive_group()
    src.add_argument("--demo", type=int, metavar="N", help="N synthetic aircraft instead of live data")
    src.add_argument("--replay", metavar="FILE", help="play a saved API response (.json) or recording (.jsonl)")
    p.add_argument("--record", metavar="FILE", help="also save every live response to FILE (.jsonl)")
    ogn = p.add_mutually_exclusive_group()
    ogn.add_argument("--ogn", action="store_true", help="show OGN gliders even when off in the config")
    ogn.add_argument("--ogn-demo", type=int, metavar="N", help="N synthetic OGN gliders (implies --ogn)")
    ogn.add_argument("--ogn-replay", metavar="FILE", help="replay OGN lines saved with --ogn-record (implies --ogn)")
    p.add_argument("--ogn-record", metavar="FILE", help="also save the live OGN stream to FILE")
    p.add_argument("--lat", type=float, help="override home latitude")
    p.add_argument("--lon", type=float, help="override home longitude")
    p.add_argument("--range", type=float, dest="range_km", help="start at this range in km")
    p.add_argument("--show-fps", action="store_true", help="show frame rate on screen (F toggles on desktop)")
    p.add_argument("--web-port", type=int, metavar="PORT",
                   help="settings page port (default: config web_port, 8080 in a desktop window; 0 = off)")
    p.add_argument("--benchmark", type=float, metavar="SECONDS",
                   help="draw as fast as possible for SECONDS, print frame times, exit")
    p.add_argument("--santa", action="store_true", help="fly the 24 December easter egg now (testing)")
    p.add_argument("-v", "--verbose", action="store_true")
    return p.parse_args(argv)


class Stats:
    def __init__(self):
        self.reset(time.monotonic())

    def reset(self, now):
        self.t0 = now
        self.frames = 0
        self.work = 0.0
        self.worst = 0.0
        self.rows = 0

    def add(self, work_s, dirty):
        self.frames += 1
        self.work += work_s
        self.worst = max(self.worst, work_s)
        self.rows += sum(b - t for t, b in merge_bands(dirty, 480))

    def line(self, now):
        el = max(now - self.t0, 1e-6)
        n = max(self.frames, 1)
        # Frame time is this loop's own work. On the single-core Zero the rest of
        # the wall time goes to other threads and processes, so fps can be lower
        # than 1000 / frame time.
        return (f"{self.frames / el:.1f} fps, app work {1000 * self.work / n:.1f} ms/frame avg "
                f"/ {1000 * self.worst:.1f} max ({100 * self.work / el:.0f}% of wall time), "
                f"{self.rows / n / 4.8:.0f}% of rows copied")


def make_display(args):
    if args.headless:
        from .display import HeadlessDisplay
        return HeadlessDisplay()
    if args.desktop or sys.platform in ("win32", "darwin"):
        from .display import WindowDisplay
        return WindowDisplay()
    os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
    from .display import FramebufferDisplay
    from .touch import Touch
    cfg = args.cfg
    touch = Touch(swap_xy=cfg["touch_swap_xy"], invert_x=cfg["touch_invert_x"],
                  invert_y=cfg["touch_invert_y"])
    return FramebufferDisplay(args.fb, touch=touch)


def next_range(presets, current):
    bigger = [p for p in presets if p > current + 1e-6]
    return bigger[0] if bigger else presets[0]


def ogn_on(args, cfg):
    return bool(cfg["ogn"] or args.ogn or args.ogn_demo or args.ogn_replay)


def make_feed(args, cfg, home, range_km):
    if args.demo is not None:
        feed = DemoFeed(home, range_km, args.demo, poll_s=cfg["poll_seconds"])
    elif args.replay:
        feed = ReplayFeed(home, range_km, args.replay)
    else:
        feed = LiveFeed(home, range_km, cfg, record_path=args.record)
    if not ogn_on(args, cfg):
        return feed
    from .ogn import MergedFeed, OgnFeed
    ogn = OgnFeed(home, range_km, cfg["ogn_types"], record_path=args.ogn_record,
                  replay_path=args.ogn_replay, demo=args.ogn_demo or 0)
    return MergedFeed(feed, ogn)


def ogn_line(feed):
    """OGN state for the settings page."""
    ogn = getattr(feed, "ogn", None)
    if ogn is None:
        return t("sv_off")
    age = ogn.status.age(time.monotonic())
    if ogn.state != "connected" and not ogn.state.startswith(("demo", "replay")):
        return ogn.state
    if age is None:
        return t("sv_ogn_waiting")
    return t("sv_ogn", n=ogn.count(), time=fmt_duration(age))


def start_web(args, cfg, config_path, get_status, force_port=None):
    windowed = args.desktop or sys.platform in ("win32", "darwin")
    port = args.web_port if args.web_port is not None else (8080 if windowed or args.headless else cfg["web_port"])
    port = force_port or port
    if not port or args.benchmark:
        return None
    from .web import WebServer
    # On a PC only this computer can reach the page; on the Pi the whole home network.
    bind = "127.0.0.1" if windowed or args.headless else "0.0.0.0"
    web = WebServer(port, bind, writable_config_path(config_path), cfg, get_status)
    try:
        web.start()
    except OSError as e:
        log.warning("Settings page not started on port %d: %s", port, e)
        return None
    return web


def api_line(cfg):
    a = API.summary()
    if not a["total"]:
        return t("sv_api_none")
    per = f" ({a['by_source']})" if "," in a["by_source"] else ""
    err = t("sv_api_failed", n=a["errors"]) if a["errors"] else ""
    return t("sv_api", n=a["last_hour"], per=per, failed=err, normal=f"{3600 / cfg['poll_seconds']:.0f}")


def budget_line(cfg):
    """adsb.lol requests in the last 24 h against its daily limit."""
    BUDGET.set_limit("adsblol", adsblol_limit(cfg))
    n, cap, limit = BUDGET.used("adsblol")
    wait = BUDGET.wait("adsblol")
    line = t("sv_budget", n=n, cap=cap, limit=limit, keyed=t("sv_budget_key") if cfg["adsblol_api_key"] else "")
    return line + (t("sv_budget_paused", time=fmt_wait(wait)) if wait > 0 else "")


def fmt_duration(s):
    s = int(s)
    if s < 120:
        return f"{s} s"
    if s < 7200:
        return f"{s // 60} min"
    return f"{s // 3600} h {s % 3600 // 60} min" if s < 172800 else t("sv_days", n=s // 86400)


def main(argv=None):
    args = parse_args(sys.argv[1:] if argv is None else argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(levelname)s %(name)s: %(message)s")
    log.info("PiZeroAirRadar %s", update.version())
    config_path = args.config or default_config_path()
    cfg = args.cfg = load_config(config_path)
    i18n.set_language(cfg["language"])
    if args.lat is not None:
        cfg["latitude"] = args.lat
    if args.lon is not None:
        cfg["longitude"] = args.lon
    state_path = args.state or default_state_path()
    state = State(state_path)
    BUDGET.load(os.path.splitext(state_path)[0] + "-api-budget.json")
    presets = cfg["range_presets_km"]
    range_km = min(args.range_km or state.get("range_km") or cfg["range_km"], MAX_RANGE_KM)
    home = Home(cfg["latitude"], cfg["longitude"])
    log.info("Home %.4f, %.4f; range %g km; presets %s; rotation %d",
             home.lat, home.lon, range_km, presets, cfg["rotation"])

    if args.headless:
        os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
    display = make_display(args)
    renderer = Renderer(cfg)
    renderer.show_fps = args.show_fps or bool(args.benchmark)
    renderer.set_range(range_km, toast=False)
    trails = Trails(cfg["trail_seconds"])
    renderer.trails = trails if cfg["trails"] else None
    rotator = Rotator(cfg["rotation"])
    feed = make_feed(args, cfg, home, range_km)
    feed.start()
    santa = SantaWatch(force=args.santa)

    started = time.monotonic()
    status = {}  # shown on the settings page; replaced (not mutated) once a second

    def get_status():
        return status
    web = start_web(args, cfg, config_path, get_status)

    wifi = None
    on_pi = not (args.headless or args.desktop or sys.platform in ("win32", "darwin"))
    if on_pi and cfg["wifi_setup"] and not args.benchmark:
        from . import wifi as wifi_mod
        if wifi_mod.available():
            wifi = wifi_mod.WifiManager()
            wifi.start()
        else:
            log.info("nmcli not found: Wi-Fi setup is off")
    if web:
        web.wifi = wifi
    auto_update = update.AutoUpdate() if on_pi and not args.benchmark else None
    screen_version = None
    menu_edge = None

    running = [True]

    def stop(*_):
        running[0] = False
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)

    menu_qr = {}   # settings URL -> QR matrix, made once

    def menu_state():
        url = settings_url(web.port if web else 80)
        if url not in menu_qr:
            menu_qr[url] = wifi_qr_matrix(url)
        return {"trails": cfg["trails"], "ground": cfg["show_ground"],
                "range": f"{range_km:g} km", "wifi": wifi is not None,
                "url": url, "qr": menu_qr[url]}

    def persist():
        try:
            save_config(writable_config_path(config_path), cfg)
        except OSError as e:
            log.warning("Cannot save settings: %s", e)
        if web:
            web.sync(cfg)

    frame_s = 1.0 / cfg["fps"]
    stats = Stats()
    fps_stats = Stats()
    last_version = -1
    aircraft = []
    shown = []
    fps_now = 0.0
    next_status = 0.0
    next_frame = started
    try:
        while running[0]:
            t0 = time.monotonic()

            # Settings saved on the web page: apply without a restart.
            new = web.take_pending() if web else None
            if new:
                old, cfg = cfg, new
                args.cfg = cfg
                i18n.set_language(cfg["language"])
                presets = cfg["range_presets_km"]
                if cfg["range_km"] != old["range_km"] or range_km not in presets:
                    range_km = cfg["range_km"]
                    state.set("range_km", range_km)
                feed_keys = ("latitude", "longitude", "source", "fallback_source", "poll_seconds", "ogn")
                if any(cfg[k] != old[k] for k in feed_keys):
                    feed.stop()
                    home = Home(cfg["latitude"], cfg["longitude"])
                    feed = make_feed(args, cfg, home, range_km)
                    feed.start()
                    last_version, aircraft = -1, []
                    trails.clear()
                else:
                    feed.set_radius_km(range_km)
                    if getattr(feed, "ogn", None):
                        feed.ogn.set_types(cfg["ogn_types"])
                        last_version = -1
                show_fps = renderer.show_fps
                renderer = Renderer(cfg)
                renderer.show_fps = show_fps
                trails.keep_s = cfg["trail_seconds"]
                renderer.trails = trails if cfg["trails"] else None
                renderer.set_range(range_km, t0)
                touch = getattr(display, "touch", None)
                if touch:
                    touch.swap_xy, touch.invert_x, touch.invert_y = (
                        cfg["touch_swap_xy"], cfg["touch_invert_x"], cfg["touch_invert_y"])
                frame_s = 1.0 / cfg["fps"]
                rotator = Rotator(cfg["rotation"])
                santa.next_check = 0.0   # the santa switch or home may have changed
                log.info("New settings: home %.4f, %.4f; range %g km; presets %s; source %s; rotation %d",
                         cfg["latitude"], cfg["longitude"], range_km, presets, cfg["source"], cfg["rotation"])

            # Wi-Fi setup takes over the screen until it is done.
            lines = wifi.screen() if wifi else None
            if lines:
                if web is None:
                    web = start_web(args, cfg, config_path, get_status, force_port=80)
                    if web:
                        web.wifi = wifi
                for ev in display.poll():
                    if ev[0] == "tap":
                        wifi.cancel()
                    elif ev[0] == "quit":
                        running[0] = False
                dirty = []
                if wifi.version != screen_version:
                    screen_version = wifi.version
                    dirty = renderer.draw_screen(lines)
                surface, dirty = rotator.frame(renderer.frame, dirty)
                display.present(surface, dirty)
                time.sleep(0.1)
                next_frame = time.monotonic()
                continue
            screen_version = None

            for ev in display.poll():
                if ev[0] == "longpress":
                    renderer.selected = None
                    renderer.menu = Menu(renderer.text, menu_state(), t0)
                    continue
                if ev[0] == "tap":
                    ev = ("tap",) + rotator.tap(ev[1], ev[2])
                    menu = renderer.menu
                    if menu is not None:
                        action = menu.hit(ev[1], ev[2])
                        menu.touch(t0)
                        if action == "close":
                            renderer.menu = None
                        elif action == "wifi":
                            menu.open_wifi()
                            continue
                        elif action == "wifi-reset":
                            if not menu.reset_tapped(t0):
                                continue
                            renderer.menu = None
                            if wifi:
                                log.info("Wi-Fi reset from the quick menu: starting the setup network")
                                wifi.start_setup()
                        elif action == "trails":
                            cfg["trails"] = not cfg["trails"]
                            renderer.trails = trails if cfg["trails"] else None
                            persist()
                        elif action == "ground":
                            cfg["show_ground"] = not cfg["show_ground"]
                            persist()
                        elif action in ("range-", "range+"):
                            i = presets.index(range_km) if range_km in presets else 0
                            i = max(0, min(len(presets) - 1, i + (1 if action == "range+" else -1)))
                            if presets[i] != range_km:
                                range_km = presets[i]
                                renderer.set_range(range_km)
                                feed.set_radius_km(range_km)
                                state.set("range_km", range_km)
                        if renderer.menu is not None:
                            menu.update(menu_state())
                        continue
                if ev[0] == "quit":
                    running[0] = False
                elif ev[0] == "fps":
                    renderer.show_fps = not renderer.show_fps
                    renderer.full = True
                elif ev[0] in ("tap", "range"):
                    hexid = None
                    if ev[0] == "tap":
                        if renderer.tap_on_panel(ev[1], ev[2]):
                            renderer.selected = None
                            continue
                        hexid = renderer.hit(ev[1], ev[2])
                    if hexid:
                        renderer.select(hexid, t0)
                    else:
                        range_km = next_range(presets, range_km)
                        renderer.set_range(range_km, t0)
                        feed.set_radius_km(range_km)
                        state.set("range_km", range_km)
                        log.info("Range %g km", range_km)

            sleigh = santa.get(t0, cfg, range_km)   # 24 December, sunset to midnight, now and then
            version, latest = feed.get()
            if version != last_version:
                last_version, aircraft = version, latest
                # His trail grows per poll like the rest, from where he crosses the face's edge.
                inside = sleigh is not None and sleigh.dist <= range_km * R_FACE / R_RING
                trails.update(latest + [sleigh] if inside else latest)
            age = feed.status.age(t0)
            if age is not None and age < DROP_STALE_S:
                shown = aircraft
            else:   # ADS-B is down: OGN aircraft still show
                shown = [a for a in aircraft if a.src == "ogn"]
            ogn = getattr(feed, "ogn", None)
            if ogn is None:
                renderer.extra_credit = ""
            else:
                ogn_age = ogn.status.age(t0)
                renderer.extra_credit = "OGN" if ogn_age is not None and ogn_age < 60 else "OGN?"
            if sleigh is not None:
                shown = shown + [sleigh]

            # While the quick settings menu is open, the bezel shows the version and
            # the address of the settings page instead of the home position.
            if renderer.menu is not None:
                if menu_edge is None:
                    ver = update.version()
                    menu_edge = f"{'v' if ver[:1].isdigit() else ''}{ver}  \u00b7  {local_ip() or t('scr_no_network')}"
                renderer.set_edge(menu_edge)
            else:
                menu_edge = None
                renderer.set_edge(home_edge_text(cfg))
            dirty = renderer.draw(t0, shown, feed.status, cfg["poll_seconds"])
            surface, dirty = rotator.frame(renderer.frame, dirty)
            display.present(surface, dirty)
            t1 = time.monotonic()
            stats.add(t1 - t0, dirty)
            fps_stats.add(t1 - t0, dirty)

            if t1 - fps_stats.t0 >= 2.0:
                el = t1 - fps_stats.t0
                fps_now = fps_stats.frames / el
                renderer.fps_line = f"{fps_now:.1f} fps  {1000 * fps_stats.work / max(fps_stats.frames, 1):.0f} ms"
                fps_stats.reset(t1)
            if web and t1 >= next_status:
                next_status = t1 + 1.0
                err = feed.status.error
                if age is None or age > 120:
                    health = (t("health_no_data"), "fail") if age is not None or t1 - started > 60 else (t("health_waiting"), "caution")
                elif age > max(20.0, 3 * cfg["poll_seconds"]):
                    health = (t("health_stale"), "caution")
                else:
                    health = (t("health_ok"), "ok")
                status = {
                    "health": health[0],
                    "health_level": health[1],
                    "source": feed.status.label + (t("sv_error", error=err[:60]) if err else ""),
                    "data_age": t("sv_first_data") if age is None else t("sv_ago", time=fmt_duration(age)),
                    "aircraft": str(renderer.inside_count),
                    "range": f"{range_km:g} km",
                    "fps": f"{fps_now:.1f}" if fps_now else t("sv_measuring"),
                    "uptime": fmt_duration(t1 - started),
                    "api": api_line(cfg),
                    "budget": budget_line(cfg),
                    "ogn": ogn_line(feed),
                }
            if args.benchmark:
                if t1 - started >= args.benchmark:
                    print(f"Benchmark ({len(shown)} aircraft from {feed.status.label}): {stats.line(t1)}")
                    break
                continue
            if t1 - stats.t0 >= STATS_EVERY_S:
                if auto_update:
                    auto_update.tick(cfg)
                log.info("%s; %d aircraft; source %s; %s", stats.line(t1), len(shown),
                         feed.status.label, api_line(cfg))
                stats.reset(t1)
            next_frame += frame_s
            delay = next_frame - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            else:
                next_frame = time.monotonic()  # running late: don't try to catch up
    finally:
        feed.stop()
        if web:
            web.stop()
        display.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
