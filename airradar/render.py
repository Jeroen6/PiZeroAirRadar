"""Radar drawing with pygame.

The grid, rings and labels are drawn once per range into a background surface.
Each frame only the regions that held moving things last frame are restored
from it, and the returned dirty rectangles tell the display which parts of the
screen changed. Nothing here loops over pixels in Python.
"""
import math
import os

import pygame

from .i18n import t as tr

W = H = 480
CX = CY = 240
SCREEN = pygame.Rect(0, 0, W, H)
R_FACE = 239      # visible round face
R_RING = 212      # outer range ring = configured range
R_COMPASS = 230   # N/E/S/W letters
RIM_FACTOR = 1.5  # aircraft out to 1.5x range show as a dot on the rim
TAG_LIMIT = R_FACE - 4
R_EDGE = 229      # text curved along the bezel, between the ticks and the edge
EDGE_AT = 225     # bearing of its middle: lower left, between S and W
CREDIT_AT = 135   # data source + aircraft count: lower right, between E and S
EDGE_SIZE = 17    # bezel text size (fills the band between the ring and the edge)

C = {
    "outside": (0, 0, 0),
    "face": (5, 13, 32),
    "ring": (30, 165, 80),
    "ring_dim": (18, 95, 50),
    "spoke": (12, 48, 34),
    "label": (110, 160, 130),
    "north": (255, 205, 60),
    "compass": (170, 200, 185),
    "plane": (255, 72, 60),
    "plane_still": (255, 150, 140),
    "vector": (225, 70, 225),
    "tag": (225, 235, 245),
    "tag2": (130, 195, 160),
    "rim": (255, 150, 40),
    "select": (255, 255, 255),
    "panel": (9, 22, 50),
    "panel_edge": (70, 150, 230),
    "panel_text": (215, 228, 240),
    "warn": (255, 195, 70),
    "dim": (120, 145, 165),
    "trail": (165, 170, 180),
    "ogn": (255, 225, 40),        # OGN traffic (gliders, tow planes): yellow
    "ogn_still": (255, 240, 150),
    "climb": (110, 235, 140),
    "sink": (150, 170, 200),
}
# Quick menu and Wi-Fi screen: glass-cockpit colours, same as the settings page.
K = {
    "bg": (0, 0, 0),
    "line": (58, 63, 69),
    "divider": (43, 48, 54),
    "dim": (154, 163, 173),
    "off": (107, 115, 124),
    "white": (255, 255, 255),
    "cyan": (0, 229, 255),
    "green": (51, 255, 119),
    "amber": (255, 176, 0),
    "red": (255, 59, 48),
}
FONT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "fonts")
FACES = {"sans": "B612-Regular.ttf", "bold": "B612-Bold.ttf", "mono": "B612Mono-Regular.ttf"}
TRAIL_BANDS = 4   # fade steps along a trail (each one draw call)


def fmt_km(v):
    return f"{v:g}" if v >= 1 else f"{v:.1f}"


# Santa's sleigh (24 December only, see santa.py): a small sprite drawn once.
SANTA = {"sleigh": (215, 35, 40), "runner": (255, 205, 60), "deer": (185, 125, 70),
         "antler": (215, 175, 110), "rein": (205, 175, 95), "gift": (40, 190, 90),
         "face": (240, 200, 170), "beard": (255, 255, 255), "nose": (255, 40, 30)}
SLEIGH_W, SLEIGH_H = 40, 22
SLEIGH_NOSE = (38, 8)   # Rudolph's nose, in the right-facing sprite before scaling
SLEIGH_SCALE = 1.5


def _sleigh_sprite(right):
    s = pygame.Surface((SLEIGH_W, SLEIGH_H), pygame.SRCALPHA)
    k = SANTA
    # runner with a curl at the front, and its struts
    pygame.draw.lines(s, k["runner"], False, [(1, 19), (18, 19), (21, 16)], 2)
    for x in (5, 14):
        pygame.draw.line(s, k["runner"], (x, 16), (x, 19))
    # sleigh body with a high back
    pygame.draw.polygon(s, k["sleigh"], [(2, 10), (18, 11), (16, 16), (4, 16)])
    s.fill(k["sleigh"], (2, 5, 4, 11))
    # Santa: red coat, face, beard; a present beside him
    pygame.draw.circle(s, k["sleigh"], (9, 8), 3)
    pygame.draw.circle(s, k["face"], (9, 4), 2)
    s.fill(k["beard"], (8, 6, 3, 2))
    s.fill(k["gift"], (12, 6, 5, 5))
    pygame.draw.line(s, k["runner"], (14, 6), (14, 10))
    # reins to the reindeer
    pygame.draw.line(s, k["rein"], (18, 12), (27, 10))
    # reindeer: body, legs, neck, head, antlers
    pygame.draw.ellipse(s, k["deer"], (25, 8, 10, 5))
    for top, bottom in (((27, 12), (25, 17)), ((28, 12), (29, 17)), ((33, 12), (32, 17)), ((34, 12), (36, 16))):
        pygame.draw.line(s, k["deer"], top, bottom)
    pygame.draw.line(s, k["deer"], (34, 9), (36, 6), 2)
    pygame.draw.circle(s, k["deer"], (36, 6), 2)
    for line in (((35, 4), (33, 1)), ((33, 2), (32, 0)), ((37, 4), (38, 1))):
        pygame.draw.line(s, k["antler"], *line)
    # Drawn small in whole pixels, shown 1.5x smoothed: softer, and big enough to spot.
    s = pygame.transform.smoothscale(s, (round(SLEIGH_W * SLEIGH_SCALE), round(SLEIGH_H * SLEIGH_SCALE)))
    return s if right else pygame.transform.flip(s, True, False)


class Text:
    """Font and rendered-text cache (font.render is the slow part)."""

    def __init__(self):
        pygame.font.init()
        self.fonts = {}
        self.cache = {}

    def font(self, size, face=None):
        """face None: pygame's built-in font (radar labels); "sans", "bold" or "mono": B612."""
        f = self.fonts.get((size, face))
        if f is None:
            path = os.path.join(FONT_DIR, FACES[face]) if face else None
            try:
                f = pygame.font.Font(path, size)
            except (OSError, FileNotFoundError):
                f = pygame.font.Font(None, round(size * 1.35))   # B612 runs larger per size
            self.fonts[(size, face)] = f
        return f

    def render(self, text, size, color, face=None):
        key = (text, size, color, face)
        s = self.cache.get(key)
        if s is None:
            if len(self.cache) > 600:
                self.cache.clear()
            s = self.cache[key] = self.font(size, face).render(text, True, color)
        return s


class Menu:
    """Quick settings drawn over the radar: big touch targets, opened by
    holding a finger on the screen. items() comes from the main loop."""

    W, H = 300, 300
    ROW = 58

    CONFIRM_S = 5.0          # "reset Wi-Fi" needs a second tap within this time

    def __init__(self, text, state, now, timeout=15.0):
        self.text = text
        # {"trails": bool, "ground": bool, "range": "10 km",
        #  "wifi": bool (Wi-Fi reset possible), "url": settings page, "qr": matrix or None}
        self.state = state
        self.until = now + timeout
        self.timeout = timeout
        self.rect = pygame.Rect(0, 0, self.W, self.H)
        self.rect.center = (CX, CY)
        self.targets = []        # (screen rect, action)
        self.page = "main"       # "main" | "wifi" (QR code of the settings page, reset)
        self.confirm_until = 0.0
        self.surface = self._build()

    def touch(self, now):
        self.until = now + self.timeout

    def update(self, state):
        self.state = state
        self.surface = self._build()

    def open_wifi(self):
        self.page, self.confirm_until = "wifi", 0.0
        self.surface = self._build()

    def reset_tapped(self, now):
        """True on the second tap within CONFIRM_S: then reset Wi-Fi."""
        if now < self.confirm_until:
            return True
        self.confirm_until = now + self.CONFIRM_S
        self.surface = self._build()
        return False

    def tick(self, now):
        """Drop an unconfirmed reset after CONFIRM_S; True when the menu changed."""
        if self.confirm_until and now >= self.confirm_until:
            self.confirm_until = 0.0
            self.surface = self._build()
            return True
        return False

    def _build(self):
        s = pygame.Surface((self.W, self.H))
        s.fill(K["bg"])
        pygame.draw.rect(s, K["dim"], s.get_rect(), 1)
        self.targets = []
        if self.page == "wifi":
            self._build_wifi(s)
        else:
            self._build_main(s)
        return s

    def _target(self, r, action):
        self.targets.append((r.move(*self.rect.topleft), action))

    def _button(self, s, r, label, kind):
        """kind: "close" (filled cyan), "warn" (amber outline), "danger" (filled red)."""
        if kind == "close":
            color, fill, text_color, face = K["cyan"], K["cyan"], K["bg"], "bold"
        elif kind == "danger":
            color, fill, text_color, face = K["red"], K["red"], K["white"], "bold"
        else:
            color, fill, text_color, face = K["amber"], None, K["amber"], "sans"
        if fill:
            s.fill(fill, r)
        pygame.draw.rect(s, color, r, 1)
        g = self.text.render(label, 14, text_color, face)
        s.blit(g, g.get_rect(center=r.center))

    def _button_row(self, s, y, buttons):
        bw = (self.W - 36 - 10 * (len(buttons) - 1)) // len(buttons)
        for i, (label, action, kind) in enumerate(buttons):
            b = pygame.Rect(18 + i * (bw + 10), y, bw, 46)
            self._button(s, b, label, kind)
            self._target(b, action)

    def _build_wifi(self, s):
        t = self.text
        title = t.render(tr("mw_title"), 15, K["dim"], "sans")
        s.blit(title, title.get_rect(midtop=(self.W // 2, 14)))
        url = self.state.get("url") or ""
        qr = self.state.get("qr")
        y = 38
        if qr:
            px = max(2, min(6, 150 // len(qr)))
            q = Renderer._qr(qr, px)
            s.blit(q, q.get_rect(midtop=(self.W // 2, y)))
            y += q.get_height() + 8
        else:
            y += 50
        shown = url.split("://", 1)[-1].rstrip("/").upper()
        u = t.render(shown, 15 if qr else 19, K["cyan"], "mono")
        s.blit(u, u.get_rect(midtop=(self.W // 2, y)))
        y += u.get_height() + 4
        confirming = self.confirm_until > 0
        hint = t.render(tr("mw_reset_hint" if confirming else "mw_scan"), 12,
                        K["amber"] if confirming else K["dim"], "sans")
        s.blit(hint, hint.get_rect(midtop=(self.W // 2, y)))
        buttons = []
        if self.state.get("wifi"):
            buttons.append((tr("mw_confirm"), "wifi-reset", "danger") if confirming
                           else (tr("mw_reset"), "wifi-reset", "warn"))
        buttons.append((tr("mn_close"), "close", "close"))
        self._button_row(s, self.H - 18 - 46, buttons)

    def _build_main(self, s):
        t = self.text
        title = t.render(tr("mn_title"), 15, K["dim"], "sans")
        s.blit(title, title.get_rect(midtop=(self.W // 2, 14)))
        ox, oy = self.rect.topleft

        def target(r, action):
            self.targets.append((r.move(ox, oy), action))

        def box(r, color, width=1, fill=None, label=None, size=17, face="mono", text_color=None):
            if fill:
                s.fill(fill, r)
            pygame.draw.rect(s, color, r, width)
            if label:
                g = t.render(label, size, text_color or color, face)
                s.blit(g, g.get_rect(center=r.center))

        def row(y, label):
            s.blit(t.render(label, 17, K["white"], "sans"), (18, y + 14))
            pygame.draw.line(s, K["divider"], (18, y + self.ROW - 4), (self.W - 19, y + self.ROW - 4))

        def toggle_row(y, label, on, action):
            row(y, label)
            b = pygame.Rect(self.W - 18 - 76, y + 4, 76, 44)
            if on:
                box(b, K["green"], 2, label=tr("on"))
            else:
                box(b, K["off"], 1, label=tr("off"), text_color=K["white"])
            target(pygame.Rect(0, y, self.W, self.ROW), action)

        y = 44
        toggle_row(y, tr("mn_trails"), self.state["trails"], "trails")
        y += self.ROW
        toggle_row(y, tr("mn_ground"), self.state["ground"], "ground")
        y += self.ROW
        row(y, tr("mn_range"))
        for label, x, action in (("\u2212", self.W - 18 - 44 - 8 - 64 - 8 - 44, "range-"),
                                 ("+", self.W - 18 - 44, "range+")):
            b = pygame.Rect(x, y + 4, 44, 44)
            box(b, K["cyan"], label=label, size=22)
            target(b.inflate(14, 12), action)
        v = t.render(self.state["range"].upper(), 17, K["cyan"], "mono")
        s.blit(v, v.get_rect(center=(self.W - 18 - 44 - 8 - 32, y + 26)))
        y += self.ROW + 10
        self._button_row(s, y, [(tr("mn_wifi"), "wifi", "warn"), (tr("mn_close"), "close", "close")])

    def draw(self, frame):
        frame.blit(self.surface, self.rect)
        return self.rect

    def hit(self, x, y):
        """Action at (x, y): an item, None for empty menu space, "close" outside."""
        for r, action in self.targets:
            if r.collidepoint(x, y):
                return action
        return None if self.rect.collidepoint(x, y) else "close"


def home_edge_text(cfg):
    """Airport code when one was picked on the settings page, else the coordinates."""
    label = (cfg.get("home_label") or "").split()
    if label:
        return label[0]
    lat, lon = cfg["latitude"], cfg["longitude"]
    return (f"{abs(lat):.4f}\u00b0{'N' if lat >= 0 else 'S'}  "
            f"{abs(lon):.4f}\u00b0{'E' if lon >= 0 else 'W'}")


def polar(r, deg):
    a = math.radians(deg)
    return CX + r * math.sin(a), CY - r * math.cos(a)


class Renderer:
    def __init__(self, cfg):
        self.cfg = cfg
        self.text = Text()
        self.frame = pygame.Surface((W, H))
        self.bg = None
        self.bg_cache = {}
        self.edge = home_edge_text(cfg)   # text along the bezel
        self._credit_cache = (None, None, None)   # (text, surface, rect)
        self.range_km = None
        self.prev_rects = []
        self.full = True
        self.tag_pref = {}       # hex -> preferred tag position, keeps tags from hopping
        self.tag_cache = {}
        self.hits = []           # (hex, x, y, tag rect) of what was drawn last frame
        self.selected = None
        self.selected_until = 0.0
        self.panel_rect = None
        self._panel = (None, 0.0, None)  # (surface, built at, hex)
        self.toast_until = 0.0
        self.show_fps = False
        self.fps_line = ""
        self.inside_count = 0
        self.trails = None           # traffic.Trails, or None when trails are off
        self._trail_key = None       # what the trail layer was drawn for
        self.layer = None            # background + trails: what moved things are erased to
        self.menu = None             # on-screen quick menu (Menu) while open
        self._sleigh_sprites = {}    # facing right -> sprite (24 December only)
        self.extra_credit = ""       # second source on the bezel: "OGN", "OGN?" when it has no data

    # --- background ---------------------------------------------------------
    def set_range(self, km, now=None, toast=True):
        self.range_km = km
        self.bg = self.bg_cache.get(km)
        if self.bg is None:
            self.bg = self.bg_cache[km] = self._background(km)
        self.layer = self.bg
        self._trail_key = None
        self.full = True
        if toast and now is not None:
            self.toast_until = now + 1.5

    def set_edge(self, text):
        """Change the bezel text (baked into the background, so only redrawn on change)."""
        if text != self.edge:
            self.edge = text
            self.bg_cache.clear()
            if self.range_km is not None:
                self.set_range(self.range_km, toast=False)

    def _arc(self, text, at, color):
        """Text curved along the bottom of the bezel, centred on bearing `at`,
        reading left to right with the tops towards the centre.
        Returns (surface with alpha, rect)."""
        glyphs = [self.text.render(ch, EDGE_SIZE, color, "sans") for ch in text]
        total = sum(g.get_width() for g in glyphs)
        deg = at + math.degrees(total / 2 / R_EDGE)   # bearing decreases left to right
        parts = []
        for g in glyphs:
            half = math.degrees(g.get_width() / 2 / R_EDGE)
            deg -= half
            if g.get_width() and g.get_bounding_rect().size != (0, 0):
                rg = pygame.transform.rotozoom(g, 180 - deg, 1)
                parts.append((rg, rg.get_rect(center=polar(R_EDGE, deg))))
            deg -= half
        if not parts:
            return None, pygame.Rect(0, 0, 0, 0)
        rect = parts[0][1].unionall([r for _, r in parts[1:]])
        surf = pygame.Surface(rect.size, pygame.SRCALPHA)
        for rg, r in parts:
            surf.blit(rg, r.move(-rect.x, -rect.y))
        return surf, rect

    def _credit(self, label, count):
        """Data credit (required by adsb.fi's terms) and aircraft count on the bezel.
        Built only when the text changes; drawn each frame like any other overlay."""
        text = f"{label}  \u00b7  {count}"
        if self._credit_cache[0] != text:
            self._credit_cache = (text,) + self._arc(text, CREDIT_AT, C["label"])
        return self._credit_cache[1], self._credit_cache[2]

    def _background(self, km):
        bg = pygame.Surface((W, H))
        bg.fill(C["outside"])
        pygame.draw.circle(bg, C["face"], (CX, CY), R_FACE)
        for deg in range(0, 360, 30):
            pygame.draw.aaline(bg, C["spoke"], polar(10, deg), polar(R_RING, deg))
        for k in (1, 2, 3, 4):
            r = round(R_RING * k / 4)
            pygame.draw.circle(bg, C["ring"] if k == 4 else C["ring_dim"], (CX, CY), r, 2 if k == 4 else 1)
        for deg in range(0, 360, 10):
            if deg % 90:
                pygame.draw.aaline(bg, C["ring"], polar(R_RING + 1, deg),
                                   polar(R_RING + (8 if deg % 30 == 0 else 4), deg))
        for deg, key in ((0, "compass_n"), (90, "compass_e"), (180, "compass_s"), (270, "compass_w")):
            s = self.text.render(tr(key), 26, C["north"] if deg == 0 else C["compass"])
            bg.blit(s, s.get_rect(center=polar(R_COMPASS - (2 if deg in (0, 180) else 0), deg)))
        for k in (1, 2, 3, 4):
            r = R_RING * k / 4
            label = fmt_km(km * k / 4) + (" km" if k == 4 else "")
            s = self.text.render(label, 17, C["label"])
            bg.blit(s, (CX + r - s.get_width() - 3, CY - s.get_height()))
        pygame.draw.line(bg, C["ring"], (CX - 4, CY), (CX + 4, CY))
        pygame.draw.line(bg, C["ring"], (CX, CY - 4), (CX, CY + 4))
        if self.edge:
            surf, rect = self._arc(self.edge, EDGE_AT, C["label"])
            if surf is not None:
                bg.blit(surf, rect)
        return bg

    # --- per frame ----------------------------------------------------------
    def draw(self, now, aircraft, status, poll_s):
        """Draw one frame into self.frame; return the list of changed rects."""
        frame = self.frame
        cfg = self.cfg
        km = self.range_km
        ppk = R_RING / km
        show_ground = cfg["show_ground"]
        vec_s = cfg["vector_seconds"]

        inside, rim = [], []
        for a in aircraft:
            a.update(now)
            if a.ground and not show_ground:
                continue
            if a.dist <= km:
                inside.append(a)
            elif a.dist <= km * RIM_FACTOR:
                rim.append(a)
        inside.sort(key=lambda a: a.dist)
        self.inside_count = len(inside)

        # Trails change only when a poll adds points: they are drawn into the
        # erase layer then (one full redraw every few seconds), not every frame.
        trails = self.trails
        key = None if trails is None else (trails.version, km, show_ground)
        if key != self._trail_key:
            self._trail_key = key
            self.layer = self.bg if trails is None else self._trail_layer(inside + rim, trails, ppk)
            self.full = True

        if self.full:
            frame.blit(self.layer, (0, 0))
        else:
            for r in self.prev_rects:
                frame.blit(self.layer, r, r)
        rects = []
        add = rects.append

        if trails is not None:  # the newest bit: last poll position to where the aircraft is now
            for a in inside:
                dq = trails.points.get(a.hex)
                if dq:
                    _, x, y = dq[-1]
                    add(pygame.draw.aaline(frame, C["trail"], (CX + x * ppk, CY - y * ppk),
                                           (CX + a.x * ppk, CY - a.y * ppk)))

        for a in rim:
            x, y = polar(R_RING, a.bearing)
            add(pygame.draw.circle(frame, C["rim"], (round(x), round(y)), 4))

        pos = {}
        for a in inside:
            sx, sy = CX + a.x * ppk, CY - a.y * ppk
            pos[a.hex] = (sx, sy)
            if vec_s and (a.vx or a.vy) and a.kind != 1:   # gliders circle: their trail says more
                end = (sx + a.vx * vec_s * ppk, sy - a.vy * vec_s * ppk)
                add(pygame.draw.aaline(frame, C["vector"], (sx, sy), end))

        obstacles = [pygame.Rect(round(x) - 9, round(y) - 9, 18, 18) for h, (x, y) in pos.items() if h != "santa"]
        if "santa" in pos:   # keep other labels off the whole sleigh
            sleigh = pygame.Rect(0, 0, round(SLEIGH_W * SLEIGH_SCALE), round(SLEIGH_H * SLEIGH_SCALE))
            sleigh.center = tuple(round(v) for v in pos["santa"])
            obstacles.append(sleigh)
        placed = []
        hits = []
        for a in inside:
            sx, sy = pos[a.hex]
            add(self._symbol(frame, a, sx, sy, now))
            tag = self._tag_surface(a)
            r = self._place_tag(a.hex, sx, sy, tag.get_size(), obstacles, placed)
            if r is not None:  # no free spot: symbol only (tap it for details)
                placed.append(r)
                frame.blit(tag, r)
                add(r)
            hits.append((a.hex, sx, sy, r))
        self.hits = hits

        # Details of a tapped aircraft.
        self.panel_rect = None
        if self.selected:
            sel = next((a for a in inside if a.hex == self.selected), None)
            if sel is None or now > self.selected_until:
                self.selected = None
            else:
                sx, sy = pos[sel.hex]
                add(pygame.draw.circle(frame, C["select"], (round(sx), round(sy)), 15, 2))
                add(self._details(frame, sel, sy, now))

        # Status: no data / connecting / empty sky.
        age = status.age(now)
        stale_after = max(20.0, 3 * poll_s)
        if age is None or age > stale_after:
            if age is None and not status.error:
                lines = [(tr("scr_connecting", source=status.label), 24, C["warn"])]
            else:
                head = tr("scr_no_data") if age is None else tr("scr_no_new_data", s=int(age))
                lines = [(head, 30, C["warn"])]
                if status.error:
                    err = status.error if len(status.error) <= 44 else status.error[:41] + "..."
                    lines.append((err, 17, C["dim"]))
                lines.append((tr("scr_retrying"), 17, C["dim"]))
            add(self._message(frame, lines, CY + 60))
        elif not inside:
            s = self.text.render(tr("scr_no_aircraft", km=fmt_km(km)), 20, C["dim"])
            r = s.get_rect(center=(CX, CY + 60))
            frame.blit(s, r)
            add(r)

        # Data credit (required by adsb.fi's terms) and aircraft count, along the bezel.
        label = f"{status.label} + {self.extra_credit}" if self.extra_credit else status.label
        s, r = self._credit(label, len(inside))
        if s is not None:
            frame.blit(s, r)
            add(r)

        if self.menu is not None:
            if now > self.menu.until:
                self.menu = None
            else:
                self.menu.tick(now)
                add(self.menu.draw(frame))

        if now < self.toast_until and self.menu is None:   # the menu shows the range itself
            add(self._message(frame, [(f"{fmt_km(km)} km", 60, C["tag"])], CY))
        if self.show_fps and self.fps_line:
            s = self.text.render(self.fps_line, 17, C["dim"])
            r = s.get_rect(center=(CX, 52))
            frame.blit(s, r)
            add(r)

        # Antialiased edges can reach a pixel past the rect pygame reports.
        rects = [r.inflate(4, 4).clip(SCREEN) for r in rects]
        if self.full:
            dirty = [SCREEN.copy()]
            self.full = False
        else:
            dirty = self.prev_rects + rects
        self.prev_rects = rects
        return dirty

    def _trail_layer(self, shown, trails, ppk):
        """Background plus every shown aircraft's trail, fading toward its far end."""
        layer = self.bg.copy()
        face = C["face"]
        col = C["trail"]
        shades = [tuple(round(c + (f - c) * (0.15 + 0.75 * i / (TRAIL_BANDS - 1))) for c, f in zip(col, face))
                  for i in range(TRAIL_BANDS)]
        for a in shown:
            dq = trails.points.get(a.hex)
            if not dq or len(dq) < 2:
                continue
            pts = [(CX + x * ppk, CY - y * ppk) for _, x, y in reversed(dq)]   # newest first
            # Split by distance along the trail so the fade follows the path.
            seg = [math.hypot(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1]) for i in range(len(pts) - 1)]
            total = sum(seg) or 1.0
            bands, run = [], 0.0
            for d in seg:
                bands.append(min(TRAIL_BANDS - 1, int(TRAIL_BANDS * (run + d / 2) / total)))
                run += d
            start = 0
            for i in range(1, len(seg) + 1):
                if i == len(seg) or bands[i] != bands[start]:
                    pygame.draw.aalines(layer, shades[bands[start]], False, pts[start:i + 1])
                    start = i
        return layer

    def _sleigh(self, frame, a, sx, sy, now):
        """Santa's sleigh and reindeer, turned to the track and never upside down:
        flying west it is mirrored first. Sprites are cached per 10 degrees, so
        each frame is one blit; only Rudolph's nose is drawn per frame (it blinks)."""
        right = a.vx >= 0
        theta = 90.0 - (90.0 if a.track is None else a.track)   # flight direction, deg anticlockwise from east
        turn = (theta if right else theta - 180.0 + 360.0) % 360.0
        turn = round(turn / 10.0) * 10 % 360
        if turn > 180:
            turn -= 360                             # -90..90: reindeer stays in front, sleigh upright
        key = (right, turn)
        s = self._sleigh_sprites.get(key)
        if s is None:
            base = self._sleigh_sprites.get((right, None))
            if base is None:
                base = self._sleigh_sprites[(right, None)] = _sleigh_sprite(right)
            s = self._sleigh_sprites[key] = pygame.transform.rotozoom(base, turn, 1) if turn else base
        r = s.get_rect(center=(round(sx), round(sy)))
        frame.blit(s, r)
        if now % 1.0 < 0.6:
            w, h = SLEIGH_W * SLEIGH_SCALE, SLEIGH_H * SLEIGH_SCALE
            dx = SLEIGH_NOSE[0] * SLEIGH_SCALE - w / 2
            dy = SLEIGH_NOSE[1] * SLEIGH_SCALE - h / 2
            if not right:
                dx = -dx
            t = math.radians(turn)                  # rotate the nose with the sprite (screen y is down)
            nx = dx * math.cos(t) + dy * math.sin(t)
            ny = -dx * math.sin(t) + dy * math.cos(t)
            pygame.draw.circle(frame, SANTA["nose"], (round(sx + nx), round(sy + ny)), 3)
        return r

    def _symbol(self, frame, a, sx, sy, now=0.0):
        if getattr(a, "santa", False):
            return self._sleigh(frame, a, sx, sy, now)
        ogn = a.src == "ogn"
        if a.track is None or not (a.vx or a.vy):
            if ogn:
                color = C["ogn_still"] if a.track is None else C["ogn"]
            else:
                color = C["plane_still"] if a.track is None else C["plane"]
            return pygame.draw.circle(frame, color, (round(sx), round(sy)), 4)
        t = math.radians(a.track)
        dx, dy = math.sin(t), -math.cos(t)
        if ogn and a.kind == 1:
            return self._glider(frame, sx, sy, dx, dy)
        color = C["ogn"] if ogn else C["plane"]
        pts = [(sx + dx * 9, sy + dy * 9),
               (sx - dx * 6 - dy * 5, sy - dy * 6 + dx * 5),
               (sx - dx * 3, sy - dy * 3),
               (sx - dx * 6 + dy * 5, sy - dy * 6 - dx * 5)]
        r = pygame.draw.polygon(frame, color, pts)
        pygame.draw.aalines(frame, color, True, pts)
        return r.inflate(2, 2)

    @staticmethod
    def _glider(frame, sx, sy, dx, dy):
        """Glider outline: long thin wings, short fuselage, small tailplane."""
        col = C["ogn"]
        nose = (sx + dx * 6, sy + dy * 6)
        tail = (sx - dx * 9, sy - dy * 9)
        wing = (sx + dx * 2, sy + dy * 2)      # wings sit ahead of the middle
        span = 11
        r = pygame.draw.line(frame, col, nose, tail, 2)
        r.union_ip(pygame.draw.line(frame, col, (wing[0] - dy * span, wing[1] + dx * span),
                                    (wing[0] + dy * span, wing[1] - dx * span), 2))
        r.union_ip(pygame.draw.line(frame, col, (tail[0] - dy * 4, tail[1] + dx * 4),
                                    (tail[0] + dy * 4, tail[1] - dx * 4), 2))
        return r.inflate(2, 2)

    def _tag_surface(self, a):
        if getattr(a, "santa", False):
            alt = f"{a.alt_m:.0f} m"
        else:
            alt = "GND" if a.ground else ("" if a.alt_m is None else f"{round(a.alt_m, -1):.0f} m")
        climb = ""
        if a.src == "ogn" and not a.ground and a.vrate_ms is not None:
            # Climb shows at a glance who is thermalling.
            climb = f"{a.vrate_ms:+.1f}"
        line2 = " ".join(p for p in (a.type, alt, climb) if p)
        key = (a.label(), line2)
        if not key[0]:          # OGN aircraft that is not to be identified: altitude only
            key = (line2, "")
        s = self.tag_cache.get(key)
        if s is None:
            if len(self.tag_cache) > 300:
                self.tag_cache.clear()
            l1 = self.text.render(key[0], 18, C["tag"])
            l2 = self.text.render(key[1], 16, C["tag2"]) if key[1] else None
            w = max(l1.get_width(), l2.get_width() if l2 else 0)
            h = l1.get_height() + (l2.get_height() - 2 if l2 else 0)
            s = pygame.Surface((w, h), pygame.SRCALPHA)
            s.blit(l1, (0, 0))
            if l2:
                s.blit(l2, (0, l1.get_height() - 2))
            self.tag_cache[key] = s
        return s

    def _place_tag(self, hexid, sx, sy, size, obstacles, placed):
        w, h = size
        x, y = round(sx), round(sy)
        ox, oy = (32, 18) if hexid == "santa" else (11, 12)   # the sleigh is wider than a symbol
        candidates = [(x + ox, y - h + 2), (x + ox, y - 2), (x - ox - w, y - h + 2),
                      (x - ox - w, y - 2), (x - w // 2, y - oy - h), (x - w // 2, y + oy)]
        own = pygame.Rect(x - 9, y - 9, 18, 18)
        pref = self.tag_pref.get(hexid, 4 if hexid == "santa" else 0)
        order = [pref] + [i for i in range(len(candidates)) if i != pref]
        for i in order:
            r = pygame.Rect(candidates[i], size)
            corners = (r.topleft, r.topright, r.bottomleft, r.bottomright)
            if any(math.hypot(px - CX, py - CY) > TAG_LIMIT for px, py in corners):
                continue
            if r.collidelist(placed) != -1:
                continue
            if any(o != own and r.colliderect(o) for o in obstacles):
                continue
            self.tag_pref[hexid] = i
            return r
        return None

    def _message(self, frame, lines, cy):
        surfs = [self.text.render(t, size, col) for t, size, col in lines]
        w = max(s.get_width() for s in surfs) + 24
        h = sum(s.get_height() for s in surfs) + 14
        box = pygame.Rect(0, 0, w, h)
        box.center = (CX, cy)
        pygame.draw.rect(frame, C["panel"], box, border_radius=10)
        pygame.draw.rect(frame, C["panel_edge"], box, 1, border_radius=10)
        y = box.top + 7
        for s in surfs:
            frame.blit(s, s.get_rect(midtop=(CX, y)))
            y += s.get_height()
        return box

    def _details(self, frame, a, sy, now):
        surf, built, hexid = self._panel
        if surf is None or hexid != a.hex or now - built > 0.5:
            surf = self._build_panel(a)
            self._panel = (surf, now, a.hex)
        r = surf.get_rect(centerx=CX, top=62 if sy > CY else 288)
        frame.blit(surf, r)
        self.panel_rect = r
        return r

    def _build_panel(self, a):
        w, h = 284, 132
        s = pygame.Surface((w, h))
        s.fill(C["outside"])
        pygame.draw.rect(s, C["panel"], s.get_rect(), border_radius=12)
        pygame.draw.rect(s, C["panel_edge"], s.get_rect(), 2, border_radius=12)
        t = self.text
        title = t.render(a.label() or (a.desc or tr("pn_unknown")).upper(), 30, C["ogn"] if a.src == "ogn" else C["tag"])
        s.blit(title, (14, 8))
        kind = " ".join(p for p in (a.reg if a.reg != a.label() else "", a.desc or a.type) if p)
        if a.src == "ogn":
            kind = "OGN" + (f"  {kind}" if kind and a.label() else "")
        alt = tr("pn_on_ground") if a.ground else (tr("pn_alt_unknown") if a.alt_m is None
                                                 else f"{a.alt_m:,.0f} m".replace(",", " "))
        vs = "" if a.vrate_ms is None or a.ground else f"   {a.vrate_ms:+.1f} m/s"
        spd = tr("pn_speed_unknown") if a.speed_kmh is None else f"{a.speed_kmh:.0f} km/h"
        trk = "" if a.track is None else f"   track {a.track:03.0f}°"
        lines = [
            kind[:34],
            alt + vs,
            spd + trk,
            tr("pn_at", dist=f"{a.dist:.1f}", deg=f"{a.bearing:03.0f}") + (f"   sq {a.squawk}" if a.squawk else ""),
        ]
        if getattr(a, "santa", False):
            lines[1] = tr("pn_santa", alt=f"{a.alt_m:,.0f}".replace(",", " "))
        y = 36
        for line in lines:
            if line:
                txt = t.render(line, 20, C["panel_text"])
                s.blit(txt, (14, y))
            y += 22
        s.set_colorkey(C["outside"])
        return s

    # --- Wi-Fi setup screen ---------------------------------------------------
    def draw_screen(self, lines):
        """Full-screen text page (Wi-Fi setup); returns the dirty rects.
        A line is (text, size, kind); kind "pair" takes (label, value), "qr" a matrix."""
        styles = {"title": (K["amber"], "bold"), "strong": (K["cyan"], "mono"), "text": (K["white"], "sans"),
                  "mono": (K["white"], "mono"), "warn": (K["amber"], "mono"), "fail": (K["red"], "mono"),
                  "dim": (K["dim"], "sans")}
        f = self.frame
        f.fill(K["bg"])
        pygame.draw.circle(f, K["divider"], (CX, CY), R_FACE - 1, 2)
        surfs = []
        pairs = []
        for i, (t, size, kind) in enumerate(lines):
            if kind == "pair":
                pairs.append((self.text.render(t[0], size, K["dim"], "mono"),
                              self.text.render(t[1], size, K["cyan"], "mono")))
                if i + 1 < len(lines) and lines[i + 1][2] == "pair":
                    continue
                surfs.append(self._pairs(pairs))   # consecutive pairs as one aligned block
                pairs = []
            elif kind == "qr":
                surfs.append(self._qr(t, size))
            else:
                color, face = styles.get(kind, styles["text"])
                surfs.append(self.text.render(t, size, color, face))
        gap = 6
        y = CY - (sum(s.get_height() for s in surfs) + gap * (len(surfs) - 1)) // 2
        for s in surfs:
            f.blit(s, s.get_rect(midtop=(CX, y)))
            y += s.get_height() + gap
        self.full = True       # the radar redraws everything when it comes back
        self.selected = None
        return [SCREEN.copy()]

    @staticmethod
    def _pairs(pairs):
        """Label / value rows, labels left-aligned in one column."""
        lw = max(label.get_width() for label, _ in pairs) + 12
        rows = [max(label.get_height(), value.get_height()) for label, value in pairs]
        s = pygame.Surface((lw + max(value.get_width() for _, value in pairs), sum(rows)))
        s.fill(K["bg"])
        y = 0
        for (label, value), h in zip(pairs, rows):
            s.blit(label, (0, y))
            s.blit(value, (lw, y))
            y += h
        return s

    @staticmethod
    def _qr(matrix, px):
        """QR code: dark modules on white, px pixels per module."""
        n = len(matrix)
        s = pygame.Surface((n * px, n * px))
        s.fill((255, 255, 255))
        for y, row in enumerate(matrix):
            x = 0
            while x < n:   # one rectangle per run of dark modules
                if row[x]:
                    start = x
                    while x < n and row[x]:
                        x += 1
                    s.fill((0, 0, 0), (start * px, y * px, (x - start) * px, px))
                else:
                    x += 1
        return s

    # --- touch --------------------------------------------------------------
    def hit(self, x, y):
        """Return the hex of the aircraft at (x, y), or None."""
        best, best_d = None, 30.0
        for hexid, sx, sy, tag in self.hits:
            d = math.hypot(sx - x, sy - y)
            if d < best_d or (best is None and tag is not None and tag.collidepoint(x, y)):
                best, best_d = hexid, min(d, best_d)
        return best

    def select(self, hexid, now):
        self.selected = hexid
        self.selected_until = now + self.cfg["details_seconds"]
        self._panel = (None, 0.0, None)

    def tap_on_panel(self, x, y):
        return self.panel_rect is not None and self.panel_rect.collidepoint(x, y)
