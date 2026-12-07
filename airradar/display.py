"""Where frames go: the Pi's framebuffer (/dev/fb0), a desktop window, or nowhere.

Each display has present(frame, dirty_rects), poll() -> list of events, close().
Events: ("tap", x, y), ("fps",), ("range",), ("quit",).
"""
import logging
import os
import struct

import pygame

log = logging.getLogger(__name__)

FBIOGET_VSCREENINFO = 0x4600
KDSETMODE, KD_TEXT, KD_GRAPHICS = 0x4B3A, 0, 1


def merge_bands(rects, height, gap=8):
    """Dirty rects to sorted, merged (top, bottom) row ranges."""
    spans = sorted((max(0, r.top), min(height, r.bottom)) for r in rects if r.height > 0 and r.width > 0)
    bands = []
    for top, bottom in spans:
        if bottom <= top:
            continue
        if bands and top <= bands[-1][1] + gap:
            if bottom > bands[-1][1]:
                bands[-1][1] = bottom
        else:
            bands.append([top, bottom])
    return bands


def merge_rects(rects):
    """Join overlapping rects when that does not add much area, so overlapping
    regions (an item's old and new position) are processed once."""
    out = []
    for r in sorted(rects, key=lambda r: (r.top, r.left)):
        for i, m in enumerate(out):
            if m.colliderect(r):
                u = m.union(r)
                if u.width * u.height <= 1.25 * (m.width * m.height + r.width * r.height):
                    out[i] = u
                    break
        else:
            out.append(pygame.Rect(r))
    return out


class Rotator:
    """Turns the picture clockwise by 0, 90, 180 or 270 degrees, for a display
    mounted rotated in its case, and maps taps back the other way.

    Only the dirty rectangles are rotated (exact 90-degree turns in SDL's C
    code), so the cost scales with what changed, not with the whole screen.
    """

    def __init__(self, degrees, size=480):
        self.degrees = int(degrees) % 360
        self.n = size
        self.out = pygame.Surface((size, size)) if self.degrees else None

    def rect(self, r):
        n, d = self.n, self.degrees
        if d == 90:
            return pygame.Rect(n - r.bottom, r.left, r.height, r.width)
        if d == 180:
            return pygame.Rect(n - r.right, n - r.bottom, r.width, r.height)
        if d == 270:
            return pygame.Rect(r.top, n - r.right, r.height, r.width)
        return pygame.Rect(r)

    def frame(self, frame, dirty):
        """Return (surface, dirty rects) as they should appear on the panel."""
        if not self.degrees:
            return frame, dirty
        out = []
        for r in merge_rects(dirty):
            r = r.clip(frame.get_rect())
            if r.width <= 0 or r.height <= 0:
                continue
            t = self.rect(r)
            self.out.blit(pygame.transform.rotate(frame.subsurface(r), -self.degrees), t)
            out.append(t)
        return self.out, out

    def tap(self, x, y):
        """Panel coordinates of a tap -> coordinates in the unrotated picture."""
        n, d = self.n - 1, self.degrees
        if d == 90:
            return y, n - x
        if d == 180:
            return n - x, n - y
        if d == 270:
            return n - y, x
        return x, y


class FramebufferDisplay:
    """Copies changed row bands of the frame into the Linux framebuffer.

    The frame is converted to the framebuffer's pixel format by an SDL blit into
    a matching surface, then each band is one contiguous memory copy.
    """

    def __init__(self, device="/dev/fb0", touch=None, console="/dev/tty0"):
        import fcntl
        import mmap

        self.touch = touch
        self.fd = os.open(device, os.O_RDWR)
        var = bytearray(160)
        fcntl.ioctl(self.fd, FBIOGET_VSCREENINFO, var)
        xres, yres, _xv, _yv, _xoff, yoff, bpp, _gray = struct.unpack_from("8I", var, 0)
        red, green, blue = (struct.unpack_from("3I", var, off) for off in (32, 44, 56))
        sysfs = f"/sys/class/graphics/{os.path.basename(device)}/stride"
        try:
            with open(sysfs) as f:
                stride = int(f.read())
        except (OSError, ValueError):
            stride = xres * bpp // 8
        if bpp not in (16, 32):
            raise RuntimeError(f"Unsupported framebuffer depth {bpp} bpp")
        masks = tuple(((1 << ln) - 1) << off for off, ln, _ in (red, green, blue)) + (0,)
        self.w, self.h, self.bpp, self.stride = xres, yres, bpp, stride
        self.base = yoff * stride
        self.mm = mmap.mmap(self.fd, self.base + stride * yres, mmap.MAP_SHARED,
                            mmap.PROT_READ | mmap.PROT_WRITE)
        self.surf = pygame.Surface((xres, yres), 0, bpp, masks)
        self.pitch = self.surf.get_pitch()
        log.info("Framebuffer %s: %dx%d, %d bpp, stride %d, masks %s",
                 device, xres, yres, bpp, stride, [hex(m) for m in masks[:3]])
        if (xres, yres) != (480, 480):
            log.warning("Framebuffer is %dx%d, expected 480x480", xres, yres)

        # Stop the text console drawing its cursor and messages over the radar.
        self.console_fd = None
        try:
            self.console_fd = os.open(console, os.O_RDWR | os.O_NOCTTY)
            fcntl.ioctl(self.console_fd, KDSETMODE, KD_GRAPHICS)
        except OSError as e:
            log.warning("Cannot switch %s to graphics mode (%s); the console cursor may show", console, e)
            if self.console_fd is not None:
                os.close(self.console_fd)
                self.console_fd = None

    def present(self, frame, dirty):
        bands = merge_bands(dirty, min(self.h, frame.get_height()))
        if not bands:
            return
        fw = min(self.w, frame.get_width())
        for top, bottom in bands:
            self.surf.blit(frame, (0, top), (0, top, fw, bottom - top))
        proxy = self.surf.get_buffer()
        src = memoryview(proxy)
        try:
            mm, stride, pitch, base = self.mm, self.stride, self.pitch, self.base
            if pitch == stride:
                for top, bottom in bands:
                    mm[base + top * stride:base + bottom * stride] = src[top * pitch:bottom * pitch]
            else:
                row = min(pitch, stride)
                for top, bottom in bands:
                    for y in range(top, bottom):
                        o = base + y * stride
                        mm[o:o + row] = src[y * pitch:y * pitch + row]
        finally:
            src.release()
            del proxy

    def poll(self):
        return self.touch.poll() if self.touch else []

    def close(self):
        try:
            self.mm[self.base:self.base + self.stride * self.h] = bytes(self.stride * self.h)
        except (ValueError, OSError):
            pass
        if self.console_fd is not None:
            import fcntl
            try:
                fcntl.ioctl(self.console_fd, KDSETMODE, KD_TEXT)
            except OSError:
                pass
            os.close(self.console_fd)
        self.mm.close()
        os.close(self.fd)


class WindowDisplay:
    """480x480 window for running on a PC. Click = tap; right-click or M = hold
    (quick menu); F = fps; R = next range; Esc = quit."""

    def __init__(self, size=480):
        pygame.display.init()
        self.screen = pygame.display.set_mode((size, size))
        pygame.display.set_caption("PiZeroAirRadar")
        # Black everywhere except the round face, like the real display.
        key = (255, 0, 255)
        self.mask = pygame.Surface((size, size))
        self.mask.fill((0, 0, 0))
        pygame.draw.circle(self.mask, key, (size // 2, size // 2), size // 2)
        self.mask.set_colorkey(key)

    def present(self, frame, dirty):
        if not dirty:
            return
        self.screen.blit(frame, (0, 0))
        self.screen.blit(self.mask, (0, 0))
        pygame.display.flip()

    def poll(self):
        events = []
        for e in pygame.event.get():
            if e.type == pygame.QUIT:
                events.append(("quit",))
            elif e.type == pygame.MOUSEBUTTONUP and e.button == 1:
                events.append(("tap", e.pos[0], e.pos[1]))
            elif e.type == pygame.MOUSEBUTTONUP and e.button == 3:
                events.append(("longpress",))
            elif e.type == pygame.KEYDOWN:
                if e.key in (pygame.K_ESCAPE, pygame.K_q):
                    events.append(("quit",))
                elif e.key == pygame.K_f:
                    events.append(("fps",))
                elif e.key == pygame.K_r:
                    events.append(("range",))
                elif e.key == pygame.K_m:
                    events.append(("longpress",))
        return events

    def close(self):
        pygame.display.quit()


class HeadlessDisplay:
    """No output; for benchmarks and tests."""

    def present(self, frame, dirty):
        pass

    def poll(self):
        return []

    def close(self):
        pass
