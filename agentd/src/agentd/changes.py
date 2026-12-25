"""Finding out what a step changed: which files, what they were before, and who wrote them."""

import contextlib
import ctypes
import difflib
import hashlib
import json
import os
import re
import stat
import struct
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from .hiding import SECRET_FILE, redact
from .processes import DESK, Processes

HASHED = 16 * 1024 * 1024  # bigger files are told apart by size and time
MOST_HASHED = 256 * 1024 * 1024  # of one step
MOST_CHANGES = 100_000
COMPARED = 256 * 1024
LONGEST_DIFF = 12_000
# Programs keep rewriting these. Putting back an old copy under a running program would break it.
PASSING = re.compile(r"(?:^|/)(?:\.cache|\.local/share/baloo|\.local/share/zorvak-browser|\.config/zorvak-browser|"
                     r"\.agentd-snapshots)(?:/|$)")  # fmt: skip


class Budget:
    """How much may still be read to tell contents apart, so that a huge step does not take minutes."""

    def __init__(self):
        self.left = MOST_HASHED

    def takes(self, size: int) -> bool:
        self.left -= size
        return self.left >= 0


def look(path: Path | str, budget: Budget | None = None) -> str:
    """What is at a path, in a few words that same() can compare. Empty when there is nothing."""
    try:
        info = os.lstat(path)
    except OSError:
        return ""
    who = [stat.S_IMODE(info.st_mode), info.st_uid, info.st_gid]
    if stat.S_ISDIR(info.st_mode):
        return json.dumps(["folder", *who])
    if stat.S_ISLNK(info.st_mode):
        return json.dumps(["link", *who[1:], os.fsencode(os.readlink(path)).decode("utf-8", "surrogateescape")])
    if not stat.S_ISREG(info.st_mode):
        return json.dumps(["other"])
    digest = ""
    if info.st_size <= HASHED and (budget is None or budget.takes(info.st_size)):
        with contextlib.suppress(OSError), open(path, "rb") as f:
            digest = hashlib.blake2b(f.read(), digest_size=16).hexdigest()
    return json.dumps(["file", *who, info.st_size, info.st_mtime_ns, digest])


def same(one: str, other: str) -> bool:
    if one == other:
        return True
    a, b = (json.loads(s) if s else [""] for s in (one, other))
    if a[0] != "file" or b[0] != "file":
        return False
    # The time only matters where the contents were not read.
    return a[:5] == b[:5] and (a[6] == b[6] if a[6] and b[6] else a[5] == b[5])


def kind(seen: str) -> str:
    return json.loads(seen)[0] if seen else ""


PERSON = "/"  # no desktop has this name
AGENT = 0  # the agent whose step it was, as far as anyone can tell
OTHERS = 1  # also a program that is not this agent's, so it has to stay
ANOTHER_AGENT = 2  # only an agent on another desktop, in a step of its own
UNCERTAIN = 3  # perhaps an agent on another desktop, which worked at the same time
SHARED = 4  # this agent, and one on another desktop
ITS_OWN = (AGENT, UNCERTAIN, SHARED)  # what counts as changed by the step


@dataclass
class Change:
    path: str
    before: str
    after: str
    source: Path | None  # where the old version still is
    now: Path  # where the new version is
    theirs: int = AGENT  # who wrote it


def _alike(a: os.stat_result, b: os.stat_result) -> bool:
    return (a.st_mode, a.st_uid, a.st_gid) == (b.st_mode, b.st_uid, b.st_gid) and (
        stat.S_ISDIR(a.st_mode) or (a.st_size, a.st_mtime_ns) == (b.st_size, b.st_mtime_ns)
    )


def _entry(path: Path) -> os.stat_result | None:
    try:
        return os.lstat(path)
    except OSError:
        return None


class TooMany(RuntimeError):
    pass


class Comparison:
    """Compares places as they were and as they are."""

    def __init__(self):
        self.found: dict[str, Change] = {}
        self._budget = Budget()

    def place(self, before: Path, after: Path, name: str, deep: bool = True) -> None:
        """One path and, when deep, everything in it. Before and after may be copies; name is the real path."""
        old, new = _entry(before), _entry(after)
        if (old is None and new is None) or PASSING.search(name) or name in self.found:
            return
        if old is None or new is None or not _alike(old, new):
            self._note(before, after, name)
        folders = [p for p, s in ((before, old), (after, new)) if s is not None and stat.S_ISDIR(s.st_mode)]
        if folders and (deep or old is None or new is None):
            names: set[str] = set()
            for folder in folders:
                with contextlib.suppress(OSError):
                    names.update(os.listdir(folder))
            for child in sorted(names):
                self.place(before / child, after / child, f"{name.rstrip('/')}/{child}")

    def _note(self, before: Path, after: Path, name: str) -> None:
        was, now = look(before, self._budget), look(after, self._budget)
        if same(was, now) or "other" in (kind(was), kind(now)):
            return
        if len(self.found) >= MOST_CHANGES:
            raise TooMany(f"It changed more than {MOST_CHANGES} files")
        self.found[name] = Change(name, was, now, before if kind(was) == "file" else None, after)

    def snapshots(self, before: Path, after: Path, name: str) -> None:
        """Two Btrfs snapshots of one place. Only what differs is read, however much there is."""
        touched = _touched(before, after)
        if touched is None:
            return self.place(before, after, name)
        for path, moved in sorted(touched.items()):
            if path:
                self.place(before / path, after / path, f"{name}/{path}", deep=moved)


_FIELD = re.compile(rb"(?:\\.|[^\s\\])+")
_ESCAPED = re.compile(rb"\\([0-7]{3}|.)", re.S)
_LETTERS = {b"a": b"\a", b"b": b"\b", b"e": b"\x1b", b"f": b"\f", b"n": b"\n", b"r": b"\r", b"t": b"\t", b"v": b"\v"}


def _unescape(text: bytes) -> str:
    def one(match: re.Match) -> bytes:
        code = match.group(1)
        return bytes([int(code, 8)]) if len(code) == 3 else _LETTERS.get(code, code)

    return os.fsdecode(_ESCAPED.sub(one, text))


def _touched(before: Path, after: Path) -> dict[str, bool] | None:
    """Paths that Btrfs says differ, and whether they were moved, so that what is in them has to be looked at too."""
    send = subprocess.Popen(["btrfs", "send", "-q", "--no-data", "-p", str(before), str(after)],
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)  # fmt: skip
    dump = subprocess.Popen(["btrfs", "receive", "--dump"], stdin=send.stdout, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, env={**os.environ, "LC_ALL": "C"})  # fmt: skip
    send.stdout.close()
    root = f"./{after.name}"
    touched: dict[str, bool] = {}
    for line in dump.stdout:
        operation, *fields = _FIELD.findall(line)
        if operation == b"snapshot" or not fields:
            continue
        paths = [_unescape(fields[0])]
        if operation == b"rename" and len(fields) > 1:
            paths.append(_unescape(fields[1].removeprefix(b"dest=")))
        for path in paths:
            path = path.removeprefix(root).lstrip("/")
            # New things first get a passing name such as o259-7-0.
            if not re.fullmatch(r"o\d+-\d+-\d+(/.*)?", path):
                touched[path] = touched.get(path, False) or operation == b"rename"
    if dump.wait() or send.wait():
        return None
    return touched


def difference(change: Change) -> str:
    """What changed in a text file, as a diff. Nothing for other files and for those that hold secrets."""
    if "folder" in (kind(change.before), kind(change.after)) or SECRET_FILE.search(change.path):
        return ""
    sides = []
    for seen, path in ((change.before, change.source), (change.after, change.now)):
        if kind(seen) != "file":
            sides.append([])
            continue
        if json.loads(seen)[4] > COMPARED:
            return ""
        try:
            sides.append(path.read_text(encoding="utf-8").splitlines())
        except (OSError, UnicodeDecodeError):
            return ""
    lines = list(difflib.unified_diff(*sides, lineterm="", n=2))[2:]
    text = redact("\n".join(lines))
    return text if len(text) <= LONGEST_DIFF else f"{text[:LONGEST_DIFF]}\n..."


@dataclass
class Written:
    """Who wrote which files while a step ran, each file by its device and number."""

    desk: str
    crowded: bool = False  # agents on other desktops worked at the same time
    own: set[tuple[int, int]] = field(default_factory=set)
    agents: set[tuple[int, int]] = field(default_factory=set)
    others: set[tuple[int, int]] = field(default_factory=set)

    def who(self, file: Path, device: int | None = None) -> int:
        """The device is that of the live folder when the file is looked at in a snapshot of it."""
        if not (self.crowded or self.others):
            return AGENT
        # Databases write into helper files next to them in ways the kernel does not report.
        ends = [end for end in ("-wal", "-shm", "-journal") if str(file).endswith(end)]
        numbers = set()
        for path in (file, *(Path(str(file).removesuffix(end)) for end in ends)):
            with contextlib.suppress(OSError):
                info = os.lstat(path)
                numbers.add((device or info.st_dev, info.st_ino))
        if numbers & self.others:
            return OTHERS
        if numbers & self.agents:
            return SHARED if numbers & self.own else ANOTHER_AGENT
        return UNCERTAIN if self.crowded and not numbers & self.own else AGENT


class Writers:
    """Notes who writes which files while agents work.

    Without this, a letter that the person saves while an agent runs a long
    command would count as the agent's, and so would what an agent on another
    desktop does meanwhile. The kernel tells who writes (fanotify); it is only
    asked while a step runs.
    """

    CLOSE_WRITE, MODIFY = 0x8, 0x2
    EVENT = struct.Struct("=IBBHQii")

    def __init__(self, processes: Processes, places: list[Path]):
        self._processes, self._places = processes, places
        self._written: dict[int, Written] = {}  # by step that is running
        self._lock = threading.Lock()
        self._reading = threading.Lock()
        self._working = threading.Event()
        self._libc = ctypes.CDLL(None, use_errno=True)
        self._known: dict[int, str | None] = {}
        self._known_since = 0.0
        self._own = _cgroup(os.getpid())
        self._agents = re.sub(r"^/sys/fs/cgroup(/unified)?", "", str(processes.group))
        # Without an agent cgroup nobody can say which programs are the agents'. It also takes root.
        self._fd = -1
        if processes.has_cgroup:
            self._fd = self._libc.fanotify_init(0x1 | 0x2 | 0x10, os.O_RDONLY | os.O_LARGEFILE | os.O_CLOEXEC)
        if self._fd >= 0:
            threading.Thread(target=self._read, daemon=True).start()

    def start(self, step: int, desk: str = "") -> None:
        with self._lock:
            if self._fd >= 0 and not self._written:
                for place in self._places:  # each stands for its whole file system
                    self._mark(0x1, self.CLOSE_WRITE | self.MODIFY, place)
                self._working.set()
            new = self._written[step] = Written(desk)
            for other in self._written.values():
                if other.desk != desk:
                    other.crowded = new.crowded = True

    def end(self, step: int) -> Written:
        """Who wrote what since the step started."""
        if self._fd >= 0:
            self._take()  # what the kernel noted up to now
        with self._lock:
            written = self._written.pop(step, None) or Written("")
            if self._fd >= 0 and not self._written:
                self._mark(0x80, 0, Path("/"))
                self._working.clear()
            return written

    def close(self) -> None:
        """The kernel gives each user only 128 of these."""
        with self._reading:
            if self._fd >= 0:
                os.close(self._fd)
            self._fd = -1
            self._working.clear()

    def _mark(self, what: int, events: int, place: Path) -> None:
        self._libc.fanotify_mark(self._fd, what | 0x100, ctypes.c_uint64(events), -100, os.fsencode(place))

    def _read(self) -> None:
        while self._working.wait():
            self._take()
            # Who wrote it can only be told while that program still runs.
            time.sleep(0.005 if any(w.crowded for w in list(self._written.values())) else 0.05)

    def _take(self) -> None:
        with self._reading, contextlib.suppress(BlockingIOError):
            while self._fd >= 0:
                self._sort(os.read(self._fd, 1 << 16))

    def _sort(self, data: bytes) -> None:
        offset, now = 0, time.monotonic()
        if now - self._known_since > 2:  # process numbers are used again
            self._known, self._known_since = {}, now
        while offset + self.EVENT.size <= len(data):
            length, _, _, _, _, fd, pid = self.EVENT.unpack_from(data, offset)
            offset += length
            if fd < 0:
                continue
            try:
                if pid not in self._known:
                    self._known[pid] = self._writer(pid)
                self._note(os.fstat(fd), self._known[pid])
            finally:
                os.close(fd)

    def _note(self, info: os.stat_result, writer: str | None) -> None:
        if writer is None:
            return
        with self._lock:
            for written in self._written.values():
                kind = written.others if writer == PERSON else written.own if writer == written.desk else written.agents
                kind.add((info.st_dev, info.st_ino))

    def _writer(self, pid: int) -> str | None:
        """The desktop of the agent whose program this is, PERSON for anyone else's, and None if that is not known.

        A program that ended already is not known. It is taken for the agent's, because those of people stay open.
        """
        group = _cgroup(pid)
        if group == self._agents:
            return ""
        if group.startswith(f"{self._agents}/"):
            return group.removeprefix(f"{self._agents}/").partition("/")[0].removeprefix(DESK)
        # What agentd does itself, it does for an agent.
        if not group or pid == os.getpid() or _parent(pid) == os.getpid() or (group == self._own and group != "/"):
            return None
        return PERSON


def _cgroup(pid: int) -> str:
    try:
        return Path(f"/proc/{pid}/cgroup").read_text().rpartition("::")[2].strip()
    except OSError:
        return ""


def _parent(pid: int) -> int:
    try:
        return int(Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[1])
    except (OSError, IndexError, ValueError):
        return 0
