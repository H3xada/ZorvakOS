"""Works out how to go back to an earlier point without touching the person's own work.

For every file that agents changed since then, it follows the file's versions
from now to the past. As long as each version is the one an agent left behind,
the file goes back. A version that no agent left behind is somebody's own work,
and there it stops.
"""

import contextlib
import json
import os
from dataclasses import dataclass, field
from pathlib import Path

from .changes import ANOTHER_AGENT, OTHERS, SHARED, UNCERTAIN, Change, kind, look, same
from .history import BACK, History, clone

LATER = "It was changed after the agent's last change"
BETWEEN = "Goes back only to a version that no agent made"
DURING = "Another program wrote it while the agent worked"
TOGETHER = "Another agent worked at the same time and may have changed it"


@dataclass
class File:
    path: str
    now: str
    then: str
    source: Path | None  # the old version, for a file
    kept: str = ""  # why it does not go all the way back
    older: tuple[str, Path | None] | None = None  # what it was at the point itself, if it does not get there


@dataclass
class Plan:
    steps: list[dict]
    files: list[File] = field(default_factory=list)
    reverses: list[dict] = field(default_factory=list)
    kept_reverses: list[dict] = field(default_factory=list)
    cannot: list[dict] = field(default_factory=list)

    @property
    def changing(self) -> list[File]:
        return [f for f in self.files if not same(f.now, f.then)]


def since(history: History, step: int) -> list[dict]:
    """The agents' steps from this one on, and goings back, except those that took back the person's own steps."""
    steps = history.rows("SELECT * FROM steps WHERE id >= ? ORDER BY id", step)
    own = {s["id"] for s in history.rows("SELECT id, action FROM steps WHERE owner = 1") if s["action"] not in BACK}
    return [s for s in steps if not s["owner"]
            or (s["action"] in BACK and not any(m[0] in own for m in json.loads(s["marks"])))]  # fmt: skip


def plan(history: History, steps: list[dict]) -> Plan:
    made = Plan(steps)
    numbers = {s["id"]: s for s in steps}
    marks = ",".join("?" * len(numbers))
    changes: dict[str, list[dict]] = {}
    if numbers:
        for row in history.rows(f"SELECT * FROM changes WHERE step IN ({marks}) AND theirs != {ANOTHER_AGENT}", *numbers):
            changes.setdefault(row["path"], []).append({**row, **{k: numbers[row["step"]][k] for k in ("started", "ended")}})
    first = min((s["started"] for s in steps), default=0)
    # What the person did, and agents on other desktops than those whose steps these are.
    desks = {s["desk"] for s in steps}
    others: dict[str, list[dict]] = {}
    for row in history.rows("SELECT changes.*, started, ended, owner, desk FROM changes JOIN steps ON steps.id = step "
                            "WHERE theirs != ? AND ended >= ?", ANOTHER_AGENT, first):  # fmt: skip
        if row["step"] not in numbers and (row["owner"] or row["desk"] not in desks):
            others.setdefault(row["path"], []).append(row)
    others_run = min((s["started"] for s in history.rows("SELECT started, desk FROM steps WHERE back = 'running' AND owner = 0")
                      if s["desk"] not in desks), default=float("inf"))  # fmt: skip
    for path, found in sorted(changes.items()):
        if all(c["theirs"] == OTHERS for c in found):
            continue  # none of it is an agent's
        file = _follow(history, path, found, others.get(path, []), others_run)
        if file.kept or not same(file.now, file.then):
            made.files.append(file)
    _keep_filled_folders(made)
    _plan_reverses(history, made, numbers)
    for step in steps:
        if step["back"] in ("no", "unknown") and not step["undone"]:
            made.cannot.append({"step": step["id"], "text": step["text"], "why": step["why"]})
    return made


def _keep_filled_folders(made: Plan) -> None:
    """A folder that agents made stays when there is something in it that stays."""
    going = {f.path for f in made.files if f.now and not f.then}
    for file in sorted(made.files, key=lambda f: f.path, reverse=True):
        if file.path in going and kind(file.now) == "folder":
            with contextlib.suppress(OSError):
                if any(f"{file.path}/{name}" not in going for name in os.listdir(file.path)):
                    going.discard(file.path)
                    file.then, file.kept = file.now, "Something that stays is in it"


def _follow(history: History, path: str, changes: list[dict], others: list[dict], others_run: float) -> File:
    """Others are changes of the same file in steps that are not part of this; others_run is since when such a step runs."""
    now = look(path)
    state, source, reached, passed, kept = now, None, float("inf"), [now], ""

    def old(change: dict) -> Path | None:
        return history.saved(change["step"], change["number"]) if kind(change["before"]) == "file" else None

    for change in sorted(changes, key=lambda c: (c["ended"], c["step"]), reverse=True):
        during = any(o["started"] >= change["started"] and o["ended"] <= change["ended"] and same(o["after"], change["after"])
                     for o in others if o["owner"])  # fmt: skip
        if change["theirs"] == OTHERS or during:
            kept = DURING
            break
        together = any(o["started"] <= change["ended"] and o["ended"] >= change["started"] for o in others if not o["owner"])
        if together or change["theirs"] == SHARED or (change["theirs"] == UNCERTAIN and others_run <= change["ended"]):
            kept = TOGETHER
            break
        # Steps that ran at the same time saw some of each other's versions.
        overlaps = change["ended"] > reached
        leads_here = any(same(change["after"], p) for p in passed) if overlaps else same(change["after"], state)
        if not leads_here and not (overlaps and same(change["before"], state)):
            kept = LATER if state is now else BETWEEN
            break
        if change["started"] < reached:
            state, source, reached = change["before"], old(change), change["started"]
            passed.append(state)
    file = File(path, now, state, source, kept)
    if kept:
        oldest = min(changes, key=lambda c: (c["started"], c["step"]))
        file.older = (oldest["before"], old(oldest))
        if same(oldest["before"], file.then):
            file.kept, file.older = "", None
    return file


def _plan_reverses(history: History, made: Plan, numbers: dict[int, dict]) -> None:
    """The actions that take back what is not a file, newest first."""
    for step in reversed(made.steps):
        if step["undone"]:
            continue
        for reverse in json.loads(step["reverse"]):
            if step["action"] in BACK and reverse["of"] in numbers:
                continue  # taken back and brought back again
            later = history.rows("SELECT reverse FROM steps WHERE owner = 1 AND undone = 0 AND id > ? AND reverse != '[]'",
                                 step["id"])  # fmt: skip
            mine = [r for row in later for r in json.loads(row["reverse"]) if r["action"] == reverse["action"]]
            left = _without(reverse, mine)
            if left != reverse:
                made.kept_reverses.append({"step": step["id"], "label": reverse["label"]})
            if left:
                made.reverses.append(left)


def _without(reverse: dict, mine: list[dict]) -> dict | None:
    """What is left of a reversal once what the person set later is taken out."""
    args = reverse["args"]
    if isinstance(args.get("changes"), dict):
        taken = {k for r in mine for k in r["args"].get("changes", {})}
        args = {**args, "changes": {k: v for k, v in args["changes"].items() if k not in taken}}
        return {**reverse, "args": args} if args["changes"] else None
    if reverse["action"] == "background_set":
        args = {k: v for k, v in args.items() if not any(k in r["args"] for r in mine)}
        return {**reverse, "args": args} if args else None
    subject = next(iter(args.items()), None)
    return None if any(next(iter(r["args"].items()), None) == subject for r in mine) else reverse


def mark(history: History, steps: list[dict], by: int, untouched: set[int]) -> list[list[int]]:
    """Note on the steps that they are taken back. Answers with what was noted there before."""
    numbers, before = {s["id"] for s in steps}, []

    def note(number: int, undone: int) -> None:
        was = history.step(number)
        if was is not None:
            before.append([number, was["undone"]])
            history.write("UPDATE steps SET undone = ? WHERE id = ?", undone, number)

    for step in reversed(steps):
        if step["undone"] or step["id"] in untouched or (step["back"] not in ("yes", "files") and step["action"] not in BACK):
            continue
        if step["action"] in BACK:  # what it had taken back is there again
            for number, was in json.loads(step["marks"]):
                if number not in numbers:
                    note(number, was)
        note(step["id"], by)
    return before


def carry_out(files: list[File], keep: Path) -> tuple[list[Change], list[dict]]:
    """Put files back. The versions there now go to a folder first. Answers with what changed and what failed."""
    keep.mkdir(parents=True, exist_ok=True, mode=0o700)
    done: list[Change] = []
    failed: list[dict] = []

    def put(file: File, work) -> None:
        path, saved = Path(file.path), None
        try:
            if not same(look(path), file.now):
                raise OSError("It changed just now")
            if kind(file.now) == "file":
                saved = keep / str(len(done) + len(failed))
                clone(path, saved)
            work(path)
        except OSError as error:
            failed.append({"path": file.path, "why": error.strerror or str(error)})
        else:
            done.append(Change(file.path, file.now, look(path), saved, path))

    # Things go away from the inside out, and come back from the outside in.
    gone = [f for f in files if kind(f.now) and kind(f.then) != kind(f.now)]
    for file in sorted(gone, key=lambda f: f.path, reverse=True):
        if kind(file.then) == "":
            put(file, _remove)
    for file in sorted((f for f in files if f.then), key=lambda f: f.path):
        put(file, lambda path, file=file: _bring_back(path, file))
    return done, failed


def _remove(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        path.rmdir()  # stays when something of the person is in it
    else:
        path.unlink()


def _bring_back(path: Path, file: File) -> None:
    what, *facts = json.loads(file.then)
    if kind(file.now) not in ("", what):
        _remove(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if what == "folder":
        path.mkdir(exist_ok=True)
        os.chmod(path, facts[0])
        os.chown(path, facts[1], facts[2])
        return
    new = path.with_name(f".zorvak-back-{os.getpid()}-{abs(hash(path.name))}")
    new.unlink(missing_ok=True)
    if what == "link":
        os.symlink(facts[2], new)
        os.lchown(new, facts[0], facts[1])
    else:
        clone(file.source, new)
    new.replace(path)
