"""Restore points, and going back to them.

A restore point covers people's home folders (a Btrfs snapshot) and /etc (a
copy). A file action also keeps the old version of the one path it changes, so
it can be undone even where there is no Btrfs. An action whose effect lives
elsewhere, such as installing an app, records the action that reverses it.

While several agents work at once, a restore point is kept from after a command
too. What differs between the two is what the command changed, so undoing it
leaves the work of the others alone.
"""

import filecmp
import json
import os
import shutil
import stat
import subprocess
import threading
import time
from pathlib import Path

from .config import Config
from .desktop import current_desk

SNAPSHOT_DIR = ".agentd-snapshots"
BTRFS_SUBVOLUME_INODE = 256
MOST_KEPT = 5  # times the number kept for one desktop


class UndoError(RuntimeError):
    pass


def _run(*command: str) -> None:
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode != 0:
        raise UndoError(f"{command[0]} failed: {result.stderr.strip()}")


def _remove(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)


def _copy(source: Path, target: Path) -> None:
    _run("cp", "-a", "--reflink=auto", "--", str(source), str(target))


def _signs(folder: Path, same_files: bool) -> dict[str, tuple]:
    """What tells whether something in a folder changed, by its path in it.

    In snapshots of one Btrfs subvolume a file that nobody touched keeps its
    number and the time of its last change, which nothing can set back. Copies
    have new ones, so there the time of the last writing has to do.
    """
    signs: dict[str, tuple] = {}
    waiting = [""]
    while waiting:
        inside = waiting.pop()
        try:
            entries = list(os.scandir(folder / inside))
        except OSError:
            continue  # it went away meanwhile
        for entry in entries:
            path = f"{inside}/{entry.name}" if inside else entry.name
            if path == SNAPSHOT_DIR:
                continue
            try:
                info = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            sign = (stat.S_IFMT(info.st_mode), stat.S_IMODE(info.st_mode), info.st_uid, info.st_gid)
            if stat.S_ISDIR(info.st_mode):
                waiting.append(path)
            elif same_files:
                sign += (info.st_ino, info.st_ctime_ns)
            else:
                sign += (info.st_size, info.st_mtime_ns)
            signs[path] = sign
    return signs


def _different(one: dict[str, tuple], other: dict[str, tuple]) -> set[str]:
    return {path for path in one.keys() | other.keys() if one.get(path) != other.get(path)}


def _same(one: Path, other: Path) -> bool:
    """Whether a file is the same again, such as after a later change to it was undone."""
    try:
        first, second = one.lstat(), other.lstat()
        if (first.st_mode, first.st_uid, first.st_gid) != (second.st_mode, second.st_uid, second.st_gid):
            return False
        if stat.S_ISLNK(first.st_mode):
            return os.readlink(one) == os.readlink(other)
        return stat.S_ISREG(first.st_mode) and filecmp.cmp(one, other, shallow=False)
    except OSError:
        return False


class UndoStore:
    def __init__(self, config: Config):
        self.config = config
        self.dir = config.state / "undo"
        self.dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.snapshots = config.home / SNAPSHOT_DIR
        self._lock = threading.RLock()
        self.others_work = lambda: False  # set by the service: whether several agents are at work

    def home_can_snapshot(self) -> bool:
        if not self.config.home.is_dir() or not shutil.which("btrfs"):
            return False
        if self.config.home.stat().st_ino != BTRFS_SUBVOLUME_INODE:
            return False
        result = subprocess.run(
            ["stat", "-f", "-c", "%T", str(self.config.home)], capture_output=True, text=True
        )
        return result.stdout.strip() == "btrfs"

    def _save(self, record: dict) -> None:
        if "desk" not in record:  # whose work it is
            desk = current_desk()
            record["desk"] = desk.name if desk is not None else ""
        target = self.dir / str(record["id"]) / "record.json"
        temporary = target.with_suffix(".tmp")
        temporary.write_text(json.dumps(record))
        temporary.replace(target)

    def records(self) -> list[dict]:
        """Every restore point, newest first."""
        found = [json.loads(p.read_text()) for p in self.dir.glob("*/record.json")]
        return sorted(found, key=lambda r: r["id"], reverse=True)

    def get(self, action_id: int) -> dict:
        path = self.dir / str(action_id) / "record.json"
        if not path.exists():
            raise UndoError(f"There is no restore point for action {action_id}")
        return json.loads(path.read_text())

    def checkpoint(self, action_id: int, label: str, safety: bool = False) -> dict:
        with self._lock:
            folder = self.dir / str(action_id)
            folder.mkdir(mode=0o700)
            covers = ["etc"]
            _copy(self.config.etc, folder / "etc")
            if self.home_can_snapshot():
                self._snapshot(str(action_id))
                covers.append("home")
            record = {"id": action_id, "kind": "checkpoint", "label": label,
                      "time": time.time(), "covers": covers,
                      "undone": False, "safety": safety}  # fmt: skip
            self._save(record)
            self._prune()
            return record

    def _snapshot(self, name: str) -> None:
        self.snapshots.mkdir(mode=0o700, exist_ok=True)
        _run("btrfs", "subvolume", "snapshot", "-r", str(self.config.home), str(self.snapshots / name))

    def finish(self, action_id: int) -> None:
        """Keep how things are after a command, if other agents may change them from here on."""
        with self._lock:
            if not self.others_work() or not (self.dir / str(action_id) / "record.json").exists():
                return
            record = self.get(action_id)
            if record["kind"] != "checkpoint" or "ended" in record:
                return
            _copy(self.config.etc, self.dir / str(action_id) / "etc-after")
            if "home" in record["covers"]:
                self._snapshot(f"{action_id}-after")
            self._save({**record, "ended": time.time()})

    def save_paths(self, action_id: int, label: str, paths: list[Path]) -> dict:
        """Keep the current version of paths that are about to change."""
        with self._lock:
            folder = self.dir / str(action_id)
            folder.mkdir(mode=0o700)
            saved = []
            for index, path in enumerate(paths):
                existed = path.exists() or path.is_symlink()
                if existed:
                    _copy(path, folder / f"path-{index}")
                saved.append({"path": str(path), "existed": existed})
            record = {"id": action_id, "kind": "paths", "label": label,
                      "time": time.time(), "paths": saved, "undone": False}  # fmt: skip
            self._save(record)
            self._prune()
            return record

    def save_reverse(self, action_id: int, label: str, action: str, args: dict) -> dict:
        with self._lock:
            (self.dir / str(action_id)).mkdir(mode=0o700)
            record = {"id": action_id, "kind": "reverse", "label": label, "time": time.time(),
                      "action": action, "args": args, "undone": False}  # fmt: skip
            self._save(record)
            self._prune()
            return record

    def mark_undone(self, action_id: int) -> None:
        with self._lock:
            record = self.get(action_id)
            record["undone"] = True
            self._save(record)

    def _check_not_shared(self, record: dict) -> None:
        paths = {item["path"] for item in record["paths"]}
        for other in self.records():
            if other["id"] > record["id"] and other["kind"] == "paths" and not other["undone"]:
                both = paths & {item["path"] for item in other["paths"]}
                if both and other.get("desk", "") != record.get("desk", ""):
                    whose = other.get("desk") or "an agent on the person's desktop"
                    raise UndoError(f"{whose} changed {min(both)} since, in action {other['id']}; that has to be undone first")

    def is_shared(self, record: dict) -> bool:
        """Whether others did something since that putting everything back would take with it."""
        return "ended" in record or any(
            r["id"] > record["id"] and r.get("desk", "") != record.get("desk", "") for r in self.records()
        )

    def restore_own(self, record: dict) -> list[str]:
        """Put back only what one command changed; returns what someone else changed too, which stays."""
        if "ended" not in record:
            raise UndoError(
                f"Others worked since action {record['id']}, and what it changed cannot be told from what they did. "
                f"'restore {record['id']}' puts everything back to before it, also their work"
            )
        with self._lock:
            left_alone = []
            for part, target in (("etc", self.config.etc), ("home", self.config.home)):
                if part in record["covers"]:
                    left_alone += [str(target / p) for p in self._restore_part(record, part, target)]
            return left_alone

    def _sides(self, record: dict, part: str) -> tuple[Path, Path]:
        """Where a part is kept as it was before and after a command."""
        if part == "home":
            return self.snapshots / str(record["id"]), self.snapshots / f"{record['id']}-after"
        folder = self.dir / str(record["id"])
        return folder / "etc", folder / "etc-after"

    def _restore_part(self, record: dict, part: str, target: Path) -> list[str]:
        exact = part == "home"
        before, after = self._sides(record, part)
        old, new, now = (_signs(folder, exact) for folder in (before, after, target))
        changed = _different(old, new)
        if not changed:
            return []
        shared = self._changed_by_others(record, part, target, now) & changed
        own = {path for path in changed - shared
               if now.get(path) == new.get(path) or _same(target / path, after / path)}  # fmt: skip
        # A folder it made stays when something of others is in it.
        gone = sorted((path for path in own if path not in old), key=lambda p: p.count("/"), reverse=True)
        for path in gone:
            if stat.S_ISDIR(new[path][0]):
                try:
                    (target / path).rmdir()
                except OSError:
                    own.discard(path)
            else:
                (target / path).unlink(missing_ok=True)
        back = sorted(path for path in own if path in old)
        for path in back:  # what is of another kind now, such as a folder where a file was, makes room
            if path in new and new[path][0] != old[path][0]:
                _remove(target / path)
        if back:
            subprocess.run(["rsync", "-aAXH", "--no-implied-dirs", "--ignore-times", "--from0", "--files-from=-",
                            f"{before}/", f"{target}/"], input="\0".join(back).encode("utf-8", "surrogateescape"),
                           capture_output=True, check=True)  # fmt: skip
        return sorted(changed - own)

    def _changed_by_others(self, record: dict, part: str, target: Path, now: dict[str, tuple]) -> set[str]:
        """What others changed while a command ran. Two commands at once both see what either did."""
        changed: set[str] = set()
        for other in self.records():
            if other.get("desk", "") == record.get("desk", "") or other["time"] > record["ended"]:
                continue
            if other["kind"] == "checkpoint" and other.get("ended", time.time()) >= record["time"]:
                if part in other["covers"]:
                    before, after = self._sides(other, part)
                    exact = part == "home"
                    changed |= _different(_signs(before, exact), _signs(after, exact) if "ended" in other else now)
            elif other["kind"] == "paths" and other["time"] >= record["time"]:
                for item in other["paths"]:
                    path = Path(item["path"])
                    if path.is_relative_to(target):
                        name = str(path.relative_to(target))
                        changed |= {name} | {p for p in now if p.startswith(f"{name}/")}
        return changed

    def restore(self, record: dict) -> list[str]:
        """Put back what a checkpoint or paths record holds; returns what it covered."""
        with self._lock:
            folder = self.dir / str(record["id"])
            if record["kind"] == "paths":
                self._check_not_shared(record)
                for index, item in enumerate(record["paths"]):
                    path = Path(item["path"])
                    _remove(path)
                    if item["existed"]:
                        path.parent.mkdir(parents=True, exist_ok=True)
                        _copy(folder / f"path-{index}", path)
                return [item["path"] for item in record["paths"]]
            if record["kind"] != "checkpoint":
                raise UndoError(f"Cannot restore a {record['kind']} record")
            self._sync(folder / "etc", self.config.etc)
            if "home" in record["covers"]:
                self._sync(
                    self.snapshots / str(record["id"]), self.config.home, f"/{SNAPSHOT_DIR}"
                )
            return record["covers"]

    @staticmethod
    def _sync(source: Path, target: Path, exclude: str | None = None) -> None:
        # Compare contents: two edits within a second can leave size and time alike.
        command = ["rsync", "-aAXH", "--checksum", "--delete"]
        if exclude:
            command.append(f"--exclude={exclude}")
        _run(*command, f"{source}/", f"{target}/")

    def _prune(self) -> None:
        """Each desktop keeps its latest ones, so that a busy agent does not use up those of the others."""
        kept: dict[str, int] = {}
        for number, record in enumerate(self.records()):
            desk = record.get("desk", "")
            kept[desk] = kept.get(desk, 0) + 1
            if kept[desk] <= self.config.keep_checkpoints and number < MOST_KEPT * self.config.keep_checkpoints:
                continue
            for snapshot in (self.snapshots / str(record["id"]), self.snapshots / f"{record['id']}-after"):
                if snapshot.exists():
                    _run("btrfs", "subvolume", "delete", str(snapshot))
            shutil.rmtree(self.dir / str(record["id"]))
