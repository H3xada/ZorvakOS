import json
import os

import pytest

from agentd.client import AgentdError
from agentd.client import call as send
from agentd.secrets import looks_secret


@pytest.fixture
def person(server):
    """What the person does in the Settings app."""
    return lambda action, **args: send(action, args, agent="owner", via="app")


def texts(answer):
    return [n["text"] for n in answer["notes"]]


def everything_kept(config):
    return "".join(f.read_text(errors="replace") for f in config.state.rglob("*") if f.is_file())


def test_what_one_agent_saves_another_reads(call, server, config):
    call("memory_save", text="Prefers  short answers\n")
    call("memory_save", text="Builds with ninja", about="Rocket")
    assert call("memory_save", text="builds with NINJA", about="rocket")["number"] == 2  # not a second time
    found = send("memory_find", {}, agent="codex", via="mcp")
    assert texts(found) == ["Builds with ninja", "Prefers short answers"]
    assert found["notes"][0]["saved_by"] == "test"
    assert texts(call("memory_find", about="ROCKET")) == ["Builds with ninja"]
    assert texts(call("memory_find", query="which answers")) == ["Prefers short answers"]
    assert call("overview")["shared_memory"] == {
        "about_the_person": ["Prefers short answers [1]"], "notes_per_project": {"Rocket": 1}}  # fmt: skip
    files = list((config.state / "memory").iterdir())
    assert len(files) == 1 and files[0].stat().st_mode & 0o777 == 0o600


def test_what_agents_do_can_be_undone(call):
    call("memory_save", text="Likes tea")
    call("memory_change", number=1, text="Likes coffee")
    call("memory_forget_all")
    assert texts(call("memory_find")) == []
    call("undo")
    assert texts(call("memory_find")) == ["Likes coffee"]
    call("undo")
    assert texts(call("memory_find")) == ["Likes tea"]
    call("undo")
    assert texts(call("memory_find")) == []


def test_what_the_person_deletes_is_gone_for_good(call, person, config):
    call("memory_save", text="Likes zebras")
    call("memory_change", number=1, text="Likes zebras and lions")
    call("batch", steps=[{"action": "memory_save", "args": {"text": "Fears zebras"}}])
    assert not person("memory_find")["notes"][0]["saved_by"] == "the person"
    person("memory_forget", number=1)
    assert texts(call("memory_find")) == ["Fears zebras"]
    assert everything_kept(config).count("zebras") == 1  # the note that is left, and nothing in the log or undo
    call("memory_forget", number=2)
    person("memory_forget_all")
    assert "zebras" not in everything_kept(config)
    with pytest.raises(AgentdError, match="nothing to undo"):
        call("undo")


def test_undo_does_not_take_back_what_the_person_wrote(call, person):
    call("memory_save", text="Likes tea")
    call("file_list", path="/")
    person("memory_change", number=1, text="Likes coffee")
    assert person("memory_find")["notes"][0]["saved_by"] == "the person"
    with pytest.raises(AgentdError, match="nothing to undo"):
        call("undo")
    assert texts(call("memory_find")) == ["Likes coffee"]


def test_only_the_person_turns_it_on_again(call, person):
    call("memory_save", text="Likes tea")
    person("memory_switch", state="off")
    for action, args in (("memory_find", {}), ("memory_save", {"text": "a"}), ("memory_forget", {"number": 1}),
                         ("memory_switch", {"state": "on"})):  # fmt: skip
        with pytest.raises(AgentdError, match="[Tt]he person"):
            call(action, **args)
    assert "tea" not in json.dumps(call("overview"))
    assert person("memory_find")["on"] is False and texts(person("memory_find")) == ["Likes tea"]
    person("memory_switch", state="on")
    assert texts(call("memory_find")) == ["Likes tea"]


def test_the_person_reaches_it_while_agents_are_stopped(call, person):
    call("memory_save", text="Likes tea")
    call("stop")
    with pytest.raises(AgentdError, match="stopped"):
        call("memory_find")
    person("memory_forget", number=1)
    assert texts(person("memory_find")) == []


def test_each_person_has_their_own(call, server):
    call("memory_save", text="Likes tea")
    request = {"action": "memory_find", "agent": "test", "via": "mcp"}
    other = server.service.handle(request, os.getpid(), 4321)
    assert other["result"]["notes"] == []


def test_passwords_are_refused_and_not_logged(call, config):
    with pytest.raises(AgentdError, match="was not saved"):
        call("memory_save", text="The wifi password is zebra")
    with pytest.raises(AgentdError, match="was not saved"):
        call("memory_save", text="Likes tea", about="password: zebra")
    call("batch", steps=[{"action": "memory_save", "args": {"text": "password=zebra"}}])
    assert "zebra" not in everything_kept(config)


@pytest.mark.parametrize("text", [
    "My password is hunter2", "Password for the router: abc", "wifi password at home is sunshine", "login password hunter22",
    "The PIN is 4821", "pin code 482133", "API key = abcdef", "Use ghp_" + "a1B2" * 9, "key AKIA" + "ABCDEFGH12345678",
    "sk-ant-api03-abcdefghijklmnop", "postgres://me:pw@host/db", "-----BEGIN OPENSSH PRIVATE KEY-----",
    "Card 4111 1111 1111 1111", "it is x8Kd92mQz7Lp4Vn1Rt6Yw3Bs", "The recovery key was 123456-654321",
])  # fmt: skip
def test_secrets_are_noticed(text):
    assert looks_secret(text)


@pytest.mark.parametrize("text", [
    "The password manager is Bitwarden", "Passwords are in KeePass", "The password is stored in Bitwarden",
    "Never type a password without asking", "Keep answers under 200 tokens", "Token limit is 4000", "Lives in Dubai, UTC+4",
    "Wants to pin 3 windows to the bar", "Phone support opens at 0800 123 4567", "Project is in ~/Projects/Rocket2026/app",
    "Uses commit 543d3bc", "Release on 2026-12-24 at 18:00", "Prefers MyProjectReport2026December24 as file names",
    "The secret of a good readme is to be short",
])  # fmt: skip
def test_ordinary_notes_are_not_taken_for_secrets(text):
    assert not looks_secret(text)


def test_notes_have_limits(call):
    for text, message in ((" ", "empty"), ("a " * 300, "at most 500")):
        with pytest.raises(AgentdError, match=message):
            call("memory_save", text=text)
    with pytest.raises(AgentdError, match="no note 7"):
        call("memory_change", number=7, text="a")


def test_the_time_machine_takes_a_note_back_and_forward_again(call):
    call("memory_save", text="Likes tea")
    call("memory_change", number=1, text="Likes coffee")
    step = call("timeline_list")["steps"][0]["step"]
    back = call("timeline_go_back", step=step)["step"]
    assert texts(call("memory_find")) == ["Likes tea"]
    call("timeline_go_back", step=back)
    assert texts(call("memory_find")) == ["Likes coffee"]


def test_the_time_machine_never_brings_back_what_the_person_deleted(call, person):
    call("memory_save", text="Likes tea")
    call("memory_change", number=1, text="Likes coffee")
    step = call("timeline_list")["steps"][0]["step"]
    person("memory_forget", number=1)
    assert "no longer kept" in " ".join(call("timeline_go_back", step=step)["problems"])
    assert texts(call("memory_find")) == []
