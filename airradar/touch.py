"""Taps from the HyperPixel 2.1 Round touch controller (ft5x06), read straight
from evdev without blocking. No extra Python packages needed."""
import errno
import logging
import os
import re
import struct
import time

log = logging.getLogger(__name__)

EV_SYN, EV_KEY, EV_ABS = 0, 1, 3
ABS_X, ABS_Y, ABS_MT_X, ABS_MT_Y = 0x00, 0x01, 0x35, 0x36
BTN_TOUCH = 0x14A
EVENT = struct.Struct("llHHi")  # struct input_event with native long time fields
TAP_MAX_MOVE = 40               # px: further than this is a swipe, not a tap
RETRY_S = 10.0
LONG_PRESS_S = 1.5              # hold this long: quick settings menu


def find_touch_device(name="ft5x06"):
    try:
        with open("/proc/bus/input/devices") as f:
            blocks = f.read().split("\n\n")
    except OSError:
        return None
    for block in blocks:
        if name in block:
            m = re.search(r"Handlers=.*?(event\d+)", block)
            if m:
                return "/dev/input/" + m.group(1)
    return None


class Touch:
    def __init__(self, size=480, swap_xy=False, invert_x=False, invert_y=False):
        self.size = size
        self.swap_xy, self.invert_x, self.invert_y = swap_xy, invert_x, invert_y
        self.fd = None
        self.next_try = 0.0
        self.buf = b""
        self.x = self.y = None
        self.down = False
        self.start = None
        self.t_down = 0.0
        self.long_fired = False
        self._open()

    def _open(self):
        self.next_try = time.monotonic() + RETRY_S
        dev = find_touch_device()
        if not dev:
            log.warning("No ft5x06 touch device found; will retry")
            return
        try:
            self.fd = os.open(dev, os.O_RDONLY | os.O_NONBLOCK)
            log.info("Touch: %s", dev)
        except OSError as e:
            log.warning("Cannot open touch device %s: %s", dev, e)

    def _map(self, x, y):
        if self.swap_xy:
            x, y = y, x
        if self.invert_x:
            x = self.size - 1 - x
        if self.invert_y:
            y = self.size - 1 - y
        return x, y

    def poll(self):
        if self.fd is None:
            if time.monotonic() >= self.next_try:
                self._open()
            return []
        try:
            self.buf += os.read(self.fd, EVENT.size * 64)
        except BlockingIOError:
            pass
        except OSError as e:
            if e.errno != errno.EAGAIN:
                log.warning("Touch device lost: %s", e)
                os.close(self.fd)
                self.fd = None
            return []
        taps = []
        n = len(self.buf) // EVENT.size
        for i in range(n):
            _, _, etype, code, value = EVENT.unpack_from(self.buf, i * EVENT.size)
            if etype == EV_ABS and code in (ABS_X, ABS_MT_X):
                self.x = value
            elif etype == EV_ABS and code in (ABS_Y, ABS_MT_Y):
                self.y = value
            elif etype == EV_KEY and code == BTN_TOUCH:
                self.down = bool(value)
                if not value and self.start and self.x is not None:
                    sx, sy = self.start
                    if not self.long_fired and abs(self.x - sx) + abs(self.y - sy) <= TAP_MAX_MOVE:
                        taps.append(("tap",) + self._map(sx, sy))
                    self.start = None
            elif etype == EV_SYN and self.down and self.start is None and self.x is not None:
                self.start = (self.x, self.y)
                self.t_down = time.monotonic()
                self.long_fired = False
        self.buf = self.buf[n * EVENT.size:]
        if (self.down and self.start and not self.long_fired
                and time.monotonic() - self.t_down >= LONG_PRESS_S
                and abs(self.x - self.start[0]) + abs(self.y - self.start[1]) <= TAP_MAX_MOVE):
            self.long_fired = True
            taps.append(("longpress",))
        return taps
