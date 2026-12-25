import json
import os
import shlex
import sqlite3
import subprocess
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from agentd import changes, history
from agentd.actions import all_actions
from agentd.client import AgentdError
from agentd.client import call as send
from agentd.hiding import blacken, hide, redact, secret_places
from agentd.mcp_server import READ_ONLY

from .conftest import needs_btrfs

USER = "root" if os.getuid() == 0 else __import__("getpass").getuser()
needs_cgroup = pytest.mark.skipif("AGENTD_TEST_CGROUP" not in os.environ, reason="needs AGENTD_TEST_CGROUP")


@pytest.fixture
def run(call):
    """Runs a shell command as an agent and gives its step number."""

    def shell(command):
        assert call("shell_run", command=command, user=USER)["exit_code"] == 0
        return latest(call)

    return shell


@pytest.fixture
def me(server):
    """The person's own actions."""

    def act(action, **args):
        return send(action, args, agent="owner", via="cli")

    return act


def latest(call, **args):
    return call("timeline_list", **args)["steps"][0]["step"]


def step(call, number):
    return call("timeline_show", step=number)


# Passwords


@pytest.mark.parametrize(
    "text",
    [
        "mysql --password hunter22 -u me", "mysql --password=hunter22", "export DB_PASSWORD='hunter22 x'", "TOKEN=hunter22",
        '{"api_key": "hunter22"}', "curl -u me:hunter22 https://x", "curl -H 'Authorization: Bearer hunter22hunter22'",
        "git clone https://me:hunter22@example.org/x", "echo hunter22 | sudo -S ls", "echo 'me:hunter22' | chpasswd",
        "sshpass -p hunter22 ssh x", "echo hunter22 | passwd --stdin me", "PGPASSWORD=hunter22 psql", "secret: hunter22",
        "-----BEGIN OPENSSH PRIVATE KEY-----\nhunter22\n-----END OPENSSH PRIVATE KEY-----", "sk-ant-api03-hunter22hunter22",
        "client_secret = \"hunter22\"", "ghp_hunter22hunter22hunter22",
    ],
)  # fmt: skip
def test_secrets_are_hidden(text):
    assert "hunter22" not in redact(text) and "***" in redact(text)


@pytest.mark.parametrize(
    "text", ["ls -la /home/me/Documents", "echo pinned: 5", "git commit -m 'Fix the token parser'", "cat compass.txt",
             "https://example.org/a:b@c", "keyboard=us", "make -j4 && echo done | tee log"]
)  # fmt: skip
def test_ordinary_text_stays(text):
    assert redact(text) == text


def test_what_is_typed_is_not_written_down():
    assert hide("screen_type", {"text": "hunter22"}) == {"text": "(8 characters)"}
    assert hide("screen_fill", {"name": "Password:", "text": "x"})["text"] == "***"
    assert hide("screen_fill", {"name": "City", "text": "Dubai"})["text"] == "Dubai"
    fields = hide("browser_fill", {"fields": {"E-mail": "a@b.c", "Security code": "123", "[17]": "maybe"}})["fields"]
    assert fields == {"E-mail": "a@b.c", "Security code": "***", "[17]": "***"}
    steps = hide("batch", {"steps": [{"action": "screen_type", "args": {"text": "hunter22"}}]})["steps"]
    assert steps == [{"action": "screen_type", "args": {"text": "(8 characters)"}}]
    assert hide("file_write", {"path": "/home/me/.env", "content": "A=b"})["content"] == "***"


def test_no_secret_reaches_the_disk(call, home, config, server):
    (home / "app.conf").write_text("password = hunter22\nport = 1\n")
    call("file_edit", path=f"{home}/app.conf", old="port = 1", new="port = 2")
    call("shell_run", command="echo TOKEN=hunter22 > /dev/null", user=USER)
    call("batch", steps=[{"action": "shell_run", "args": {"command": ": --password hunter22", "user": USER}}])
    with pytest.raises(AgentdError):
        call("file_read", path="/none/password=hunter22")
    server.service.history.settle()
    shown = json.dumps([step(call, s["step"]) for s in call("timeline_list")["steps"]])
    assert "hunter22" not in shown and "+port = 2" in shown
    written = [config.state / "log.jsonl", *(config.state / "history").glob("timeline.db*"), *(config.state / "undo").glob("*/record.json")]
    assert all(b"hunter22" not in f.read_bytes() for f in written)
    assert (config.state / "history/timeline.db").stat().st_mode & 0o077 == 0


# What is on the timeline


def test_every_step_says_whether_it_can_be_taken_back(call, home, me):
    call("file_write", path=f"{home}/a.txt", content="one\n")
    call("file_read", path=f"{home}/a.txt")
    me("file_write", path=f"{home}/mine", content="")
    with pytest.raises(AgentdError):
        call("screen_type", text="hello")
    with pytest.raises(AgentdError):
        call("disk_format", device=f"{home}/a.txt", format="ext4")
    steps = {s["action"]: s for s in call("timeline_list")["steps"] if s["agent"] == "test"}
    assert steps["file_write"]["back"] == "yes" and steps["file_write"]["text"] == "Wrote a.txt"
    assert steps["file_read"]["back"] == "look"
    assert steps["disk_format"]["back"] == "look" and "not a disk" in steps["disk_format"]["error"]  # it did not happen
    assert call("timeline_list", contains="mine")["steps"][0]["agent"] == "you"
    shown = step(call, steps["file_write"]["step"])
    assert shown["changed"] == [{"path": f"{home}/a.txt", "what": "created", "diff": "@@ -0,0 +1 @@\n+one"}]


def test_what_cannot_be_taken_back_is_said():
    for action in ("screen_press", "browser_press", "disk_format", "system_power", "shell_session"):
        assert history.why_not(action) != history.why_not("unheard_of"), action


def test_actions_that_look_are_known():
    looking = {name for name in all_actions() if history.only_looks(name)}
    assert looking == READ_ONLY, "name the action in LOOKS in history.py, or in READ_ONLY in permissions.py"
    assert history.HARMLESS <= set(all_actions())


def test_the_list_can_be_read_in_parts_and_searched(call, home):
    for n in range(6):
        call("file_write", path=f"{home}/{n}_%.txt", content="x")
    first = call("timeline_list", count=2)
    assert first["more"] and len(first["steps"]) == 2
    older = call("timeline_list", count=2, before=first["steps"][-1]["step"])["steps"]
    assert older[0]["step"] < first["steps"][-1]["step"]
    newer = call("timeline_list", count=2, after=older[-1]["step"])["steps"]
    assert newer[-1]["step"] == older[0]["step"]
    assert [s["text"] for s in call("timeline_list", contains="4_%")["steps"]] == ["Wrote 4_%.txt"]
    assert {s["back"] for s in call("timeline_list", only_changes=True)["steps"]} == {"yes"}


# Going back


def test_going_back_over_several_steps_and_forward_again(call, home):
    file = home / "a.txt"
    file.write_text("first")
    call("file_write", path=str(file), content="second")
    start = latest(call)
    call("file_move", source=str(file), target=f"{home}/sub/b.txt")
    call("file_write", path=f"{home}/sub/c.txt", content="c")
    preview = call("timeline_preview", step=start)
    assert {f["path"]: f["do"] for f in preview["files"]} == {
        str(file): "bring back", f"{home}/sub/b.txt": "remove", f"{home}/sub/c.txt": "remove"
    }  # fmt: skip
    assert not file.exists() and not preview["kept"]
    done = call("timeline_go_back", step=start)
    assert file.read_text() == "first" and not (home / "sub/b.txt").exists() and done["file_count"] == 3
    back = latest(call)
    assert step(call, start)["taken_back_by"] == back
    call("timeline_go_back", step=back)
    assert (home / "sub/b.txt").read_text() == "second" and (home / "sub/c.txt").read_text() == "c" and not file.exists()
    assert "taken_back_by" not in step(call, start)
    # Straight through both goings back to the beginning.
    call("timeline_go_back", step=start)
    assert file.read_text() == "first" and not (home / "sub/c.txt").exists()


def test_the_persons_later_work_stays(call, home):
    for name in ("agent", "person", "both"):
        (home / name).write_text("before")
        call("file_write", path=f"{home}/{name}", content="agent")
    start = latest(call) - 2
    (home / "person").write_text("mine")
    (home / "both").write_text("mine")
    call("file_write", path=f"{home}/both", content="agent again")
    preview = call("timeline_preview", step=start)
    assert {k["path"] for k in preview["kept"]} == {f"{home}/person", f"{home}/both"}
    done = call("timeline_go_back", step=start)
    assert (home / "agent").read_text() == "before"
    assert (home / "person").read_text() == "mine"
    assert (home / "both").read_text() == "mine"  # what the agent wrote over comes back
    assert len(done["kept"]) == 2


def test_a_changed_file_goes_back_when_asked_and_others_can_be_left(call, home):
    for name in ("a", "b"):
        (home / name).write_text("before")
        call("file_write", path=f"{home}/{name}", content="agent")
    (home / "a").write_text("mine")
    with pytest.raises(AgentdError, match="no older version"):
        call("timeline_go_back", step=1, also=[f"{home}/none"])
    call("timeline_go_back", step=1, also=[f"{home}/a"], leave=[f"{home}/b"])
    assert (home / "a").read_text() == "before" and (home / "b").read_text() == "agent"
    call("timeline_go_back", step=latest(call), only=True)
    assert (home / "a").read_text() == "mine"  # even that is not lost


def test_only_one_step_can_be_taken_back(call, home):
    call("file_write", path=f"{home}/a", content="a")
    call("file_write", path=f"{home}/b", content="b")
    call("timeline_go_back", step=1, only=True)
    assert not (home / "a").exists() and (home / "b").exists()
    with pytest.raises(AgentdError, match="already taken back"):
        call("timeline_go_back", step=1, only=True)


def test_folders_of_agents_stay_when_the_person_put_something_in(call, home):
    call("file_write", path=f"{home}/new/deep/a", content="a")
    (home / "new/deep/mine").write_text("mine")
    call("timeline_go_back", step=1)
    assert os.listdir(home / "new/deep") == ["mine"]


def test_the_persons_own_steps_are_not_taken_back(call, me, home):
    call("file_write", path=f"{home}/a", content="agent")
    me("file_write", path=f"{home}/b", content="me")
    me("file_write", path=f"{home}/a", content="me")
    with pytest.raises(AgentdError, match="Nothing would change"):
        call("timeline_go_back", step=1)
    me("undo")  # the person's own undo is the person's work too
    call("timeline_go_back", step=1)
    assert (home / "b").read_text() == "me" and not (home / "a").exists()


def test_links_folders_and_rights_come_back(call, home, root):
    folder = home / "f"
    (folder / "sub").mkdir(parents=True)
    (folder / "sub").chmod(0o711)
    (folder / "x").write_text("x")
    (folder / "x").chmod(0o640)
    os.chown(folder / "x", 1234, 1235)
    os.symlink("x", folder / "link")
    call("file_delete", path=str(folder))
    call("timeline_go_back", step=1)
    info = (folder / "x").stat()
    assert (info.st_mode & 0o777, info.st_uid, info.st_gid) == (0o640, 1234, 1235)
    assert os.readlink(folder / "link") == "x" and (folder / "sub").stat().st_mode & 0o777 == 0o711


def test_a_command_is_taken_back_in_etc_without_the_persons_later_change(run, call, config):
    (config.etc / "other").write_text("before")
    number = run(f"echo agent > {config.etc}/hosts; echo agent > {config.etc}/other; ln -s hosts {config.etc}/link")
    (config.etc / "other").write_text("mine")
    answer = call("undo")
    assert (config.etc / "hosts").read_text() == "original" and not (config.etc / "link").is_symlink()
    assert (config.etc / "other").read_text() == "mine" and any("other" in line for line in answer)
    assert step(call, number)["taken_back_by"]


@pytest.fixture
def light(server, monkeypatch):
    """A setting that is not a file, behind service_control."""
    state = {"x": "inactive", "y": "inactive"}

    def system(*command, **_):
        state[command[-1]] = {"start": "active", "stop": "inactive"}[command[1]]

    monkeypatch.setattr("agentd.actions.system", system)
    monkeypatch.setattr("agentd.actions._service_state", lambda name, _: state[name])
    return state


def test_actions_are_reversed_both_ways(call, light):
    call("service_control", name="x", operation="start")
    call("timeline_go_back", step=1)
    assert light["x"] == "inactive"
    call("timeline_go_back", step=2)
    assert light["x"] == "active"
    call("timeline_go_back", step=1)
    assert light["x"] == "inactive"
    call("timeline_go_back", step=4)
    assert light["x"] == "active"


def test_a_setting_the_person_changed_later_stays(call, me, light):
    for name in ("x", "y"):
        call("service_control", name=name, operation="start")
    me("service_control", name="x", operation="stop")
    me("service_control", name="x", operation="start")
    done = call("timeline_go_back", step=1)
    assert light == {"x": "active", "y": "inactive"} and "yourself" in done["kept"][0]["why"]


# On a real Btrfs home folder


@needs_btrfs
def test_a_command_is_taken_back_in_home(run, call, home):
    for name in ("gone", "old name", "tab\tñ", "edited", "later", "same"):
        (home / name).write_text(name)
    (home / "dir/deep").mkdir(parents=True)
    (home / "dir/deep/x").write_text("x")
    q = shlex.quote
    number = run(f"cd {q(str(home))} && rm gone && mv 'old name' 'new name' && mv dir moved && echo y >> moved/deep/x && "
                 f"echo z > edited && echo z > later && mkdir -p proj/a && echo p > proj/a/p && touch same && "
                 f"echo q > {q('tab' + chr(9) + 'ñ')} && mkdir .cache && touch .cache/x && chmod 600 same")  # fmt: skip
    (home / "later").write_text("mine")
    (home / "unrelated").write_text("mine")
    (home / "proj/mine").write_text("mine")
    shown = step(call, number)
    changed = {f["path"].removeprefix(f"{home}/"): f["what"] for f in shown["changed"]}
    assert shown["back"] == "files" and ".cache/x" not in changed
    assert changed["gone"] == "deleted" and changed["moved/deep/x"] == "created" and changed["tab\tñ"] == "changed"
    call("timeline_go_back", step=number)
    assert {p.name for p in home.iterdir()} == {".agentd-snapshots", ".cache", "gone", "old name", "tab\tñ", "edited",
                                                "later", "same", "dir", "unrelated", "proj"}  # fmt: skip
    assert (home / "dir/deep/x").read_text() == "x" and (home / "edited").read_text() == "edited"
    assert (home / "tab\tñ").read_text() == "tab\tñ" and (home / "same").stat().st_mode & 0o777 != 0o600
    assert (home / "later").read_text() == "mine" and (home / "unrelated").read_text() == "mine"
    assert os.listdir(home / "proj") == ["mine"]


@needs_btrfs
def test_undo_reaches_further_than_the_restore_points(run, call, home, server):
    server.service.actions._config.keep_checkpoints = 2
    first = run(f"echo 1 > {home}/a")
    for n in range(4):
        run(f"echo {n} >> {home}/a")
    assert len(call("restore_points")) == 2
    call("timeline_go_back", step=first)
    assert not (home / "a").exists()
    assert not list((home / ".agentd-snapshots").glob("after-*"))


@needs_btrfs
def test_steps_at_the_same_time_and_inside_each_other(call, home):
    (home / "f").write_text("0")
    call("batch", parallel=True, steps=[
        {"action": "shell_run", "args": {"command": f"sleep {n / 5}; echo {n} >> {home}/f; sleep {n / 5}", "user": USER}}
        for n in range(1, 4)
    ])  # fmt: skip
    first = min(s["step"] for s in call("timeline_list")["steps"] if s["action"] == "shell_run")
    call("timeline_go_back", step=first)
    assert (home / "f").read_text() == "0"


@needs_btrfs
def test_a_job_is_compared_when_it_ends(call, home):
    job = call("job_start", command=f"sleep 1; echo x > {home}/made", user=USER)["job"]
    with pytest.raises(AgentdError, match="Still running"):
        call("timeline_go_back", step=job)
    assert call("wait_for", kind="job", target=str(job), timeout=10)["happened"]
    limit = time.monotonic() + 5
    while step(call, job)["back"] == "running" and time.monotonic() < limit:
        time.sleep(0.05)
    call("timeline_go_back", step=job)
    assert not (home / "made").exists()


@needs_btrfs
@needs_cgroup
def test_what_the_person_saves_while_an_agent_works_is_not_the_agents(call, home, root):
    (home / "letter").write_text("before")
    (home / "db").write_text("before")
    outcome = threading.Thread(target=lambda: call("shell_run", command=f"sleep 2; echo agent > {home}/made", user=USER))
    outcome.start()
    time.sleep(0.7)
    # A program of the person, that stays open like an editor. It saves the way editors do, next to it and then over it.
    script = (f"import os,time; f=open('{home}/db','a'); f.write('mine'); f.flush(); "
              f"g=open('{home}/letter.new','w'); g.write('mine'); g.close(); os.replace('{home}/letter.new','{home}/letter'); "
              f"time.sleep(3)")  # fmt: skip
    # In a control group of its own, as everything a person opens is, and not in the one of agentd.
    group = Path(os.environ["AGENTD_TEST_CGROUP"] + "-person")
    group.mkdir(exist_ok=True)
    script = f"open('{group}/cgroup.procs','w').write('0'); {script}"
    editor = subprocess.Popen(["python3", "-c", script], start_new_session=True)
    # Not a child of agentd, which is this very process in the tests.
    changes._parent, parent = (lambda pid: 1), changes._parent
    try:
        outcome.join()
    finally:
        changes._parent = parent
        editor.wait()
        group.rmdir()
    number = next(s["step"] for s in call("timeline_list")["steps"] if s["action"] == "shell_run")
    assert [f["path"] for f in step(call, number)["changed"]] == [f"{home}/made"]
    call("timeline_go_back", step=number)
    assert (home / "letter").read_text() == "mine" and (home / "db").read_text() == "beforemine"
    assert not (home / "made").exists()


# Space


def test_the_oldest_is_forgotten_first_and_going_past_it_is_refused(call, home, server):
    store = server.service.history
    for _ in range(4):
        (home / "big").write_bytes(os.urandom(300_000))
        call("file_delete", path=f"{home}/big")
    assert store.used() > 1_200_000
    store.set("limit_gb", str(700_000 / history.GIB))
    assert store.used() < 700_000
    backs = [s["back"] for s in call("timeline_list")["steps"] if s["action"] == "file_delete"]
    assert backs == ["yes", "yes", "gone", "gone"]
    with pytest.raises(AgentdError, match="removed to save space"):
        call("timeline_go_back", step=1)
    store.set("limit_gb", str(1000 / history.GIB))
    call("timeline_go_back", step=4)  # the latest change stays, however big
    assert (home / "big").stat().st_size == 300_000


def test_pictures_are_kept_until_turned_off_or_cleared(call, home, server, config):
    from base64 import b64encode

    store, asked = server.service.history, []
    store._ask_picture = lambda step, desk: asked.append(step)
    call("file_write", path=f"{home}/a", content="a")
    with pytest.raises(AgentdError):
        call("screen_press", name="OK")
    assert asked == [2]
    store.picture(2, b64encode(b"jpeg").decode())
    assert step(call, 2)["picture"] and "screen after step 2" in call("timeline_picture", step=2)["text"]
    with pytest.raises(AgentdError, match="no picture"):
        call("timeline_picture", step=1)
    call("timeline_settings", pictures="off")
    store.picture(1, b64encode(b"jpeg").decode())
    assert os.listdir(config.state / "history/pictures") == ["2.jpg"]
    call("timeline_clear")
    assert os.listdir(config.state / "history/pictures") == [] and os.listdir(config.state / "history/files") == []
    assert [s["action"] for s in call("timeline_list")["steps"]][-1] == "timeline_clear"


def test_a_cut_off_step_and_a_damaged_history_do_not_stop_agentd(config):
    from agentd.daemon import Service

    first = Service(config)
    first.history.started(1, "shell_run", {"command": "x"}, "claude", False)
    first.history.close()
    second = Service(config)
    assert second.history.step(1)["back"] == "unknown"
    second.history.close()
    for file in (config.state / "history").glob("timeline.db*"):
        file.write_bytes(b"nonsense" * 1000)
    third = Service(config)
    assert third.history.rows("SELECT * FROM steps") == []
    third.history.close()
    with pytest.raises(sqlite3.DatabaseError):
        sqlite3.connect(next((config.state / "history").glob("broken-*.db"))).execute("SELECT * FROM steps")


def test_passwords_are_black_in_pictures():
    Image = pytest.importorskip("PIL.Image")

    def control(role, name, text, states=(), area=(110, 20, 40, 10)):
        return SimpleNamespace(role=role, name=name, text=text, states=set(states), area=area)

    window = {"app": "firefox", "caption": "Shop", "deleted": False, "minimized": False, "frame": [0, 0, 5, 5]}
    vault = {**window, "app": "org.keepassxc.KeePassXC", "frame": [7, 7, 7, 7]}
    hidden = [control("password text", "", "••••"), control("text", "Password", "hunter22", {"editable"}),
              control("terminal line", "export TOKEN=hunter22", "")]  # fmt: skip
    shown = [control("label", "Password", ""), control("text", "City", "Dubai", {"editable"}), control("button", "Forgot password?", "")]
    assert len(secret_places([window], {"a": [*hidden, *shown]})) == 3
    assert secret_places([window, vault], {"a": shown}) == [(7, 7, 7, 7)]
    picture = blacken(Image.new("RGB", (200, 100), "white"), secret_places([], {"a": hidden}), [100, 0, 100, 50])
    assert picture.getpixel((25, 50)) == (0, 0, 0) and picture.getpixel((150, 50)) == (255, 255, 255)
