"""The terminal and editor for real. Needs a display, kitty, and Kate with editor/ installed as its plugin."""

import os
import pwd
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from agentd import apps, base
from agentd.client import AgentdError
from agentd.desktop import Desktop
from agentd.terminal import Terminals

SYSTEM = Path(__file__).parents[2] / "system_files"


@pytest.fixture
def desktop(tmp_path, monkeypatch, server):
    if not os.environ.get("DISPLAY"):
        pytest.skip("needs a display")
    runtime = tmp_path / "run/1000"
    runtime.mkdir(parents=True, mode=0o700)
    home = tmp_path / "person"
    (home / ".config/kitty").mkdir(parents=True)
    config = (SYSTEM / "etc/xdg/kitty/kitty.conf").read_text()
    watcher = "/usr/share/zorvakos/terminal_watcher.py"
    assert watcher in config
    (home / ".config/kitty/kitty.conf").write_text(config.replace(watcher, f"{SYSTEM}{watcher}"))
    (home / ".bashrc").write_text("PS1='person$ '\n")
    env = {"HOME": str(home), "XDG_RUNTIME_DIR": str(runtime), "LIBGL_ALWAYS_SOFTWARE": "1",
           **{k: os.environ[k] for k in ("DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS") if k in os.environ}}  # fmt: skip
    person = Desktop(pwd.getpwuid(os.getuid()).pw_name, home, env)
    for module in (apps, base):
        monkeypatch.setattr(module, "find_desktop", lambda: person)
    monkeypatch.setattr(apps, "RUNTIME_ROOT", tmp_path / "run")
    monkeypatch.setattr(apps, "LOOK_IDLE", 0.5)
    server.service.actions._follow_apps()
    return person


def until(check, limit=10):
    end = time.monotonic() + limit
    while not (found := check()):
        assert time.monotonic() < end
        time.sleep(0.05)
    return found


@pytest.fixture
def terminal(desktop, monkeypatch, call):
    if not shutil.which("kitty"):
        pytest.skip("needs kitty")
    monkeypatch.setattr(apps, "TERMINAL", str(SYSTEM / "usr/bin/zorvak-terminal"))

    def person_types(text, name="work"):
        """Keys as the person presses them, past everything agentd keeps track of."""
        line = Terminals(lambda: Path(desktop.env["XDG_RUNTIME_DIR"]) / "zorvak-terminal.sock")
        line._send(line._typing(line.find(name), text), answer=False)

    return person_types


def test_shared_terminal(terminal, call, home):
    run = lambda **args: call("shell_session", name="work", **args)  # noqa: E731
    assert run(command="echo hello; false", on_screen=True) == {"output": "hello", "exit_code": 1, "still_running": False}
    run(command=f"cd {home}; X=5")
    assert run(command='pwd; echo "$X"')["output"] == f"{home}\n5"
    assert run(command="for i in 1 2; do\necho $i\ndone\ncat <<A\nit's\nA")["output"] == "1\n2\nit's"
    assert run(command="# nothing")["still_running"] is False
    assert run(command="true")["output"] == ""
    assert run(command="printf x")["output"] == "x"
    assert run(command="printf 'a\\nb'")["output"] == "a\nb"
    assert run(command="printf %0500d 7")["output"] == "7".zfill(500)
    assert run(command="seq 5000")["output"].splitlines()[-1] == "5000"
    assert "hello" in call("shell_read", name="work", whole=True)

    # What the person began to type is not run together with an agent's command.
    terminal(f"touch {home}/half")
    assert run(command="echo mine")["output"] == "mine"
    assert not (home / "half").exists()

    # The person goes on in the same shell, and the agent hears that it failed.
    terminal("Y=person; ls /nowhere\r")
    until(lambda: call("events", contains="ls /nowhere"))
    assert run(command="echo $Y")["output"] == "person"

    # Programs that ask, by the agent or the person.
    assert run(command="read -p 'name? ' n; echo hi $n", timeout=1)["still_running"]
    with pytest.raises(AgentdError, match="still running"):
        run(command="true")
    terminal("Ann\r")
    assert run(timeout=5)["output"].endswith("hi Ann")
    assert run(command="sleep 60", timeout=0.5)["still_running"]
    shown = next(t for t in call("shell_list") if t["name"] == "work")
    assert shown["programs"] == ["sleep 60"] and shown["folder"] == str(home)
    assert run(input="\x03", timeout=5)["exit_code"] == 130

    # Another tab, one the person opened, and closing.
    call("shell_session", name="second", command="true", on_screen=True)
    assert {"work", "second"} <= {t["name"] for t in call("shell_list")}
    call("shell_close", name="second")
    with pytest.raises(AgentdError, match="no terminal named second"):
        call("shell_read", name="second")
    call("shell_close", name="work")
    until(lambda: not call("shell_list"))


@pytest.fixture
def editor(desktop, monkeypatch, call, server):
    plugins = Path("/usr").glob("lib*/**/kf6/ktexteditor/zorvakagents.so")
    if not (shutil.which("kate") and next(plugins, None)):
        pytest.skip("needs Kate with its plugin")
    monkeypatch.setattr(apps, "EDITOR", str(SYSTEM / "usr/bin/zorvak-editor"))

    def person_presses(*keys):
        subprocess.run(["xdotool", "key", "--delay", "30", *keys], check=True)

    return person_presses


def test_shared_editor(editor, call, home):
    file = home / "notes.txt"
    file.write_text("one\ntwo\nthree\n")
    opened = call("editor_open", path=str(file), line=2, to_line=2)
    assert opened["cursor"][0] == 2 and opened["in_front"]
    assert call("editor_read")["selected"] == "two"

    # An edit is seen before it is saved, and saving can be undone.
    assert call("editor_edit", old="two", new="zwei")["replaced"] == 1
    assert file.read_text() == "one\ntwo\nthree\n"
    assert call("editor_read", file="notes.txt")["text"] == "one\nzwei\nthree\n"
    with pytest.raises(AgentdError, match="appears 4 times"):
        call("editor_edit", old="e", new="E")
    call("editor_save")
    assert file.read_text() == "one\nzwei\nthree\n"
    call("undo")
    assert file.read_text() == "one\ntwo\nthree\n"

    # A whole new text leaves the cursor alone.
    other = home / "other.txt"
    other.write_text("a\nb\nc\n")
    call("editor_open", path=str(other), line=3)
    call("editor_write", text="a\nB1\nB2\nc\n")
    assert call("editor_read")["cursor"] == [4, 1]
    call("editor_control", operation="undo")
    assert call("editor_read")["text"] == "a\nb\nc\n"
    assert {f["name"] for f in call("editor_list")} >= {"notes.txt", "other.txt"}

    # The person types; the agent sees it, edits next to it, and hears of the saving.
    if shutil.which("xdotool"):
        time.sleep(0.5)
        editor("End", "x", "y")
        until(lambda: call("editor_read")["text"] == "a\nb\ncxy\n")
        call("editor_edit", old="a", new="A")
        editor("z", "ctrl+s")
        until(lambda: other.read_text() == "A\nb\ncxyz\n")
        until(lambda: call("events", contains=f"Saved in the editor: {other}"))

    call("editor_edit", old="b", new="bb")
    with pytest.raises(AgentdError, match="unsaved changes"):
        call("editor_control", operation="close", file=str(other))
    call("editor_control", operation="discard", file=str(other))
    assert "other.txt" not in {f["name"] for f in call("editor_list")}
