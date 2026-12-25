"""New files in folders, told by the kernel, so that waiting for one costs nothing."""

import ctypes
import os
import select
import struct
from collections.abc import Callable
from pathlib import Path

CLOSE_WRITE, MOVED_FROM, MOVED_TO, CREATE, DELETE = 0x8, 0x40, 0x80, 0x100, 0x200
DELETE_SELF, MOVE_SELF, IGNORED, IS_DIR, ONLY_DIR = 0x400, 0x800, 0x8000, 0x40000000, 0x01000000
# What programs name a file while it is not finished yet.
UNFINISHED = (".part", ".crdownload", ".tmp", ".download", ".partial", ".filepart", ".swp")


def is_unfinished(name: str) -> bool:
    return name.startswith((".", "~$")) or name.lower().endswith((*UNFINISHED, "~"))


class Arrivals:
    """Calls arrived(path) once for each file that is new in a followed folder and complete."""

    def __init__(self, arrived: Callable[[Path], None]):
        self._arrived = arrived
        self._libc = ctypes.CDLL(None, use_errno=True)
        self._fd = self._libc.inotify_init1(os.O_NONBLOCK | os.O_CLOEXEC)
        if self._fd < 0:
            raise OSError(ctypes.get_errno(), "The kernel does not tell about files")
        self._woken = os.eventfd(0, os.EFD_NONBLOCK | os.EFD_CLOEXEC)
        self._folders: dict[int, Path] = {}
        self._there: dict[int, set[str]] = {}

    def follow(self, folders: set[Path]) -> set[Path]:
        """Follow exactly these folders; returns those that do not exist now."""
        for number, folder in list(self._folders.items()):
            if folder not in folders:
                self._libc.inotify_rm_watch(self._fd, number)
                self._forget(number)
        missing = set()
        for folder in folders - set(self._folders.values()):
            events = CLOSE_WRITE | MOVED_FROM | MOVED_TO | DELETE | DELETE_SELF | MOVE_SELF | ONLY_DIR
            number = self._libc.inotify_add_watch(self._fd, os.fsencode(folder), ctypes.c_uint32(events))
            if number < 0:
                missing.add(folder)
                continue
            self._folders[number] = folder
            self._there[number] = set(os.listdir(folder))
        return missing

    def _forget(self, number: int) -> None:
        self._folders.pop(number, None)
        self._there.pop(number, None)

    def wait(self, seconds: float) -> None:
        """Pass on what arrives, for about this long at most, or until wake."""
        ready = select.select([self._fd, self._woken], [], [], seconds)[0]
        if self._woken in ready:
            os.eventfd_read(self._woken)
        if self._fd not in ready:
            return
        data, place = os.read(self._fd, 1 << 16), 0
        while place < len(data):
            number, event, _, length = struct.unpack_from("iIII", data, place)
            name = os.fsdecode(data[place + 16 : place + 16 + length].rstrip(b"\0"))
            place += 16 + length
            if number in self._folders:
                self._happened(number, event, name)

    def _happened(self, number: int, event: int, name: str) -> None:
        folder, there = self._folders[number], self._there[number]
        if event & (DELETE_SELF | MOVE_SELF | IGNORED):
            self._libc.inotify_rm_watch(self._fd, number)
            self._forget(number)
        elif event & (DELETE | MOVED_FROM):
            there.discard(name)
        elif event & (CLOSE_WRITE | MOVED_TO) and not event & IS_DIR and name not in there and not is_unfinished(name):
            path = folder / name
            try:
                # Some browsers first put an empty file in the place of the one that comes.
                complete = path.is_file() and path.stat().st_size > 0
            except OSError:
                return
            if complete:
                there.add(name)
                self._arrived(path)

    def wake(self) -> None:
        """End a wait at once, from another thread."""
        os.eventfd_write(self._woken, 1)

    def close(self) -> None:
        os.close(self._fd)
        os.close(self._woken)
