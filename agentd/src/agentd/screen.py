"""agentd's side of screen control: talks to screen_helper.py.

The helper runs as the desktop user, because KWin only accepts clients from the
user's own session.
"""

import json
import os
import select
import subprocess
import threading
import time

from .desktop import find_desktop
from .processes import Processes

HELPER = os.environ.get(
    "AGENTD_SCREEN_HELPER", "/usr/libexec/agentd-screen/bin/python3 -m agentd.screen_helper"
).split()


class Screen:
    def __init__(self, processes: Processes):
        self._processes = processes
        self._helper: subprocess.Popen | None = None
        self._buffer = b""
        self._lock = threading.Lock()

    def call(self, method: str, timeout: float = 40, **args) -> dict:
        with self._lock:
            if self._helper is None or self._helper.poll() is not None:
                self._start()
            try:
                self._helper.stdin.write(json.dumps({"method": method, "args": args}).encode() + b"\n")
                self._helper.stdin.flush()
                reply = json.loads(self._read_line(timeout))
            except (OSError, ValueError) as error:
                self._discard()
                raise RuntimeError(f"Screen control stopped answering: {error}") from error
        if "error" in reply:
            raise RuntimeError(reply["error"])
        return reply["result"]

    def _start(self) -> None:
        self._discard()
        desktop = find_desktop()
        self._buffer = b""
        self._helper = self._processes.start(
            HELPER, user=desktop.user, env=desktop.env, stdin=subprocess.PIPE, stdout=subprocess.PIPE
        )
        ready = json.loads(self._read_line(30))
        if "error" in ready:
            self._discard()
            raise RuntimeError(f"Cannot control the screen: {ready['error']}")

    def _read_line(self, timeout: float) -> bytes:
        fd = self._helper.stdout.fileno()
        deadline = time.monotonic() + timeout
        while b"\n" not in self._buffer:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not select.select([fd], [], [], remaining)[0]:
                raise OSError(f"no answer within {timeout:.0f} seconds")
            chunk = os.read(fd, 1 << 20)
            if not chunk:
                raise OSError("the helper exited")
            self._buffer += chunk
        line, _, self._buffer = self._buffer.partition(b"\n")
        return line

    def _discard(self) -> None:
        if self._helper is not None:
            self._helper.kill()
            self._helper = None
