#!/usr/bin/python3
"""Draw a radar-style test pattern straight to /dev/fb0 (no X, no pygame).

Checks: full 480x480 visible, circle is round (not stretched), colour order
(red top-left, green top-right, blue bottom-left, white bottom-right) and
orientation (the yellow N marker should be at the top of the case).
Run with sudo. Takes up to a minute on a Pi Zero W (pure Python, once).
"""
import math
import sys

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

    cx, cy = (w - 1) / 2, (h - 1) / 2
    outer = min(w, h) / 2 - 8
    rings = [outer * k / 4 for k in (1, 2, 3, 4)]
    swatch = 36
    sq = {  # centre of each colour square
        (-1, -1): red, (1, -1): green, (-1, 1): blue, (1, 1): white,
    }
    off = outer * 0.45

    print(f"Framebuffer {w}x{h}, {bpp} bpp, stride {stride}. Drawing...", flush=True)
    with open(FB, "r+b") as fb:
        for y in range(h):
            dy = y - cy
            row = bytearray()
            for x in range(w):
                dx = x - cx
                r = math.hypot(dx, dy)
                if r > min(w, h) / 2:
                    px = black
                elif any(abs(r - rr) < 1.5 for rr in rings) or (r < outer and (abs(dx) < 1 or abs(dy) < 1)):
                    px = grid
                elif r < 4:
                    px = white
                elif abs(dx) < 10 and outer - 34 < -dy < outer - 6:
                    px = yellow  # north marker
                else:
                    px = bg
                    for (sx, sy), col in sq.items():
                        if abs(dx - sx * off) < swatch / 2 and abs(dy - sy * off) < swatch / 2:
                            px = col
                            break
                row += px
            fb.seek(y * stride)
            fb.write(row)
    print("Done. Expect: green rings, yellow N marker at top, red/green/blue/white squares clockwise from top-left.")


if __name__ == "__main__":
    main()
