"""What a person does with the mouse and keyboard while they teach, in terms of buttons and fields.

Runs inside screen_watcher.py, which knows what is on the screen. agentd tells
it that the mouse was pressed or that something was typed, never which letters.
What was typed is read from the field afterwards, and never from a password
field.
"""

import contextlib
import math
import re
import time
from collections import deque
from collections.abc import Callable

from .controls import Control

MOST_TEXT = 5000
FAR = 12  # pixels the mouse moves while pressed, from which it is a drag
NOT_A_THING = {"frame", "window", "dialog", "title bar", "panel", "filler", "scroll pane", "viewport", "application",
               "layered pane", "root pane", "split pane", "document web", "document frame", "section", "grouping",
               "tool bar", "menu bar", "status bar", "list", "tree", "table", "page tab list", "form", "landmark",
               "unknown", "separator"}  # fmt: skip
WORDS = ("label", "image", "icon", "static", "text line")  # often what is on a button, not a thing of its own
SPLIT = re.compile(r"\s+")


def is_password(control: Control) -> bool:
    return control.role == "password text"


def under(x: float, y: float, controls: list[Control], windows: dict[str, dict]) -> tuple[Control | None, str]:
    """The control at a position, and the id of the window it is in: the smallest one that says what it is."""

    def inside(area) -> bool:
        return area is not None and area[0] <= x < area[0] + area[2] and area[1] <= y < area[1] + area[3]

    def front(window: dict) -> tuple:
        return window["popup"], window["active"], window.get("order", 0)

    # An open menu is above the active window, and that one above the others.
    at = [w for w in windows.values() if not w["deleted"] and not w["minimized"] and inside(w["frame"])]
    top = max(at, key=front, default=None)
    if top is None:
        return None, ""
    found = [c for c in controls if c.window == top["id"] and inside(c.area)]
    good = [c for c in found if c.role not in NOT_A_THING and (c.name.strip() or "editable" in c.states)]
    # The words on a button are smaller than the button and say the same.
    good.sort(key=lambda c: (c.area[2] * c.area[3], -c.depth))
    for control in good:
        if control.role not in WORDS:
            return control, top["id"]
    return (good[0] if good else None), top["id"]


def label_of(field: Control, controls: list[Control]) -> str:
    """The name of a field, or of the label before it, which screen_fill also understands."""
    if field.name.strip():
        return _one_line(field.name)
    before = controls[: next((n for n, c in enumerate(controls) if c is field), 0)]
    near = next((c for c in reversed(before) if c.window == field.window and c.name.strip()), None)
    return _one_line(near.name) if near is not None and near.role == "label" else ""


def without_text(name: str, text: str) -> str:
    """The name of a field without what was typed: editors call a new text "Untitled (its first line)"."""
    text = _one_line(text)
    own, _, added = name.removesuffix(")").rpartition(" (")
    if name.endswith(")") and own and text.startswith(added.rstrip("….")):
        return own
    return "" if name == text else name


def _one_line(text: str) -> str:
    return SPLIT.sub(" ", text).strip()


class Learner:
    """Turns presses and typing into what they were about. tell(event) gets each one when it is complete."""

    def __init__(self, tell: Callable[[dict], None], read_text: Callable[[Control], str]):
        self._tell, self._read_text = tell, read_text
        self.on = False
        # Where the mouse was and what was on the screen, with the time. News of a press can come late.
        self._places: deque[tuple[float, float, float]] = deque(maxlen=500)
        self._screens: deque[tuple[float, tuple]] = deque(maxlen=10)
        self._down: tuple | None = None
        self._last_press = (0.0, "", (0.0, 0.0))
        self._field: tuple[Control, str, str] | None = None  # what is typed in, its name and program
        self._text = ""
        self._typed = False
        self._unknown = ""
        self._controls: list[Control] = []
        self._programs: dict[int, str] = {}
        self._windows: dict[str, dict] = {}

    def start(self) -> None:
        self.__init__(self._tell, self._read_text)
        self.on = True

    def stop(self) -> None:
        if self.on:
            self._finish_typing()
        self.on = False

    def see(self, programs: dict[str, list[Control]], windows: dict[str, dict]) -> None:
        """What is on the screen now, each time it was read."""
        self._controls = [c for found in programs.values() for c in found]
        self._programs = {id(c): name for name, found in programs.items() for c in found}
        self._windows = windows
        self._screens.append((time.time(), (self._controls, self._programs, windows)))
        if self._typed:
            self._look_at_field()

    def _program(self, control: Control | None, window: str) -> str:
        """The name that finds this program again: its own, or that of its window when it describes nothing."""
        shown = self._windows.get(window, {})
        name = self._programs.get(id(control), "") if control is not None and control.element is not None else ""
        return name or str(shown.get("app", ""))

    def moved(self, x: float, y: float, at: float | None = None) -> None:
        self._places.append((time.time() if at is None else at, x, y))

    def _place(self, at: float) -> tuple[float, float]:
        """Where the mouse was at that time."""
        here = next((p for p in reversed(self._places) if p[0] <= at), self._places[0] if self._places else (0, 0.0, 0.0))
        return here[1], here[2]

    def _screen_at(self, at: float, place: tuple[float, float]) -> tuple:
        """What was on the screen when the mouse was pressed there, not what the press made of it."""
        now = self._controls, self._programs, self._windows
        before = next((seen for when, seen in reversed(self._screens) if when <= at), now)
        if before is not now and under(*place, before[0], before[2])[0] is None:
            _, window = under(*place, now[0], now[2])
            if window and window not in before[2]:
                return now  # it had only just opened
        return before

    # The mouse

    def button(self, which: str, down: bool, at: float | None = None) -> None:
        at = time.time() if at is None else at
        here = self._place(at)
        if down:
            self._finish_typing()
            now = self._controls, self._programs, self._windows
            self._controls, self._programs, self._windows = self._screen_at(at, here)
            control, window = under(*here, self._controls, self._windows)
            # Worked out now, because the press can change what is on the screen before the button is released.
            shown = self._windows.get(window, {})
            event = {"app": shown.get("app", ""), "opens": shown.get("file", ""),
                     "program": self._program(control, window), "on_page": self._on_page(here, window)}  # fmt: skip
            self._down = which, control, window, here, event, self._same(control)
            self._controls, self._programs, self._windows = now
            return
        if self._down is None:
            return
        which, control, window, place, event, same = self._down
        self._down = None
        if not window:
            return
        if math.dist(place, here) > FAR:
            onto, other = under(*here, self._controls, self._windows)
            if control is not None and onto is not control:
                target = onto.name if onto else self._windows.get(other, {}).get("caption", "")
                self._tell({**event, "did": "drag", "name": _one_line(control.name), "onto": _one_line(target)})
            return
        if control is None:
            self._tell({**event, "did": "press-unknown"})
            return
        if is_password(control) or "editable" in control.states:
            return  # going into a field; what is typed there comes later
        name = _one_line(control.name)
        then, before, there = self._last_press
        if which == "left" and before == name and at - then < 0.5 and math.dist(there, place) < FAR:
            self._last_press = (0.0, "", place)
            self._tell({**event, "did": "press", "how": "double", "name": name, "role": control.role})
            return
        self._last_press = at, name, place
        self._tell({**event, "did": "press", "how": "right" if which == "right" else "", "name": name,
                    "role": control.role, "same": same})  # fmt: skip

    def _same(self, control: Control | None) -> int:
        """How many things in its window have the name of this one. screen_press looks in the active window first."""
        if control is None:
            return 0
        name = _one_line(control.name)
        return len({c.middle for c in self._controls if _one_line(c.name) == name and c.role not in NOT_A_THING
                    and (control.role in WORDS or c.role not in WORDS) and c.window == control.window})  # fmt: skip

    def _on_page(self, place: tuple[float, float], window: str) -> bool:
        pages = [c.area for c in self._controls if c.role == "document web" and c.window == window and c.area]
        return any(x <= place[0] < x + width and y <= place[1] < y + height for x, y, width, height in pages)

    # The keyboard

    def typing(self) -> None:
        """A letter, digit or sign was typed; which one is not known here."""
        self._typed = True

    def key(self, name: str) -> None:
        """A key that is not a letter, or a combination such as ctrl+s."""
        if self._typed or self._field:
            self._look_at_field()
        if self._field is not None:
            control = self._field[0]
            if name == "Return" and "multi-line" not in control.states:
                self._finish_typing(submit=True)
                return
            if "+" not in name and name != "Escape":
                return  # moving around in the text, or making a new line in it
            if name.startswith(("ctrl+", "shift+")) and name.split("+")[-1] in "acvxz":
                self._typed = True  # the text it leaves behind is what counts
                return
        self._finish_typing()
        window = next((w for w in self._windows.values() if w["active"]), {})
        app = str(window.get("app", ""))
        self._tell({"did": "key", "key": name, "app": app, "opens": window.get("file", ""), "program": app,
                    "on_page": False})  # fmt: skip

    def _focused(self) -> Control | None:
        active = {w["id"] for w in self._windows.values() if w["active"] or w["popup"]}
        focused = [c for c in self._controls if "focused" in c.states and c.window in active]
        fields = [c for c in focused if is_password(c) or "editable" in c.states]
        return fields[-1] if fields else None

    def _look_at_field(self) -> None:
        """Keep up with the field that is typed in. Its dialog may be gone by the time the typing is over."""
        now = self._focused()
        if self._field is None or (now is not None and not self._is_same(now, self._field[0])):
            if self._field is not None:
                self._tell_field(False)
            if now is None:
                window = next((w for w in self._windows.values() if w["active"]), {})
                self._unknown = str(window.get("app", ""))
                return
            self._field = now, label_of(now, self._controls), self._program(now, now.window)
            self._text, self._unknown = "", ""
        elif now is not None:
            self._field = now, self._field[1], self._field[2]
        control = self._field[0]
        if not is_password(control):
            with contextlib.suppress(Exception):  # it closed meanwhile; what was read last stays
                self._text = self._read_text(control)[:MOST_TEXT]

    @staticmethod
    def _is_same(one: Control, other: Control) -> bool:
        return one.element == other.element if one.element is not None else one.middle == other.middle

    def _finish_typing(self, submit: bool = False) -> None:
        if self._typed:
            self._look_at_field()
        if self._field is not None and self._typed:
            self._tell_field(submit)
        elif self._typed and self._unknown:
            self._tell({"did": "type-unknown", "app": self._unknown, "program": self._unknown, "on_page": False})
        self._field, self._text, self._typed, self._unknown = None, "", False, ""

    def _tell_field(self, submit: bool) -> None:
        control, name, program = self._field
        name = without_text(name, self._text) if self._text.strip() else name
        shown = self._windows.get(control.window, {})
        on_page = bool(control.middle) and self._on_page(control.middle, control.window)
        event = {"app": shown.get("app", ""), "opens": shown.get("file", ""), "program": program, "name": name,
                 "submit": submit, "on_page": on_page}  # fmt: skip
        if is_password(control):
            self._tell({**event, "did": "password"})
        else:
            self._tell({**event, "did": "fill", "text": self._text})
