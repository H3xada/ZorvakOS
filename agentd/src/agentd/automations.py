"""Automations: "every morning do this", "when a file arrives, do that".

An automation starts a skill, or gives the person's AI agent a task, at some
time, when a file arrives, when something happens on this computer, or when
someone signs in. when.py reads the words that say when. What was due while
the computer was off is done once, as soon as it is on again.
"""

import contextlib
import fnmatch
import json
import logging
import os
import subprocess
import threading
import time
from collections import deque
from datetime import datetime, timedelta
from pathlib import Path

from . import when as moments
from .arrivals import Arrivals
from .base import ActionError, Base
from .desktop import find_desktop
from .hiding import redact
from .processes import Stopped
from .skills import needs_person

LOOK = 20  # seconds between looks at the clock, which also notices that the computer slept
SAME_EVENT = 5
QUEUE = 1000
# More than this in an hour is a circle, such as an automation that starts itself.
MOST_RUNS, MOST_TASKS = 500, 20
FROM_FILE = {"file": "the whole path of the file", "file_name": "its name"}
FROM_EVENT = {"event": "what happened"}
log = logging.getLogger("agentd")


class AutomationActions(Base):
    def __init__(self, *args):
        super().__init__(*args)
        self._automation_file = self._config.state / "automations.json"
        self._automation_lock = threading.RLock()
        self._automations: dict[str, dict] = {}
        with contextlib.suppress(OSError, ValueError):
            self._automations = {a["name"]: a for a in json.loads(self._automation_file.read_text())}
        self._waiting: dict[str, deque] = {}
        self._automating: dict[str, float] = {}
        self._ran: dict[str, deque] = {}
        self._own_files: dict[str, dict[str, float]] = {}
        self._last_event: dict[str, tuple[str, float]] = {}
        self._automations_changed = threading.Event()
        self._arrivals: Arrivals | None = None
        self._circles: set[str] = set()  # turned off because they ran too often
        self._desktop_user = ""

    # What the person and agents do with them

    def automation_list(self) -> list[dict]:
        """List the automations: when each runs, what it does, how the last time went and when the next one is."""
        with self._automation_lock:
            return [self._as_shown(a) for a in self._automations.values()]

    def _as_shown(self, automation: dict) -> dict:
        due = self._due(automation) if automation["on"] else None
        return {**{k: automation[k] for k in ("name", "skill", "task", "inputs", "on", "last", "made_by")},
                "when": moments.say(automation["trigger"]), "kind": automation["trigger"]["kind"],
                "next": due.isoformat(" ", "minutes") if due else "",
                "running": automation["name"] in self._automating}  # fmt: skip

    def automation_add(self, name: str, when: str, skill: str = "", task: str = "", inputs: dict | None = None) -> dict:
        """Do something by itself from now on: a skill, or a task in words for the person's AI agent.

        When is said like "every weekday at 7:30", "every 2 hours", "on
        2027-03-01 at 08:00", "every month on day 1 at 09:00", "file in
        ~/Downloads named *.pdf", "event Notification from Mail" or "sign-in".
        A skill that has the inputs file, file_name or event gets them from
        what happened. Prefer a skill with exact steps: it is quicker, costs
        nothing and does the same every time. Replaces one with the same name.
        """
        name = " ".join(name.split())
        if not name or len(name) > 80:
            raise ActionError("Give the automation a short name")
        if bool(skill) == bool(task.strip()):
            raise ActionError("Say either which skill it runs or which task your AI agent gets")
        trigger = moments.parse(when)
        if trigger["kind"] == "once" and moments.next_time(trigger, datetime.now()) is None:
            raise ActionError(f"{trigger['at']} is over already")
        if trigger["kind"] == "file":
            # Kept as a full path: at the start of the computer nobody is signed in yet whose ~ it could be.
            folder = self._path(trigger["folder"])
            if not folder.is_dir():
                raise ActionError(f"There is no folder {folder}")
            trigger["folder"] = str(folder)
        inputs = {k: v if isinstance(v, str) else json.dumps(v) for k, v in (inputs or {}).items()}
        if skill:
            self._check_inputs(skill, trigger, inputs)
        elif inputs:
            raise ActionError("A task has no inputs; put everything into its words")
        caller = self._current.caller
        automation = {
            "name": name, "trigger": trigger, "skill": skill, "task": task.strip(), "inputs": inputs, "on": True,
            "since": _now(), "last": None, "made_by": "you" if caller["agent"] in ("owner", "") else caller["agent"],
        }  # fmt: skip
        with self._automation_lock:
            self._automation_was(name, f"add the automation {name}")
            self._automations[name] = automation
            self._ran.pop(name, None)
            self._circles.discard(name)
            self._save_automations()
            return self._as_shown(automation)

    def _check_inputs(self, name: str, trigger: dict, inputs: dict[str, str]) -> None:
        skill, _ = self._skill(name)
        given = FROM_FILE if trigger["kind"] == "file" else FROM_EVENT if trigger["kind"] == "event" else {}
        if unknown := set(inputs) - set(skill.inputs):
            raise ActionError(f"The skill {name} does not ask for {', '.join(sorted(unknown))}")
        missing = [f"{n} ({f['about']})" for n, f in skill.inputs.items()
                   if "default" not in f and n not in inputs and n not in given]  # fmt: skip
        if missing:
            raise ActionError(f"The skill {name} needs to know: {', '.join(missing)}")

    def _named(self, name: str) -> dict:
        if name not in self._automations:
            raise ActionError(f"There is no automation named {name!r}; automation_list names them")
        return self._automations[name]

    def automation_switch(self, name: str, on: bool = False) -> dict:
        """Turn an automation on or off. What was missed while it was off is not done later."""
        with self._automation_lock:
            automation = self._named(name)
            self._automation_was(name, f"turn {name} {'on' if on else 'off'}")
            automation["on"] = on
            if on:
                automation["since"] = _now()
                self._ran.pop(name, None)
                self._circles.discard(name)
            else:
                self._waiting.pop(name, None)
            self._save_automations()
            return self._as_shown(automation)

    def automation_remove(self, name: str) -> str:
        """Delete an automation. The skill it used stays. Can be undone."""
        with self._automation_lock:
            self._named(name)
            self._automation_was(name, f"remove the automation {name}")
            del self._automations[name]
            self._waiting.pop(name, None)
            self._save_automations()
        return f"Removed {name}"

    def automation_run(self, name: str) -> str:
        """Do an automation now, to try it. How it went is in automation_list and comes as news.

        One that waits for a file or an event gets none, so its skill must have defaults for them.
        """
        with self._automation_lock:
            self._named(name)
            self._start_run(name, {}, asked=True)
        return f"Started {name}"

    def _save_automations(self) -> None:
        new = self._automation_file.with_suffix(".new")
        new.touch(mode=0o600)
        new.write_text(json.dumps(list(self._automations.values()), ensure_ascii=False, indent=1))
        new.replace(self._automation_file)
        self._look_again()

    def _look_again(self) -> None:
        self._automations_changed.set()
        if self._arrivals is not None:
            self._arrivals.wake()

    def _automation_was(self, name: str, label: str) -> None:
        """Make the change that comes now undoable. How this automation went meanwhile is no part of it."""
        before = self._automations.get(name)
        self._reversible(label, "_automation_put_back", name=name, before=before and {**before})

    def _automation_put_back(self, name: str, before: dict | None) -> None:
        with self._automation_lock:
            self._automation_was(name, f"change the automation {name} back")
            self._waiting.pop(name, None)
            if before is None:
                self._automations.pop(name, None)
            else:
                # What it missed since then is over.
                self._automations[name] = {**before, "since": _now()}
            self._save_automations()

    # Noticing that it is time

    def _follow_automations(self) -> None:
        self._news.listeners.append(self._event_happened)
        threading.Thread(target=self._follow_clock, daemon=True).start()
        threading.Thread(target=self._follow_folders, daemon=True).start()

    def _follow_clock(self) -> None:
        while True:
            try:
                self._look_at_clock()
                self._look_who_is_here()
            except Exception:
                log.exception("Automations")
            with self._automation_lock:
                due = [d for a in self._automations.values() if a["on"] and (d := self._due(a))]
            wait = min([LOOK, *((d - datetime.now()).total_seconds() for d in due)])
            self._automations_changed.wait(max(0.2, wait))
            self._automations_changed.clear()

    @staticmethod
    def _due(automation: dict) -> datetime | None:
        # A clock that was wrong and went back must not hold everything up until then.
        since = min(datetime.fromisoformat(automation["since"]), datetime.now() + timedelta(minutes=1))
        return moments.next_time(automation["trigger"], since)

    def _look_at_clock(self) -> None:
        time.tzset()  # the person may have travelled
        if self._processes.stopped:
            return
        now = datetime.now()
        with self._automation_lock:
            for name, automation in list(self._automations.items()):
                due = self._due(automation) if automation["on"] else None
                if due is None or due > now:
                    continue
                automation["since"] = _now()
                if automation["trigger"]["kind"] == "once":
                    automation["on"] = False
                self._save_automations()
                self._start_run(name, {})

    def _look_who_is_here(self) -> None:
        try:
            user = find_desktop().user
        except RuntimeError:
            user = ""
        if user and user != self._desktop_user:
            self._link_skills()
            with self._automation_lock:
                for name, automation in list(self._automations.items()):
                    if automation["on"] and automation["trigger"]["kind"] == "sign-in":
                        self._start_run(name, {})
        self._desktop_user = user

    def _follow_folders(self) -> None:
        arrivals = self._arrivals = Arrivals(self._file_arrived)
        while True:
            with self._automation_lock:
                folders = {Path(a["trigger"]["folder"]) for a in self._automations.values()
                           if a["on"] and a["trigger"]["kind"] == "file"}  # fmt: skip
            try:
                arrivals.follow(folders)  # one that is not there now, such as on a USB stick, is tried again later
                arrivals.wait(LOOK)
            except OSError as error:
                log.info("Following folders: %s", error)
                time.sleep(LOOK)

    def _file_arrived(self, path: Path) -> None:
        with self._automation_lock:
            for name, automation in list(self._automations.items()):
                trigger = automation["trigger"]
                if (automation["on"] and trigger["kind"] == "file" and Path(trigger["folder"]) == path.parent
                        and fnmatch.fnmatch(path.name.lower(), trigger["pattern"].lower())
                        and time.monotonic() - self._own_files.get(name, {}).get(str(path), -60) > 30):  # fmt: skip
                    self._start_run(name, {"file": str(path), "file_name": path.name})

    def _event_happened(self, event: dict) -> None:
        if event["kind"] == "automation" or event.get("desk"):  # what happens on a hidden desktop is that agent's own
            return
        for name, automation in list(self._automations.items()):
            trigger = automation["trigger"]
            if automation["on"] and trigger["kind"] == "event" and trigger["words"].lower() in event["text"].lower():
                text, at = self._last_event.get(name, ("", -SAME_EVENT))
                if text == event["text"] and time.monotonic() - at < SAME_EVENT:
                    continue
                self._last_event[name] = event["text"], time.monotonic()
                self._start_run(name, {"event": event["text"]})

    # Doing it

    def _start_run(self, name: str, given: dict[str, str], asked: bool = False) -> None:
        if self._processes.stopped:
            if asked:
                raise Stopped
            return
        with self._automation_lock:
            automation = self._automations.get(name)
            if automation is None:
                return
            ran, now = self._ran.setdefault(name, deque()), time.monotonic()
            while ran and now - ran[0] > 3600:
                ran.popleft()
            ran.append(now)
            if len(ran) > (MOST_TASKS if self._uses_agent(automation) else MOST_RUNS):
                automation["on"] = False
                self._waiting.pop(name, None)
                self._circles.add(name)
                self._save_automations()
                self._ended(name, False, f"It ran {len(ran) - 1} times within an hour, so it was turned off")
                return
            waiting = self._waiting.setdefault(name, deque(maxlen=QUEUE))
            waiting.append(given)
            if name in self._automating:
                return
            self._automating[name] = time.time()
        threading.Thread(target=self._work_off, args=(name,), daemon=True).start()

    def _uses_agent(self, automation: dict) -> bool:
        if automation["task"]:
            return True
        try:
            steps = self._skill(automation["skill"])[0].steps
        except (ActionError, OSError):
            return False
        return not steps or any(s.get("action") == "task_run" for s in steps)

    def _work_off(self, name: str) -> None:
        """Do everything that waits for this automation, one after the other."""
        while True:
            with self._automation_lock:
                automation, waiting = self._automations.get(name), self._waiting.get(name)
                if automation is None or not waiting:
                    self._automating.pop(name, None)
                    return
                given = waiting.popleft()
            try:
                self._ended(name, True, self._automate(automation, given))
            except Stopped:
                self._waiting.pop(name, None)
                self._ended(name, False, "Agents were stopped", tell=False)
            except Exception as error:
                self._ended(name, False, str(error) or type(error).__name__)

    def _automate(self, automation: dict, given: dict[str, str]) -> str:
        caller = {"agent": f"automation: {automation['name']}", "via": "automation", "pid": os.getpid(), "uid": 0}
        if automation["skill"]:
            skill, _ = self._skill(automation["skill"])
            inputs = {**{k: v for k, v in given.items() if k in skill.inputs}, **automation["inputs"]}
            defaults = {k: facts["default"] for k, facts in skill.inputs.items() if "default" in facts}
            signed_in = needs_person(skill.steps, defaults | inputs)
            action, args = "skill_run", {"name": skill.name, "inputs": inputs}
        else:
            information = "\n".join(f"{k}: {v}" for k, v in given.items())
            signed_in = True
            action, args = "task_run", {"task": automation["task"], "information": information}
        if signed_in:
            self._wait_for_person(automation["name"])
        reply = self._run_step(action, args, caller)
        if self._processes.stopped:
            raise Stopped
        if not reply["ok"]:
            raise ActionError(reply["error"])
        answer = reply["result"]
        return str(answer.get("answer", "")) if isinstance(answer, dict) else str(answer)

    def _wait_for_person(self, name: str) -> None:
        """What uses the desktop waits until someone is signed in, for example after the computer started."""
        while True:
            try:
                find_desktop()
                return
            except RuntimeError:
                if self._processes.stopped or name not in self._automations or not self._automations[name]["on"]:
                    raise Stopped from None
                time.sleep(3)

    def _files_of_step(self, name: str, args: dict) -> None:
        """What an automation puts into the folder it watches does not start it again."""
        own = self._own_files.setdefault(name, {})
        now = time.monotonic()
        for path in [p for p, at in own.items() if now - at > 60]:
            del own[path]
        for value in args.values():
            if isinstance(value, str) and value.startswith(("/", "~")) and "\n" not in value:
                with contextlib.suppress(ActionError, RuntimeError):
                    own[str(self._path(value))] = now

    def _ended(self, name: str, ok: bool, said: str, tell: bool = True) -> None:
        said = redact(said)
        with self._automation_lock:
            automation = self._automations.get(name)
            if automation is None or (ok and name in self._circles):
                return  # why it was turned off matters more than that its last run went well
            automation["last"] = {"time": time.time(), "ok": ok, "said": said[:2000]}
            self._save_automations()
        if not ok and tell:
            self._news.add(f"Automation {name} did not work: {said[:300]}", "automation")
            self._notify(f"{name} did not work", said[:300])
        elif ok:
            self._news.add(f"Automation {name} is done", "automation")

    def _notify(self, title: str, text: str) -> None:
        """A message for the person. It is not work of an agent, so it also comes when those are stopped."""
        with contextlib.suppress(RuntimeError, OSError, KeyError):
            desktop = find_desktop()
            command = ["notify-send", "--app-name=ZorvakOS", "--icon=zorvak-skills", "--", title,
                       text.replace("&", "&amp;").replace("<", "&lt;")]  # fmt: skip
            owner = desktop.home.stat()
            message = subprocess.Popen(command, env={**desktop.env, "PATH": "/usr/bin", "HOME": str(desktop.home)},
                                       user=owner.st_uid, group=owner.st_gid, extra_groups=[], cwd="/",
                                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                       stderr=subprocess.DEVNULL)  # fmt: skip
            threading.Thread(target=message.wait, daemon=True).start()


def _now() -> str:
    return datetime.now().isoformat(" ", "seconds")
