"""Reading and pressing the controls of open programs, inside the desktop session.

kwin-mcp reads every control of a program, also those in closed menus, with a
dozen questions for each. This asks only about what is on the screen, and only
what an agent needs, which is several times faster and gives it less to read.

Windows programs and programs that draw everything themselves describe nothing
here. screen_watcher.py reads those in other ways and leaves what it found in a
file, which is added to every answer.
"""

import json
import os
import time
from dataclasses import dataclass
from pathlib import Path

import gi
from kwin_mcp.accessibility import _kwin_windows, _resolve_app

gi.require_version("Atspi", "2.0")
from gi.repository import Atspi  # noqa: E402

# Worth telling an agent; that a control is enabled and visible goes without saying.
STATES = ("focused", "checked", "selected", "expanded", "pressed", "editable", "busy")
WITH_VALUE = {"slider", "scroll bar", "progress bar", "spin button", "level bar", "dial"}
# What programs call pressing, best first.
PRESS = ("press", "click", "toggle", "activate", "dodefault", "jump", "open", "showmenu")
MAX_TEXT = 200
MAX_DEPTH = 40
MAX_CHANGES = 60
LATE = 0.7  # seconds for one answer, from which a program counts as busy; less than ANSWER in screen_watcher.py
SETTLE = 0.3  # seconds without a change that count as finished
SETTLE_LIMIT = 3
# Text read from pixels takes a moment longer to follow.
SETTLE_PIXELS = 1.5
PIXELS_AGE = 1.5  # seconds that text read from pixels counts as current
PIXELS_WAIT = 5


@dataclass
class Control:
    element: object
    depth: int
    role: str
    name: str
    states: set[str]
    middle: tuple[int, int] | None
    text: str = ""
    value: float | None = None
    area: tuple[int, int, int, int] | None = None  # x, y, width, height on the screen
    window: str = ""

    @property
    def line(self) -> str:
        return self.what + (f" at {self.middle[0]},{self.middle[1]}" if self.middle else "")

    @property
    def what(self) -> str:
        line = f"{self.role} {json.dumps(self.name, ensure_ascii=False)}"
        if self.text and self.text.strip() != self.name.strip():
            line += f" text={json.dumps(self.text, ensure_ascii=False)}"
        if self.value is not None:
            line += f" value={self.value:g}"
        notes = [s for s in STATES if s in self.states] + ([] if "sensitive" in self.states else ["disabled"])
        return line + (f" ({', '.join(notes)})" if notes else "")

    @property
    def tells_something(self) -> bool:
        return bool(self.name or self.text or self.value is not None or "editable" in self.states)


def _read(element, depth: int, offset: tuple[int, int] | None) -> Control:
    states = {state.value_nick for state in element.get_state_set().get_states()}
    control = Control(element, depth, element.get_role_name() or "unknown", element.get_name() or "", states, None)
    component = element.get_component_iface()
    if component is not None and offset is not None:
        area = component.get_extents(Atspi.CoordType.WINDOW)
        if area.width > 0 and area.height > 0:
            control.area = (area.x + offset[0], area.y + offset[1], area.width, area.height)
            control.middle = (control.area[0] + area.width // 2, control.area[1] + area.height // 2)
    if "editable" in states or control.role in ("text", "entry", "terminal", "document text"):
        text = element.get_text_iface()
        if text is not None:
            count = Atspi.Text.get_character_count(text)
            control.text = Atspi.Text.get_text(text, 0, min(count, MAX_TEXT)) + ("…" if count > MAX_TEXT else "")
    if control.role in WITH_VALUE:
        value = element.get_value_iface()
        if value is not None:
            control.value = float(Atspi.Value.get_current_value(value))
    return control


class Late(Exception):
    """A program is too busy to answer."""


def _in_time(began: float) -> None:
    if time.monotonic() - began > LATE:
        raise Late


def _walk(element, depth: int, offset, hidden: bool, found: list[Control], patient: bool = True) -> None:
    began = time.monotonic()
    try:
        control = _read(element, depth, offset)
        if not patient:
            _in_time(began)
        if not hidden and "showing" not in control.states:
            return
        found.append(control)
        if depth < MAX_DEPTH:
            for index in range(element.get_child_count()):
                child = element.get_child_at_index(index)
                if child is not None:
                    _walk(child, depth + 1, offset, hidden, found, patient)
    except gi.repository.GLib.Error:
        pass  # it closed while being read


def windows() -> list[dict]:
    found, error = _kwin_windows()
    if error:
        raise RuntimeError(f"The desktop does not say which windows are open: {error}")
    return found


def others_file() -> Path:
    return Path(os.environ["XDG_RUNTIME_DIR"]) / "zorvak-screen.json"


def _others(app_name: str) -> dict[str, list[Control]]:
    """What screen_watcher.py read in programs that describe nothing themselves."""
    asked = time.time()
    while True:
        try:
            seen = json.loads(others_file().read_text())
        except (OSError, ValueError):
            return {}
        programs = {name: found for name, found in seen["programs"].items() if app_name.lower() in name.lower()}
        pixels = any(name in seen["pixels"] for name in programs)
        if not pixels or seen["checked"] > asked - PIXELS_AGE or time.time() - asked > PIXELS_WAIT:
            break
        time.sleep(0.1)
    return {
        name: [
            Control(None, c["depth"], c["role"], c["name"], set(c["states"]), tuple(c["middle"]), c["text"],
                    window=c["window"])
            for c in found
        ]
        for name, found in programs.items()
    }  # fmt: skip


def read(app_name: str = "", hidden: bool = False) -> dict[str, list[Control]]:
    """The controls of every open program, or of those whose name has some text in it."""
    return {**describing(app_name, hidden, *_kwin_windows()), **_others(app_name)}


def describing(app_name: str, hidden: bool, windows: list[dict], error: str = "",
               busy: set[int] | None = None) -> dict[str, list[Control]]:  # fmt: skip
    """The controls of the programs that describe them.

    A program that is busy answers nothing, and each question to it waits in vain.
    With a set for busy, such a program is left out and its process put in there.
    """
    desktop = Atspi.get_desktop(0)
    programs: dict[str, list[Control]] = {}
    for index in range(desktop.get_child_count()):
        program = desktop.get_child_at_index(index)
        began = time.monotonic()
        name = (program.get_name() or "") if program is not None else ""
        if program is not None and busy is not None and time.monotonic() - began > LATE:
            busy.add(program.get_process_id())
            continue
        if program is None or app_name.lower() not in name.lower():
            continue
        controls = programs.setdefault(name, [])
        already = len(controls)
        _, places, tops = _resolve_app(program, windows, error)
        try:
            for top, place in zip(tops, places, strict=True):
                if top is not None:
                    # Chromium and programs made with Electron describe themselves once this is asked.
                    top.get_attributes()
                    start = len(controls)
                    _walk(top, 0, place.offset, hidden, controls, busy is None)
                    for control in controls[start:]:
                        control.window = place.window["id"] if place.window else ""
        except Late:
            busy.add(program.get_process_id())
            del controls[already:]
    return programs


def _telling(programs: dict[str, list[Control]]) -> list[Control]:
    return [c for controls in programs.values() for c in controls if c.tells_something]


def tree(app_name: str) -> str:
    return as_text(read(app_name)) or "No open program shows any controls"


def as_text(programs: dict[str, list[Control]]) -> str:
    lines = []
    for name, controls in programs.items():
        lines.append(f"{name}:")
        above: list[int] = []
        for control in controls:
            if control.tells_something:
                while above and above[-1] >= control.depth:
                    above.pop()
                above.append(control.depth)
                lines.append("  " * len(above) + control.line)
    return "\n".join(lines)


def _matching(query: str, programs: dict[str, list[Control]]) -> list[Control]:
    """Controls named exactly so, or else those that have the words somewhere."""
    wanted = " ".join(query.split()).casefold()
    controls = [c for controls in programs.values() for c in controls]
    exact = [c for c in controls if " ".join(c.name.split()).casefold().rstrip(":") == wanted.rstrip(":")]
    return exact or [c for c in controls if wanted in f"{c.role} {c.name} {c.text}".casefold()]


def find(query: str, app_name: str) -> list[str]:
    return [c.line for c in _matching(query, read(app_name))]


def _pressing(control: Control) -> tuple[object, int] | None:
    if control.element is None:
        return None
    actions = control.element.get_action_iface()
    if actions is None:
        return None
    names = [(Atspi.Action.get_action_name(actions, n) or "").lower()
             for n in range(Atspi.Action.get_n_actions(actions))]  # fmt: skip
    return next(((actions, names.index(name)) for name in PRESS if name in names), None)


def _one(controls: list[Control], name: str) -> Control:
    if len(controls) > 1:
        # A dialog often has a button that the window behind it has too, such as Save.
        active = {w["id"] for w in _kwin_windows()[0] if w["active"]}
        controls = [c for c in controls if c.window in active] or controls
    if len(controls) == 1:
        return controls[0]
    options = "; ".join(c.line for c in controls[:10])
    raise ValueError(f"{len(controls)} controls match {name!r}. Be more exact, or click a position: {options}")


def press(engine, name: str, app_name: str, how: str = "") -> dict:
    """Press a control by name; how is empty, or right or double for the mouse button."""
    programs = read(app_name)
    matches = _matching(name, programs)
    able = [c for c in matches if _pressing(c)]
    if not matches:
        # Something in a closed menu can be pressed without opening the menu.
        able = [c for c in _matching(name, read(app_name, hidden=True)) if _pressing(c)]
        if not able:
            raise ValueError(f"There is nothing named {name!r} on the screen")
    control = _one(able or [c for c in matches if c.middle], name)
    if "sensitive" not in control.states:
        raise ValueError(f"{control.line} cannot be pressed now")
    before = _telling(programs)
    if how:
        if not control.middle:
            raise ValueError(f"{control.line} is not on the screen")
        engine.mouse_click(x=control.middle[0], y=control.middle[1], button="right" if how == "right" else "left",
                           double=how == "double")  # fmt: skip
    elif able:
        actions, index = _pressing(control)
        Atspi.Action.do_action(actions, index)
    else:
        engine.mouse_click(x=control.middle[0], y=control.middle[1])
    return {"done": f"Pressed {control.line}", **_changes(before, app_name, control.element is None)}


def fill(engine, name: str, text: str, app_name: str, submit: bool) -> dict:
    programs = read(app_name)
    controls = [c for controls in programs.values() for c in controls]
    wanted = " ".join(name.split()).casefold().rstrip(":")
    named = [c for c in _matching(name, programs) if c.middle]
    fields = [c for c in named if "editable" in c.states]
    if not fields:
        # Many programs name only the label; its field is the next one.
        for index, control in enumerate(controls):
            if control.name.casefold().strip().rstrip(":") == wanted:
                fields = [c for c in controls[index + 1 :] if c.middle and "editable" in c.states][:1]
                break
    if not fields:
        raise ValueError(f"There is no text field named {name!r} on the screen")
    field = _one(fields, name)
    before = _telling(programs)
    engine.mouse_click(x=field.middle[0], y=field.middle[1])
    engine.keyboard_key(key="ctrl+a")
    (engine.keyboard_type if text.isascii() else engine.keyboard_type_unicode)(text=text)
    if submit:
        engine.keyboard_key(key="Return")
    return {"done": f"Filled {field.line}", **_changes(before, app_name, field.element is None)}


def _changes(before: list[Control], app_name: str, slow: bool) -> dict:
    """What is new and gone on the screen, once it has stopped changing. What only moved is left out."""
    started = quiet_since = time.monotonic()
    now = _telling(read(app_name))
    while time.monotonic() - started < SETTLE_LIMIT:
        # A window that is being replaced is briefly missing altogether.
        if now and time.monotonic() - quiet_since >= (SETTLE_PIXELS if slow else SETTLE):
            break
        time.sleep(0.05)
        latest = _telling(read(app_name))
        if [c.line for c in latest] != [c.line for c in now]:
            now, quiet_since = latest, time.monotonic()
    old, new = {c.what for c in before}, {c.what for c in now}
    changes = {"appeared": [c.line for c in now if c.what not in old],
               "went_away": [c.what for c in before if c.what not in new]}  # fmt: skip
    return {
        key: lines if len(lines) <= MAX_CHANGES else [*lines[:MAX_CHANGES], f"... and {len(lines) - MAX_CHANGES} more"]
        for key, lines in changes.items()
    }
