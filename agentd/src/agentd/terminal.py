"""Controlling the ZorvakOS terminal from the inside.

The terminal is kitty. It answers on a socket that only the person's own
account and root can open. Through it an agent works in the same terminals the
person sees: it reads their text exactly, knows when a command ends and with
which exit code, and types into whatever runs there.
"""

import base64
import ctypes
import json
import os
import socket
import time
from collections.abc import Callable
from pathlib import Path

from .base import ActionError

VERSION = [0, 40, 0]  # of kitty's control protocol; what is used here has been there since
END = b"\x1b\\"
# What a terminal remembers; terminal_watcher.py sets the last two.
NAME, ENDED, PRINTED = "zorvak_name", "zorvak_ended", "zorvak_printed"
NOT_STARTED = 1.5  # seconds after which a command that did not start will not
# Shells keep what this takes off the line, and Ctrl+Y brings it back.
CLEAR_LINE = "\x05\x15"


SETRESUID = 117 if os.uname().machine == "x86_64" else 147


def _connect_as_owner(line: socket.socket, path: Path) -> None:
    """Connect as the person whose terminal it is, because kitty turns everyone else away, root too.

    os.seteuid would change all of agentd; the system call itself changes only
    the thread that makes it.
    """
    call, unchanged = ctypes.CDLL(None, use_errno=True).syscall, ctypes.c_long(-1)
    owner, own = path.stat().st_uid, os.geteuid()
    if owner == own:
        line.connect(str(path))
        return
    if call(ctypes.c_long(SETRESUID), unchanged, ctypes.c_long(owner), unchanged):
        raise OSError(ctypes.get_errno(), "Could not become the owner of the terminal")
    try:
        line.connect(str(path))
    finally:
        if call(ctypes.c_long(SETRESUID), unchanged, ctypes.c_long(own), unchanged):
            os._exit(1)  # never goes on with the wrong rights; systemd starts agentd again


class Terminal:
    """One terminal: a tab, or a part of a split one."""

    def __init__(self, window: dict, shown: bool, os_window: int):
        self.id, self.pid, self.title, self.folder = window["id"], window["pid"], window["title"], window["cwd"]
        self.lines, self.columns = window["lines"], window["columns"]
        self.at_prompt = window["at_prompt"]
        self.command, self.exit_code = window["last_reported_cmdline"], window["last_cmd_exit_status"]
        self.name = window["user_vars"].get(NAME) or f"screen-{self.id}"
        self.ended = int(window["user_vars"].get(ENDED, 0))
        self.printed = json.loads(window["user_vars"].get(PRINTED, "{}"))
        self.shown, self.os_window = shown, os_window
        self.programs = [" ".join(p["cmdline"] or []) for p in window["foreground_processes"]]
        self.shell = Path((window["cmdline"] or [""])[0]).name.lstrip("-")


class Terminals:
    def __init__(self, path: Callable[[], Path]):
        self._path = path

    @property
    def is_open(self) -> bool:
        try:
            self.list()
            return True
        except (ActionError, RuntimeError):
            return False

    def _send(self, *messages: tuple[str, dict], answer: bool = True) -> object:
        data = b"".join(
            b"\x1bP@kitty-cmd"
            + json.dumps({"cmd": c, "version": VERSION, "no_response": not answer, "payload": p}).encode() + END
            for c, p in messages
        )  # fmt: skip
        reply = b""
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as line:
            line.settimeout(10)
            try:
                _connect_as_owner(line, self._path())
                line.sendall(data)
                while answer and not reply.endswith(END):
                    part = line.recv(1 << 20)
                    if not part:
                        raise ActionError("The terminal closed")
                    reply += part
            except TimeoutError:
                raise ActionError("The terminal does not answer") from None
            except OSError:
                raise ActionError("The ZorvakOS terminal is not open") from None
        if not answer:
            return None
        found = json.loads(reply.partition(b"@kitty-cmd")[2][: -len(END)])
        if not found["ok"]:
            raise ActionError(found["error"])
        return found.get("data")

    def list(self) -> list[Terminal]:
        return [
            Terminal(window, tab["is_active"], os_window["id"])
            for os_window in json.loads(self._send(("ls", {})))
            for tab in os_window["tabs"]
            for window in tab["windows"]
        ]

    def find(self, name: str) -> Terminal | None:
        found = [t for t in self.list() if t.name == name]
        return found[0] if found else None

    def _now(self, terminal: Terminal) -> Terminal | None:
        return next((t for t in self.list() if t.id == terminal.id), None)

    def text(self, terminal: Terminal, extent: str = "screen") -> str:
        return self._send(("get-text", {"match": f"id:{terminal.id}", "extent": extent})) or ""

    def open(self, name: str, folder: str) -> Terminal:
        self._send(("launch", {"args": [], "type": "tab", "cwd": folder, "var": [f"{NAME}={name}"],
                               "tab_title": name}))  # fmt: skip
        return self.wait_ready(name)

    def rename(self, terminal: Terminal, name: str) -> Terminal:
        self._send(("set-user-vars", {"match": f"id:{terminal.id}", "var": [f"{NAME}={name}"]}))
        self._send(("set-tab-title", {"match": f"window_id:{terminal.id}", "title": name}))
        return self.wait_ready(name)

    def wait_ready(self, name: str) -> Terminal:
        """Wait for the shell in a new terminal to ask for its first command."""
        limit = time.monotonic() + 15
        while time.monotonic() < limit:
            found = self.find(name)
            if found is not None and found.at_prompt:
                return found
            time.sleep(0.05)
        raise ActionError(f"The shell in terminal {name} did not start")

    def close(self, terminal: Terminal) -> None:
        self._send(("close-window", {"match": f"id:{terminal.id}"}))

    # Working in one

    def _typing(self, terminal: Terminal, text: str, paste: str = "disable") -> tuple[str, dict]:
        data = f"base64:{base64.b64encode(text.encode()).decode()}"
        return "send-text", {"match": f"id:{terminal.id}", "data": data, "bracketed_paste": paste}

    def run(self, terminal: Terminal, command: str, timeout: float) -> dict:
        command = command.strip("\n")
        if "\n" in command and terminal.shell in ("bash", "sh"):
            command = f"{{ {command}\n}}"  # as one command, so that it ends once
        # What the person had begun to type is taken off the line first, never run.
        self._send(self._typing(terminal, CLEAR_LINE), self._typing(terminal, command, "auto"),
                   self._typing(terminal, "\r"), answer=False)  # fmt: skip
        return self.wait(terminal, timeout, starting=True)

    def type(self, terminal: Terminal, text: str, timeout: float) -> dict:
        self._send(self._typing(terminal, text.replace("\n", "\r")), answer=False)
        return self.wait(terminal, timeout, starting=terminal.at_prompt)

    def wait(self, terminal: Terminal, timeout: float, starting: bool = False) -> dict:
        """Wait for the command to end, and give what it printed so far."""
        started, now = time.monotonic(), terminal
        while True:
            waited = time.monotonic() - started
            now = self._now(terminal)
            if now is None:  # the shell ended, and its terminal with it
                return {"output": "", "exit_code": None, "still_running": False}
            if now.ended > terminal.ended or (not starting and now.at_prompt):
                return {"output": self._output(now), "exit_code": now.exit_code, "still_running": False}
            if starting and now.at_prompt and waited > min(NOT_STARTED, timeout):
                # Nothing to run, such as a comment, or something the shell could not read.
                return {"output": self.last_lines(now), "exit_code": None, "still_running": False}
            if waited >= timeout:
                output = self.last_lines(now) if now.at_prompt else self.text(now, "last_cmd_output")
                return {"output": output, "exit_code": None, "still_running": True}
            time.sleep(0.02 if waited < 1 else 0.1)

    def _output(self, terminal: Terminal) -> str:
        """Everything the last command printed; terminal_watcher.py says what kitty leaves out."""
        last = terminal.printed.get("last", "")
        if terminal.printed.get("only"):
            return last
        output = self.text(terminal, "last_cmd_output")
        return output + ("" if terminal.printed.get("goes_on") else "\n") + last if last else output

    def last_lines(self, terminal: Terminal, count: int = 10) -> str:
        return "\n".join(self.text(terminal).rstrip().splitlines()[-count:])
