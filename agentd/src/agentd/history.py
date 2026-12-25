"""The time machine's memory: what every step was, which files it changed and what they were before.

Restore points (undo.py) hold whole folders and only the latest ones are kept.
Of each step, this keeps just the old versions of what it changed, which is
little, so it reaches much further back. way_back.py works out how to go back
with it, and timeline.py has the actions.
"""

import base64
import contextlib
import fcntl
import json
import logging
import os
import queue
import shutil
import sqlite3
import subprocess
import threading
import time
from pathlib import Path

from .changes import Change, Comparison, TooMany, Writers, difference
from .config import Config
from .feed import OWNER, UNSAID, agent_name, words
from .hiding import redact
from .processes import Processes
from .undo import UndoError, UndoStore

GIB = 1 << 30
MOST_STEPS = 20_000
MOST_DIFFS = 40  # of one step
ROW = 400  # bytes that remembering one changed file takes, about
BACK = {"undo", "timeline_go_back"}
FICLONE = 0x40049409
# Actions that only look are known by how their names end; the others are named here.
LOOKING = {"list", "read", "find", "get", "search", "tree", "shot", "watch", "windows", "status", "details", "progress",
           "tabs", "requests", "response", "picture", "commands", "output", "prefixes", "preview"}  # fmt: skip
LOOKS = {"log", "status", "restore_points", "overview", "find_actions", "events", "system_log", "background_show", "timeline_show",
         "permission_show", "phone_show"}  # fmt: skip
# These do something, but nothing that would have to be taken back.
HARMLESS = {"wait_for", "stop", "resume", "app_open", "app_show", "setting_show", "screen_focus", "screen_scroll",
            "files_open", "files_select", "files_tab", "files_filter", "editor_open", "browser_open", "browser_tab", "shell_close",
            "fork_create", "timeline_settings", "person_ask", "permission_set", "approval_answer", "phone_on",
            "phone_off", "phone_pair", "phone_remove", "memory_switch",
            "model_start", "model_stop", "app_bring", "skill_run", "skill_suggest", "automation_run", "task_run",
            "teach_start", "teach_stop"}  # fmt: skip
PROGRAM = "What the program did then, and anything it sent, can't be taken back from here."
WEBSITE = "What the website got can't be taken back."
WHY_NOT = {
    "browser": WEBSITE, "screen": PROGRAM,
    "editor": "Ctrl+Z in the editor takes it back.", "files": "Ctrl+Z in the files app takes it back, if it can be.",
    "disk_format": "What was on the disk is erased for good.",
    "system_update": "Use system_rollback to start the version before it.",
    "system_power": "It is done.",
    "network_wifi_connect": "The computer joined the network. Leave it from the network menu.",
    "shell_session": "It typed into a program that was running.",
    "timeline_clear": "What was cleared is gone.",
    "fork_discard": "A copy is deleted for good.",
    "teach": "What was learned was not saved yet, so how it was before is gone.",
}  # fmt: skip
SEEN = ("screen_", "browser_", "app_open", "app_bring", "app_show", "exe_run", "files_", "editor_", "setting_show", "background_set")
SCHEMA = """
CREATE TABLE IF NOT EXISTS steps (
    id INTEGER PRIMARY KEY, started REAL NOT NULL, ended REAL, agent TEXT NOT NULL, owner INTEGER NOT NULL,
    action TEXT NOT NULL, args TEXT NOT NULL, text TEXT NOT NULL, error TEXT NOT NULL DEFAULT '',
    back TEXT NOT NULL DEFAULT 'running', why TEXT NOT NULL DEFAULT '', reverse TEXT NOT NULL DEFAULT '[]',
    marks TEXT NOT NULL DEFAULT '[]', undone INTEGER NOT NULL DEFAULT 0, files INTEGER NOT NULL DEFAULT 0,
    bytes INTEGER NOT NULL DEFAULT 0, picture INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS changes (
    step INTEGER NOT NULL, number INTEGER NOT NULL, path TEXT NOT NULL, before TEXT NOT NULL, after TEXT NOT NULL,
    theirs INTEGER NOT NULL, diff TEXT NOT NULL, PRIMARY KEY (step, number)) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS changed_paths ON changes (path);
CREATE TABLE IF NOT EXISTS settings (name TEXT PRIMARY KEY, value TEXT NOT NULL);
"""
log = logging.getLogger("agentd")


def only_looks(action: str) -> bool:
    return action in LOOKS or ("_" in action and action.rpartition("_")[2] in LOOKING)


def why_not(action: str) -> str:
    return WHY_NOT.get(action) or WHY_NOT.get(action.partition("_")[0]) or "There is no way to take this back."


def clone(source: Path, target: Path) -> None:
    """Copy a file with everything about it. On Btrfs both share their space until one changes."""
    with open(source, "rb") as old, open(os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as new:
        try:
            fcntl.ioctl(new.fileno(), FICLONE, old.fileno())
        except OSError:
            shutil.copyfileobj(old, new, 1 << 20)
    info = os.stat(source)
    with contextlib.suppress(PermissionError):
        os.chown(target, info.st_uid, info.st_gid)
    shutil.copystat(source, target)


class History:
    def __init__(self, config: Config, undo: UndoStore, processes: Processes):
        self._config, self._undo = config, undo
        self.dir = config.state / "history"
        for folder in (self.dir, self.dir / "files", self.dir / "pictures"):
            folder.mkdir(exist_ok=True, mode=0o700)
        self._lock = threading.RLock()
        self._db = self._open()
        self._writers = Writers(processes, [config.home, config.etc])
        # Steps that go on after their answer, such as background jobs: "answered", "over" or neither yet.
        self._late: dict[int, str] = {}
        self._own: dict[int, list[Change]] = {}  # what a step that goes back says it changed
        self._work: queue.Queue = queue.Queue()
        self._ask_picture = None  # set by the service
        self._clear_up()
        threading.Thread(target=self._compare_homes, daemon=True).start()

    def _open(self) -> sqlite3.Connection:
        file = self.dir / "timeline.db"
        os.close(os.open(file, os.O_CREAT | os.O_RDWR, 0o600))
        db = sqlite3.connect(file, check_same_thread=False, isolation_level=None)
        try:
            db.executescript("PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL;" + SCHEMA)
        except sqlite3.DatabaseError as error:  # damaged, for example by a full disk; agents must still work
            log.info("The history cannot be read and starts anew: %s", error)
            db.close()
            for part in self.dir.glob("timeline.db*"):
                part.replace(part.with_name(f"broken-{part.name}"))
            return self._open()
        db.row_factory = sqlite3.Row
        return db

    def _clear_up(self) -> None:
        """agentd may have been cut off in the middle of a step."""
        self.write("UPDATE steps SET back = 'unknown', ended = started, why = ? WHERE back = 'running'",
                   "It was cut off, so what it changed is not known.")  # fmt: skip
        for left in self._undo.snapshots.glob("after-*") if self._undo.snapshots.is_dir() else []:
            self._delete_snapshot(left)

    def write(self, statement: str, *values) -> None:
        with self._lock:
            self._db.execute(statement, values)

    def rows(self, statement: str, *values) -> list[dict]:
        with self._lock:
            return [dict(row) for row in self._db.execute(statement, values)]

    def step(self, number: int) -> dict | None:
        return next(iter(self.rows("SELECT * FROM steps WHERE id = ?", number)), None)

    # Writing down a step

    def started(self, number: int, action: str, args: dict, agent: str, owner: bool) -> None:
        """The arguments come in without passwords, see hiding.py."""
        if (action in UNSAID and action not in ("stop", "resume")) or (action.startswith("timeline_") and only_looks(action)):
            return
        self.write(
            "INSERT OR REPLACE INTO steps (id, started, agent, owner, action, args, text) VALUES (?, ?, ?, ?, ?, ?, ?)",
            number, time.time(), agent_name("" if agent == OWNER and not owner else agent), owner, action,
            json.dumps(_shorter(args), ensure_ascii=False, default=str), words(action, args, running=False),
        )  # fmt: skip

    def changing(self, number: int) -> None:
        """Before a step that may change any file."""
        self._writers.start(number)

    def goes_on(self, number: int) -> None:
        """The step only started something; finished() is called when that ends."""
        self._late[number] = ""

    def finished(self, number: int) -> None:
        with self._lock:
            answered = self._late.get(number) == "answered"
            if number in self._late:
                self._late[number] = "over"
        if answered:
            self.ended(number)

    def note(self, number: int, changes: list[Change], reverse: list[dict], marks: list[list[int]]) -> None:
        """What a step that goes back changed itself."""
        self._own[number] = changes
        self.write("UPDATE steps SET reverse = ?, marks = ? WHERE id = ?", json.dumps(reverse), json.dumps(marks), number)

    def ended(self, number: int, error: str = "") -> None:
        step = self.step(number)
        if step is None:
            self._writers.end(number)
            return
        self.write("UPDATE steps SET ended = ?, error = ? WHERE id = ?", time.time(), redact(error)[:500] or step["error"], number)
        with self._lock:
            if self._late.get(number) == "" and not error:
                self._late[number] = "answered"
                return
            self._late.pop(number, None)
        try:
            self._judge(step, error)
        except Exception as problem:  # the history must never get in the way of the work itself
            log.warning("The history of step %s is not complete: %s", number, problem)
            self._writers.end(number)
            self._settle_step(number, "unknown", "What it changed could not be worked out.")
        if step["action"].startswith(SEEN) and not only_looks(step["action"]) and self.pictures_on and self._ask_picture:
            self._ask_picture(number)

    def _judge(self, step: dict, error: str) -> None:
        number, action = step["id"], step["action"]
        try:
            record = self._undo.get(number)
        except UndoError:
            record = None
        if record is None:
            self._writers.end(number)
            nothing = error or only_looks(action) or action in HARMLESS or _only_read(step)
            self._settle_step(number, "look" if nothing else "no", "" if nothing else why_not(action))
        elif record["kind"] == "reverse":
            reverse = [{"action": record["action"], "args": record["args"], "label": record["label"], "of": number}]
            self.write("UPDATE steps SET reverse = ? WHERE id = ?", json.dumps(reverse), number)
            self._settle_step(number, "yes", "")
        elif record["kind"] == "paths":
            comparison, folder = Comparison(), self._undo.dir / str(number)
            for index, item in enumerate(record["paths"]):
                comparison.place(folder / f"path-{index}", Path(item["path"]), item["path"])
            self._save(number, list(comparison.found.values()))
            self._settle_step(number, "yes", "")
        else:
            self._judge_checkpoint(number, action, record)

    def _judge_checkpoint(self, number: int, action: str, record: dict) -> None:
        written = self._writers.end(number)
        comparison = Comparison()
        own = self._own.pop(number, None)
        for change in own or []:
            comparison.found[change.path] = change
        comparison.place(self._undo.dir / str(number) / "etc", self._config.etc, str(self._config.etc))
        for change in comparison.found.values():
            if own is None:
                change.theirs = _written_by_others(change.now, None, written)
        if own is not None or "home" not in record["covers"]:
            self._save(number, list(comparison.found.values()))
            shutil.rmtree(self.dir / "kept" / str(number), ignore_errors=True)
            back, why = ("yes", "") if own is not None else (
                "files", "Only its changes to system settings (/etc) are known here, because the home folders are not on Btrfs.")  # fmt: skip
            return self._settle_step(number, back, why)
        # The state right now has to be caught now; comparing can wait, so that the agent can go on.
        after = self._undo.snapshots / f"after-{number}"
        subprocess.run(["btrfs", "subvolume", "snapshot", "-r", str(self._config.home), str(after)],
                       check=True, capture_output=True)  # fmt: skip
        self._undo.pinned.add(number)
        self._work.put((number, action, after, comparison, written))

    def _compare_homes(self) -> None:
        while True:
            job = self._work.get()
            try:
                if job is not None:
                    self._compare_home(*job)
            except Exception as problem:
                log.warning("The history of step %s is not complete: %s", job[0], problem)
                why = f"{problem}, too many to keep track of." if isinstance(problem, TooMany) else "What it changed could not be worked out."
                self._settle_step(job[0], "unknown", why)
            finally:
                self._work.task_done()
            if job is None:
                return

    def _compare_home(self, number: int, action: str, after: Path, comparison: Comparison, written: set) -> None:
        before = self._undo.snapshots / str(number)
        try:
            known = set(comparison.found)
            comparison.snapshots(before, after, str(self._config.home))
            device = self._config.home.stat().st_dev
            for path, change in comparison.found.items():
                if path not in known:
                    change.theirs = _written_by_others(change.now, device, written)
            self._save(number, list(comparison.found.values()))
        finally:
            self._undo.pinned.discard(number)
            self._delete_snapshot(after)
        why = "Files it changed can be put back. What it sent, or changed outside home folders and /etc, can't."
        self._settle_step(number, "files", why)

    @staticmethod
    def _delete_snapshot(snapshot: Path) -> None:
        subprocess.run(["btrfs", "subvolume", "delete", str(snapshot)], capture_output=True)

    def _save(self, number: int, changes: list[Change]) -> None:
        """Keep the old versions of what a step changed."""
        folder, size, rows = self.dir / "files" / str(number), 0, []
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(mode=0o700)
        for index, change in enumerate(changes):
            if change.source is not None:
                self._keep(change.source, folder / str(index))
                size += (folder / str(index)).stat().st_blocks * 512
            diff = difference(change) if index < MOST_DIFFS and not change.theirs else ""
            size += ROW + len(diff)
            path = os.fsencode(change.path).decode("utf-8", "surrogateescape").encode("utf-8", "backslashreplace").decode()
            if path == change.path:  # a name that is not text cannot be shown or given to an action
                rows.append((number, index, path, change.before, change.after, change.theirs, diff))
        with self._lock:
            self._db.execute("BEGIN")
            self._db.execute("DELETE FROM changes WHERE step = ?", (number,))
            self._db.executemany("INSERT INTO changes VALUES (?, ?, ?, ?, ?, ?, ?)", rows)
            self._db.execute("UPDATE steps SET files = ?, bytes = ? WHERE id = ?",
                             (sum(not c.theirs for c in changes), size, number))  # fmt: skip
            self._db.execute("COMMIT")

    def _keep(self, source: Path, target: Path) -> None:
        # The copies that undo.py and way_back.py made never change, so they can be shared.
        if source.is_relative_to(self._undo.dir) or source.is_relative_to(self.dir):
            with contextlib.suppress(OSError):
                return os.link(source, target, follow_symlinks=False)
        clone(source, target)

    def saved(self, step: int, number: int) -> Path:
        return self.dir / "files" / str(step) / str(number)

    def _settle_step(self, number: int, back: str, why: str) -> None:
        self.write("UPDATE steps SET back = ?, why = ? WHERE id = ?", back, why, number)
        self._prune()

    def settle(self) -> None:
        """Wait until everything that ended is written down."""
        self._work.join()

    def close(self) -> None:
        self._work.put(None)
        self._work.join()

    def knows(self, number: int) -> bool:
        """Whether going back past this step touches only what the step changed."""
        step = self.step(number)
        # What is still being compared will be known; a job or program that still runs is not.
        return step is not None and (step["back"] in ("yes", "files") or (step["back"] == "running" and number not in self._late))

    # Pictures

    @property
    def pictures_on(self) -> bool:
        return self.setting("pictures", "on") == "on"

    def picture(self, number: int, jpeg: str) -> None:
        """Called when the desktop has taken the picture that belongs to a step."""
        data = base64.b64decode(jpeg)
        file = self.dir / "pictures" / f"{number}.jpg"
        with self._lock:
            if self.pictures_on and self.step(number) is not None:
                with open(os.open(file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as f:
                    f.write(data)
                self.write("UPDATE steps SET picture = ? WHERE id = ?", len(data), number)

    def read_picture(self, number: int) -> bytes:
        return (self.dir / "pictures" / f"{number}.jpg").read_bytes()

    # Settings and space

    def setting(self, name: str, default: str) -> str:
        found = self.rows("SELECT value FROM settings WHERE name = ?", name)
        return found[0]["value"] if found else default

    def set(self, name: str, value: str) -> None:
        self.write("INSERT OR REPLACE INTO settings VALUES (?, ?)", name, value)
        self._prune()

    @property
    def limit(self) -> int:
        """Bytes the history may take: 2 GB, or less on a small disk, unless someone chose."""
        chosen = float(self.setting("limit_gb", "0"))
        return int(chosen * GIB) if chosen else min(2 * GIB, shutil.disk_usage(self.dir).total // 20)

    def used(self) -> int:
        return self.rows("SELECT coalesce(sum(bytes + picture), 0) AS used FROM steps")[0]["used"]

    def _prune(self) -> None:
        """Forget the oldest first. The latest change stays, however big it is."""
        with self._lock:
            limit = self.limit
            if self._undo.disk_is_nearly_full():
                limit //= 4
            pictures = self.rows("SELECT coalesce(sum(picture), 0) AS used FROM steps")[0]["used"]
            if pictures > limit // 2:
                for row in self.rows("SELECT id, picture FROM steps WHERE picture > 0 ORDER BY id"):
                    self.drop_picture(row["id"])
                    pictures -= row["picture"]
                    if pictures <= limit // 2:
                        break
            over = self.used() - limit
            if over > 0:
                for row in self.rows("SELECT id, bytes, picture FROM steps WHERE bytes > 0 ORDER BY id")[:-1]:
                    self._forget(row["id"])
                    over -= row["bytes"] + row["picture"]
                    if over <= 0:
                        break
            self.write("DELETE FROM steps WHERE id IN (SELECT id FROM steps WHERE bytes = 0 AND picture = 0 AND back != "
                       "'running' ORDER BY id DESC LIMIT -1 OFFSET ?)", MOST_STEPS)  # fmt: skip

    def drop_picture(self, number: int) -> None:
        (self.dir / "pictures" / f"{number}.jpg").unlink(missing_ok=True)
        self.write("UPDATE steps SET picture = 0 WHERE id = ?", number)

    def _forget(self, number: int) -> None:
        """The step stays on the timeline, but nothing before it can be reached any more."""
        self.drop_picture(number)
        shutil.rmtree(self.dir / "files" / str(number), ignore_errors=True)
        self.write("DELETE FROM changes WHERE step = ?", number)
        self.write("UPDATE steps SET bytes = 0, back = CASE WHEN back IN ('yes', 'files') THEN 'gone' ELSE back END, "
                   "why = CASE WHEN back IN ('yes', 'files') THEN 'The old versions were removed to save space.' ELSE why END "
                   "WHERE id = ?", number)  # fmt: skip

    def clear(self, pictures_only: bool, but: int) -> int:
        """Forget everything that has ended, except one step: the one that asks for this."""
        self.settle()
        with self._lock:
            steps = [r["id"] for r in self.rows("SELECT id FROM steps WHERE back != 'running' AND id != ?", but)]
            for number in steps:
                if pictures_only:
                    self.drop_picture(number)
                else:
                    self._forget(number)
            if not pictures_only:
                self.write("DELETE FROM steps WHERE back != 'running' AND id != ?", but)
                self._db.execute("VACUUM")
            self.write("PRAGMA wal_checkpoint(TRUNCATE)")
        return len(steps)


def _only_read(step: dict) -> bool:
    return step["action"] == "shell_session" and not json.loads(step["args"]).get("input")


def _written_by_others(now: Path, device: int | None, written: set[tuple[int, int]]) -> bool:
    """The device is that of the live folder when the file is looked at in a snapshot of it."""
    if not written:
        return False
    # Databases write into helper files next to them in ways the kernel does not report.
    for path in (now, *(Path(str(now).removesuffix(end)) for end in ("-wal", "-shm", "-journal") if str(now).endswith(end))):
        with contextlib.suppress(OSError):
            info = os.lstat(path)
            if (device or info.st_dev, info.st_ino) in written:
                return True
    return False


def _shorter(value):
    if isinstance(value, str) and len(value) > 2000:
        return f"{value[:2000]}... ({len(value)} characters)"
    if isinstance(value, dict):
        return {k: _shorter(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_shorter(v) for v in value[:50]]
    return value
