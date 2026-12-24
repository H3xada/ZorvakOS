"""A terminal that stays open between actions, so folder, variables and programs persist."""

import base64
import os
import pwd
import re
import select
import subprocess
import termios
import time

from .processes import Processes

# The prompt marks where a command's output ends and carries its exit code.
PROMPT = re.compile(rb"\x1e(\d+)\x1e")
START = """exec <"$0" >"$0" 2>&1; export TERM=dumb PAGER=cat GIT_PAGER=cat SYSTEMD_PAGER=cat
exec env PS1='\\036$?\\036' PS2= HISTFILE= bash --norc --noprofile --noediting -i"""


class ShellSession:
    def __init__(self, processes: Processes, user: str, cwd: str | None):
        self.user = user
        self._terminal, terminal = os.openpty()
        try:
            settings = termios.tcgetattr(terminal)
            settings[1] &= ~termios.OPOST
            settings[3] &= ~termios.ECHO
            termios.tcsetattr(terminal, termios.TCSANOW, settings)
            name = os.ttyname(terminal)
            account = pwd.getpwnam(user)
            if account.pw_uid != os.getuid():
                os.chown(name, account.pw_uid, account.pw_gid)
            self._process = processes.start(
                ["/bin/bash", "-c", START, name], user=user, cwd=cwd,
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )  # fmt: skip
            self.busy = True
            self.read(10)
        finally:
            # Only now: a terminal nobody has open yet reads as closed.
            os.close(terminal)

    @property
    def open(self) -> bool:
        return self._process.poll() is None

    def run(self, command: str, timeout: float) -> dict:
        # One line whatever the command holds, so the prompt appears exactly once.
        # A terminal takes at most 4096 bytes a line, so the parts add up in a variable.
        encoded = base64.b64encode(command.encode()).decode()
        parts = [encoded[i : i + 3000] for i in range(0, len(encoded), 3000)]
        for index, part in enumerate(parts):
            self.busy = True
            self._write(f"__agentd{'+' if index else ''}={part}\n".encode())
            self.read(10)
        self.busy = True
        self._write(b'eval "$(base64 -d <<< "$__agentd")"\n')
        return self.read(timeout)

    def type(self, text: str, timeout: float) -> dict:
        self._write(text.encode())
        return self.read(timeout)

    def _write(self, data: bytes) -> None:
        while data:
            data = data[os.write(self._terminal, data[:4000]) :]

    def read(self, timeout: float) -> dict:
        """Collect output until the prompt is back, the shell ends, or time is up."""
        output, deadline, exit_code = b"", time.monotonic() + timeout, None
        while self.busy:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not select.select([self._terminal], [], [], remaining)[0]:
                break
            try:
                output += os.read(self._terminal, 1 << 16)
            except OSError:  # the shell ended
                self.busy = False
                exit_code = self._process.wait(5)
                break
            if found := PROMPT.search(output):
                output, exit_code, self.busy = output[: found.start()], int(found.group(1)), False
        return {"output": output.decode("utf-8", "replace"), "exit_code": exit_code, "still_running": self.busy}

    def close(self) -> None:
        self._process.kill()
        os.close(self._terminal)
