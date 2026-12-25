"""What agents are doing, in words for the person at the computer.

The desktop shows this next to its stop and undo buttons. A program that asks
agentd to "follow" gets the whole state as one JSON line, and another line
each time it changes.
"""

import re
import threading
import time
from pathlib import PurePath

KEPT = 40  # steps of all agents together
LONGEST = 80
WORKING = 90  # seconds after its last step that an agent still counts as working
OWNER = "owner"

# While it runs, once it is done, and the argument that says what it is about.
WORDS = {
    "shell_run": ("Running", "Ran", "command"),
    "file_read": ("Reading", "Read", "path"),
    "file_write": ("Writing", "Wrote", "path"),
    "file_edit": ("Editing", "Edited", "path"),
    "file_list": ("Looking in", "Looked in", "path"),
    "file_search": ("Searching", "Searched", "path"),
    "file_move": ("Moving", "Moved", "source"),
    "file_delete": ("Deleting", "Deleted", "path"),
    "app_search": ("Searching the app store for", "Searched the app store for", "query"),
    "app_install": ("Installing", "Installed", "app_id"),
    "app_remove": ("Removing", "Removed", "app_id"),
    "app_open": ("Opening", "Opened", "app"),
    "exe_run": ("Opening", "Opened", "path"),
    "exe_reset": ("Deleting the Windows folder", "Deleted the Windows folder", "prefix"),
    "package_install": ("Installing", "Installed", "names"),
    "package_remove": ("Removing", "Removed", "names"),
    "screen_press": ("Pressing", "Pressed", "name"),
    "screen_fill": ("Filling in", "Filled in", "name"),
    "screen_focus": ("Switching to", "Switched to", "app_name"),
    "screen_tree": ("Reading the screen", "Read the screen", ""),
    "screen_find": ("Looking on the screen for", "Looked on the screen for", "query"),
    "screen_shot": ("Taking a picture of the screen", "Took a picture of the screen", ""),
    "screen_watch": ("Watching the screen", "Watched the screen", ""),
    "screen_click": ("Clicking", "Clicked", ""),
    "screen_drag": ("Dragging", "Dragged", ""),
    "screen_scroll": ("Scrolling", "Scrolled", ""),
    "screen_type": ("Typing", "Typed", ""),
    "screen_key": ("Pressing the keys", "Pressed the keys", "key"),
    "browser_open": ("Opening", "Opened", "url"),
    "browser_read": ("Reading a web page", "Read a web page", ""),
    "browser_press": ("Pressing on a web page:", "Pressed on a web page:", "name"),
    "browser_fill": ("Filling in a web page", "Filled in a web page", ""),
    "team_start": ("Starting a team", "Started a team", ""),
    "desk_open": ("Opening a hidden desktop", "Opened a hidden desktop", "name"),
    "desk_use": ("Changing desktops", "Changed desktops", ""),
    "desk_close": ("Closing a hidden desktop", "Closed a hidden desktop", "name"),
    "setting_set": ("Changing the setting", "Changed the setting", "key"),
    "background_set": ("Changing the background", "Changed the background", ""),
    "background_reset": ("Bringing back the first background", "Brought back the first background", ""),
    "memory_find": ("Looking in the shared memory", "Looked in the shared memory", ""),
    "memory_save": ("Remembering something", "Remembered something", ""),
    "memory_change": ("Correcting a memory", "Corrected a memory", ""),
    "memory_forget": ("Forgetting something", "Forgot something", ""),
    "memory_forget_all": ("Forgetting everything", "Forgot everything", ""),
    "memory_switch": ("Switching the shared memory", "Switched the shared memory", "state"),
    "service_control": ("Changing the service", "Changed the service", "name"),
    "network_wifi_connect": ("Joining", "Joined", "name"),
    "system_update": ("Updating the system", "Updated the system", ""),
    "system_power": ("Turning off or restarting", "Turned off or restarted", ""),
    "person_ask": ("Asking you:", "Asked you:", "question"),
    "wait_for": ("Waiting for", "Waited for", "target"),
    "app_bring": ("Opening", "Opened", "app"),
    "screen_press_with": ("Pressing", "Pressed", "name"),
    "skill_run": ("Doing", "Did", "name"),
    "skill_save": ("Learning", "Learned", "name"),
    "skill_remove": ("Forgetting", "Forgot", "name"),
    "skill_install": ("Installing the skill", "Installed the skill", "source"),
    "skill_suggest": ("Suggesting a skill", "Suggested a skill", ""),
    "automation_add": ("Adding the automation", "Added the automation", "name"),
    "automation_switch": ("Switching the automation", "Switched the automation", "name"),
    "automation_remove": ("Removing the automation", "Removed the automation", "name"),
    "automation_run": ("Starting the automation", "Started the automation", "name"),
    "task_run": ("Doing by itself:", "Did by itself:", "task"),
    "undo": ("Undoing", "Undid the latest change", ""),
    "timeline_go_back": ("Going back to before step", "Went back to before step", "step"),
    "timeline_clear": ("Clearing the timeline", "Cleared the timeline", ""),
}  # fmt: skip
HANDS = {f"screen_{name}" for name in ("press", "press_with", "fill", "click", "drag", "scroll", "type", "key")}
PATHS = {"path", "source"}
# Steps that hold other steps, or say nothing about the computer.
UNSAID = {"batch", "wait_for", "status", "log", "restore_points", "find_actions", "events", "overview", "stop", "resume",
          "permission_show", "permission_set", "approval_list", "approval_answer", "phone_show",
          "team_list", "team_wait", "desk_list"}  # fmt: skip


def words(action: str, args: dict, running: bool) -> str:
    """One step as a short line, such as "Moved holiday.jpg"."""
    if action not in WORDS:
        name = action.replace("_", " ")
        return name[:1].upper() + name[1:]
    now, done, about = WORDS[action]
    subject = args.get(about, "")
    if isinstance(subject, list):
        subject = ", ".join(map(str, subject))
    subject = " ".join(str(subject).split())
    if about in PATHS:
        subject = PurePath(subject.replace("\\", "/")).name or subject
    if len(subject) > LONGEST:
        subject = subject[: LONGEST - 3] + "..."
    return f"{now if running else done} {subject}".strip()


def window(action: str, args: dict) -> str:
    """Part of the name of the window a step uses; * is the one in front."""
    if action.startswith("browser_"):
        return "zorvak-browser"
    if action.startswith("screen_"):
        return str(args.get("app_name", "")) or ("*" if action in HANDS else "")
    return ""


def agent_name(agent: str) -> str:
    """Agents are known by the command that starts them."""
    known = {"claude": "Claude Code", "codex": "Codex", "gemini": "Gemini CLI", "mcp": "AI agent", "": "AI agent"}
    return known.get(agent, re.sub(r"[-_]+", " ", agent)[:40])


class Feed:
    def __init__(self, stopped, undoable, asking, exact, desks):
        self._asking = asking  # lists the questions that wait for the person
        self._stopped = stopped  # says whether agents are stopped
        self._undoable = undoable  # lists what can be undone, newest first
        self._exact = exact  # says whether undoing a step touches only what that step changed
        self._desks = desks  # lists the hidden desktops
        self._steps: dict[int, dict] = {}
        self._next_undo: dict | None = None
        self._changed = threading.Condition()

    def started(self, number: int, action: str, args: dict, agent: str, desk: str = "") -> None:
        if agent == OWNER or action in UNSAID:
            return
        step = {
            "id": number, "agent": agent_name(agent), "action": action, "started": time.time(), "ended": None,
            "text": words(action, args, running=True), "done": words(action, args, running=False),
            # Windows on a hidden desktop are not those the person sees.
            "window": "" if desk else window(action, args), "error": "", "desk": desk,
        }  # fmt: skip
        with self._changed:
            self._steps[number] = step
            finished = [n for n, s in self._steps.items() if s["ended"]]
            for old in finished[: max(0, len(self._steps) - KEPT)]:
                del self._steps[old]
            self._changed.notify_all()

    def ended(self, number: int, error: str = "") -> None:
        """Also called for steps that are not shown, because an undo changes what can be undone."""
        next_undo = next((r for r in self._undoable() if not r["undone"] and not r.get("safety")), None)
        with self._changed:
            step = self._steps.get(number)
            if step:
                step.update(ended=time.time(), error=error[:200], text=step["text"] if error else step["done"])
            self._next_undo = next_undo
            self._changed.notify_all()

    def touch(self) -> None:
        """Something else that is in the state changed."""
        with self._changed:
            self._changed.notify_all()

    def state(self) -> dict:
        """Undo always takes back the latest change, so only that one is offered."""
        now = time.time()
        with self._changed:
            steps = [{k: v for k, v in s.items() if k not in ("done", "action")} for s in self._steps.values()]
            undo = self._next_undo
        stopped = self._stopped()
        working = {f"{s['agent']} on {s['desk']}" if s["desk"] else s["agent"]
                   for s in steps if not s["ended"] or now - s["ended"] < WORKING}  # fmt: skip
        return {
            "stopped": stopped,
            "working": [] if stopped else sorted(working),
            "steps": steps[::-1],
            "desks": self._desks(),
            "asking": self._asking(),
            # A checkpoint the history does not know puts back everything in the home folders and /etc,
            # which deserves a question first.
            "undo": undo and {"id": undo["id"], "label": undo["label"],
                              "whole": undo["kind"] == "checkpoint" and not self._exact(undo["id"])},  # fmt: skip
        }

    def follow(self):
        """The state now, and again whenever it changes; None now and then, to notice who left."""
        last = None
        while True:
            state = self.state()
            yield state if state != last else None
            last = state
            with self._changed:
                self._changed.wait(timeout=2)
            time.sleep(0.05)  # steps that come together make one line
