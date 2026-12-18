#!/usr/bin/env python3
"""
Send a 1px relative pointer nudge via Linux /dev/uinput after app startup.

On Raspberry Pi OS (mutter Wayland), if the mouse has never moved since reboot,
the compositor keeps showing the default desktop cursor and does not deliver
wl_pointer::enter to a newly mapped fullscreen window. A 1px nudge (below the
app's 6px cursor-wake threshold) hands pointer ownership to the fullscreen window
so its CursorVisible(false) takes effect automatically after reboot.
"""
from __future__ import annotations

import fcntl
import os
import struct
import sys
import time

UI_SET_EVBIT = 0x40045564
UI_SET_KEYBIT = 0x40045565
UI_SET_RELBIT = 0x40045566
UI_DEV_SETUP = 0x405C5503
UI_DEV_CREATE = 0x5501
UI_DEV_DESTROY = 0x5502

EV_SYN = 0x00
EV_KEY = 0x01
EV_REL = 0x02
REL_X = 0x00
REL_Y = 0x01
BTN_LEFT = 0x110


def nudge_once() -> None:
    if not os.path.exists("/dev/uinput"):
        return
    fd = os.open("/dev/uinput", os.O_WRONLY | os.O_NONBLOCK)
    try:
        fcntl.ioctl(fd, UI_SET_EVBIT, EV_KEY)
        fcntl.ioctl(fd, UI_SET_KEYBIT, BTN_LEFT)
        fcntl.ioctl(fd, UI_SET_EVBIT, EV_REL)
        fcntl.ioctl(fd, UI_SET_RELBIT, REL_X)
        fcntl.ioctl(fd, UI_SET_RELBIT, REL_Y)
        setup = struct.pack("HHHH80sI", 0x03, 0x1234, 0x5678, 1, b"photo-frame-cursor-nudge", 0)
        fcntl.ioctl(fd, UI_DEV_SETUP, setup)
        fcntl.ioctl(fd, UI_DEV_CREATE)
        time.sleep(0.25)

        def emit(ev_type: int, code: int, value: int) -> None:
            os.write(fd, struct.pack("llHHi", 0, 0, ev_type, code, value))

        emit(EV_REL, REL_X, 1)
        emit(EV_SYN, 0, 0)
        time.sleep(0.05)
        emit(EV_REL, REL_X, -1)
        emit(EV_SYN, 0, 0)
        time.sleep(0.1)
    finally:
        try:
            fcntl.ioctl(fd, UI_DEV_DESTROY)
        except OSError:
            pass
        os.close(fd)


def main() -> int:
    # Cold boot on Pi 3 takes ~10-15s for initial weather fetch + first frame + 3s idle hide
    delays = [16.0, 10.0]
    for delay in delays:
        time.sleep(delay)
        try:
            nudge_once()
        except Exception as exc:
            sys.stderr.write(f"[nudge_cursor] warning: {exc}\n")
            return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
