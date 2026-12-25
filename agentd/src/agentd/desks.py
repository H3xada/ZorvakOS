"""Hidden desktops: each has a screen, mouse, keyboard and programs of its own that no monitor shows.

So several agents can work at once, without fighting over the person's mouse
or getting in each other's windows. A hidden desktop is KWin, the program that
also draws the person's desktop, drawing into memory, with its own message bus.
It runs as the person, so programs find the person's files and settings.
system_files/usr/libexec/zorvak-desk starts it.

Nobody has to be signed in for one.
"""

import contextlib
import os
import pwd
import re
import shutil
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path

from .base import ActionError
from .config import Config
from .desktop import Desktop, find_person, on
from .processes import Processes
from .watch import News, Watch

SESSION = os.environ.get("AGENTD_DESK_SESSION", "/usr/libexec/zorvak-desk")
OWN_FILES = ".local/share/zorvak-desks"  # in the person's home: what programs keep for one hidden desktop
START_LIMIT = 30
NEEDS_MB = 500  # free memory without which a hidden desktop would only slow everything down
NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,30}")


def free_memory_mb() -> int:
    return int(re.search(r"MemAvailable:\s+(\d+)", Path("/proc/meminfo").read_text()).group(1)) // 1024


def person() -> pwd.struct_passwd:
    """Whoever is signed in, or else the first account of a person."""
    with contextlib.suppress(RuntimeError):
        return pwd.getpwnam(find_person().user)
    if os.getuid() != 0:
        return pwd.getpwuid(os.getuid())
    people = [a for a in pwd.getpwall() if 1000 <= a.pw_uid < 60000 and Path(a.pw_dir).is_dir()
              and not a.pw_shell.endswith(("nologin", "false"))]  # fmt: skip
    if not people:
        raise ActionError("This computer has no account of a person yet, and a hidden desktop belongs to one")
    return min(people, key=lambda a: a.pw_uid)


class Desk:
    """One hidden desktop. It starts when something on it is first needed."""

    def __init__(self, name: str, size: tuple[int, int], config: Config, processes: Processes, news: News,
                 started: Callable[[], None]):  # fmt: skip
        self.name, self.size = name, size
        self.parts: dict[str, object] = {}  # see PerDesktop
        self.runtime = config.socket.parent / "desks" / name
        self.closed = False
        self._processes, self._news, self._started = processes, news, started
        self._watch = lambda: Watch(config, processes, news, self)
        self.watch: Watch | None = None
        self._session: subprocess.Popen | None = None
        self._desktop: Desktop | None = None
        self._waiter: threading.Thread | None = None
        self._lock = threading.RLock()

    @property
    def session(self) -> subprocess.Popen | None:
        """What keeps it going, when it runs."""
        return self._session if self._desktop is not None else None

    @property
    def is_open(self) -> bool:
        return self.session is not None

    def desktop(self) -> Desktop:
        with self._lock:
            if self.closed:
                raise ActionError(f"The hidden desktop {self.name} is closed. desk_open opens one, and "
                                  "desk_use without a name goes to the person's desktop")  # fmt: skip
            if self._desktop is None:
                self._start()
            return self._desktop

    def _start(self) -> None:
        if free_memory_mb() < NEEDS_MB:
            raise ActionError(f"Only {free_memory_mb()} MB of memory is free, too little for a hidden desktop; close something")
        account = person()
        own = Path(account.pw_dir) / OWN_FILES / self.name
        self._clean(own)
        self.runtime.parent.mkdir(mode=0o711, exist_ok=True)
        self.runtime.mkdir(mode=0o700)
        os.chown(self.runtime, account.pw_uid, account.pw_gid)
        share = f"{account.pw_dir}/.local/share"
        env = {
            "XDG_RUNTIME_DIR": str(self.runtime),
            "DBUS_SESSION_BUS_ADDRESS": f"unix:path={self.runtime}/bus",
            "WAYLAND_DISPLAY": "wayland-0",
            "XDG_CURRENT_DESKTOP": "KDE", "XDG_SESSION_TYPE": "wayland",
            "KDE_FULL_SESSION": "true", "KDE_SESSION_VERSION": "6",
            "XDG_DATA_DIRS": f"{share}/flatpak/exports/share:/var/lib/flatpak/exports/share:/usr/local/share:/usr/share",
            # Programs only describe what they show when told that someone reads it.
            "GNOME_ACCESSIBILITY": "1", "QT_ACCESSIBILITY": "1", "QT_LINUX_ACCESSIBILITY_ALWAYS_ACTIVE": "1",
            # A browser refuses to share its folder with the one that the person has open.
            "ZORVAK_BROWSER_PROFILE": str(own / "browser"),
        }  # fmt: skip
        log = self.runtime.parent / f"{self.name}.log"
        log.touch(mode=0o600)
        with on(self), open(log, "wb") as output:
            session = self._processes.start(
                [SESSION, *map(str, self.size)], user=account.pw_name, env=env,
                stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT,
            )  # fmt: skip
        ready, limit = self.runtime / "ready", time.monotonic() + START_LIMIT
        while not ready.exists():
            if session.poll() is not None or time.monotonic() > limit:
                self._processes.end(session)
                said = log.read_text(errors="replace")[-1000:].strip()
                self._clean(own)
                raise ActionError(f"The hidden desktop {self.name} did not start: {said}")
            time.sleep(0.02)
        env.update(line.split("=", 1) for line in ready.read_text().splitlines())
        self._session, self._desktop = session, Desktop(account.pw_name, Path(account.pw_dir), env)
        self.watch = self._watch()
        self.watch.start()
        with on(self):
            self._started()
        self._waiter = threading.Thread(target=self._wait, args=(session, own), daemon=True)
        self._waiter.start()

    def _wait(self, session: subprocess.Popen, own: Path) -> None:
        """It can end by itself too, and then starts anew when needed."""
        session.wait()
        self._processes.end(session)  # what started with it
        with self._lock:
            self._desktop = None
            self.watch.end()
            self.parts.clear()
            if self.closed:
                self._clean(own)
            else:
                self._news.add(f"The hidden desktop {self.name} ended, and what was open on it closed", "problem",
                               desk=self.name)  # fmt: skip

    def _clean(self, own: Path) -> None:
        for folder in (self.runtime, own):
            # Programs show the person's files in here, such as the document portal in doc. Those must not be deleted.
            for mount in _mounts(folder):
                subprocess.run(["umount", "--lazy", "--", str(mount)], capture_output=True)
            if not _mounts(folder):
                shutil.rmtree(folder, ignore_errors=True)
        self.runtime.with_suffix(".log").unlink(missing_ok=True)

    def close(self) -> None:
        self.closed = True  # first, so that nothing starts it again
        self._processes.end_desk(self.name)
        if self._waiter is not None:
            self._waiter.join(5)  # it clears up, and the name is free after that

    def memory_mb(self) -> int:
        """What everything on it takes, with a fair share of what programs have in common."""
        total = 0
        for pid in self._processes.of_desk(self.name):
            with contextlib.suppress(OSError, AttributeError):
                text = Path(f"/proc/{pid}/smaps_rollup").read_text()
                total += int(re.search(r"^Pss:\s+(\d+)", text, re.M).group(1))
        return total // 1024


def _mounts(folder: Path) -> list[Path]:
    """What is mounted in a folder, the innermost first."""
    lines = Path("/proc/self/mountinfo").read_text().splitlines()
    places = [Path(re.sub(r"\\([0-7]{3})", lambda code: chr(int(code[1], 8)), line.split()[4])) for line in lines]
    return [place for place in reversed(places) if place.is_relative_to(folder)]


def _birth(pid: int) -> str:
    """Tells a process from a later one with the same number."""
    return Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[19]


def _parent(pid: int) -> int:
    return int(Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[1])


class Desks:
    """All hidden desktops, and which agent works on which."""

    def __init__(self, config: Config, processes: Processes, news: News, started: Callable[[], None]):
        self._make = lambda name, size: Desk(name, size, config, processes, news, started)
        self._processes = processes
        self._desks: dict[str, Desk] = {}
        self._agents: dict[int, tuple[str, object]] = {}  # process: its birth, where it chose to work
        self._lock = threading.RLock()
        shutil.rmtree(config.socket.parent / "desks", ignore_errors=True)  # agentd ended without closing them

    def open(self) -> list[Desk]:
        return [desk for desk in list(self._desks.values()) if not desk.closed]

    def get(self, name: str) -> Desk:
        desk = self._desks.get(name)
        if desk is None or desk.closed:
            if self._processes.is_stopped(name):
                raise ActionError(f"The owner stopped the agent on {name}")
            there = ", ".join(d.name for d in self.open()) or "none"
            raise ActionError(f"There is no hidden desktop named {name}; open now: {there}")
        return desk

    def add(self, name: str, size: tuple[int, int]) -> Desk:
        """A new one, with a name of its own when none is given."""
        with self._lock:
            if not name:
                name = next(f"desk-{n}" for n in range(1, 1000) if f"desk-{n}" not in self._desks or self._desks[f"desk-{n}"].closed)
            if not NAME.fullmatch(name):
                raise ActionError("A name has up to 31 small letters, digits and -")
            if self._processes.is_stopped(name):
                raise ActionError(f"The owner stopped the agent on {name}; choose another name")
            if name in self._desks and not self._desks[name].closed:
                raise ActionError(f"There already is a hidden desktop named {name}")
            desk = self._desks[name] = self._make(name, size)
            return desk

    # Which agent works where

    def adopted(self, pid: int) -> None:
        """An agent that "aictl agent" started; all it starts itself works where it does."""
        self._remember(pid, ...)

    def _remember(self, pid: int, desk) -> None:
        with self._lock:
            for old in list(self._agents):
                if not Path(f"/proc/{old}").exists():
                    del self._agents[old]
            self._agents[pid] = _birth(pid), desk

    def _known(self, pid: int) -> int:
        """The closest of a process and those that started it which is known as an agent, or 0."""
        with contextlib.suppress(OSError, IndexError, ValueError):
            while pid > 1:
                if pid in self._agents and self._agents[pid][0] == _birth(pid):
                    return pid
                pid = _parent(pid)
        return 0

    def move(self, caller: dict, desk: Desk | None) -> None:
        """From now on this agent works there."""
        agent = self._known(caller["pid"])
        if not agent:
            # The MCP server's parent is the agent; on a command line it is the terminal.
            agent = _parent(caller["pid"]) if caller["via"] == "mcp" else os.getsid(caller["pid"])
        self._remember(agent, desk)

    def place(self, pid: int, desk: Desk) -> None:
        self._remember(pid, desk)

    def of(self, caller: dict) -> Desk | None:
        """Where the one who asks for an action works; None is the person's desktop."""
        if caller.get("named_desk"):
            return self.get(caller["named_desk"])
        known = self._known(caller["pid"])
        if known and self._agents[known][1] is not ...:
            return self._agents[known][1]
        # Codex does not pass its environment on to the MCP server, so the cgroup says it too.
        name = caller.get("desk") or self._processes.desk_of(caller["pid"])
        # A closed one is answered as well, so that nothing meant for it happens on the person's desktop.
        return (self._desks.get(name) or self.get(name)) if name else None
