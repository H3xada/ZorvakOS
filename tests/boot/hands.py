"""A mouse and a keyboard made with uinput: presses one place on the screen, then types "hi".

Usage: hands.py X,Y WIDTH,HEIGHT, both as the desktop counts them.
"""

import fcntl
import os
import struct
import sys
import time

SET_EV, SET_KEY, SET_ABS = 0x40045564, 0x40045565, 0x40045567
SETUP, ABS_SETUP, CREATE = 0x405C5503, 0x401C5504, 0x5501
SYN, KEY, ABS = 0, 1, 3
LEFT, H, I = 0x110, 35, 23
MOST = 10000


def device(name: bytes, keys: list[int], axes: tuple[int, ...] = ()) -> int:
    fd = os.open("/dev/uinput", os.O_WRONLY)
    fcntl.ioctl(fd, SET_EV, KEY)
    for key in keys:
        fcntl.ioctl(fd, SET_KEY, key)
    if axes:
        fcntl.ioctl(fd, SET_EV, ABS)
    for axis in axes:
        fcntl.ioctl(fd, SET_ABS, axis)
        fcntl.ioctl(fd, ABS_SETUP, struct.pack("H2x6i", axis, 0, 0, MOST, 0, 0, 0))
    fcntl.ioctl(fd, SETUP, struct.pack("4H80sI", 3, 1, 1, 1, name, 0))
    fcntl.ioctl(fd, CREATE)
    return fd


def tell(fd: int, *events: tuple[int, int, int]) -> None:
    for kind, code, value in (*events, (SYN, 0, 0)):
        os.write(fd, struct.pack("qqHHi", 0, 0, kind, code, value))
    time.sleep(0.15)


(x, y), (width, height) = ([float(n) for n in pair.split(",")] for pair in sys.argv[1:3])
mouse = device(b"test mouse", [LEFT], (0, 1))
keyboard = device(b"test keyboard", list(range(1, 100)))
time.sleep(3)  # until the desktop and libinput have found them
tell(mouse, (ABS, 0, round((x - 20) / width * MOST)), (ABS, 1, round(y / height * MOST)))
tell(mouse, (ABS, 0, round(x / width * MOST)))
time.sleep(1)
for state in (1, 0):
    tell(mouse, (KEY, LEFT, state))
time.sleep(2)
for letter in (H, I):
    for state in (1, 0):
        tell(keyboard, (KEY, letter, state))
time.sleep(2)
