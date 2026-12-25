"""Keeps a live copy of the screen as text, and says what happens on it.

Runs inside the desktop session for as long as someone is signed in. It learns
what is on the screen from five places:
- programs that describe their controls (most Linux programs and browsers),
- reports that agentd passes on from inside Windows programs (windows/look.c),
- what agentd passes on from the ZorvakOS terminal,
- the pixels of windows that describe nothing, read by pixels.py,
- the notifications programs send.

It waits for the desktop to say that something changed instead of looking again
and again. Pixels are only read while an agent is working. One JSON message per
line goes to agentd on stdout; what agentd tells it arrives on stdin.
"""

import contextlib
import json
import math
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path

import dbus
import dbus.service
import gi
from dbus.mainloop.glib import DBusGMainLoop

from . import controls
from .controls import Control
from .hiding import secret_places
from .pictures import capture, remember
from .pointing import Learner

gi.require_version("Atspi", "2.0")
from gi.repository import Atspi, GLib  # noqa: E402

READER = os.environ.get("AGENTD_PIXEL_READER", "/usr/libexec/agentd-read/bin/python3 -m agentd.pixels").split()
TICK = 100  # milliseconds
SETTLE = 0.15  # seconds of quiet before the screen is read again
LATEST = 0.8  # but no later than this while it keeps changing
RECHECK = 10  # for programs that change without saying so
WORKING = 120  # an agent counts as working this long after its last action
PIXEL_PAUSE = 0.5
ANSWER = 800  # milliseconds that a program gets for each answer, also right after its start
FEW = 4  # a window with fewer readable controls is also read from its pixels
CANVAS = {"canvas", "drawing area", "image", "video", "animation"}
CANVAS_SHARE = 0.25  # of its window, from which a drawing is read from its pixels
TITLE_BAR = {"frame", "window", "dialog", "title bar"}
# Changes in these are worth telling without being asked; new rows and menu items are not.
TELLING = {"alert", "label", "heading", "notification", "status bar", "info bar", "static", "paragraph", "text line",
           "progress bar", "push button", "button"}  # fmt: skip
TERMINAL = "zorvak-terminal"  # it draws its text itself, so agentd passes on what it shows
OWN = {"plasmashell", "kwin_wayland", "xwaylandvideobridge", "krunner"}
MOST_SHOWN = 12
PICTURE_PAUSE = 1  # seconds between two pictures for the timeline
ATSPI_EVENTS = ("object:state-changed:showing", "object:children-changed", "object:text-changed",
                "object:property-change:accessible-name", "object:property-change:accessible-value",
                "object:state-changed:checked", "object:state-changed:selected", "window:")  # fmt: skip

SERVICE = "org.zorvakos.Watcher"
SCRIPT = """
function report() {
    var out = [];
    var windows = workspace.windowList();
    for (var i = 0; i < windows.length; i++) {
        var w = windows[i], f = w.frameGeometry, c = w.clientGeometry, b = w.bufferGeometry;
        out.push({
            pid: w.pid, id: String(w.internalId), app: String(w.resourceClass), file: String(w.desktopFileName), order: w.stackingOrder, caption: String(w.caption),
            normal: w.normalWindow, popup: w.popupWindow, managed: w.managed, deleted: w.deleted,
            desktop: w.desktopWindow, dock: w.dock, notification: w.notification || w.criticalNotification,
            active: w === workspace.activeWindow, dialog: w.dialog, minimized: w.minimized,
            hung: w.unresponsive === true,
            frame: [f.x, f.y, f.width, f.height].map(Math.round),
            client: [c.x, c.y, c.width, c.height].map(Math.round),
            buffer: [b.x, b.y, b.width, b.height].map(Math.round)
        });
    }
    callDBus("SERVICE", "/", "SERVICE", "Windows", JSON.stringify(out));
}
function follow(w) {
    ["frameGeometryChanged", "captionChanged", "minimizedChanged", "unresponsiveChanged"].forEach(function (name) {
        if (w[name]) w[name].connect(report);
    });
}
workspace.windowList().forEach(follow);
workspace.windowAdded.connect(function (w) { follow(w); report(); });
workspace.windowRemoved.connect(report);
workspace.windowActivated.connect(report);
report();
""".replace("SERVICE", SERVICE)


# While a person teaches: where the mouse is. KWin tells it to scripts only.
TEACH_SERVICE = SERVICE + ".teach"
TEACH_SCRIPT = """
var timer = new QTimer();
timer.singleShot = true;
timer.interval = 8;
function tell() { callDBus("SERVICE", "/", "SERVICE", "Mouse", workspace.cursorPos.x, workspace.cursorPos.y, Date.now()); }
timer.timeout.connect(tell);
workspace.cursorPosChanged.connect(function () { if (!timer.active) timer.start(); });
tell();
""".replace("SERVICE", SERVICE)


def say(message: dict) -> None:
    _answers.write(json.dumps(message, ensure_ascii=False) + "\n")


def short(text: str, limit: int = 160) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def title(window: dict) -> str:
    return short(f'{window["app"] or "a program"} "{window["caption"]}"' if window["caption"] else window["app"])


def ours(window: dict) -> bool:
    """A window of a program, not a part of the desktop itself."""
    return not (window["deleted"] or window["desktop"] or window["dock"] or window["notification"]
                or window["popup"] or window["app"] in OWN) and window["managed"]  # fmt: skip


def is_windows_program(pid: int) -> bool:
    try:
        return "wine" in os.readlink(f"/proc/{pid}/exe").lower()
    except OSError:
        return False


def place_windows(report: list[dict], windows: list[dict]) -> dict[str, list[Control]]:
    """Controls of Windows programs, moved to where their windows are on the screen.

    A Windows program knows its own positions in its own pixels. Its window is
    found by title and size; the bottom left corner of the inside is the same in
    both, whatever the title bar, menu and screen scaling add.
    """
    placed: dict[str, list[Control]] = {}
    free = [w for w in windows if not w["deleted"]]
    scale = 1.0
    for shown in sorted(report, key=lambda r: r["menu"]):
        left, top, right, bottom = shown["area"]
        size = max(1, right - left), max(1, bottom - top)

        def misfit(window: dict, size=size, shown=shown) -> float:
            width, height = window["client"][2:]
            stretch = abs(width / size[0] - scale) + abs(height / size[1] - scale)
            return stretch + (0 if window["caption"] == shown["title"] else 2)

        found = min(free, key=misfit, default=None)
        x, y, base, area = 0.0, 0.0, bottom, ""
        if found is not None and (found["caption"] == shown["title"] or misfit(found) < 2.5):
            free.remove(found)
            x, y, width, height = found["client"]
            if not shown["menu"]:
                scale = width / size[0]
            y, area = y + height, found["id"]
        else:
            x, y = left * scale, bottom * scale
        name = title(found) if area else shown["title"] or "a menu"
        for control in shown["controls"]:
            l, t, r, b = control["area"]  # noqa: E741
            box = (x + (l - left) * scale, y - (base - t) * scale, (r - l) * scale, (b - t) * scale)
            states = set(control["states"])
            states = states - {"disabled"} if "disabled" in states else states | {"sensitive"}
            placed.setdefault(name, []).append(_control(control["role"], control["name"], control["text"], states, box,
                                                        area))  # fmt: skip
        placed.setdefault(name, [])
    return placed


def place_terminals(report: list[dict], windows: list[dict]) -> dict[str, list[Control]]:
    """The lines of each window of the ZorvakOS terminal, at about their place on the screen."""
    placed: dict[str, list[Control]] = {}
    free = [w for w in windows if w["app"] == TERMINAL and not w["deleted"]]
    for shown in report:
        window = next((w for w in free if w["caption"] in shown["titles"]), free[0] if free else None)
        if window is None:
            break
        free.remove(window)
        x, y, width, height = window["client"]
        row = height / max(1, shown["rows"])
        placed.setdefault(title(window), []).extend(
            _control("terminal line", line.rstrip(), "", {"sensitive"}, (x, y + number * row, width, row), window["id"])
            for number, line in enumerate(shown["lines"])
            if line.strip()
        )
    return placed


def _control(role: str, name: str, text: str, states: set[str], box, window: str) -> Control:
    x, y, width, height = (round(n) for n in box)
    return Control(None, 1, role, name, states, (x + width // 2, y + height // 2), text,
                   area=(x, y, width, height), window=window)  # fmt: skip


class Pixels:
    """Takes pictures of windows and has pixels.py read them, one at a time."""

    def __init__(self, bus):
        self._bus = bus
        self._reader: subprocess.Popen | None = None
        self._asked: tuple | None = None
        self.lines: dict[str, list[Control]] = {}
        self.wanted: dict[str, list[tuple[int, int, int, int]]] = {}
        self.checked = 0.0
        self._round: list[tuple[str, int]] = []
        self._round_started = self._next = 0.0
        self.broken = ""
        self._picture = Path(tempfile.mkdtemp(prefix="zorvak-", dir=os.environ["XDG_RUNTIME_DIR"])) / "picture"

    def step(self, windows: dict[str, dict]) -> None:
        """Called often. Starts the next picture when the last one is done and it is time."""
        if self._asked or time.monotonic() < self._next or self.broken:
            return
        if not self._round:
            if not self.wanted:
                self.lines, self.checked = {}, time.time()
                return
            self._round = [(window, n) for window, places in self.wanted.items() for n in range(len(places))]
            self._round_started = time.time()
        window_id, number = self._round.pop(0)
        window, places = windows.get(window_id), self.wanted.get(window_id, [])
        if window is None or number >= len(places):
            return
        try:
            self._ask(window, number, places[number])
        except (dbus.DBusException, OSError, KeyError) as error:
            self._finish(0.5)
            say({"note": f"cannot take a picture of {title(window)}: {error}"})

    def _ask(self, window: dict, number: int, place: tuple[int, int, int, int]) -> None:
        options = {"include-cursor": False, "native-resolution": True}
        picture, raw = capture(self._bus, "CaptureWindow", window["id"], **options)
        self._picture.write_bytes(raw)
        if self._reader is None or self._reader.poll() is not None:
            # A reader that ends right away, for example on a very old processor, is not tried forever.
            if self._reader is not None:
                self.broken = "the program that reads pixels ended"
                say({"note": self.broken})
                return
            self._reader = subprocess.Popen(READER, stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0)
            self._listening = GLib.io_add_watch(self._reader.stdout.fileno(), GLib.PRIORITY_DEFAULT, GLib.IO_IN | GLib.IO_HUP, self._answer)
            self._buffer = b""
        x, y, width, height = window["client"]
        scale = picture["width"] / max(1, width)
        crop = [round((place[0] - x) * scale), round((place[1] - y) * scale),
                round(place[2] * scale), round(place[3] * scale)]  # fmt: skip
        key = f"{window['id']}#{number}"
        open_places = [f"{w}#{n}" for w, places in self.wanted.items() for n in range(len(places))]
        request = {"key": key, "file": str(self._picture), "crop": crop, "open": open_places, **picture}
        self._asked = (window["id"], key, place, scale)
        self._reader.stdin.write(json.dumps(request).encode() + b"\n")

    def _answer(self, fd: int, condition) -> bool:
        data = os.read(fd, 1 << 20)
        if not data:
            self._asked = None
            return False
        self._buffer += data
        while b"\n" in self._buffer:
            line, _, self._buffer = self._buffer.partition(b"\n")
            self._take(json.loads(line))
        return True

    def _take(self, answer: dict) -> None:
        window, key, place, scale = self._asked
        if "error" in answer:
            say({"note": f"reading pixels failed: {answer['error']}"})
        else:
            self.lines[key] = [
                _control("text line", text, "", {"sensitive"},
                         (place[0] + left / scale, place[1] + top / scale, (right - left) / scale, (bottom - top) / scale),
                         window)
                for text, left, top, right, bottom in answer["lines"]
            ]  # fmt: skip
        self._finish(max(PIXEL_PAUSE, 2 * answer["took"]))

    def _finish(self, pause: float) -> None:
        self._asked = None
        if not self._round:
            self.checked = self._round_started
            self._next = time.monotonic() + pause
            keys = {f"{w}#{n}" for w, places in self.wanted.items() for n in range(len(places))}
            self.lines = {key: lines for key, lines in self.lines.items() if key in keys}

    def rest(self) -> None:
        """Give back the memory the reader takes; the next picture starts it again."""
        if self._reader is not None and not self._asked and not self.broken:
            # GLib would check a closed file again and again, without a pause.
            GLib.source_remove(self._listening)
            self._reader.kill()
            self._reader.communicate()
            self._reader = None

    def close(self) -> None:
        if self._reader is not None:
            self._reader.kill()
        self._picture.unlink(missing_ok=True)
        with contextlib.suppress(OSError):
            self._picture.parent.rmdir()


class Watcher(dbus.service.Object):
    def __init__(self, bus):
        self._bus = bus
        self._service = dbus.service.BusName(SERVICE, bus, replace_existing=True, allow_replacement=True)
        super().__init__(bus, "/")
        self.connected = False
        self.windows: dict[str, dict] = {}
        self._reports: dict[str, list[dict]] = {}  # what agentd passes on from Windows programs
        self._terminals: list[dict] = []
        self._pixels = Pixels(bus)
        self._told: dict[str, dict] = {}  # windows that agents know are open
        self._new: dict[str, float] = {}
        self._hung: set[str] = set()
        self._shown: dict[str, set[str]] = {}  # window: what was on it when last told
        self._changed_at = self._quiet_since = time.monotonic()
        self._dirty = True
        self._read_at = self._took = 0.0
        self._programs: dict[str, list[Control]] = {}
        self._described: dict[str, list[Control]] = {}
        self._text = self._asked_for = None
        self._agent_at = 0.0
        self._remember: int | None = None  # the step that a picture is wanted of
        self._remembered_at = 0.0
        self._start = True
        self._input = b""
        self._learner = Learner(lambda event: say({"taught": event}), whole_text)

    @dbus.service.method(SERVICE, in_signature="ddd")
    def Mouse(self, x: float, y: float, at: float) -> None:  # noqa: N802 - D-Bus method name
        self._learner.moved(float(x), float(y), float(at) / 1000)

    def _teach(self, message: dict) -> None:
        """What agentd passes on from the mouse and keyboard while the person teaches."""
        if "on" in message:
            unload_script(self._bus, TEACH_SERVICE)
            if message["on"]:
                self._learner.start()
                self._learner.see(self._programs, self.windows)
                load_script(self._bus, TEACH_SCRIPT, TEACH_SERVICE)
            else:
                self.look()
                self._learner.stop()
                say({"taught": {"did": "end"}})
        elif self._learner.on and not is_locked(self._bus):
            if "button" in message:
                self._learner.button(message["button"], message["down"], message["at"])
            elif "typing" in message:
                self._learner.typing()
                self.touch()
            elif "key" in message:
                if message["key"] == "Return":
                    self.look()  # the last letters, before the dialog closes
                self._learner.key(message["key"])

    @dbus.service.method(SERVICE, in_signature="s")
    def Windows(self, payload: str) -> None:  # noqa: N802 - D-Bus method name
        self.connected = True
        self.windows = {w["id"]: w for w in json.loads(payload)}
        self.touch()

    def touch(self, *_) -> None:
        now = time.monotonic()
        if not self._dirty:
            self._dirty, self._changed_at = True, now
        self._quiet_since = now

    def hear(self, fd: int, condition) -> bool:
        """What agentd says: that an agent is working, or what a Windows program shows."""
        data = os.read(fd, 1 << 20)
        if not data:
            _loop.quit()
            return False
        self._input += data
        while b"\n" in self._input:
            line, _, self._input = self._input.partition(b"\n")
            message = json.loads(line)
            if "agent" in message:
                self._agent_at = time.monotonic()
            elif "teach" in message:
                try:
                    self._teach(message["teach"])
                except dbus.DBusException as error:
                    say({"note": f"cannot follow what is being taught: {error}"})
            elif "picture" in message:
                self._remember = message["picture"]
            elif "terminals" in message:
                self._terminals = message["terminals"]
                self.touch()
            elif message["windows"] is None:
                self._reports.pop(message["folder"], None)
                self.touch()
            else:
                self._reports[message["folder"]] = message["windows"]
                self.touch()
        return True

    def tick(self) -> bool:
        now = time.monotonic()
        working = now - self._agent_at < WORKING
        if working:
            before = self._pixels.checked, sum(map(len, self._pixels.lines.values()))
            self._pixels.step(self.windows)
            if (self._pixels.checked, sum(map(len, self._pixels.lines.values()))) != before:
                self.touch()
        else:
            self._pixels.rest()
        # Reading takes at most a third of the time, so that a busy screen does not slow the computer.
        rested = now - self._read_at > max(2 * self._took, 0 if working or self._learner.on else 2)
        due = self._dirty and (now - self._quiet_since > SETTLE or now - self._changed_at > LATEST)
        if rested and (due or self._new or (working and now - self._read_at > RECHECK)):
            self._dirty = False
            self.look()
            self._read_at = time.monotonic()
            self._took = self._read_at - now
        if self._remember is not None and time.monotonic() - self._remembered_at > PICTURE_PAUSE:
            self._remember_screen()
        return True

    def _remember_screen(self) -> None:
        """A picture for the timeline. Without knowing where passwords are, there is none."""
        step, self._remember = self._remember, None
        try:
            self.look()  # what is on the screen at this moment, not a moment ago
            places = secret_places(list(self.windows.values()), self._programs)
            say({"picture": step, "jpeg": remember(self._bus, places)})
        except Exception as error:
            say({"note": f"no picture for the timeline: {error}"})
        self._remembered_at = time.monotonic()

    def look(self) -> None:
        windows = list(self.windows.values())
        busy: set[int] = set()
        described = controls.describing("", False, windows, busy=busy)
        if busy:
            # What a program showed before it got busy is most likely still there. It is asked again soon.
            theirs = {w["id"] for w in windows if w["pid"] in busy}
            for name, found in self._described.items():
                if kept := [c for c in found if c.window in theirs]:
                    described.setdefault(name, []).extend(kept)
            self.touch()
        self._described = described
        folders = {w["pid"] for w in windows if ours(w) and is_windows_program(w["pid"])}
        if folders != self._asked_for:
            self._asked_for = folders
            say({"windows_programs": sorted(folders)})
        inside = place_windows([w for report in self._reports.values() for w in report],
                               [w for w in windows if w["pid"] in folders])  # fmt: skip
        inside.update(place_terminals(self._terminals, windows))
        by_window: dict[str, list[Control]] = {}
        for found in (*described.values(), *inside.values()):
            for control in found:
                by_window.setdefault(control.window, []).append(control)
        self._pixels.wanted = {w["id"]: places for w in windows
                               if ours(w) and not w["minimized"] and (places := self._unread(w, by_window))}  # fmt: skip
        read = self._from_pixels(by_window)
        others = dict(inside)
        for window_id, lines in read.items():
            name = title(self.windows[window_id])
            others[name] = [*others.get(name, []), *lines]
            by_window.setdefault(window_id, []).extend(lines)
        for window_id in self._pixels.wanted:
            others.setdefault(title(self.windows[window_id]), [])
        self._keep(others)
        self._programs = {**described, **others}
        if self._learner.on:
            self._learner.see(self._programs, self.windows)
        text = controls.as_text(self._programs)
        if text != self._text:
            self._text = text
            say({"screen": text})
        self._tell(by_window)

    @staticmethod
    def _unread(window: dict, by_window: dict[str, list[Control]]) -> list[tuple[int, int, int, int]]:
        found = by_window.get(window["id"], [])
        if window["app"] == TERMINAL:
            return []
        # What a Windows program draws itself, and its menus, are never described.
        if sum(c.tells_something and c.role not in TITLE_BAR for c in found) < FEW or is_windows_program(window["pid"]):
            return [tuple(window["client"])]
        whole = max(1, window["client"][2] * window["client"][3])
        return [c.area for c in found
                if c.role in CANVAS and c.area and c.area[2] * c.area[3] > whole * CANVAS_SHARE][:2]  # fmt: skip

    def _from_pixels(self, by_window: dict[str, list[Control]]) -> dict[str, list[Control]]:
        """Lines read from pixels, without what the program said itself."""
        read: dict[str, list[Control]] = {}
        for lines in self._pixels.lines.values():
            for line in lines:
                if line.window not in self.windows:
                    continue
                known = by_window.get(line.window, [])
                x, y = line.middle
                if not any(
                    c.tells_something and c.role not in TITLE_BAR | CANVAS and c.area
                    and c.area[0] <= x <= c.area[0] + c.area[2] and c.area[1] <= y <= c.area[1] + c.area[3]
                    for c in known
                ):  # fmt: skip
                    read.setdefault(line.window, []).append(line)
        return read

    def _keep(self, others: dict[str, list[Control]]) -> None:
        """Leave what programs do not say themselves where screen_helper.py finds it."""
        seen = {
            "checked": self._pixels.checked if not self._pixels.broken else math.inf,
            "pixels": [title(self.windows[w]) for w in self._pixels.wanted],
            "programs": {
                name: [{"depth": c.depth, "role": c.role, "name": c.name, "text": c.text, "states": sorted(c.states),
                        "middle": c.middle, "window": c.window} for c in found]
                for name, found in others.items()
            },
        }  # fmt: skip
        file = controls.others_file()
        new = file.with_suffix(".new")
        new.touch(mode=0o600)
        new.write_text(json.dumps(seen))
        new.replace(file)

    # Telling agents what happened

    def _tell(self, by_window: dict[str, list[Control]]) -> None:
        now = time.monotonic()
        open_now = {w["id"]: w for w in self.windows.values() if ours(w)}
        if self._start:  # what was open before is no news
            self._start = False
            self._told = open_now
            self._shown = {w: self._telling(by_window, w) for w in open_now}
            return
        for window_id in [w for w in self._told if w not in open_now]:
            say({"event": f"Window closed: {title(self._told.pop(window_id))}", "kind": "window"})
            self._shown.pop(window_id, None)
        for window_id, window in open_now.items():
            if window_id in self._told:
                self._told[window_id] = window
                self._tell_changes(window, by_window)
                continue
            since = self._new.setdefault(window_id, now)
            content = [c.what for c in by_window.get(window_id, []) if c.tells_something and c.role not in TITLE_BAR]
            slow = window_id in self._pixels.wanted and now - self._agent_at < WORKING
            if (content and now - since > 0.3) or now - since > (4 if slow else 1.5):
                more = f"; and {len(content) - MOST_SHOWN} more" if len(content) > MOST_SHOWN else ""
                shows = " It shows: " + "; ".join(short(c, 200) for c in content[:MOST_SHOWN]) + more if content else ""
                kind = "Dialog" if window["dialog"] else "Window"
                say({"event": f"{kind} opened: {title(window)}.{shows}", "kind": "window"})
                self._told[window_id] = window
                self._shown[window_id] = self._telling(by_window, window_id)
                self._new.pop(window_id)
        self._new = {w: since for w, since in self._new.items() if w in open_now}
        hung = {w for w in open_now if open_now[w]["hung"]}
        for window_id in hung - self._hung:
            say({"event": f"Not responding: {title(open_now[window_id])}", "kind": "problem"})
        for window_id in (self._hung - hung) & set(open_now):
            say({"event": f"Responding again: {title(open_now[window_id])}", "kind": "problem"})
        self._hung = hung

    @staticmethod
    def _telling(by_window: dict[str, list[Control]], window_id: str) -> set[str]:
        return {c.what for c in by_window.get(window_id, []) if c.role in TELLING and c.tells_something}

    def _tell_changes(self, window: dict, by_window: dict[str, list[Control]]) -> None:
        shown = self._telling(by_window, window["id"])
        before = self._shown.get(window["id"], set())
        new = [c.what for c in by_window.get(window["id"], []) if c.what in shown - before]
        self._shown[window["id"]] = shown
        if new:
            more = f"; and {len(new) - 4} more" if len(new) > 4 else ""
            say({"event": f"New in {title(window)}: " + "; ".join(short(c, 120) for c in new[:4]) + more,
                 "kind": "change", "window": window["id"]})  # fmt: skip


def follow_notifications() -> dbus.bus.BusConnection:
    """Hear every notification that programs send, without taking them away from the desktop."""
    bus = dbus.bus.BusConnection(os.environ["DBUS_SESSION_BUS_ADDRESS"])

    def heard(_, message) -> None:
        if message.get_member() == "Notify" and message.get_interface() == "org.freedesktop.Notifications":
            app, _, _, summary, body, *_ = message.get_args_list()
            text = re.sub(r"<[^>]*>", "", str(body))
            say({"event": f"Notification from {short(app) or 'a program'}: {short(summary)}"
                          + (f" - {short(text, 300)}" if text.strip() else ""), "kind": "notification"})  # fmt: skip

    bus.add_message_filter(heard)
    monitoring = dbus.Interface(bus.get_object("org.freedesktop.DBus", "/org/freedesktop/DBus"),
                                "org.freedesktop.DBus.Monitoring")  # fmt: skip
    monitoring.BecomeMonitor(["interface='org.freedesktop.Notifications',member='Notify'"], dbus.UInt32(0))
    return bus


class Notifications(dbus.service.Object):
    """Takes the notifications on a hidden desktop, which has nothing else that would show them."""

    NAME = "org.freedesktop.Notifications"

    def __init__(self, bus):
        super().__init__(dbus.service.BusName(self.NAME, bus), "/org/freedesktop/Notifications")
        self._number = 0

    @dbus.service.method(NAME, in_signature="susssasa{sv}i", out_signature="u")
    def Notify(self, app, replaces, icon, summary, body, actions, hints, timeout):  # noqa: N802
        self._number += 1
        return replaces or self._number  # follow_notifications hears it

    @dbus.service.method(NAME, in_signature="u")
    def CloseNotification(self, number) -> None:  # noqa: N802
        pass

    @dbus.service.method(NAME, out_signature="as")
    def GetCapabilities(self):  # noqa: N802
        return ["body"]

    @dbus.service.method(NAME, out_signature="ssss")
    def GetServerInformation(self):  # noqa: N802
        return "ZorvakOS", "ZorvakOS", "1", "1.2"


def ask_programs_to_describe(bus) -> None:
    """Programs only describe their controls while the desktop says that someone wants to know."""
    status = dbus.Interface(bus.get_object("org.a11y.Bus", "/org/a11y/bus"), "org.freedesktop.DBus.Properties")
    status.Set("org.a11y.Status", "IsEnabled", dbus.Boolean(True, variant_level=1))


def scripting(bus) -> dbus.Interface:
    return dbus.Interface(bus.get_object("org.kde.KWin", "/Scripting"), "org.kde.kwin.Scripting")


def load_script(bus, text: str, name: str) -> Path:
    """Run a script in KWin. KWin reads the file a moment later, so it stays until the next one of this name."""
    file = Path(os.environ["XDG_RUNTIME_DIR"]) / f"{name}.js"
    file.write_text(text)
    scripting(bus).loadScript(str(file), name, signature="ss")
    scripting(bus).start()
    return file


def unload_script(bus, name: str) -> None:
    scripting(bus).unloadScript(name)


def is_locked(bus) -> bool:
    try:
        return bool(bus.get_object("org.freedesktop.ScreenSaver", "/ScreenSaver").GetActive(
            dbus_interface="org.freedesktop.ScreenSaver", timeout=1))  # fmt: skip
    except dbus.DBusException:
        return False


def whole_text(control: Control) -> str:
    """All of what a field holds now, not only what the copy of the screen has."""
    text = control.element.get_text_iface() if control.element is not None else None
    if text is None:
        return control.text
    return Atspi.Text.get_text(text, 0, min(Atspi.Text.get_character_count(text), 5000))


def follow_windows(bus, watcher: Watcher) -> None:
    unload_script(bus, SERVICE)
    unload_script(bus, TEACH_SERVICE)  # one that a watcher before this one left behind
    file = load_script(bus, SCRIPT, SERVICE)
    # It answers with the windows that are open.
    limit = time.monotonic() + 10
    while not watcher.connected:
        if time.monotonic() > limit:
            raise RuntimeError("KWin does not say which windows are open")
        GLib.MainContext.default().iteration(False) or time.sleep(0.01)
    file.unlink(missing_ok=True)


def main() -> None:
    global _answers, _loop
    _answers = os.fdopen(os.dup(1), "w", buffering=1)
    os.dup2(2, 1)
    DBusGMainLoop(set_as_default=True)
    _loop = GLib.MainLoop()
    bus = dbus.SessionBus()
    bus.call_on_disconnection(lambda _: _loop.quit())
    ask_programs_to_describe(bus)
    Atspi.set_timeout(ANSWER, ANSWER)
    notifications = Notifications(bus) if "AGENTD_DESK" in os.environ else None  # noqa: F841 - it answers while it exists
    watcher = Watcher(bus)
    follow_windows(bus, watcher)
    listener = Atspi.EventListener.new(watcher.touch)
    for event in ATSPI_EVENTS:
        listener.register(event)
    monitor = None
    try:
        monitor = follow_notifications()
    except dbus.DBusException as error:
        say({"note": f"cannot follow notifications: {error}"})
    GLib.io_add_watch(0, GLib.PRIORITY_DEFAULT, GLib.IO_IN | GLib.IO_HUP, watcher.hear)
    GLib.timeout_add(TICK, watcher.tick)
    try:
        _loop.run()
    finally:
        watcher._pixels.close()
        controls.others_file().unlink(missing_ok=True)
        if monitor is not None:
            monitor.close()


if __name__ == "__main__":
    main()
