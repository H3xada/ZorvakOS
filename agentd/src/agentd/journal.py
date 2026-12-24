"""Append-only record of every action."""

import json
import os
import threading
import time
from pathlib import Path

MAX_VALUE = 500
SECRET_KEYS = {"password", "stdin"}


def _shorten(value):
    if isinstance(value, str) and len(value) > MAX_VALUE:
        return f"{value[:MAX_VALUE]}... ({len(value)} characters)"
    if isinstance(value, dict):
        if str(value.get("action", "")).startswith("memory_") and isinstance(value.get("args"), dict):
            # What the person deletes from the memory must not live on in the log.
            hidden = {k: "***" if isinstance(v, str) and v else v for k, v in value["args"].items()}
            value = {**value, "args": hidden}
        return {k: "***" if k in SECRET_KEYS and v else _shorten(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_shorten(v) for v in value[:50]]
    return value


class Journal:
    def __init__(self, state: Path):
        self.path = state / "log.jsonl"
        self._lock = threading.Lock()
        self._next = max((e["id"] for e in self.entries()), default=0) + 1

    def new_id(self) -> int:
        with self._lock:
            value, self._next = self._next, self._next + 1
            return value

    def write(self, action_id: int, event: str, **fields) -> None:
        entry = {"id": action_id, "time": time.time(), "event": event, **_shorten(fields)}
        line = json.dumps(entry, ensure_ascii=False, default=str) + "\n"
        with self._lock:
            fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(line)
                f.flush()
                os.fsync(f.fileno())

    def entries(self) -> list[dict]:
        try:
            lines = self.path.read_text(encoding="utf-8").splitlines()
        except FileNotFoundError:
            return []
        result = []
        for line in lines:
            try:
                result.append(json.loads(line))
            except ValueError:
                continue  # a line cut short by a power loss
        return result

    def recent(self, count: int) -> list[dict]:
        """The latest actions, newest first, with start and end merged."""
        merged: dict[int, dict] = {}
        for entry in self.entries():
            merged.setdefault(entry["id"], {}).update(entry)
        return sorted(merged.values(), key=lambda e: e["id"], reverse=True)[:count]
