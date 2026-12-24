"""The line to ZorvakOS Files.

Every window of it opens a socket (files/channel.cpp in this repository) that
takes requests and tells what happens in the window, one JSON object per line.
"""

import itertools
import json
import socket
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future
from pathlib import Path

from .base import ActionError


class FileWindow:
    """One open window."""

    def __init__(self, path: Path, tell: Callable[[str], None]):
        self.path, self._tell = path, tell
        self._numbers = itertools.count(1)
        self._waiting: dict[int, Future] = {}
        self._lock = threading.Lock()
        self.used = 0.0  # when an agent last worked in it
        self.is_open = True
        self._socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            self._socket.connect(str(path))
        except OSError:
            self._socket.close()
            raise
        threading.Thread(target=self._listen, daemon=True).start()

    def ask(self, do: str, timeout: float = 40, stopped: Callable[[], bool] = lambda: False, **request) -> object:
        number, answer = next(self._numbers), Future()
        self._waiting[number] = answer
        limit = time.monotonic() + timeout
        try:
            with self._lock:
                self._socket.sendall(json.dumps({"id": number, "do": do, **request}).encode() + b"\n")
            while True:
                try:
                    reply = answer.result(0.1)
                    break
                except TimeoutError:
                    if stopped():
                        raise ActionError("Agents were stopped") from None
                    if time.monotonic() > limit:
                        raise ActionError(f"The files app did not answer within {timeout:.0f} seconds") from None
        except OSError as error:
            raise ActionError(f"The files app closed: {error}") from None
        finally:
            self._waiting.pop(number, None)
        if "error" in reply:
            raise ActionError(reply["error"])
        return reply["result"]

    def _listen(self) -> None:
        with self._socket.makefile("rb") as stream:
            try:
                for line in stream:
                    message = json.loads(line)
                    if "event" in message:
                        self._tell(message["event"])
                    elif waiting := self._waiting.get(message["id"]):
                        waiting.set_result(message)
            except OSError:
                pass
        self.is_open = False
        self._socket.close()
        for waiting in list(self._waiting.values()):
            if not waiting.done():
                waiting.set_result({"error": "The files app closed"})


class FileWindows:
    """All open windows."""

    def __init__(self, folder: Callable[[], list[Path]], tell: Callable[[str], None]):
        self._find, self._tell = folder, tell
        self._windows: dict[Path, FileWindow] = {}
        self._lock = threading.Lock()

    def open(self) -> list[FileWindow]:
        with self._lock:
            paths = self._find()
            self._windows = {p: w for p, w in self._windows.items() if w.is_open and p in paths}
            for path in paths:
                if path not in self._windows:
                    try:
                        self._windows[path] = FileWindow(path, self._tell)
                    except ConnectionRefusedError:
                        path.unlink(missing_ok=True)  # left behind by a crash
                    except OSError:
                        pass
            return list(self._windows.values())
