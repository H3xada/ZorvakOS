"""Reading and pressing the controls of open programs, inside the desktop session.

kwin-mcp reads every control of a program, also those in closed menus, with a
dozen questions for each. This asks only about what is on the screen, and only
what an agent needs, which is several times faster and gives it less to read.
"""

import json
import time
from dataclasses import dataclass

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
SETTLE = 0.3  # seconds without a change that count as finished
SETTLE_LIMIT = 3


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
            control.middle = (area.x + area.width // 2 + offset[0], area.y + area.height // 2 + offset[1])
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


def _walk(element, depth: int, offset, hidden: bool, found: list[Control]) -> None:
    try:
        control = _read(element, depth, offset)
        if not hidden and "showing" not in control.states:
            return
        found.append(control)
        if depth < MAX_DEPTH:
            for index in range(element.get_child_count()):
                child = element.get_child_at_index(index)
                if child is not None:
                    _walk(child, depth + 1, offset, hidden, found)
    except gi.repository.GLib.Error:
        pass  # it closed while being read


def read(app_name: str = "", hidden: bool = False) -> dict[str, list[Control]]:
    """The controls of every open program, or of those whose name has some text in it."""
    windows, error = _kwin_windows()
    desktop = Atspi.get_desktop(0)
    programs: dict[str, list[Control]] = {}
    for index in range(desktop.get_child_count()):
        program = desktop.get_child_at_index(index)
        name = (program.get_name() or "") if program is not None else ""
        if program is None or app_name.lower() not in name.lower():
            continue
        controls = programs.setdefault(name, [])
        _, places, tops = _resolve_app(program, windows, error)
        for top, place in zip(tops, places, strict=True):
            if top is not None:
                _walk(top, 0, place.offset, hidden, controls)
    return programs


def _telling(programs: dict[str, list[Control]]) -> list[Control]:
    return [c for controls in programs.values() for c in controls if c.tells_something]


def tree(app_name: str) -> str:
    lines = []
    for name, controls in read(app_name).items():
        lines.append(f"{name}:")
        above: list[int] = []
        for control in controls:
            if control.tells_something:
                while above and above[-1] >= control.depth:
                    above.pop()
                above.append(control.depth)
                lines.append("  " * len(above) + control.line)
    return "\n".join(lines) or "No open program shows any controls"


def _matching(query: str, programs: dict[str, list[Control]]) -> list[Control]:
    """Controls named exactly so, or else those that have the words somewhere."""
    wanted = " ".join(query.split()).casefold()
    controls = [c for controls in programs.values() for c in controls]
    exact = [c for c in controls if " ".join(c.name.split()).casefold().rstrip(":") == wanted.rstrip(":")]
    return exact or [c for c in controls if wanted in f"{c.role} {c.name} {c.text}".casefold()]


def find(query: str, app_name: str) -> list[str]:
    return [c.line for c in _matching(query, read(app_name))]


def _pressing(control: Control) -> tuple[object, int] | None:
    actions = control.element.get_action_iface()
    if actions is None:
        return None
    names = [(Atspi.Action.get_action_name(actions, n) or "").lower()
             for n in range(Atspi.Action.get_n_actions(actions))]  # fmt: skip
    return next(((actions, names.index(name)) for name in PRESS if name in names), None)


def _one(controls: list[Control], name: str) -> Control:
    if len(controls) == 1:
        return controls[0]
    options = "; ".join(c.line for c in controls[:10])
    raise ValueError(f"{len(controls)} controls match {name!r}. Be more exact, or click a position: {options}")


def press(engine, name: str, app_name: str) -> dict:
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
    if able:
        actions, index = _pressing(control)
        Atspi.Action.do_action(actions, index)
    else:
        engine.mouse_click(x=control.middle[0], y=control.middle[1])
    return {"done": f"Pressed {control.line}", **_changes(before, app_name)}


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
    return {"done": f"Filled {field.line}", **_changes(before, app_name)}


def _changes(before: list[Control], app_name: str) -> dict:
    """What is new and gone on the screen, once it has stopped changing. What only moved is left out."""
    started = quiet_since = time.monotonic()
    now = _telling(read(app_name))
    while time.monotonic() - started < SETTLE_LIMIT:
        # A window that is being replaced is briefly missing altogether.
        if now and time.monotonic() - quiet_since >= SETTLE:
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
