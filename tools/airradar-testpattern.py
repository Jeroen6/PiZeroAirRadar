#!/usr/bin/python3
"""Draw a radar-style test pattern straight to /dev/fb0 (no X, no pygame).

Checks: full 480x480 visible, circle is round (not stretched), colour order
(red top-left, green top-right, blue bottom-left, white bottom-right) and
orientation (the yellow N marker should be at the top of the case).
Run with sudo. Draws in well under a second on a Pi Zero W.
"""
import math
import sys
import time

FB = "/dev/fb0"
SYS = "/sys/class/graphics/fb0/"


def read_sys(name, default=None):
    try:
        with open(SYS + name) as f:
            return f.read().strip()
    except OSError:
        return default


def main():
    w, h = (int(v) for v in read_sys("virtual_size", "480,480").split(","))
    bpp = int(read_sys("bits_per_pixel", "16"))
    stride = int(read_sys("stride", str(w * bpp // 8)))
    if bpp not in (16, 32):
        sys.exit(f"Unsupported framebuffer depth: {bpp} bpp")

    def pack(r, g, b):
        if bpp == 16:
            v = ((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3)
            return v.to_bytes(2, "little")
        return bytes((b, g, r, 255))  # BGRA

    black = pack(0, 0, 0)
    bg = pack(4, 10, 28)
    grid = pack(16, 140, 48)
    red, green, blue, white = pack(255, 0, 0), pack(0, 255, 0), pack(0, 0, 255), pack(255, 255, 255)
    yellow = pack(255, 220, 0)
    bp = bpp // 8

    cx, cy = w // 2, h // 2
    radius = min(w, h) // 2
    outer = radius - 8

    print(f"Framebuffer {w}x{h}, {bpp} bpp, stride {stride}. Drawing...", flush=True)
    t0 = time.monotonic()

    # Build the frame in memory with slice operations (row spans, not single
    # pixels), so it takes well under a second even on a Pi Zero W.
    buf = bytearray(stride * h)

    def hline(y, x0, x1, col):
        if 0 <= y < h:
            x0, x1 = max(0, x0), min(w, x1)
            if x1 > x0:
                o = y * stride + x0 * bp
                buf[o:o + (x1 - x0) * bp] = col * (x1 - x0)

    def rect(x0, y0, x1, y1, col):
        for y in range(y0, y1):
            hline(y, x0, x1, col)

    def plot(x, y, col):
        if 0 <= x < w and 0 <= y < h:
            o = y * stride + x * bp
            buf[o:o + bp] = col

    # Background disc, black outside the round glass.
    for y in range(h):
        dy = y - cy + 0.5
        if abs(dy) < radius:
            half = int(math.sqrt(radius * radius - dy * dy))
            hline(y, cx - half, cx + half, bg)

    # Range rings, about 3 px thick.
    for k in (1, 2, 3, 4):
        rr = outer * k / 4
        steps = int(2 * math.pi * rr * 2)
        for i in range(steps):
            a = 2 * math.pi * i / steps
            ca, sa = math.cos(a), math.sin(a)
            for d in (-1, 0, 1):
                plot(int(round(cx + (rr + d) * ca)), int(round(cy + (rr + d) * sa)), grid)

    # Cross hairs.
    for t in (-1, 0):
        hline(cy + t, cx - outer, cx + outer, grid)
    for y in range(cy - outer, cy + outer):
        plot(cx - 1, y, grid)
        plot(cx, y, grid)

    # North marker, colour squares, centre dot.
    rect(cx - 10, cy - outer + 6, cx + 10, cy - outer + 34, yellow)
    off, half = int(outer * 0.45), 18
    for (sx, sy), col in {(-1, -1): red, (1, -1): green, (-1, 1): blue, (1, 1): white}.items():
        x, y = cx + sx * off, cy + sy * off
        rect(x - half, y - half, x + half, y + half, col)
    rect(cx - 4, cy - 4, cx + 4, cy + 4, white)

    with open(FB, "r+b") as fb:
        fb.write(buf)
    print(f"Done in {time.monotonic() - t0:.2f} s. Expect: green rings, yellow N marker at top, "
          "red/green/blue/white squares clockwise from top-left.")


if __name__ == "__main__":
    main()
