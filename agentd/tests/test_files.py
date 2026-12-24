import os
import shutil
import subprocess
import threading
import time
from pathlib import Path

import pytest

from agentd import files
from agentd.client import AgentdError

COMMAND = Path(__file__).parents[2] / "system_files/usr/bin/zorvak-files"


@pytest.fixture
def folder(home):
    place = home / "Pictures & more"
    (place / "Trips").mkdir(parents=True)
    for name in ("b.jpg", "a.jpg", "100% #1?.txt", ".hidden"):
        (place / name).write_text(name)
    return place


@pytest.fixture
def app(tmp_path, monkeypatch, server, call, folder):
    """The real program, with the plugin from files/ installed where Qt looks for it."""
    if "AGENTD_TEST_FILES" not in os.environ:
        pytest.skip("needs AGENTD_TEST_FILES")
    runtime = tmp_path / "run/1000"
    runtime.mkdir(parents=True, mode=0o700)
    monkeypatch.setattr(files, "RUNTIME_ROOT", tmp_path / "run")
    # Dolphin does not start for root when sudo made it root.
    env = {**{k: v for k, v in os.environ.items() if not k.startswith("SUDO_")}, "XDG_RUNTIME_DIR": str(runtime), "HOME": str(tmp_path), "LANG": "C.UTF-8",
           "XDG_DATA_HOME": str(tmp_path / "data"), "QT_QPA_PLATFORM": "offscreen"}  # fmt: skip
    window = subprocess.Popen(["dbus-run-session", str(COMMAND), str(folder)], env=env, start_new_session=True)
    limit = time.monotonic() + 30
    while not server.service.actions._file_windows.open():
        assert time.monotonic() < limit and window.poll() is None
        time.sleep(0.05)
    yield window
    if window.poll() is None:
        while "dialog" in call("files_read"):  # after a failed test
            call("files_answer", button="Cancel")
        call("files_command", name="file_quit")
    assert window.wait(20) == 0
    with pytest.raises(AgentdError, match="not open"):
        call("files_read")


def test_reading_and_moving_around(app, call, folder):
    seen = call("files_open", path=str(folder))
    assert seen["folder"] == str(folder)
    assert seen["items"] == ["Trips/", "100% #1?.txt, 12 bytes", "a.jpg, 5 bytes", "b.jpg, 5 bytes"]
    assert call("files_read", max_items=1)["more_items"] == 3

    # Settings of the view, by name and by menu text.
    assert call("files_command", name="show_hidden_files")["appeared"] == [".hidden, 7 bytes"]
    assert "details" in call("files_command", name="Details")["switched_on"]
    assert sorted(call("files_filter", text="jpg")["went_away"]) == [".hidden", "100% #1?.txt", "Trips"]
    assert call("files_read")["filter"] == "jpg"
    assert len(call("files_filter")["appeared"]) == 3
    with pytest.raises(AgentdError, match="commands match sort"):
        call("files_command", name="sort")
    with pytest.raises(AgentdError, match="No command"):
        call("files_command", name="fly to the moon")
    assert any("Ctrl+" in c for c in call("files_commands", contains="tab"))

    # What a person or another program does is visible at once.
    (folder / "new.txt").touch()
    limit = time.monotonic() + 5
    while "new.txt, 0 bytes" not in call("files_read")["items"]:
        assert time.monotonic() < limit

    # Tabs, two folders side by side, and back.
    assert len(call("files_open", path=str(folder / "Trips"), new_tab=True)["tabs"]) == 2
    assert call("files_command", name="split_view")["tabs"][1] == [str(folder / "Trips")] * 2
    assert call("files_open", path=str(folder.parent))["folder"] == str(folder.parent)
    assert sorted(call("files_read")["tabs"][1]["folders"]) == [str(folder.parent), str(folder / "Trips")]
    assert call("files_command", name="go_back")["folder"] == str(folder / "Trips")
    assert call("files_tab", tab=0)["folder"] == str(folder)
    assert "tabs" in call("files_tab", tab=1, close=True)
    with pytest.raises(AgentdError, match="only tab"):
        call("files_tab", tab=0, close=True)

    # Problems.
    with pytest.raises(AgentdError, match="does not exist"):
        call("files_open", path=str(folder / "none"))
    shutil.rmtree(folder)
    limit = time.monotonic() + 5
    while call("files_read")["folder"] == str(folder):
        assert time.monotonic() < limit


def test_selecting_and_dialogs(app, call, folder):
    assert call("files_open", path=str(folder / "b.jpg"))["selected"] == [str(folder / "b.jpg")]
    chosen = call("files_select", items=["*.JPG", str(folder / "Trips"), "100% #1?.txt"])["selected"]
    assert sorted(chosen) == sorted(str(folder / n) for n in ("a.jpg", "b.jpg", "Trips", "100% #1?.txt"))
    assert call("files_select", items=[])["selected"] == "nothing"
    assert len(call("files_command", name="edit_select_all")["selected"]) == 4
    with pytest.raises(AgentdError, match="Nothing in the open folder matches"):
        call("files_select", items=["none"])

    call("files_select", items=["Trips"])
    dialog = call("files_command", name="properties")["dialog"]
    assert "Trips" in dialog["title"] and "Cancel" in dialog["buttons"]
    with pytest.raises(AgentdError, match="no button Maybe; there are: "):
        call("files_answer", button="Maybe")
    assert "dialog" not in call("files_answer", button="cancel")
    dialog = call("files_command", name="Create New > Folder")["dialog"]
    with pytest.raises(AgentdError, match="A dialog is open"):
        call("files_command", name="file_quit")
    call("files_answer", button="OK", fields={dialog["fields"][0]["name"]: "By dialog"})
    limit = time.monotonic() + 5
    while not (folder / "By dialog").is_dir():
        assert time.monotonic() < limit
        time.sleep(0.05)


def test_changing_files(app, call, folder):
    trips = folder / "Trips"
    call("files_open", path=str(folder))
    call("files_change", operation="new_folder", items=["Winter/Snow"])
    assert (folder / "Winter/Snow").is_dir()
    call("undo")
    assert not (folder / "Winter").exists()

    # Copies, and names that are taken.
    call("files_change", operation="copy", items=["*.jpg", "100% #1?.txt"], to=str(trips))
    assert sorted(os.listdir(trips)) == ["100% #1?.txt", "a.jpg", "b.jpg"]
    (folder / "a.jpg").write_text("newer")
    copy = {"operation": "copy", "items": ["a.jpg"], "to": str(trips)}
    with pytest.raises(AgentdError, match="already exists"):
        call("files_change", **copy)
    call("files_change", **copy, conflict="skip")
    assert (trips / "a.jpg").read_text() == "a.jpg"
    call("files_change", **copy, conflict="keep_both")
    assert len(os.listdir(trips)) == 4
    call("files_change", **copy, conflict="replace")
    assert (trips / "a.jpg").read_text() == "newer"
    call("undo")
    assert (trips / "a.jpg").read_text() == "a.jpg"

    # Asking the person shows them Dolphin's own question, while the agent waits.
    asked = threading.Thread(target=call, args=("files_change",), kwargs={**copy, "conflict": "ask"})
    asked.start()
    limit = time.monotonic() + 5
    while "dialog" not in (seen := call("files_read")):
        assert time.monotonic() < limit
    assert "Overwrite" in seen["dialog"]["buttons"]
    call("files_answer", button="Overwrite")
    asked.join(5)
    assert (trips / "a.jpg").read_text() == "newer"

    call("files_change", operation="rename", items=[str(folder / "b.jpg")], to="50% #2.jpg")
    assert (folder / "50% #2.jpg").read_text() == "b.jpg" and not (folder / "b.jpg").exists()
    call("files_command", name="edit_undo")  # the person's own undo
    time.sleep(0.5)
    assert (folder / "b.jpg").exists()
    call("files_change", operation="move", items=[str(folder / "b.jpg")], to=str(trips), conflict="replace")
    assert not (folder / "b.jpg").exists()
    call("undo")
    assert (folder / "b.jpg").exists()

    # The trash and back.
    call("files_change", operation="trash", items=["a.jpg"])
    assert not (folder / "a.jpg").exists()
    seen = call("files_open", path="trash:/")
    assert seen["items"] == ["a.jpg, 5 bytes"]
    call("files_change", operation="restore", items=["a.jpg"])
    assert (folder / "a.jpg").read_text() == "newer"
    call("files_change", operation="delete", items=[str(folder / "a.jpg")])
    assert not (folder / "a.jpg").exists()
    call("undo")
    assert (folder / "a.jpg").exists()

    for wrong, why in (({"operation": "copy", "items": ["a.jpg"]}, "needs it"),
                       ({"operation": "delete", "items": ["/etc"]}, "too broad"),
                       ({"operation": "copy", "items": [str(folder / "b.jpg")], "to": "/none"}, "not a folder")):  # fmt: skip
        with pytest.raises(AgentdError, match=why):
            call("files_change", **wrong)


def test_a_stop_ends_a_long_copy(app, server, call, folder, monkeypatch):
    monkeypatch.setattr(files, "ANSWER_WITHIN", 0)
    big = folder / "big"
    with open(big, "wb") as f:
        for _ in range(300):
            f.write(os.urandom(1024 * 1024))
    call("files_change", operation="copy", items=[str(big)], to=str(folder / "Trips"))
    server.service.actions._cancel_changes(server.service.actions._file_windows.open())
    time.sleep(0.5)
    assert not (folder / "Trips/big").exists()
    assert call("events", contains="could not finish copy")
