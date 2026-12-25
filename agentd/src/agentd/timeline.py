"""The time machine: a timeline of everything agents did, and going back to a point on it."""

import base64
import json
import re
import threading
import time
from typing import Literal

from .base import ActionError, Base
from .changes import kind
from .history import BACK, GIB
from .way_back import File, Plan, carry_out, mark, plan, since

MOST_LISTED = 200


def _moment(when: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(when))


def _done(before: str, after: str) -> str:
    return "changed" if before and after else "created" if after else "deleted"


class TimelineActions(Base):
    def __init__(self, *args):
        super().__init__(*args)
        self._going_back = threading.Lock()

    def timeline_list(self, count: int = 50, before: int = 0, after: int = 0, agent: str = "", contains: str = "",
                      only_changes: bool = False) -> dict:  # fmt: skip
        """List what agents and people did on this computer, newest first, and whether it can be taken back.

        Before and after are step numbers, to read on in either direction.
        Under back, "yes" means it can be taken back whole, "files" that the
        files a command changed can be put back but not what it sent, "no"
        that it cannot be, "gone" that the old versions were removed to save
        space, and "look" that there is nothing to take back.
        """
        where, values = ["1"], []
        for condition, value in (("id < ?", before), ("id > ?", after), ("agent = ?", agent)):
            if value:
                where.append(condition)
                values.append(value)
        if contains:
            pattern = "%" + re.sub(r"([\\%_])", r"\\\1", contains) + "%"
            where.append(r"(text LIKE ? ESCAPE '\' OR args LIKE ? ESCAPE '\' OR id IN "
                         r"(SELECT step FROM changes WHERE path LIKE ? ESCAPE '\'))")  # fmt: skip
            values += [pattern] * 3
        if only_changes:
            where.append("back != 'look'")
        count = max(1, min(count, 1000))
        # Reading on towards now starts at the oldest that is new.
        order = "ASC" if after and not before else "DESC"
        found = self._history.rows(
            f"SELECT * FROM steps WHERE {' AND '.join(where)} ORDER BY id {order} LIMIT ?", *values, count + 1
        )
        agents = self._history.rows("SELECT DISTINCT agent FROM steps WHERE owner = 0 ORDER BY agent")
        return {"steps": sorted(map(_line, found[:count]), key=lambda s: -s["step"]), "more": len(found) > count,
                "agents": [a["agent"] for a in agents]}  # fmt: skip

    def timeline_show(self, step: int) -> dict:
        """Read one step of the timeline: what was asked, which files it changed and how, and what taking it back does."""
        self._history.settle()
        found = self._step(step)
        changes = self._history.rows("SELECT * FROM changes WHERE step = ? AND theirs IN (0, 3, 4) ORDER BY number LIMIT ?",
                                     step, MOST_LISTED)  # fmt: skip
        files = []
        for change in changes:
            file = {"path": change["path"], "what": _done(change["before"], change["after"])}
            if "folder" in (kind(change["before"]), kind(change["after"])):
                file["folder"] = True
            files.append({**file, "diff": change["diff"]} if change["diff"] else file)
        answer = {**_line(found), "args": json.loads(found["args"]), "changed": files}
        if found["files"] > len(files):
            answer["more_files"] = found["files"] - len(files)
        if reverse := json.loads(found["reverse"]):
            answer["reverses"] = [r["label"] for r in reverse]
        return answer

    def timeline_picture(self, step: int) -> dict:
        """See the screen as it was right after a step. Password fields and password programs are black in it."""
        found = self._step(step)
        try:
            picture = self._history.read_picture(step)
        except FileNotFoundError:
            raise ActionError(f"There is no picture of step {step}") from None
        return {"text": f"The screen after step {step}, {found['text']}, at {_moment(found['ended'])}",
                "pictures": [{"image_jpeg_base64": base64.b64encode(picture).decode()}]}  # fmt: skip

    def timeline_preview(self, step: int, only: bool = False) -> dict:
        """Say what timeline_go_back would do, without doing it."""
        made = self._plan(step, only)
        return {
            "to": self._step(step)["started"],
            "steps": sum(not s["undone"] and s["back"] in ("yes", "files") for s in made.steps),
            "files": [_told(f) for f in made.changing[:MOST_LISTED]],
            "file_count": len(made.changing),
            "actions": [r["label"] for r in made.reverses],
            "kept": [{"path": f.path, "why": f.kept} for f in made.files if f.kept][:MOST_LISTED]
            + [{"setting": r["label"], "why": "You changed it yourself later"} for r in made.kept_reverses],
            "cannot": made.cannot[-MOST_LISTED:],
        }

    def timeline_go_back(self, step: int, only: bool = False, also: list[str] | None = None,
                         leave: list[str] | None = None) -> dict:  # fmt: skip
        """Go back to just before a step: take back what agents did from there on. timeline_preview shows it first.

        Files that the person or another program changed after the agent stay
        as they are. Name such a path under also to go back with it anyway, or
        one under leave to not touch it. With only, just this one step is
        taken back. Going back is a step itself, so it can be taken back too.
        What agents on other desktops did stays; only the owner takes back all of it.
        What left the computer, such as a sent message, stays sent.
        """
        with self._going_back:
            made = self._plan(step, only)
            wanted, left = {str(self._path(p)) for p in also or []}, {str(self._path(p)) for p in leave or []}
            if unknown := wanted - {f.path for f in made.files if f.older}:
                raise ActionError(f"There is no older version to go back to of {', '.join(sorted(unknown))}")
            for file in made.files:
                if file.path in wanted and file.older:
                    (file.then, file.source), file.kept = file.older, ""
            made.files = [f for f in made.files if not any(f.path == p or f.path.startswith(f"{p}/") for p in left)]
            if not made.changing and not made.reverses:
                raise ActionError("Nothing would change: there is nothing to take back, or it was changed again since")
            self._safety_checkpoint(f"before going back to step {step}")
            return self._carry_out(made, f"to before step {step}" if not only else f"on step {step}")

    def timeline_settings(self, pictures: Literal["keep", "on", "off"] = "keep", limit_gb: float = 0) -> dict:
        """Change what the timeline keeps: pictures of the screen, and how much disk space it may take."""
        if pictures != "keep":
            self._history.set("pictures", pictures)
        if limit_gb:
            if not 0.1 <= limit_gb <= 1000:
                raise ActionError("The limit is 0.1 to 1000 GB")
            self._history.set("limit_gb", str(limit_gb))
        return self.timeline_status()

    def timeline_status(self) -> dict:
        """Say what the timeline keeps, how much disk space it takes and may take, and how far back it goes."""
        oldest = self._history.rows("SELECT min(started) AS time FROM steps")[0]["time"]
        return {"pictures": "on" if self._history.pictures_on else "off", "used_gb": round(self._history.used() / GIB, 3),
                "limit_gb": round(self._history.limit / GIB, 1), "since": oldest}  # fmt: skip

    def timeline_clear(self, pictures_only: bool = False) -> str:
        """Forget the timeline, or only its pictures. This CANNOT be undone. It leaves the restore points and the log."""
        steps = self._history.clear(pictures_only, but=self._id)
        return f"Forgot {'the pictures of ' if pictures_only else ''}{steps} steps"

    # How

    def _step(self, step: int) -> dict:
        found = self._history.step(step)
        if found is None:
            raise ActionError(f"There is no step {step} on the timeline")
        return found

    def _plan(self, step: int, only: bool) -> Plan:
        self._history.settle()
        found = self._step(step)
        if only and not self._is_own(found["desk"]):
            raise ActionError(f"Step {step} is the work of another agent, on {found['desk'] or 'the desktop of the person'}")
        if only and found["undone"]:
            raise ActionError(f"Step {step} was already taken back by step {found['undone']}")
        steps = [found] if only else [s for s in since(self._history, step) if s["id"] != self._own_id
                                                                          and self._is_own(s["desk"])]  # fmt: skip
        running = [s for s in steps if s["back"] == "running"]
        if running:
            names = ", ".join(f"{s['id']} ({s['text']})" for s in running[:5])
            raise ActionError(f"Still running: step {names}. Wait for it, or stop it first")
        if gone := [s["id"] for s in steps if s["back"] == "gone"]:
            raise ActionError(f"The old versions up to step {max(gone)} were removed to save space. "
                              f"The earliest point that can be reached is before the step after it")  # fmt: skip
        return plan(self._history, steps)

    @property
    def _own_id(self) -> int:
        return getattr(self._current, "id", 0)

    def _carry_out(self, made: Plan, where: str) -> dict:
        """Do what a plan says, as part of the step that is running."""
        own, collected, failed_steps = self._id, [], set()
        changes, failed = carry_out(made.changing, self._config.state / "history/kept" / str(own))
        problems = [f"{f['path']}: {f['why']}" for f in failed]
        for reverse in made.reverses:
            self._current.collecting = found = []
            try:
                getattr(self, reverse["action"])(**reverse["args"])
            except Exception as error:
                problems.append(f"{reverse['label']}: {error}")
                failed_steps.add(reverse["of"])
            finally:
                self._current.collecting = None
            collected += [{**r, "of": reverse["of"]} for r in found]
        self._notice_files([c.path for c in changes])
        moved = {c.path for c in changes}
        untouched = failed_steps | self._untouched(made, moved)
        marks = mark(self._history, made.steps, own, untouched)
        self._history.note(own, changes, collected[::-1], marks)
        taken = [n for n, _ in marks]
        if self._news is not None and changes:
            self._news.add(f"Agents' work was taken back, {where}: {len(changes)} files changed. Read them again before "
                           f"you go on", "timeline")  # fmt: skip
        answer = {"step": own, "taken_back": sorted(taken), "files": [_told_change(c) for c in changes[:MOST_LISTED]],
                  "file_count": len(changes), "actions": [r["label"] for r in made.reverses if r["of"] not in failed_steps]}  # fmt: skip
        kept = [{"path": f.path, "why": f.kept} for f in made.files if f.kept]
        kept += [{"setting": r["label"], "why": "You changed it yourself later"} for r in made.kept_reverses]
        more = {"kept": kept[:MOST_LISTED], "cannot": made.cannot[-MOST_LISTED:], "problems": problems}
        return {**answer, **{k: v for k, v in more.items() if v}}

    def _untouched(self, made: Plan, moved: set[str]) -> set[int]:
        """Steps of which every file stayed as it was do not count as taken back."""
        still = {f.path for f in made.files if f.kept} - moved
        untouched = set()
        for step in made.steps:
            paths = {r["path"] for r in self._history.rows("SELECT path FROM changes WHERE step = ? AND theirs IN (0, 3, 4)", step["id"])}
            if paths and paths <= still:
                untouched.add(step["id"])
        return untouched


def _line(step: dict) -> dict:
    line = {"step": step["id"], "time": step["started"], "agent": "you" if step["owner"] else step["agent"],
            "action": step["action"], "text": step["text"], "back": step["back"]}  # fmt: skip
    if step["ended"]:
        line["seconds"] = round(step["ended"] - step["started"], 2)
    line.update({k: step[k] for k in ("why", "error", "files") if step[k]})
    if step["undone"]:
        line["taken_back_by"] = step["undone"]
    if step["picture"]:
        line["picture"] = True
    if step["action"] in BACK:
        line["went_back"] = True
    return line


def _told(file: File) -> dict:
    told = {"path": file.path, "do": {"created": "bring back", "deleted": "remove", "changed": "put back the old version"}[
        _done(file.now, file.then)]}  # fmt: skip
    return {**told, "note": file.kept} if file.kept else told


def _told_change(change) -> dict:
    return {"path": change.path, "what": {"created": "brought back", "deleted": "removed", "changed": "put back"}[
        _done(change.before, change.after)]}  # fmt: skip
