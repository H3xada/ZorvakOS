import hashlib
import json
import os
import subprocess
import sys

import pytest

from agentd import agent_home

SOUND = b"\x00\x20\x00\xe0" * 4000


@pytest.fixture
def person(tmp_path):
    """An account of its own, with stand-ins for the programs that the screen starts."""
    home, programs = tmp_path / "home", tmp_path / "bin"
    home.mkdir()
    programs.mkdir()

    class Person:
        calls = tmp_path / "calls"
        speech = home / ".local/share/zorvakos/speech/base-q5_1.bin"
        config = home / ".config/zorvakos"
        env = {"HOME": str(home), "PATH": f"{programs}:/usr/bin:/bin", "CALLS": str(calls),
               "PYTHONPATH": os.pathsep.join(sys.path)}  # fmt: skip

        def program(self, name, script):
            file = programs / name
            file.write_text(f"#!/bin/bash\n{script}\n")
            file.chmod(0o755)
            return file

        def start(self, *arguments):
            return subprocess.Popen([sys.executable, "-m", "agentd.agent_home", *arguments], env=self.env, text=True,
                                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)  # fmt: skip

        def run(self, *arguments, stdin=""):
            """Its lines of JSON, and its exit code."""
            process = self.start(*arguments)
            output, errors = process.communicate(stdin, timeout=30)
            assert "Traceback" not in errors, errors
            return [json.loads(line) for line in output.splitlines() if line.startswith("{")], process.returncode

        def called(self):
            return self.calls.read_text().splitlines()

    return Person()


RECORD = r"""printf '%s\n' "$(basename "$0")" "$@" >> "$CALLS" """


def test_says_which_agents_are_ready(person):
    [state], code = person.run("state")
    assert code == 0 and state["choice"] == "" and not state["claude"]["installed"] and not state["open"]["installed"]

    person.program("claude", """echo '{"loggedIn": false}'; exit 1""")
    [state], _ = person.run("state")
    assert state["claude"] == {"installed": True, "signed_in": False, "account": ""}

    person.program("claude", """[ "$*" = "auth status" ] && echo '{"loggedIn": true, "email": "a@example.com"}'""")
    [state], _ = person.run("state")
    assert state["claude"] == {"installed": True, "signed_in": True, "account": "a@example.com"}


def test_a_broken_claude_counts_as_signed_out(person):
    person.program("claude", "echo oops")
    [state], _ = person.run("state")
    assert state["claude"] == {"installed": True, "signed_in": False, "account": ""}


def test_finds_claude_where_its_installer_puts_it(person):
    own = person.config.parent.parent / ".local/bin"
    own.mkdir(parents=True)
    person.program("claude", "echo '{}'").rename(own / "claude")
    [state], _ = person.run("state")
    assert state["claude"]["installed"]


def test_remembers_the_choice_for_other_programs(person):
    assert person.run("choose", "zorvak-agent") == ([], 0)
    assert json.loads((person.config / "agent-choice.json").read_text()) == {"agent": "zorvak-agent"}
    [state], _ = person.run("state")
    assert state["choice"] == "zorvak-agent"


@pytest.mark.parametrize("task", ["update", "-y do it", 'say "hi"; rm $HOME', "two\nlines"])
def test_a_task_reaches_the_agent_as_one_text(person, task):
    person.program("zorvak-terminal", 'exec "$@"')
    person.program("aictl", RECORD)
    assert person.run("start", "claude", "--", task) == ([], 0)
    assert person.called() == ["aictl", "agent", "claude", "--", *task.split("\n")]


def test_starts_the_open_agent_without_skipping_its_questions(person):
    person.program("zorvak-terminal", 'exec "$@"')
    person.program("zorvak-agent", RECORD)
    assert person.run("start", "zorvak-agent", "--", "tidy up") == ([], 0)
    assert person.called() == ["zorvak-agent", "--", "tidy up"]


def test_says_so_when_the_terminal_does_not_open(person):
    person.program("zorvak-terminal", "exit 1")
    assert person.run("start", "claude", "--", "x") == ([{"error": "The terminal did not open"}], 1)


def test_signs_in_through_claude_itself(person):
    person.program("claude", RECORD)
    assert person.run("sign-in")[1] == 0
    assert person.run("sign-in", "--console")[1] == 0
    assert person.called() == ["claude", "auth", "login", "--claudeai", "claude", "auth", "login", "--console"]


def test_installs_claude_with_its_own_installer_first(person):
    person.program("claude-made", RECORD)
    person.program("curl", r"""for last; do :; done; [ "$last" = https://claude.ai/install.sh ] || exit 3
while [ "$1" != -o ]; do shift; done
echo 'mkdir -p ~/.local/bin; cp "$(command -v claude-made)" ~/.local/bin/claude' > "$2" """)
    assert person.run("sign-in")[1] == 0
    assert person.called() == ["claude", "auth", "login", "--claudeai"]


def test_no_installer_no_sign_in(person):
    person.program("curl", "exit 6")
    assert person.run("sign-in")[1] == 1
    assert not person.calls.exists()


def test_the_key_of_a_server_is_no_argument(person):
    person.program("zorvak-agent", RECORD + '; echo "key $ZORVAK_AGENT_KEY" >> "$CALLS"')
    wanted = json.dumps({"server": "http://box:11434/v1", "model": "qwen", "key": "secret"})
    assert person.run("server", stdin=wanted + "\n") == ([], 0)
    assert person.called() == ["zorvak-agent", "--server", "http://box:11434/v1", "--model", "qwen", "--save", "key secret"]

    person.program("zorvak-agent", "echo 'zorvak-agent: no such address' >&2; exit 1")
    assert person.run("server", stdin=wanted + "\n") == ([{"error": "zorvak-agent: no such address"}], 1)


def speak(person, sound):
    person.speech.parent.mkdir(parents=True, exist_ok=True)
    person.speech.write_bytes(b"model")
    (person.speech.parent / "sound").write_bytes(sound)
    person.program("parec", f"cat {person.speech.parent}/sound; exec sleep 30")
    person.env["ZORVAK_SPEECH_PYTHON"] = str(person.program("writer", 'wc -c >> "$CALLS"; echo " Make a folder "'))
    process = person.start("listen")
    lines = [json.loads(process.stdout.readline())]
    while lines[-1].get("level", 1) == 0 and sound.strip(b"\0"):
        lines.append(json.loads(process.stdout.readline()))
    process.stdin.write("\n")
    output, _ = process.communicate(timeout=30)
    return lines + [json.loads(line) for line in output.splitlines()]


def test_writes_down_speech(person):
    lines = speak(person, SOUND)
    assert max(line.get("level", 0) for line in lines) == 0.25
    assert lines[-2:] == [{"state": "writing"}, {"state": "done", "text": "Make a folder"}]
    assert person.called() == [str(len(SOUND))]


def test_says_that_it_heard_nothing(person):
    assert speak(person, b"\0" * 16000)[-1]["error"].startswith("Nothing was heard")


def test_says_that_the_microphone_does_not_work(person):
    person.speech.parent.mkdir(parents=True)
    person.speech.write_bytes(b"model")
    person.program("parec", "echo 'Connection refused' >&2; exit 1")
    person.env["ZORVAK_SPEECH_PYTHON"] = "/bin/cat"
    process = person.start("listen")
    output = process.stdout.read()
    assert "The microphone does not work: Connection refused" in output


def test_only_the_right_speech_model_is_kept(tmp_path, monkeypatch, capsys):
    source, target = tmp_path / "source", tmp_path / "speech/model.bin"
    source.write_bytes(b"model" * 1000)
    monkeypatch.setattr(agent_home, "SPEECH_MODEL", target)
    monkeypatch.setattr(agent_home, "SPEECH_ADDRESS", source.as_uri())
    with pytest.raises(agent_home.HomeError, match="damaged"):
        agent_home._get_speech_model()
    assert list(target.parent.iterdir()) == []
    monkeypatch.setattr(agent_home, "SPEECH_SHA256", hashlib.sha256(source.read_bytes()).hexdigest())
    agent_home._get_speech_model()
    assert target.read_bytes() == source.read_bytes() and list(target.parent.iterdir()) == [target]
    assert json.loads(capsys.readouterr().out.splitlines()[-1]) == {"state": "downloading", "percent": 100}
