import inspect
import json
import socket

import pytest

from agentd.actions import all_actions
from agentd.client import call as send
from agentd.feed import WORDS, words


@pytest.fixture
def follow(server, config):
    """Connects like the desktop does, and gives a function that waits for a state."""
    with socket.socket(socket.AF_UNIX) as connection:
        connection.settimeout(10)
        connection.connect(str(config.socket))
        connection.sendall(b'{"action": "follow"}\n')
        with connection.makefile("r", encoding="utf-8") as lines:

            def until(wanted):
                for line in lines:
                    if line.strip() and wanted(state := json.loads(line)):
                        return state
                raise AssertionError("agentd closed the connection")

            yield until


def test_words_name_real_actions_and_arguments():
    for action, (_, _, about) in WORDS.items():
        parameters = inspect.signature(all_actions()[action]).parameters
        assert not about or about in parameters, (action, list(parameters))


def test_words_are_short_and_plain():
    assert words("file_move", {"source": "/home/a/x.jpg", "target": "/b"}, running=True) == "Moving x.jpg"
    assert words("file_move", {"source": "/home/a/x.jpg"}, running=False) == "Moved x.jpg"
    assert len(words("shell_run", {"command": "echo " * 100}, running=True)) < 100
    assert words("disk_list", {}, running=False) == "Disk list"


def test_the_desktop_hears_of_steps_undo_and_stop(follow, call, home):
    assert follow(lambda s: True) == {"stopped": False, "working": [], "steps": [], "asking": [], "undo": None, "desks": []}
    call("file_write", path=f"{home}/note.txt", content="a")
    state = follow(lambda s: s["steps"] and s["steps"][0]["ended"])
    assert state["steps"][0]["text"] == "Wrote note.txt"
    assert state["working"] == ["test"]
    assert state["undo"]["id"] == state["steps"][0]["id"] and not state["undo"]["whole"]
    call("undo", via="cli")
    assert follow(lambda s: s["undo"] is None)
    with pytest.raises(Exception, match="No such file"):
        call("file_read", path=f"{home}/none")
    assert "No such file" in follow(lambda s: s["steps"][0]["error"])["steps"][0]["error"]
    call("stop")
    assert follow(lambda s: s["stopped"])["working"] == []


def test_what_the_owner_does_is_not_shown(server, config, home):
    send("file_write", {"path": f"{home}/mine", "content": ""}, agent="owner", via="cli")
    assert server.service.feed.state()["steps"] == []
