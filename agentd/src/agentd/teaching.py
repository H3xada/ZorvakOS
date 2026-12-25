"""Teach by showing: the person does a task once, and it becomes a skill.

Only the person can start it, a message stays on the screen for as long as it
is on, and it ends by itself after half an hour. The mouse and keyboard are
read only in that time. Which letters are typed is dropped right here;
pointing.py reads the text from the field it went into, but never from a
password field. What looks like a password or a key elsewhere is not kept either
(hiding.py). The person sees every step before anything is saved.
"""

import contextlib
import json
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Literal

from . import skill_files
from .base import ActionError, Base
from .desktop import find_desktop
from .hiding import is_secret_name, redact

LONGEST = 1800
SLOWEST = 10  # seconds, for a slow computer to say what happened last
INPUT = ["libinput", "debug-events", "--show-keycodes"]
LINE = re.compile(r"\b(KEYBOARD_KEY|POINTER_BUTTON)\b.*?\b((?:KEY|BTN)_\w+)\s+\(\d+\)\s+(pressed|released)")
BUTTONS = {"BTN_LEFT": "left", "BTN_RIGHT": "right"}
MODIFIERS = {"LEFTCTRL": "ctrl", "RIGHTCTRL": "ctrl", "LEFTALT": "alt", "LEFTMETA": "super", "RIGHTMETA": "super",
             "LEFTSHIFT": "shift", "RIGHTSHIFT": "shift", "RIGHTALT": "altgr"}  # fmt: skip
KEYS = {"ENTER": "Return", "KPENTER": "Return", "ESC": "Escape", "TAB": "Tab", "DELETE": "Delete", "HOME": "Home",
        "END": "End", "PAGEUP": "Page_Up", "PAGEDOWN": "Page_Down", "UP": "Up", "DOWN": "Down", "LEFT": "Left",
        "RIGHT": "Right", "INSERT": "Insert", **{f"F{n}": f"F{n}" for n in range(1, 13)}}  # fmt: skip
SIGNS = {"MINUS", "EQUAL", "LEFTBRACE", "RIGHTBRACE", "SEMICOLON", "APOSTROPHE", "GRAVE", "BACKSLASH", "COMMA", "DOT",
         "SLASH", "SPACE", "BACKSPACE", "102ND", "KPDOT", "KPPLUS", "KPMINUS", "KPASTERISK", "KPSLASH", "RO", "YEN"}  # fmt: skip
BROWSER, TERMINAL = "zorvak-browser", "zorvak-terminal"
# Parts of the desktop itself. What a press there opened is what counts.
DESKTOP = {"plasmashell", "krunner", "kwin_wayland", "ksmserver", "xwaylandvideobridge", "", "zorvak-skills"}
MOVES_ONLY = {"Tab", "shift+Tab", "alt+Tab"}


class Hands:
    """Turns what libinput tells about keys into what is passed on: never a letter, only that one was typed."""

    def __init__(self):
        self._held: set[str] = set()

    def read(self, line: str) -> dict | None:
        found = LINE.search(line)
        if not found:
            return None
        kind, code, state = found.groups()
        down = state == "pressed"
        if kind == "POINTER_BUTTON":
            return {"button": BUTTONS[code], "down": down} if code in BUTTONS else None
        name = code.removeprefix("KEY_")
        if name in MODIFIERS:
            (self._held.add if down else self._held.discard)(MODIFIERS[name])
            return None
        if not down:
            return None
        letter = len(name) == 1 or name in SIGNS or re.fullmatch(r"KP\d", name)
        if self._held & {"ctrl", "alt", "super"}:
            key = KEYS.get(name) or (name.lower() if len(name) == 1 else {"SPACE": "space"}.get(name))
            held = [m for m in ("ctrl", "alt", "shift", "super") if m in self._held]
            return {"key": "+".join([*held, key])} if key else None
        if letter:
            return {"typing": True}
        if name in KEYS:
            return {"key": ("shift+" if "shift" in self._held else "") + KEYS[name]}
        return None


class Lesson:
    """The steps of what a person showed."""

    def __init__(self, address: str = ""):
        self.steps: list[dict] = []
        self.address = address  # of the web page that is open
        self._front = ""  # the program that the last step brought to the front
        self._in_web = False  # whether a step opened that page
        self._page_press = 0.0

    def add(self, event: dict) -> None:
        did, app = event.get("did"), event.get("app", "")
        if did == "command":
            self._command(event)
            return
        if did == "fill" and _is_secret(event):
            did, event = "secret", {**event, "did": "secret"}
        if app in DESKTOP or did == "end" or (did == "key" and event["key"] in MOVES_ONLY):
            return
        if app == TERMINAL:
            return  # the commands themselves come from the terminal
        if app == BROWSER:
            self._in_browser(event)
            return
        self._bring(app, event.get("opens") or app)
        program = event["program"]
        if did == "press" and event.get("same", 1) > 1:
            self._by_person({**event, "did": "press-many"}, program)
        elif did == "press" and event["how"]:
            self._do("screen_press_with", name=event["name"], how=event["how"], app_name=program)
        elif did == "press":
            self._do("screen_press", name=event["name"], app_name=program)
        elif did == "fill" and event["name"]:
            more = {"submit": True} if event["submit"] else {}
            self._do("screen_fill", name=event["name"], text=event["text"], app_name=program, **more)
        elif did == "fill":
            self._do("screen_type", text=event["text"])
            if event["submit"]:
                self._do("screen_key", key="Return")
        elif did == "key":
            self._do("screen_key", key=event["key"])
        else:
            self._by_person(event, program)

    def _do(self, action: str, **args) -> None:
        self.steps.append({"action": action, "args": args})

    def _bring(self, app: str, opens: str) -> None:
        if app != self._front:
            self._front = app
            self._do("app_bring", app=opens)

    def _by_person(self, event: dict, program: str) -> None:
        """What has no name that would find it again is left to the person."""
        words = {
            "password": f"Type the password in {program}",
            "secret": f"Type {event.get('name') or 'the password or key'} in {program}; it is not kept",
            "drag": f"Drag {event.get('name')} to {event.get('onto') or 'its new place'} in {program}",
            "press-unknown": f"Press the right place in {program}; it has no name",
            "press-many": f"Press the right {event.get('name')} in {program}; there are several",
            "type-unknown": f"Type what is needed in {program}",
        }[event["did"]]
        if not self.steps or self.steps[-1] != {"person": words}:
            self.steps.append({"person": words})

    def _in_browser(self, event: dict) -> None:
        did = event["did"]
        if not event["on_page"] and did != "key":
            return  # the address bar and the buttons around the page; where they led is what counts
        if self.address and not self._in_web:
            self._open(self.address)
        self._front, self._in_web = BROWSER, True
        self._page_press = time.monotonic()
        if did == "press" and event.get("same", 1) > 1:
            self._by_person({**event, "did": "press-many"}, "the web page")
        elif did == "press" and event["how"] != "right":
            self._do("browser_press", name=event["name"])
        elif did == "fill" and event["name"]:
            more = {"submit": True} if event["submit"] else {}
            self._do("browser_fill", fields={event["name"]: event["text"]}, **more)
        elif did == "key" and event["key"] not in ("ctrl+l", "ctrl+t", "ctrl+w"):
            self._do("browser_key", key=event["key"].replace("Return", "Enter"))
        elif did != "key":
            self._by_person(event, "the web page")

    def web_address(self, address: str) -> None:
        """The page in the browser is another one now. Unless a press on a page led there, it was opened by hand."""
        if address == self.address or address.startswith(("about:", "chrome")):
            return
        self.address = address
        if time.monotonic() - self._page_press > 5:
            self._front, self._in_web = BROWSER, True
            if self.steps and self.steps[-1].get("action") == "browser_open":
                self.steps.pop()  # it only led on to this one
            self._open(address)

    def _open(self, address: str) -> None:
        if redact(address) == address:
            self._do("browser_open", url=address)
        else:  # it holds a key
            self.steps.append({"person": f"Open this web page, with the key in its address: {redact(address)}"})

    def _command(self, event: dict) -> None:
        command, user = event["command"], "{{person}}"
        if redact(command) != command:
            self.steps.append({"person": f"Do this in the terminal, with the password or key in it: {redact(command)}"})
            return
        if command.startswith("sudo "):
            command, user = command.removeprefix("sudo ").lstrip(), "root"
        self._do("shell_run", command=command, user=user, cwd=event["folder"])


class TeachActions(Base):
    def __init__(self, *args):
        super().__init__(*args)
        self._lesson: Lesson | None = None
        self._teaching = False
        self._teach_began = 0.0
        self._teach_lock = threading.RLock()
        self._teach_told = threading.Event()  # everything that happened until the end was told
        self._listener: subprocess.Popen | None = None

    def teach_start(self) -> str:
        """Start to learn from what the person does now, until teach_stop. Only for the person.

        It notes which buttons are pressed, what is typed into fields, web
        pages that are opened and commands in the terminal. Passwords are not
        kept, and nothing is saved before teach_save.
        """
        if not shutil.which(INPUT[0]):
            raise ActionError("This system cannot follow the mouse and keyboard: libinput's tools are missing")
        with self._teach_lock:
            if self._teaching:
                return "Teaching is on already"
            if self._watch is None or not self._watch.teach({"on": True}):
                raise ActionError("The screen cannot be read now, so nothing can be learned from it")
            lesson = self._lesson = Lesson(self._open_address())
            self._teaching, self._teach_began = True, time.time()
            self._watch.taught = self._learn
            tap = "--enable-tap" if self._taps() else "--disable-tap"
            # Not in the agents' group, but ended with teaching and with agentd.
            self._listener = subprocess.Popen(["stdbuf", "-oL", *INPUT, tap], stdin=subprocess.DEVNULL,
                                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)  # fmt: skip
        for follow in (self._listen_to_hands, self._listen_to_browser, self._show_teaching):
            threading.Thread(target=follow, args=(lesson,), daemon=True).start()
        self._news.add("The person started to teach something", "teach")
        return "Teaching is on. Do the task now, then press Done"

    def _learn(self, event: dict) -> None:
        if event.get("did") == "end":
            self._teach_told.set()
            return
        with self._teach_lock:
            if self._lesson is not None:
                self._lesson.add(event)

    def _learn_command(self, command: str, folder: str) -> None:
        """Called when a command that the person typed in the ZorvakOS terminal has ended."""
        if self._teaching and command.strip():
            self._learn({"did": "command", "command": command, "folder": folder})

    def _taps(self) -> bool:
        with contextlib.suppress(Exception):
            return next(s["value"] for s in self.setting_list("input")["input"]["settings"]
                        if s["id"] == "touchpad-tap") == "on"  # fmt: skip
        return False

    def _listen_to_hands(self, lesson: Lesson) -> None:
        hands, listener = Hands(), self._listener
        for line in listener.stdout:
            if self._lesson is not lesson or not self._teaching:
                break
            if happened := hands.read(line):
                self._watch.teach({**happened, "at": time.time()})
        listener.kill()
        listener.wait()

    def _open_address(self) -> str:
        with contextlib.suppress(Exception):
            tabs = self.browser_tabs()
            return next((t["url"] for t in tabs if t["current"]), tabs[0]["url"] if tabs else "")
        return ""

    def _listen_to_browser(self, lesson: Lesson) -> None:
        while self._teaching and self._lesson is lesson:
            if address := self._open_address():
                with self._teach_lock:
                    if self._teaching:
                        lesson.web_address(address)
            time.sleep(0.7)

    def _show_teaching(self, lesson: Lesson) -> None:
        """A message that stays for as long as teaching is on, with the button that ends it."""
        try:
            desktop = find_desktop()
            owner = desktop.home.stat()
            message = subprocess.Popen(
                ["notify-send", "--app-name=ZorvakOS", "--urgency=critical", "--icon=zorvak-skills", "--wait",
                 "--action=done=Done", "--print-id", "ZorvakOS is learning from what you do",
                 "Do the task now. Passwords are not kept. Press Done when you are finished."],
                env={**desktop.env, "PATH": "/usr/bin", "HOME": str(desktop.home)}, user=owner.st_uid,
                group=owner.st_gid, extra_groups=[], cwd="/", stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, text=True,
            )  # fmt: skip
        except (RuntimeError, OSError):
            self._end_teaching(lesson)  # nothing would show that it is on
            return
        until = time.monotonic() + LONGEST
        while message.poll() is None and self._teaching and self._lesson is lesson and time.monotonic() < until:
            time.sleep(0.2)
        # Closing the message ends it too, because then nothing shows that it is on.
        self._end_teaching(lesson)
        if message.poll() is None:
            message.terminate()
        shown = message.communicate()[0].split()
        if shown and shown[0].isdigit():
            subprocess.run(["busctl", "--user", "call", "org.freedesktop.Notifications", "/org/freedesktop/Notifications",
                            "org.freedesktop.Notifications", "CloseNotification", "u", shown[0]],
                           env={**desktop.env, "PATH": "/usr/bin"}, user=owner.st_uid, group=owner.st_gid,
                           extra_groups=[], capture_output=True, timeout=10)  # fmt: skip
        if lesson.steps:
            self._open_skills_window("teach")

    def _open_skills_window(self, page: str) -> None:
        with contextlib.suppress(Exception):
            self._current.id = self._journal.new_id()
            self._start_for_person("zorvak-skills", page)

    def _end_teaching(self, lesson: Lesson | None = None) -> None:
        with self._teach_lock:
            if not self._teaching or (lesson is not None and self._lesson is not lesson):
                return
            self._teaching = False
            listener = self._listener
        listener.kill()
        self._teach_told.clear()
        if self._watch.teach({"on": False}):
            self._teach_told.wait(SLOWEST)  # what was typed last is told now
        self._news.add("The person finished teaching", "teach")

    def teach_stop(self) -> dict:
        """End teaching and see the steps that were learned. teach_save keeps them as a skill."""
        self._end_teaching()
        return self.teach_status()

    def teach_status(self) -> dict:
        """See whether the person is teaching now, and the steps learned so far that are not saved yet."""
        with self._teach_lock:
            steps = list(self._lesson.steps) if self._lesson else []
        return {"on": self._teaching, "since": self._teach_began if self._teaching else 0,
                "steps_in_words": skill_files.describe_steps(steps), "steps": steps}  # fmt: skip

    def teach_change(self, step: int, operation: Literal["remove", "ask"], name: str = "") -> dict:
        """Change what was learned before it is saved: remove a step, or ask each time for the text typed in it.

        Steps count from 1. The name is what the text is called, such as customer.
        """
        with self._teach_lock:
            steps = self._lesson.steps if self._lesson else []
            if not 1 <= step <= len(steps):
                raise ActionError(f"There is no step {step}")
            if operation == "remove":
                del steps[step - 1]
                return self.teach_status()
            args = steps[step - 1].get("args", {})
            name = re.sub(r"[^a-z0-9]+", "_", (name or _field_name(args)).lower()).strip("_")[:40]
            if not skill_files.INPUT.fullmatch(name) or name in skill_files.KNOWN:
                name = f"text_{step}"
            if "text" in args:
                args["text"] = f"{{{{{name}}}}}"
            elif "fields" in args:
                args["fields"] = dict.fromkeys(args["fields"], f"{{{{{name}}}}}")
            else:
                raise ActionError("Nothing is typed in this step")
        return self.teach_status()

    def teach_save(self, name: str, description: str) -> dict:
        """Save what was learned as a skill. The description says what it does and when to use it."""
        self._end_teaching()
        with self._teach_lock:
            steps = self._lesson.steps if self._lesson else []
            if not steps:
                raise ActionError("Nothing was learned yet")
            asked = sorted(set().union(*(skill_files.used(s) for s in steps)) - set(skill_files.KNOWN))
            inputs = {a: {"about": a.replace("_", " ")} for a in asked}
            saved = self.skill_save(name, description, steps=json.loads(json.dumps(steps)), inputs=inputs)
            self._lesson = None
        return saved

    def teach_forget(self) -> str:
        """Throw away what was learned and not saved."""
        self._end_teaching()
        with self._teach_lock:
            self._lesson = None
        return "Forgotten"

    # What learned steps are carried out with

    def app_bring(self, app: str) -> str:
        """Bring a program to the front, and open it if it is not open. Takes an id from app_list or a command."""
        if self._bring_to_front(app):
            return f"{app} is in front"
        if entry := _menu_entry(app, find_desktop().home):
            self._open_in_desktop(["gio", "launch", str(entry)])
        else:
            self.app_open(app)
        limit = time.monotonic() + 40
        while time.monotonic() < limit:
            if self._bring_to_front(app):
                return f"Opened {app}"
            time.sleep(0.3)
        raise ActionError(f"{app} was opened, but no window of it appeared")

    def _bring_to_front(self, app: str) -> bool:
        with contextlib.suppress(RuntimeError):
            self.screen_focus(app.rpartition(".")[2])
            return True
        return False

    def screen_press_with(self, name: str, how: Literal["right", "double"], app_name: str = "") -> dict:
        """Right click or double click something by its name, and see what changed on the screen."""
        return self._screen.call("press", name=name, app_name=app_name, how=how)["answer"]


def _menu_entry(app: str, home: Path) -> Path | None:
    """The file that opens this program from the menu, when it is named so."""
    if "/" in app:
        return None
    for place in (home / ".local/share", Path("/var/lib/flatpak/exports/share"), Path("/usr/local/share"), Path("/usr/share")):
        for name in (app, app.lower(), f"org.kde.{app.lower()}"):
            if (entry := place / "applications" / f"{name}.desktop").is_file():
                return entry
    return None


def _is_secret(event: dict) -> bool:
    return is_secret_name(event["name"]) or redact(event["text"]) != event["text"]


def _field_name(args: dict) -> str:
    return str(args.get("name") or next(iter(args.get("fields") or {}), "text"))
