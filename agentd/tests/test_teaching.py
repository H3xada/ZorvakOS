import json
import subprocess
import sys
import threading
import time
import types

import pytest

from agentd import skill_files, teaching
from agentd.teaching import Hands, Lesson

from .test_skills import desktop  # noqa: F401


def line(code, state="pressed", kind="KEYBOARD_KEY"):
    return f"-event4   {kind}            +1.250s\t{code} (30) {state}"


def test_letters_are_dropped_before_anything_else_sees_them():
    hands = Hands()
    assert hands.read(line("KEY_P")) == {"typing": True} == hands.read(line("KEY_5")) == hands.read(line("KEY_SPACE"))
    assert hands.read(line("KEY_P", "released")) is None
    assert hands.read(line("KEY_LEFTSHIFT")) is None and hands.read(line("KEY_P")) == {"typing": True}
    assert hands.read(line("KEY_LEFTSHIFT", "released")) is None
    hands.read(line("KEY_LEFTCTRL"))
    assert hands.read(line("KEY_S")) == {"key": "ctrl+s"}
    hands.read(line("KEY_LEFTCTRL", "released"))
    assert hands.read(line("KEY_ENTER")) == {"key": "Return"}
    # The other key for Alt makes letters on many keyboards.
    hands.read(line("KEY_RIGHTALT"))
    assert hands.read(line("KEY_Q")) == {"typing": True}


def test_the_mouse_is_read_also_when_the_touchpad_is_tapped():
    hands = Hands()
    assert hands.read(line("BTN_LEFT", "pressed, seat count: 1", "POINTER_BUTTON")) == {"button": "left", "down": True}
    assert hands.read(line("BTN_RIGHT", "released, seat count: 0", "POINTER_BUTTON")) == {"button": "right", "down": False}
    assert hands.read("-event5   POINTER_MOTION   +1.2s\t 1.00/ 2.00") is None


def event(did, app="kcalc", **more):
    return {"did": did, "app": app, "program": app, "on_page": False, **more}


def test_a_lesson_becomes_steps_that_a_skill_accepts():
    lesson = Lesson("https://start.test/")
    lesson.add(event("press", "plasmashell", name="Calculator", how=""))
    lesson.add(event("press", name="7", how="", role="button"))
    lesson.add(event("press", name="History", how="right", role="button"))
    lesson.add(event("fill", name="Customer", text="Ann", submit=True))
    lesson.add(event("password"))
    lesson.add(event("key", key="ctrl+s"))
    lesson.add(event("key", key="Tab"))
    lesson.add(event("press", "zorvak-browser", name="Buy", how="", on_page=True))
    lesson.web_address("https://start.test/thanks")
    lesson.add({"did": "command", "command": "sudo dnf5 check", "folder": "/tmp"})
    lesson.add({"did": "end"})
    assert [s.get("action", "person") for s in lesson.steps] == [
        "app_bring", "screen_press", "screen_press_with", "screen_fill", "person", "screen_key", "browser_open",
        "browser_press", "shell_run"]  # fmt: skip
    assert lesson.steps[0]["args"] == {"app": "kcalc"} and lesson.steps[-1]["args"]["user"] == "root"
    made = skill_files.write("s", "d", "", None, lesson.steps)
    assert "Type “Ann” in Customer in kcalc and press Return" in made.instructions


def test_pages_opened_by_hand_are_steps_and_pages_behind_links_are_not():
    lesson = Lesson("")
    lesson.web_address("https://a.test/")
    lesson.web_address("https://a.test/home")
    assert [s["args"]["url"] for s in lesson.steps] == ["https://a.test/home"]


def test_what_looks_like_a_password_or_a_key_is_left_to_the_person():
    lesson = Lesson("")
    lesson.add(event("fill", name="Security code", text="hunter22", submit=False))
    lesson.add(event("fill", name="", text="TOKEN=hunter22", submit=False))
    lesson.add({"did": "command", "command": "mysql --password=hunter22", "folder": "/"})
    lesson.web_address("https://a.test/?token=hunter22")
    assert "hunter22" not in json.dumps(lesson.steps)
    asked = [s["person"] for s in lesson.steps if "person" in s]
    assert len(asked) == 4 and asked[0] == "Type Security code in kcalc; it is not kept"
    assert "mysql --password=***" in asked[2] and "https://a.test/?token=***" in asked[3]


def test_agents_cannot_start_it_and_the_person_decides_what_is_kept(call, server, desktop, monkeypatch):  # noqa: F811
    with pytest.raises(RuntimeError, match="Only the owner"):
        call("teach_start")
    lesson = server.service.actions._lesson = Lesson("")
    lesson.add(event("fill", name="Customer name", text="Ann", submit=False))
    lesson.add(event("press", name="Wrong", how="", role="button"))
    call("teach_change", via="app", step=3, operation="remove")
    call("teach_change", via="app", step=2, operation="ask")
    call("teach_save", via="app", name="new-customer", description="Adds a customer")
    saved = call("skill_read", name="new-customer")
    assert saved["inputs"] == {"customer_name": {"about": "customer name"}}
    assert saved["steps"][1]["args"]["text"] == "{{customer_name}}" and len(saved["steps"]) == 2
    assert call("teach_status")["steps"] == []


def test_nothing_that_is_told_late_is_missed(server):
    """A slow computer says what was typed last only a while after the end."""
    actions = server.service.actions
    lesson = actions._lesson = Lesson("")

    def tell(message):
        def later():
            time.sleep(1)
            actions._learn(event("fill", name="Customer", text="Ann", submit=False))
            actions._learn({"did": "end"})

        threading.Thread(target=later).start()
        return True

    actions._watch.teach = tell
    actions._teaching, actions._listener = True, subprocess.Popen(["sleep", "60"])
    actions._end_teaching(lesson)
    actions._listener.wait()
    assert lesson.steps[-1]["args"]["text"] == "Ann"


# What is under the mouse. The modules that need a desktop are replaced.


@pytest.fixture
def pointing(monkeypatch):
    if "agentd.controls" not in sys.modules:
        from dataclasses import dataclass

        @dataclass
        class Control:
            element: object
            depth: int
            role: str
            name: str
            states: set
            middle: tuple
            text: str = ""
            value: float | None = None
            area: tuple | None = None
            window: str = ""

        fake = types.ModuleType("agentd.controls")
        fake.Control = Control
        monkeypatch.setitem(sys.modules, "agentd.controls", fake)
    from agentd import pointing

    return pointing


@pytest.fixture
def lesson(pointing):
    from agentd.controls import Control

    def control(role, name, x, y, width=80, height=20, states=(), text=""):
        return Control(object(), 2, role, name, {"sensitive", *states}, (x + width // 2, y + height // 2), text,
                       area=(x, y, width, height), window="w")  # fmt: skip

    window = {"id": "w", "app": "form", "file": "org.form", "caption": "A form", "popup": False, "active": True,
              "deleted": False, "minimized": False, "frame": [0, 0, 400, 300]}  # fmt: skip
    told = []
    learner = pointing.Learner(told.append, lambda c: c.text)
    learner.start()
    shown = {
        "frame": control("frame", "A form", 0, 0, 400, 300), "label": control("label", "Name:", 10, 10),
        "name": control("text", "", 100, 10, states={"editable"}), "secret": control("password text", "Pin", 100, 40, states={"editable"}),
        "ok": control("button", "OK", 10, 80), "word": control("label", "OK", 30, 82, 20, 16),
    }  # fmt: skip

    def see(focus="", **texts):
        for key, c in shown.items():
            c.states.discard("focused")
            c.text = texts.get(key, c.text)
        if focus:
            shown[focus].states.add("focused")
        learner.see({"form": list(shown.values())}, {"w": window})

    def click(x, y, to=None):
        learner.moved(x, y)
        learner.button("left", True)
        learner.moved(*(to or (x, y)))
        learner.button("left", False)

    see()
    return types.SimpleNamespace(learner=learner, told=told, see=see, click=click)


def test_a_press_is_the_button_and_not_the_word_on_it(lesson):
    lesson.click(35, 88)
    assert lesson.told == [{"app": "form", "opens": "org.form", "program": "form", "on_page": False, "did": "press",
                            "how": "", "name": "OK", "role": "button", "same": 1}]  # fmt: skip
    lesson.click(35, 88)
    assert lesson.told[-1]["how"] == "double"
    lesson.click(35, 88, to=(200, 200))
    assert lesson.told[-1]["did"] == "drag"


def test_a_press_that_is_told_late_is_what_was_there_then(lesson):
    learner = lesson.learner
    learner.moved(35, 88)
    pressed = time.time()
    learner.see({}, {**learner._windows})  # the press changed everything before anyone heard of it
    learner.moved(300, 200)
    learner.button("left", True, pressed)
    learner.button("left", False, pressed)
    assert (lesson.told[-1]["did"], lesson.told[-1]["name"]) == ("press", "OK")


def test_text_is_read_from_its_field_and_passwords_never_are(lesson):
    lesson.click(120, 15)
    lesson.see("name")
    lesson.learner.typing()
    lesson.see("name", name="An")
    lesson.see("name", name="Ann")
    lesson.click(120, 45)
    lesson.see("secret")
    lesson.learner.typing()
    lesson.see("secret", secret="1234")
    lesson.learner.key("Return")
    assert [(t["did"], t["name"], t.get("text")) for t in lesson.told] == [("fill", "Name:", "Ann"), ("password", "Pin", None)]
    assert "1234" not in repr(lesson.told) and lesson.told[-1]["submit"]


def test_a_field_that_is_named_after_its_text_is_found_again(pointing):
    assert pointing.without_text("Untitled (hi)", "hi") == "Untitled"
    assert pointing.without_text("Untitled (Dear Ann, all…)", "Dear Ann, all is\nwell") == "Untitled"
    assert pointing.without_text("Phone (work)", "123") == "Phone (work)"
    assert pointing.without_text("Dear Ann", "Dear Ann") == ""


def test_a_dialog_that_closes_keeps_the_text_that_was_read_last(lesson):
    lesson.learner.typing()
    lesson.see("name", name="Ann")
    lesson.learner.see({}, {})
    lesson.learner.stop()
    assert lesson.told[0]["text"] == "Ann"


def test_what_the_reader_of_the_mouse_prints_is_not_kept(monkeypatch):
    assert "--show-keycodes" in teaching.INPUT  # the reason for Hands: without it, no shortcut could be learned


def test_a_program_comes_back_to_the_front_and_unclear_presses_are_left_to_the_person():
    lesson = Lesson()
    press = {"did": "press", "how": "", "on_page": False, "opens": "", "same": 1, "name": "Save"}
    for app, same in (("a", 1), ("b", 1), ("a", 2)):
        lesson.add({**press, "app": app, "program": app, "same": same})
    assert skill_files.describe_steps(lesson.steps) == [
        "Open a", "Press Save in a", "Open b", "Press Save in b", "Open a",
        "You: Press the right Save in a; there are several",
    ]  # fmt: skip
