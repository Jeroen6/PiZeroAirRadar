"""Radar drawing with pygame.

The grid, rings and labels are drawn once per range into a background surface.
Each frame only the regions that held moving things last frame are restored
from it, and the returned dirty rectangles tell the display which parts of the
screen changed. Nothing here loops over pixels in Python.
"""
import math

import pygame

W = H = 480
CX = CY = 240
SCREEN = pygame.Rect(0, 0, W, H)
R_FACE = 239      # visible round face
R_RING = 212      # outer range ring = configured range
R_COMPASS = 230   # N/E/S/W letters
RIM_FACTOR = 1.5  # aircraft out to 1.5x range show as a dot on the rim
TAG_LIMIT = R_FACE - 4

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
    "menu_on": (30, 165, 80),
    "menu_off": (60, 75, 100),
}
TRAIL_BANDS = 4   # fade steps along a trail (each one draw call)


def fmt_km(v):
    return f"{v:g}" if v >= 1 else f"{v:.1f}"


class Text:
    """Font and rendered-text cache (font.render is the slow part)."""

    def __init__(self):
        pygame.font.init()
        self.fonts = {}
        self.cache = {}

    def font(self, size):
        f = self.fonts.get(size)
        if f is None:
            f = self.fonts[size] = pygame.font.Font(None, size)
        return f

    def render(self, text, size, color):
        key = (text, size, color)
        s = self.cache.get(key)
        if s is None:
            if len(self.cache) > 600:
                self.cache.clear()
            s = self.cache[key] = self.font(size).render(text, True, color)
        return s


class Menu:
    """Quick settings drawn over the radar: big touch targets, opened by
    holding a finger on the screen. items() comes from the main loop."""

    W, H = 300, 300
    ROW = 58

    def __init__(self, text, state, now, timeout=15.0):
        self.text = text
        self.state = state       # {"trails": bool, "ground": bool, "range": "10 km", "wifi": bool}
        self.until = now + timeout
        self.timeout = timeout
        self.rect = pygame.Rect(0, 0, self.W, self.H)
        self.rect.center = (CX, CY)
        self.targets = []        # (screen rect, action)
        self.surface = self._build()

    def touch(self, now):
        self.until = now + self.timeout

    def update(self, state):
        self.state = state
        self.surface = self._build()

    def _build(self):
        t = self.text
        s = pygame.Surface((self.W, self.H))
        s.fill(C["outside"])
        box = s.get_rect()
        pygame.draw.rect(s, C["panel"], box, border_radius=16)
        pygame.draw.rect(s, C["panel_edge"], box, 2, border_radius=16)
        title = t.render("Quick settings", 26, C["north"])
        s.blit(title, title.get_rect(midtop=(self.W // 2, 12)))
        self.targets = []
        ox, oy = self.rect.topleft

        def target(r, action):
            self.targets.append((r.move(ox, oy), action))

        def toggle_row(y, label, on, action):
            s.blit(t.render(label, 24, C["panel_text"]), (20, y + 16))
            pill = pygame.Rect(self.W - 100, y + 10, 80, 38)
            pygame.draw.rect(s, C["menu_on"] if on else C["menu_off"], pill, border_radius=19)
            knob = (pill.right - 19, pill.centery) if on else (pill.left + 19, pill.centery)
            pygame.draw.circle(s, C["tag"], knob, 15)
            target(pygame.Rect(0, y, self.W, self.ROW), action)

        y = 48
        toggle_row(y, "Trails", self.state["trails"], "trails")
        y += self.ROW
        toggle_row(y, "Ground traffic", self.state["ground"], "ground")
        y += self.ROW
        s.blit(t.render("Range", 24, C["panel_text"]), (20, y + 16))
        for label, x, action in (("-", self.W - 150, "range-"), ("+", self.W - 60, "range+")):
            b = pygame.Rect(x, y + 8, 44, 42)
            pygame.draw.rect(s, C["menu_off"], b, border_radius=10)
            g = t.render(label, 34, C["tag"])
            s.blit(g, g.get_rect(center=b.center))
            target(b.inflate(16, 14), action)
        v = t.render(self.state["range"], 22, C["tag"])
        s.blit(v, v.get_rect(center=(self.W - 83, y + 29)))
        y += self.ROW + 12
        buttons = [("Wi-Fi setup", "wifi")] if self.state.get("wifi") else []
        buttons.append(("Close", "close"))
        bw = (self.W - 40 - 12 * (len(buttons) - 1)) // len(buttons)
        for i, (label, action) in enumerate(buttons):
            b = pygame.Rect(20 + i * (bw + 12), y, bw, 46)
            pygame.draw.rect(s, C["menu_off"] if action != "close" else C["menu_on"], b, border_radius=12)
            g = t.render(label, 22, C["tag"])
            s.blit(g, g.get_rect(center=b.center))
            target(b, action)
        s.set_colorkey(C["outside"])
        return s

    def draw(self, frame):
        frame.blit(self.surface, self.rect)
        return self.rect

    def hit(self, x, y):
        """Action at (x, y): an item, None for empty menu space, "close" outside."""
        for r, action in self.targets:
            if r.collidepoint(x, y):
                return action
        return None if self.rect.collidepoint(x, y) else "close"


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
        for deg, letter in ((0, "N"), (90, "E"), (180, "S"), (270, "W")):
            s = self.text.render(letter, 26, C["north"] if letter == "N" else C["compass"])
            bg.blit(s, s.get_rect(center=polar(R_COMPASS - (2 if deg in (0, 180) else 0), deg)))
        for k in (1, 2, 3, 4):
            r = R_RING * k / 4
            label = fmt_km(km * k / 4) + (" km" if k == 4 else "")
            s = self.text.render(label, 17, C["label"])
            bg.blit(s, (CX + r - s.get_width() - 3, CY - s.get_height()))
        pygame.draw.line(bg, C["ring"], (CX - 4, CY), (CX + 4, CY))
        pygame.draw.line(bg, C["ring"], (CX, CY - 4), (CX, CY + 4))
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
            if vec_s and (a.vx or a.vy):
                end = (sx + a.vx * vec_s * ppk, sy - a.vy * vec_s * ppk)
                add(pygame.draw.aaline(frame, C["vector"], (sx, sy), end))

        obstacles = [pygame.Rect(round(x) - 9, round(y) - 9, 18, 18) for x, y in pos.values()]
        placed = []
        hits = []
        for a in inside:
            sx, sy = pos[a.hex]
            add(self._symbol(frame, a, sx, sy))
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
                lines = [(f"Connecting to {status.label}...", 24, C["warn"])]
            else:
                head = "No data" if age is None else f"No new data for {int(age)} s"
                lines = [(head, 30, C["warn"])]
                if status.error:
                    err = status.error if len(status.error) <= 44 else status.error[:41] + "..."
                    lines.append((err, 17, C["dim"]))
                lines.append(("Retrying automatically", 17, C["dim"]))
            add(self._message(frame, lines, CY + 60))
        elif not inside:
            s = self.text.render(f"No aircraft within {fmt_km(km)} km", 20, C["dim"])
            r = s.get_rect(center=(CX, CY + 60))
            frame.blit(s, r)
            add(r)

        # Footer: data credit (required by adsb.fi's terms) and aircraft count.
        s = self.text.render(f"{status.label}  ·  {len(inside)}", 17, C["dim"])
        r = s.get_rect(center=(CX, H - 34))
        frame.blit(s, r)
        add(r)

        if self.menu is not None:
            if now > self.menu.until:
                self.menu = None
            else:
                add(self.menu.draw(frame))

        if now < self.toast_until:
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

    def _symbol(self, frame, a, sx, sy):
        if a.track is None or not (a.vx or a.vy):
            color = C["plane_still"] if a.track is None else C["plane"]
            return pygame.draw.circle(frame, color, (round(sx), round(sy)), 4)
        t = math.radians(a.track)
        dx, dy = math.sin(t), -math.cos(t)
        pts = [(sx + dx * 9, sy + dy * 9),
               (sx - dx * 6 - dy * 5, sy - dy * 6 + dx * 5),
               (sx - dx * 3, sy - dy * 3),
               (sx - dx * 6 + dy * 5, sy - dy * 6 - dx * 5)]
        r = pygame.draw.polygon(frame, C["plane"], pts)
        pygame.draw.aalines(frame, C["plane"], True, pts)
        return r.inflate(2, 2)

    def _tag_surface(self, a):
        alt = "GND" if a.ground else ("" if a.alt_m is None else f"{round(a.alt_m, -1):.0f} m")
        line2 = " ".join(p for p in (a.type, alt) if p)
        key = (a.label(), line2)
        s = self.tag_cache.get(key)
        if s is None:
            if len(self.tag_cache) > 300:
                self.tag_cache.clear()
            l1 = self.text.render(key[0], 18, C["tag"])
            l2 = self.text.render(line2, 16, C["tag2"]) if line2 else None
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
        candidates = [(x + 11, y - h + 2), (x + 11, y - 2), (x - 11 - w, y - h + 2),
                      (x - 11 - w, y - 2), (x - w // 2, y - 12 - h), (x - w // 2, y + 12)]
        own = pygame.Rect(x - 9, y - 9, 18, 18)
        pref = self.tag_pref.get(hexid, 0)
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
        title = t.render(a.label(), 30, C["tag"])
        s.blit(title, (14, 8))
        kind = " ".join(p for p in (a.reg if a.reg != a.label() else "", a.desc or a.type) if p)
        alt = "on ground" if a.ground else ("alt ?" if a.alt_m is None else f"{a.alt_m:,.0f} m".replace(",", " "))
        vs = "" if a.vrate_ms is None or a.ground else f"   {a.vrate_ms:+.1f} m/s"
        spd = "speed ?" if a.speed_kmh is None else f"{a.speed_kmh:.0f} km/h"
        trk = "" if a.track is None else f"   track {a.track:03.0f}°"
        lines = [
            kind[:34],
            alt + vs,
            spd + trk,
            f"{a.dist:.1f} km at {a.bearing:03.0f}°" + (f"   sq {a.squawk}" if a.squawk else ""),
        ]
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
        """Full-screen text page (Wi-Fi setup); returns the dirty rects."""
        colors = {"title": C["north"], "strong": C["tag"], "text": C["panel_text"],
                  "warn": C["warn"], "dim": C["dim"]}
        f = self.frame
        f.fill(C["outside"])
        pygame.draw.circle(f, C["face"], (CX, CY), R_FACE)
        pygame.draw.circle(f, C["ring_dim"], (CX, CY), R_RING, 1)
        surfs = [self._qr(t, size) if kind == "qr" else self.text.render(t, size, colors.get(kind, C["panel_text"]))
                 for t, size, kind in lines]
        gap = 8
        y = CY - (sum(s.get_height() for s in surfs) + gap * (len(surfs) - 1)) // 2
        for s in surfs:
            f.blit(s, s.get_rect(midtop=(CX, y)))
            y += s.get_height() + gap
        self.full = True       # the radar redraws everything when it comes back
        self.selected = None
        return [SCREEN.copy()]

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
