"""What every group of actions shares: paths, restore points and system tools."""

import os
import subprocess
import threading
import time
from pathlib import Path

from .config import Config
from .desktop import find_desktop
from .hiding import redact
from .history import History
from .journal import Journal
from .processes import Processes
from .undo import UndoStore

# Copying one of these to make it undoable would copy most of the disk.
TOO_BROAD = {"/", "/boot", "/etc", "/home", "/ostree", "/sysroot", "/usr", "/var", "/var/home"}
KEEP_OUTPUTS = 100


class ActionError(RuntimeError):
    pass


def system(*command: str, timeout: float = 1800, stdin: str | None = None) -> str:
    """Run a system tool to its end; a stop does not cut it off halfway."""
    options = {"stdin": subprocess.DEVNULL} if stdin is None else {"input": stdin}
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=timeout, **options)
    except FileNotFoundError:
        raise ActionError(f"This system has no {command[0]}") from None
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        raise ActionError(f"{command[0]} failed ({result.returncode}): {detail}")
    return result.stdout.strip()


class Base:
    def __init__(self, config: Config, journal: Journal, processes: Processes):
        self._config = config
        self._journal = journal
        self._processes = processes
        self._undo = UndoStore(config)
        self._history = History(config, self._undo, processes)
        self._current = threading.local()
        self._undo.by_itself = lambda: getattr(self._current, "caller", {}).get("via") == "automation"
        self._news = None  # set by the service: what happens on this computer

    @property
    def _id(self) -> int:
        """The log number of the action this thread is carrying out."""
        return self._current.id

    # While an undo runs an action backwards, that action makes no restore point
    # of its own. How to reverse it again becomes part of the undo.

    @property
    def _reversing(self) -> bool:
        return getattr(self._current, "collecting", None) is not None

    def _checkpoint(self, label: str) -> None:
        if not self._reversing:
            self._history.changing(self._id)
            self._undo.checkpoint(self._id, redact(label))

    def _keep(self, label: str, paths: list[Path]) -> None:
        if not self._reversing:
            self._undo.save_paths(self._id, redact(label), paths)

    def _reversible(self, label: str, action: str, **args) -> None:
        if self._reversing:
            self._current.collecting.append({"action": action, "args": args, "label": redact(label)})
        else:
            self._undo.save_reverse(self._id, redact(label), action, args)

    def _path(self, path: str) -> Path:
        if path == "~" or path.startswith("~/"):
            path = str(find_desktop().home) + path[1:]
        if not path.startswith("/"):
            raise ActionError(f"Use a full path that starts with / or ~/, not {path!r}")
        return Path(os.path.normpath(path))

    def _changeable(self, path: str) -> Path:
        target = self._path(path)
        if str(target) in TOO_BROAD:
            raise ActionError(f"{target} is too broad for a file action; use shell_run")
        return target

    def _open_in_desktop(self, command: list[str], env: dict | None = None, ended=None) -> dict:
        """Ended is called with the number of this step once the program has closed."""
        desktop = find_desktop()
        logs = self._config.state / "apps"
        logs.mkdir(exist_ok=True, mode=0o700)
        log = logs / f"{self._id}.log"
        with open(log, "wb") as output:
            child = self._processes.start(
                command, user=desktop.user, env={**desktop.env, **(env or {})},
                stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT,
            )  # fmt: skip
        if ended is not None:
            number = self._id
            threading.Thread(target=lambda: (child.wait(), ended(number)), daemon=True).start()
        time.sleep(1)
        if child.poll() not in (None, 0):
            raise ActionError(f"It closed with an error: {log.read_text(errors='replace')[-2000:]}")
        return {"pid": child.pid, "output_file": str(log)}

    @staticmethod
    def _make_parents(path: Path) -> None:
        """Create missing folders, owned like the folder they are created in."""
        missing = []
        while not path.exists():
            missing.append(path)
            path = path.parent
        owner = path.stat()
        for folder in reversed(missing):
            folder.mkdir()
            os.chown(folder, owner.st_uid, owner.st_gid)

    def _short(self, text: str, limit: int, name: str) -> str:
        """Cut the middle out of a long text and keep all of it in a file."""
        if limit <= 0 or len(text) <= limit:
            return text
        folder = self._config.state / "output"
        folder.mkdir(exist_ok=True, mode=0o700)
        file = folder / f"{self._id}-{name}.txt"
        file.write_text(text, encoding="utf-8")
        for old in sorted(folder.iterdir(), key=lambda f: f.stat().st_mtime)[:-KEEP_OUTPUTS]:
            old.unlink(missing_ok=True)
        half = limit // 2
        return (f"{text[:half]}\n... {len(text) - 2 * half} characters left out; all of it is in "
                f"{file} ...\n{text[-half:]}")  # fmt: skip
