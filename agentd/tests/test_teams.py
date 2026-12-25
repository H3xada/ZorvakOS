"""Hidden desktops and teams of agents.

Most of it uses a stand-in for the desktop itself. The last ones start real
ones: as root, with AGENTD_TEST_CGROUP, KWin, KWrite and kwin-mcp (its Python
in AGENTD_TEST_SCREEN), and an account of a person.
"""

import os
import pwd
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from agentd import browser_host, desks, desktop, screen, teams, watch
from agentd.client import AgentdError
from agentd.client import call as send
from agentd.config import Config

from .conftest import needs_btrfs

USER = pwd.getpwuid(os.getuid()).pw_name
SOURCE = Path(desks.__file__).parents[1]
SYSTEM = Path(__file__).parents[2] / "system_files"
needs_cgroup = pytest.mark.skipif("AGENTD_TEST_CGROUP" not in os.environ, reason="needs AGENTD_TEST_CGROUP")


def until(check, limit=10):
    end = time.monotonic() + limit
    while not (found := check()):
        assert time.monotonic() < end
        time.sleep(0.05)
    return found


def script(file: Path, text: str) -> str:
    file.write_text(f"#!/bin/sh\n{text}")
    file.chmod(0o755)
    return str(file)


@pytest.fixture
def stand_in(tmp_path, monkeypatch):
    """Everything about a hidden desktop except its screen."""
    session = script(tmp_path / "session", 'echo DISPLAY=:77 > "$XDG_RUNTIME_DIR/ready"; exec sleep 600')
    account = pwd.struct_passwd((USER, "x", os.getuid(), os.getgid(), "", str(tmp_path / "person"), "/bin/sh"))
    (tmp_path / "person").mkdir()
    monkeypatch.setattr(desks, "SESSION", session)
    monkeypatch.setattr(watch, "WATCHER", ["sleep", "600"])
    monkeypatch.setattr(desktop, "RUNTIME_ROOT", tmp_path / "nobody-signed-in")
    for module in (desks, teams):
        monkeypatch.setattr(module, "person", lambda: account)
    monkeypatch.setattr(teams, "SPARE_MB", 0)
    monkeypatch.setattr(teams, "AGENT_MB", 1)


@pytest.fixture
def on(stand_in, call, server):
    """Carries out an action the way an agent on that hidden desktop does."""
    opened = set()

    def run(desk, action, **args):
        if desk not in opened:
            opened.add(desk)
            call("desk_open", name=desk)
            call("desk_use")
        [step] = call("batch", steps=[{"action": action, "args": args}], desk=desk)
        if "error" in step:
            raise AgentdError(step["error"])
        return step["result"]

    yield run
    for desk in server.service.desks.open():
        desk.close()


def env_of(on, desk, name):
    return on(desk, "shell_run", command=f'printf %s "${name}"', user=USER)["stdout"]


def test_each_works_on_the_desktop_it_chose(stand_in, call, server):
    first = call("desk_open")
    assert first["desk"] == "desk-1" and first["size"] == "1280x800"
    assert [d.get("you_are_here") for d in call("desk_list")] == [True]
    call("desk_open", name="second", width=800, height=600)
    assert {d["desk"]: d.get("you_are_here", False) for d in call("desk_list")} == {"desk-1": False, "second": True}
    call("desk_open", name="desk-1")  # it is there already
    assert len(call("desk_list")) == 2
    assert call("desk_close") == "Closed desk-1"
    assert not any("you_are_here" in d for d in call("desk_list"))
    with pytest.raises(AgentdError, match="no hidden desktop named desk-1; open now: second"):
        call("desk_use", name="desk-1")
    with pytest.raises(AgentdError, match="cannot be closed"):
        call("desk_close")
    call("desk_close", name="second")
    assert not (server.service.actions._config.socket.parent / "desks/second").exists()


def test_a_desktop_that_does_not_start_says_why_and_leaves_nothing(stand_in, call, tmp_path, monkeypatch):
    monkeypatch.setattr(desks, "SESSION", script(tmp_path / "broken", "echo no screen today; exit 1"))
    with pytest.raises(AgentdError, match="did not start: no screen today"):
        call("desk_open", name="a")
    assert call("desk_list") == [] and not (tmp_path / "desks/a").exists()
    monkeypatch.setattr(desks, "free_memory_mb", lambda: 100)
    with pytest.raises(AgentdError, match="Only 100 MB"):
        call("desk_open", name="a")


def test_closing_does_not_delete_files_that_programs_show_there(stand_in, call, home, server, root):
    (home / "letter").write_text("mine")
    call("desk_open", name="a")
    runtime = server.service.desks.get("a").runtime
    (runtime / "doc folder").mkdir()
    subprocess.run(["mount", "--bind", str(home), str(runtime / "doc folder")], check=True)
    assert (runtime / "doc folder/letter").exists()
    call("desk_close")
    assert not runtime.exists() and (home / "letter").read_text() == "mine"


def test_what_runs_on_a_desktop_belongs_to_it(on, call):
    for name in ("a", "b"):
        assert env_of(on, name, "AGENTD_DESK") == name
        on(name, "shell_session", name="work", user=USER, command=f"X={name}")
    assert on("a", "shell_session", name="work", user=USER, command="echo $X")["output"] == "a\n"
    assert call("shell_run", command='printf %s "$AGENTD_DESK"', user=USER)["stdout"] == ""


def test_news_of_one_desktop_stays_there(on, call):
    on("a", "job_start", command="exit 4", user=USER)
    on("b", "job_start", command="exit 5", user=USER)
    until(lambda: on("a", "events", contains="exit code 4") and on("b", "events", contains="exit code 5"))
    assert not on("a", "events", contains="exit code 5")
    assert not call("events", contains="exit code")


def test_undo_of_file_actions_is_per_desktop(on, call, home):
    on("a", "file_write", path=f"{home}/a.txt", content="a")
    on("b", "file_write", path=f"{home}/b.txt", content="b")
    call("file_write", path=f"{home}/c.txt", content="c")
    on("a", "undo")
    assert sorted(p.name for p in home.glob("*.txt")) == ["b.txt", "c.txt"]
    with pytest.raises(AgentdError, match="nothing to undo"):
        on("a", "undo")
    on("a", "file_write", path=f"{home}/b.txt", content="changed by a")
    assert "changed" in on("b", "undo")[1]
    assert (home / "b.txt").read_text() == "changed by a"
    on("a", "undo")
    assert (home / "b.txt").read_text() == "b"


@needs_btrfs
def test_undo_of_a_command_leaves_the_work_of_others(on, home):
    (home / "shared").write_text("start")
    (home / "old").write_text("old")

    def run(desk, command):
        return on(desk, "shell_run", command=command, user=USER, cwd=str(home))

    run("a", "echo a > a.txt; echo a > old; mkdir -p made/deep; echo a >> shared; echo x > made/x")
    run("b", "echo b > b.txt; echo b >> shared; echo b > made/b")
    _, *kept = on("a", "undo")
    assert [line.partition(". ")[0].rpartition("/")[2] for line in kept] == ["made", "shared"]
    assert not (home / "a.txt").exists() and (home / "old").read_text() == "old"
    assert (home / "b.txt").read_text() == "b\n" and (home / "made/b").exists() and not (home / "made/deep").exists()
    assert (home / "shared").read_text() == "starta\nb\n"
    on("b", "undo")
    assert not (home / "b.txt").exists() and (home / "shared").read_text() == "starta\n"


@needs_btrfs
def test_undo_tells_commands_apart_that_ran_at_the_same_time(on, home):
    on("a", "desk_list"), on("b", "desk_list")

    def run(desk):
        command = f"for n in 1 2 3 4; do echo {desk} > {desk}$n; sleep 0.2; done"
        return on(desk, "shell_run", command=command, user=USER, cwd=str(home))

    with ThreadPoolExecutor() as pool:
        list(pool.map(run, ("a", "b")))
    said = on("a", "undo")
    left = sorted(p.name for p in home.glob("[ab]?"))
    assert [n for n in left if n[0] == "b"] == ["b1", "b2", "b3", "b4"]
    if "AGENTD_TEST_CGROUP" in os.environ:
        assert len(said) == 1 and left == ["b1", "b2", "b3", "b4"]
    # Without a control group for each nobody can tell them apart. Then the files stay, and the answer names them.
    assert all(any(f"/{n}." in line for line in said) for n in left if n[0] == "a")


@needs_btrfs
@needs_cgroup
def test_undo_while_another_agent_still_works(on, home):
    on("b", "job_start", command=f"cd {home}; for n in 1 2 3 4 5 6 7 8; do echo b >> both; echo b > b$n; sleep 0.2; done", user=USER)
    on("a", "shell_run", command="echo a >> both; echo a > a1; sleep 0.5", user=USER, cwd=str(home))
    _, *kept = on("a", "undo")
    assert not (home / "a1").exists()
    assert [line.partition(". ")[0].rpartition("/")[2] for line in kept] == ["both"]
    until(lambda: (home / "b8").exists())
    assert (home / "both").read_text().count("b") == 8


def test_an_agent_goes_back_only_through_its_own_steps(on, call, home):
    on("a", "file_write", path=f"{home}/a.txt", content="a")
    on("b", "file_write", path=f"{home}/b.txt", content="b")
    [first, second] = [s["step"] for s in call("timeline_list", only_changes=True)["steps"]][::-1]
    with pytest.raises(AgentdError, match="another agent"):
        on("a", "timeline_go_back", step=second, only=True)
    on("b", "timeline_go_back", step=first)
    assert [p.name for p in home.glob("*.txt")] == ["a.txt"]
    send("timeline_go_back", {"step": first}, agent="owner", via="cli")
    assert not list(home.glob("*.txt"))


def test_the_person_is_asked_about_steps_on_a_hidden_desktop(on, call, home, server):
    call("permission_set", level="ask_all", via="cli")
    with ThreadPoolExecutor() as pool:
        step = pool.submit(on, "a", "file_write", path=f"{home}/a.txt", content="a")
        [question] = until(server.service.approvals.open)
        assert not (home / "a.txt").exists()
        call("approval_answer", number=question["id"], answer="yes", via="cli")
        step.result()
    assert (home / "a.txt").exists()


def test_pictures_for_the_timeline_are_of_the_desktop_of_the_step(on, server, monkeypatch):
    on("a", "shell_run", command="true")
    taken = []
    monkeypatch.setattr(watch.Watch, "take_picture", lambda self, step: taken.append((self, step)))
    server.service.history._ask_picture(7, "a")
    server.service.history._ask_picture(8, "")
    server.service.history._ask_picture(9, "closed-already")
    assert [step for _, step in taken] == [7, 8] and taken[0][0] is not taken[1][0] is server.service.watch


def test_news_of_a_hidden_desktop_starts_no_automation(on, call, server, monkeypatch):
    started = []
    monkeypatch.setattr(server.service.actions, "_start_run", lambda name, given, asked=False: started.append(name))
    server.service.actions._automations["x"] = {"on": True, "trigger": {"kind": "event", "words": "came in"}}
    server.service.actions._news.listeners = [server.service.actions._event_happened]
    on("a", "desk_list")
    with desktop.on(server.service.desks.get("a")):
        server.service.actions._news.add("A letter came in", "notification")
    assert not started
    server.service.actions._news.add("A letter came in", "notification")
    assert started == ["x"]


def test_the_owner_stops_one_agent(on, call, home, server):
    for name in ("a", "b"):
        on(name, "job_start", command=f"sleep 1.5; touch {home}/{name}", user=USER)
    assert call("stop", via="cli", desk="a") == "The agent on a is stopped"
    for action in ("desk_list", "desk_use"):
        with pytest.raises(AgentdError, match="stopped"):
            on("a", action)
    with pytest.raises(AgentdError, match="stopped the agent on a"):
        call("desk_open", name="a")
    with pytest.raises(AgentdError, match="Only the owner"):
        call("resume", desk="a")
    until(lambda: (home / "b").exists())
    time.sleep(0.3)
    assert not (home / "a").exists()
    assert [s["name"] for s in server.service.actions._desk_states() if s["stopped"]] == ["a"]
    call("resume", via="cli", desk="a")
    call("desk_open", name="a")
    assert call("desk_close") == "Closed a"


# Teams


def test_a_team_works_at_once_and_reports(stand_in, call, tmp_path, server):
    command = script(tmp_path / "helper", 'echo "$AGENTD_DESK in $PWD"; sleep 1; echo "${1##*Your task: }"')
    started = time.monotonic()
    names = [m["desk"] for m in call("team_start", tasks=["count sheep", "count cows"], agent=command, folder="/")]
    assert names == ["agent-1", "agent-2"]
    first, second = call("team_wait", timeout=20)
    assert time.monotonic() - started < 1.9
    assert first["state"] == second["state"] == "done"
    assert (first["answer"], second["answer"]) == ("agent-1 in /\ncount sheep", "agent-2 in /\ncount cows")
    assert until(lambda: len(call("events", contains="is done")) == 2)
    assert call("desk_list") == [] and server.service.processes.stopped_desks == []
    assert not (tmp_path / "person/.local/share/zorvak-desks/agent-1").exists()


def test_each_of_a_team_knows_the_tasks_of_the_others(stand_in, call, tmp_path):
    call("team_start", tasks=["count sheep", "count cows"], agent=script(tmp_path / "helper", 'echo "$1"'))
    first, _ = call("team_wait", timeout=20)
    assert "one of 2 agents" in first["answer"] and "- agent-2: count cows" in first["answer"]
    assert "agent-1: count" not in first["answer"]


def test_a_team_member_that_fails_or_is_stopped(stand_in, call, tmp_path, server):
    command = script(tmp_path / "helper", 'case "$1" in *bad) echo no key >&2; exit 2;; *slow) sleep 60;; esac; echo fine')
    call("team_start", tasks=["bad", "slow", "good"], agent=command)
    until(lambda: [m["state"] for m in call("team_list")] == ["failed", "working", "done"])
    states = server.service.actions._desk_states()
    assert [(s["name"], s["task"]) for s in states] == [("agent-2", "slow")]
    call("stop", via="app", desk="agent-2")
    failed, stopped, _ = call("team_wait", timeout=10)
    assert "exit code 2" in failed["answer"] and "no key" in failed["answer"]
    assert stopped["state"] == "stopped"


def test_more_agents_than_fit_wait_for_their_turn(stand_in, call, tmp_path):
    command = script(tmp_path / "helper", "sleep 0.5; echo ok")
    call("team_start", tasks=["1", "2", "3"], agent=command, at_once=1)
    time.sleep(0.2)
    assert sorted(m["state"] for m in call("team_list")) == ["waiting", "waiting", "working"]
    assert len(call("team_wait", any_one=True, timeout=10)) == 3
    assert all(m["state"] == "done" for m in call("team_wait", timeout=10))
    with pytest.raises(AgentdError, match="not installed"):
        call("team_start", tasks=["1"], agent="no-such-agent")
    with pytest.raises(AgentdError, match="no agent named x"):
        call("team_wait", desks=["x"])


# With real desktops


def _let_in(folder: Path) -> None:
    """pytest's folders are closed to everyone else."""
    while folder not in (Path("/tmp"), Path("/")):
        folder.chmod(folder.stat().st_mode | 0o011)
        folder = folder.parent


@pytest.fixture
def config(config, request, tmp_path, monkeypatch):
    if "real" in request.fixturenames:
        monkeypatch.setenv("AGENTD_GROUP", request.getfixturevalue("account").pw_name)
        _let_in(tmp_path)
        return Config()
    return config


@pytest.fixture
def account(root):
    people = [a for a in pwd.getpwall() if 1000 <= a.pw_uid < 60000]
    if not (people and "AGENTD_TEST_SCREEN" in os.environ and "AGENTD_TEST_CGROUP" in os.environ
            and shutil.which("kwin_wayland")):  # fmt: skip
        pytest.skip("needs a person, AGENTD_TEST_SCREEN, AGENTD_TEST_CGROUP and KWin")
    return people[0]


@pytest.fixture
def real(account, config, tmp_path, monkeypatch, server):
    """Real hidden desktops, next to a desktop of the person's own; answers with how to look at that one."""
    python = os.environ["AGENTD_TEST_SCREEN"]
    session = str(SYSTEM / "usr/libexec/zorvak-desk")
    monkeypatch.setattr(desks, "SESSION", session)
    monkeypatch.setattr(screen, "HELPER", [python, "-m", "agentd.screen_helper"])
    monkeypatch.setattr(watch, "WATCHER", [python, "-m", "agentd.screen_watcher"])
    runtime = tmp_path / f"run/{account.pw_uid}"
    runtime.mkdir(parents=True)
    os.chown(runtime, account.pw_uid, account.pw_gid)
    runtime.chmod(0o700)
    monkeypatch.setattr(desktop, "RUNTIME_ROOT", runtime.parent)
    env = {"PATH": os.environ["PATH"], "HOME": account.pw_dir, "XDG_RUNTIME_DIR": str(runtime),
           "DBUS_SESSION_BUS_ADDRESS": f"unix:path={runtime}/bus"}  # fmt: skip
    own = subprocess.Popen([session, "1280", "800"], user=account.pw_uid, group=account.pw_gid, extra_groups=[], env=env,
                           start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)  # fmt: skip
    until(lambda: (runtime / "ready").exists())
    yield account
    for desk in server.service.desks.open():
        desk.close()
    os.killpg(own.pid, 9)
    own.wait()


def test_two_agents_type_at_once_on_real_desktops(real, call, tmp_path, server):
    files = {}
    for name in ("a", "b"):
        files[name] = tmp_path / f"{name}.txt"
        files[name].write_text("")
        os.chown(files[name], real.pw_uid, real.pw_gid)
    # The person works in a window too, on the desktop they see.
    (tmp_path / "own.txt").write_text("")
    os.chown(tmp_path / "own.txt", real.pw_uid, real.pw_gid)

    def on(desk, action, **args):
        [step] = send("batch", {"steps": [{"action": action, "args": args}], "desk": desk}, agent=desk or "me", via="mcp")
        assert "error" not in step, step
        return step["result"]

    call("app_open", app="kwrite", arguments=[str(tmp_path / "own.txt")])
    call("wait_for", kind="control", target="Save", timeout=20)
    before = call("screen_tree")
    for name in files:
        call("desk_open", name=name)
    call("desk_use")

    def work(name):
        on(name, "app_open", app="kwrite", arguments=[str(files[name])])
        assert on(name, "wait_for", kind="control", target="Save", timeout=20)["happened"]
        for line in range(5):
            on(name, "screen_type", text=f"{name} wrote line {line}. ")
        assert f"{name} wrote line 4" in on(name, "screen_tree")
        on(name, "screen_press", name="Save")
        until(lambda: files[name].read_text())
        on(name, "screen_click", x=640, y=400, button="right")
        return on(name, "screen_windows")

    with ThreadPoolExecutor() as pool:
        windows = dict(zip(files, pool.map(work, files), strict=True))
    for name, file in files.items():
        assert file.read_text().strip() == " ".join(f"{name} wrote line {n}." for n in range(5))
        assert file.name in windows[name] and "own.txt" not in windows[name]
    assert call("screen_tree") == before and (tmp_path / "own.txt").read_text() == ""
    until(lambda: on("a", "events", contains="Window opened"))
    assert not on("a", "events", contains="b.txt") and not call("events", contains="a.txt")
    memory = {d["desk"]: d["memory_mb"] for d in call("desk_list")}
    assert all(30 < mb < 600 for mb in memory.values()), memory
    print("memory of each, with an editor:", memory)


def test_a_notification_on_a_hidden_desktop_is_news_there(real, call):
    call("desk_open", name="a")
    time.sleep(1.5)
    call("app_open", app="gdbus", arguments=[
        "call", "--session", "--dest=org.freedesktop.Notifications", "--object-path=/org/freedesktop/Notifications",
        "--method=org.freedesktop.Notifications.Notify", "app", "0", "", "Work is ready", "Look at it", "[]", "{}", "5000",
    ])  # fmt: skip
    until(lambda: call("events", contains="Work is ready"))
    call("desk_use")
    assert not call("events", contains="Work is ready")


def test_a_real_team_member_works_on_its_own_desktop(real, call, tmp_path):
    python = f"{sys.executable} -m agentd.cli"
    command = script(tmp_path / "helper", f"""export PYTHONPATH={SOURCE} AGENTD_SOCKET={tmp_path}/s
        {python} app open kwrite && {python} wait-for control "New File" --timeout 20 > /dev/null
        {python} screen windows
        # An agent may forget its environment, as Codex does for its MCP server.
        env -u AGENTD_DESK {python} desk list --json""")
    call("team_start", tasks=["look", "look"], agent=command)
    for member in call("team_wait", timeout=40):
        assert member["state"] == "done", member
        assert member["answer"].count("kwrite (1 windows)") == 1
        assert "you_are_here" in member["answer"]


@pytest.mark.skipif(not shutil.which("zorvak-browser"), reason="needs the ZorvakOS browser")
def test_browsers_on_two_real_desktops_do_not_meet(real, call, tmp_path):
    (tmp_path / "shop.html").write_text("<title>Shop</title><button onclick=\"document.title='Sold'\">Buy</button>")
    for name in ("a", "b"):
        call("desk_open", name=name)
    call("desk_use")

    def shop(name):
        steps = [{"action": "browser_open", "args": {"url": str(tmp_path / "shop.html")}},
                 *([{"action": "browser_press", "args": {"name": "Buy"}}] if name == "a" else []),
                 {"action": "browser_tabs"}]  # fmt: skip
        return call("batch", steps=steps, desk=name)[-1]["result"]

    with ThreadPoolExecutor() as pool:
        first, second = pool.map(shop, ("a", "b"))
    assert [t["title"] for t in first] == ["Sold"] and [t["title"] for t in second] == ["Shop"]
    assert call("browser_tabs") == []


def test_a_hidden_browser_starts_with_a_copy_of_the_persons(tmp_path, monkeypatch):
    usual = tmp_path / ".local/share/zorvak-browser"
    for file in ("Default/Cookies", "Default/Cache/big", "Default/Sessions/Tabs_1"):
        (usual / file).parent.mkdir(parents=True, exist_ok=True)
        (usual / file).write_text(file)
    (usual / "SingletonLock").symlink_to("somewhere-1")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("ZORVAK_BROWSER_PROFILE", str(tmp_path / "desk/browser"))
    copy = browser_host.profile()
    assert sorted(str(p.relative_to(copy)) for p in copy.rglob("*") if not p.is_dir()) == ["Default/Cookies"]
    (copy / "Default/Cookies").write_text("changed")
    browser_host.profile()
    assert (copy / "Default/Cookies").read_text() == "changed" and (usual / "Default/Cookies").read_text() != "changed"
