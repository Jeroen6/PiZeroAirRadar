#!/usr/bin/python3
"""Print touch coordinates from the HyperPixel 2.1 Round (ft5x06) and draw a
dot where you touch. Ctrl+C to stop. Run with sudo.

Needs no extra Python packages: reads the evdev device directly.
"""
import re
import struct
import sys

EV_SYN, EV_KEY, EV_ABS = 0, 1, 3
ABS_X, ABS_Y, ABS_MT_X, ABS_MT_Y = 0x00, 0x01, 0x35, 0x36
BTN_TOUCH = 0x14A
EVENT = struct.Struct("llHHi")  # struct input_event (native long time fields)
SYS = "/sys/class/graphics/fb0/"


def find_touch_device():
    with open("/proc/bus/input/devices") as f:
        for block in f.read().split("\n\n"):
            if "ft5x06" in block:
                m = re.search(r"Handlers=.*?(event\d+)", block)
                if m:
                    return "/dev/input/" + m.group(1)
    return None


def fb_info():
    try:
        w, h = (int(v) for v in open(SYS + "virtual_size").read().split(","))
        bpp = int(open(SYS + "bits_per_pixel").read())
        stride = int(open(SYS + "stride").read())
        return w, h, bpp, stride
    except OSError:
        return None


def main():
    dev = find_touch_device()
    if not dev:
        sys.exit("No ft5x06 touch device found. Run airradar-check first.")
    info = fb_info()
    fb = open("/dev/fb0", "r+b") if info else None
    if info:
        w, h, bpp, stride = info
        dot = (b"\xff\xff" if bpp == 16 else b"\x00\xff\xff\xff")  # white / yellow
    print(f"Reading {dev}. Touch the screen; Ctrl+C to stop.")

    x = y = None
    down = False
    with open(dev, "rb") as f:
        try:
            while True:
                data = f.read(EVENT.size)
                _, _, etype, code, value = EVENT.unpack(data)
                if etype == EV_ABS and code in (ABS_X, ABS_MT_X):
                    x = value
                elif etype == EV_ABS and code in (ABS_Y, ABS_MT_Y):
                    y = value
                elif etype == EV_KEY and code == BTN_TOUCH:
                    down = bool(value)
                    if not down:
                        print("  release")
                elif etype == EV_SYN and down and x is not None and y is not None:
                    print(f"  x={x:3d} y={y:3d}")
                    if fb:
                        for yy in range(max(0, y - 3), min(h, y + 4)):
                            fb.seek(yy * stride + max(0, x - 3) * (bpp // 8))
                            fb.write(dot * (min(w, x + 4) - max(0, x - 3)))
                        fb.flush()
        except KeyboardInterrupt:
            print()


if __name__ == "__main__":
    main()
