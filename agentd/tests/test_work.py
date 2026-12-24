import getpass
import os
import socket
import threading
import time

import pytest

from agentd.client import AgentdError

USER = getpass.getuser()


def later(seconds, function):
    threading.Timer(seconds, function).start()


def test_batch_runs_in_order_and_stops_at_a_failure(call, home):
    steps = [
        {"action": "file_write", "args": {"path": f"{home}/a", "content": "1"}},
        {"action": "file_edit", "args": {"path": f"{home}/a", "old": "1", "new": "2"}},
        {"action": "file_read", "args": {"path": f"{home}/none"}},
        {"action": "file_delete", "args": {"path": f"{home}/a"}},
    ]
    done = call("batch", steps=steps)
    assert ["error" in d for d in done] == [False, False, True] and (home / "a").read_text() == "2"
    call("undo", steps=2)
    assert not (home / "a").exists()


def test_batch_can_run_side_by_side(call):
    started = time.monotonic()
    steps = [{"action": "shell_run", "args": {"command": f"sleep 1; echo {n}", "user": USER}} for n in range(5)]
    done = call("batch", steps=steps, parallel=True)
    assert [d["result"]["stdout"] for d in done] == [f"{n}\n" for n in range(5)]
    assert time.monotonic() - started < 4


def test_batch_gives_no_extra_rights(call):
    with pytest.raises(AgentdError, match="cannot hold"):
        call("batch", steps=[{"action": "batch"}])
    done = call("batch", steps=[{"action": "stop"}, {"action": "resume"}, {"action": "status"}], stop_on_error=False)
    assert "Only the owner" in done[1]["error"] and done[2]["result"]["agents_stopped"]


def test_find_actions(call):
    assert call("find_actions", query="firewall").startswith("network_firewall(port: str")
    assert "undo: " in call("find_actions")


def test_wait_for_files_ports_jobs_and_commands(call, home):
    later(0.5, (home / "f").touch)
    assert call("wait_for", kind="file", target=f"{home}/f")["happened"]
    with socket.create_server(("127.0.0.1", 0)) as server:
        port = server.getsockname()[1]
        assert call("wait_for", kind="port", target=f"127.0.0.1:{port}")["happened"]
    assert not call("wait_for", kind="port", target=f"127.0.0.1:{port}", timeout=0.3)["happened"]
    job = call("job_start", command="echo one; sleep 1; echo two; exit 3", user=USER)["job"]
    assert call("job_output", job=job)["exit_code"] is None
    assert call("wait_for", kind="job", target=str(job))["seconds"] < 3
    result = call("job_output", job=job)
    assert (result["output"], result["exit_code"]) == ("one\ntwo\n", 3)
    assert call("job_output", job=job, offset=result["next_offset"])["output"] == ""
    assert call("wait_for", kind="command", target=f"test -e {home}/f")["happened"]


def test_stop_ends_a_wait(call):
    later(0.5, lambda: call("stop", via="cli"))
    with pytest.raises(AgentdError, match="stopped"):
        call("wait_for", kind="file", target="/nonexistent", timeout=20)


def test_job_stop(call):
    job = call("job_start", command="sleep 60 & sleep 60", user=USER)["job"]
    call("job_stop", job=job)
    assert call("wait_for", kind="job", target=str(job), timeout=5)["happened"]


def test_terminal_keeps_its_state(call, home):
    run = lambda **args: call("shell_session", name="t", user=USER, **args)  # noqa: E731
    assert run(command=f"cd {home}; X=5")["exit_code"] == 0
    assert run(command="pwd; echo $X; false") == {"output": f"{home}\n5\n", "exit_code": 1, "still_running": False}
    assert run(command="cat <<'A'\nit's\nA\necho \"$X\"")["output"] == "it's\n5\n"
    long = "x" * 9000
    assert run(command=f"echo {long}")["output"] == f"{long}\n"


def test_terminal_with_a_program_that_asks(call):
    run = lambda **args: call("shell_session", name="q", user=USER, **args)  # noqa: E731
    asked = run(command="read -p 'name? ' n; echo hi $n", timeout=1)
    assert asked["still_running"] and "name?" in asked["output"]
    with pytest.raises(AgentdError, match="still running"):
        run(command="true")
    assert run(input="Ann\n")["output"] == "hi Ann\n"
    assert run(command="sleep 60", timeout=0.5)["still_running"]
    assert run(input="\x03", timeout=5)["exit_code"] == 130
    assert run(command="exit 0")["still_running"] is False
    assert run(command="echo new")["output"] == "new\n"
    call("shell_close", name="q")


def test_terminal_as_another_user(call, root):
    assert call("shell_session", name="n", command="id -un", user="nobody", cwd="/")["output"] == "nobody\n"


def test_long_output_is_shortened_and_kept(call):
    result = call("shell_run", command="seq 100000", user=USER)["stdout"]
    assert len(result) < 21_000 and result.startswith("1\n2\n") and result.endswith("100000\n")
    file = result.partition("all of it is in ")[2].partition(" ")[0]
    assert os.path.getsize(file) == 588895


def test_file_edit_needs_one_match(call, home):
    (home / "e").write_text("a b a")
    with pytest.raises(AgentdError, match="appears 2 times"):
        call("file_edit", path=f"{home}/e", old="a", new="c")
    call("file_edit", path=f"{home}/e", old="a", new="c", every=True)
    assert (home / "e").read_text() == "c b c"


def test_forks_keep_one_and_undo(call, home):
    folder = home / "project"
    folder.mkdir()
    (folder / "f").write_text("old")
    first, second = call("fork_create", path=str(folder), count=2)
    call("file_write", path=f"{first}/f", content="one")
    call("file_write", path=f"{second}/f", content="two")
    assert (folder / "f").read_text() == "old"
    call("fork_keep", fork=second)
    assert (folder / "f").read_text() == "two" and [p.name for p in home.iterdir() if "fork" in p.name] == []
    call("undo")
    assert (folder / "f").read_text() == "old"
    with pytest.raises(AgentdError, match="not a copy"):
        call("fork_discard", fork=str(folder))


def test_overview_answers_even_without_a_desktop(call):
    seen = call("overview")
    assert seen["kernel"] and "unknown" in str(seen["windows"])
