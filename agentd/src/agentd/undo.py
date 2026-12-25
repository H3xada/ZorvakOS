"""Restore points, and going back to them.

A restore point covers people's home folders (a Btrfs snapshot) and /etc (a
copy). A file action also keeps the old version of the one path it changes, so
it can be undone even where there is no Btrfs. An action whose effect lives
elsewhere, such as installing an app, records the action that reverses it.
"""

import json
import shutil
import subprocess
import threading
import time
from pathlib import Path

from .config import Config
from .desktop import current_desk

SNAPSHOT_DIR = ".agentd-snapshots"
FEWEST = 3  # restore points that stay when the disk is nearly full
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


class UndoStore:
    def __init__(self, config: Config):
        self.config = config
        self.dir = config.state / "undo"
        self.dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.snapshots = config.home / SNAPSHOT_DIR
        self._lock = threading.RLock()
        self.by_itself = lambda: False  # whether an automation is at work, set by Base
        self.pinned: set[int] = set()  # still being compared, see history.py

    def home_can_snapshot(self) -> bool:
        if not self.config.home.is_dir() or not shutil.which("btrfs"):
            return False
        if self.config.home.stat().st_ino != BTRFS_SUBVOLUME_INODE:
            return False
        result = subprocess.run(
            ["stat", "-f", "-c", "%T", str(self.config.home)], capture_output=True, text=True
        )
        return result.stdout.strip() == "btrfs"

    def disk_is_nearly_full(self) -> bool:
        """A snapshot holds on to everything that is deleted after it."""
        disk = shutil.disk_usage(self.dir)
        return disk.free < min(5 << 30, disk.total // 20)

    def _save(self, record: dict) -> None:
        if "desk" not in record:  # whose work it is, see desks.py
            desk = current_desk()
            record["desk"] = desk.name if desk is not None else ""
        record.setdefault("by_itself", self.by_itself())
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
                self.snapshots.mkdir(mode=0o700, exist_ok=True)
                _run(
                    "btrfs", "subvolume", "snapshot", "-r",
                    str(self.config.home), str(self.snapshots / str(action_id)),
                )  # fmt: skip
                covers.append("home")
            record = {"id": action_id, "kind": "checkpoint", "label": label,
                      "time": time.time(), "covers": covers,
                      "undone": False, "safety": safety}  # fmt: skip
            self._save(record)
            self._prune()
            return record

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

    def is_shared(self, record: dict) -> bool:
        """Whether agents on other desktops changed something since then."""
        return any(r["id"] > record["id"] and r.get("desk", "") != record.get("desk", "") for r in self.records())

    def mark_undone(self, action_id: int) -> None:
        with self._lock:
            record = self.get(action_id)
            record["undone"] = True
            self._save(record)

    def restore(self, record: dict) -> list[str]:
        """Put back what a checkpoint or paths record holds; returns what it covered."""
        with self._lock:
            folder = self.dir / str(record["id"])
            if record["kind"] == "paths":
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
        keep = min(FEWEST, self.config.keep_checkpoints) if self.disk_is_nearly_full() else self.config.keep_checkpoints
        # An automation that runs often does not push out what a person may want to undo.
        kept: dict[tuple, int] = {}
        for number, record in enumerate(self.records()):
            whose = record.get("desk", ""), record.get("by_itself", False)
            kept[whose] = kept.get(whose, 0) + 1
            if (kept[whose] <= keep and number < MOST_KEPT * keep) or record["id"] in self.pinned:
                continue
            snapshot = self.snapshots / str(record["id"])
            if snapshot.exists():
                _run("btrfs", "subvolume", "delete", str(snapshot))
            shutil.rmtree(self.dir / str(record["id"]))
