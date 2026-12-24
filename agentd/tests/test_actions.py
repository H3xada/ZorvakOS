import os
import subprocess
import threading
import time
from pathlib import Path

import pytest

from agentd import processes
from agentd.client import AgentdError

from .conftest import needs_btrfs

USER = "root" if os.getuid() == 0 else __import__("getpass").getuser()


def test_shell_reports_output_and_exit_code(call):
    result = call("shell_run", command="echo out; echo err >&2; exit 3", user=USER)
    assert (result["stdout"], result["stderr"], result["exit_code"]) == ("out\n", "err\n", 3)


def test_shell_passes_stdin_and_folder(call, home):
    result = call("shell_run", command="pwd; cat", user=USER, cwd=str(home), stdin="hello")
    assert result["stdout"] == f"{home}\nhello"


def test_shell_timeout_also_ends_children(call, home):
    started = time.monotonic()
    result = call("shell_run", command=f"(sleep 3; touch {home}/late) & sleep 30", user=USER, timeout=0.5)
    assert result["timed_out"] and time.monotonic() - started < 3
    time.sleep(3)
    assert not (home / "late").exists()


def test_shell_can_run_as_another_user(call, root):
    assert call("shell_run", command="id -un", user="nobody", cwd="/")["stdout"] == "nobody\n"


def test_new_files_belong_to_the_folder_owner(call, home, root):
    os.chown(home, 1234, 1234)
    call("file_write", path=f"{home}/a/b/new.txt", content="x")
    for path in ("a", "a/b", "a/b/new.txt"):
        assert (home / path).stat().st_uid == 1234


def test_write_keeps_mode_and_undo_brings_back_the_old_text(call, home):
    file = home / "f.sh"
    file.write_text("old")
    file.chmod(0o750)
    call("file_write", path=str(file), content="new")
    assert file.read_text() == "new" and file.stat().st_mode & 0o777 == 0o750
    call("undo")
    assert file.read_text() == "old" and file.stat().st_mode & 0o777 == 0o750


def test_undo_goes_back_through_several_file_actions(call, home):
    folder = home / "docs"
    call("file_write", path=f"{folder}/a.txt", content="1")
    call("file_move", source=f"{folder}/a.txt", target=f"{folder}/b.txt")
    call("file_delete", path=str(folder))
    assert not folder.exists()
    call("undo")
    assert (folder / "b.txt").read_text() == "1"
    call("undo", steps=2)
    assert not (folder / "a.txt").exists() and not (folder / "b.txt").exists()
    with pytest.raises(AgentdError, match="nothing to undo"):
        call("undo")


def test_move_refuses_to_overwrite(call, home):
    (home / "a").write_text("a")
    (home / "b").write_text("b")
    with pytest.raises(AgentdError, match="already exists"):
        call("file_move", source=f"{home}/a", target=f"{home}/b")
    assert (home / "b").read_text() == "b"


def test_file_read_handles_ranges_and_binary(call, home):
    (home / "t").write_text("0123456789")
    (home / "b").write_bytes(b"\xff\x00")
    assert call("file_read", path=f"{home}/t", offset=2, limit=3)["text"] == "234"
    assert call("file_read", path=f"{home}/b")["base64"] == "/wA="


def test_file_search_by_name_and_text(call, home):
    (home / "one.txt").write_text("needle")
    (home / "two.txt").write_text("hay")
    assert call("file_search", path=str(home), name="*.txt", contains="needle") == [f"{home}/one.txt:1:needle"]
    assert call("file_search", path=str(home), name="t*.txt") == [f"{home}/two.txt"]
    assert call("file_search", path=str(home), contains="absent") == []


@pytest.mark.parametrize("path", ["/", "/etc/", "/var/home", "relative.txt"])
def test_broad_or_relative_paths_are_refused(call, path):
    with pytest.raises(AgentdError):
        call("file_delete", path=path)


def test_undo_of_a_command_restores_etc(call, config):
    call("shell_run", command=f"echo changed > {config.etc}/hosts; touch {config.etc}/extra", user=USER)
    call("undo")
    assert (config.etc / "hosts").read_text() == "original"
    assert not (config.etc / "extra").exists()


def test_same_size_change_in_the_same_second_is_still_restored(call, config):
    before = (config.etc / "hosts").stat()
    call("shell_run", command=f"printf ORIGINAL > {config.etc}/hosts", user=USER)
    os.utime(config.etc / "hosts", ns=(before.st_atime_ns, before.st_mtime_ns))
    call("undo")
    assert (config.etc / "hosts").read_text() == "original"


@needs_btrfs
def test_undo_of_a_command_restores_home_and_can_be_reversed(call, home):
    (home / "keep.txt").write_text("keep")
    call("shell_run", command=f"rm {home}/keep.txt; touch {home}/junk", user=USER)
    call("undo")
    assert (home / "keep.txt").read_text() == "keep" and not (home / "junk").exists()
    safety = next(p for p in call("restore_points") if p["safety"])
    call("restore", action_id=safety["id"])
    assert not (home / "keep.txt").exists() and (home / "junk").exists()


@needs_btrfs
def test_old_restore_points_are_removed(call, home, server):
    server.service.actions._config.keep_checkpoints = 3
    for _ in range(5):
        call("shell_run", command="true", user=USER)
    assert len(call("restore_points")) == 3
    assert len(list((home / ".agentd-snapshots").iterdir())) == 3


def test_log_records_success_failure_and_hides_secrets(call, home):
    call("file_write", path=f"{home}/x", content="y" * 2000)
    call("shell_run", command="cat", user=USER, stdin="s3cret")
    with pytest.raises(AgentdError):
        call("file_read", path=f"{home}/missing")
    failed, shell, written = call("log")[1:4]
    assert failed["event"] == "failed" and "missing" in failed["error"]
    assert shell["event"] == "done" and shell["args"]["stdin"] == "***"
    assert written["agent"] == "test" and len(written["args"]["content"]) < 600


def test_wrong_requests_get_an_error(call):
    with pytest.raises(AgentdError, match="Unknown action"):
        call("_checkpoint", label="x")
    with pytest.raises(AgentdError, match="unexpected"):
        call("file_list", path="/", nonsense=1)


def _stop_during(call, command):
    outcome = {}

    def work():
        try:
            outcome["result"] = call("shell_run", command=command, user=USER)
        except AgentdError as error:
            outcome["error"] = str(error)

    thread = threading.Thread(target=work)
    thread.start()
    time.sleep(1)
    call("stop", via="cli")
    thread.join(5)
    assert not thread.is_alive()
    return outcome


def test_stop_ends_work_and_blocks_agents_until_the_owner_resumes(call, home):
    assert "stopped" in _stop_during(call, "sleep 60")["error"]
    with pytest.raises(AgentdError, match="stopped"):
        call("file_list", path=str(home))
    with pytest.raises(AgentdError, match="Only the owner"):
        call("resume")
    assert call("status")["agents_stopped"]
    call("resume", via="cli")
    call("file_list", path=str(home))


def test_owner_can_undo_while_agents_are_stopped(call, home):
    call("file_write", path=f"{home}/x", content="y")
    call("stop", via="cli")
    with pytest.raises(AgentdError, match="stopped"):
        call("undo")
    call("undo", via="cli")
    assert not (home / "x").exists()


@pytest.mark.skipif("AGENTD_TEST_CGROUP" not in os.environ, reason="needs AGENTD_TEST_CGROUP")
def test_stop_reaches_detached_children_and_adopted_agents(call, home, server):
    agent = subprocess.Popen(["sleep", "60"])
    server.service.processes.adopt(agent.pid)
    _stop_during(call, f"setsid -f sh -c 'sleep 3; touch {home}/escaped'; sleep 60")
    assert agent.wait(5) == -9
    time.sleep(3)
    assert not (home / "escaped").exists()


@pytest.mark.skipif("AGENTD_TEST_CGROUP" not in os.environ, reason="needs AGENTD_TEST_CGROUP")
def test_a_persons_program_is_given_back_after_an_agent_used_it(server, config, monkeypatch):
    own = Path("/proc/self/cgroup").read_text().rpartition("::")[2].strip().lstrip("/")
    monkeypatch.setattr(processes, "CGROUPS", next(r for r in config.cgroup.parents if (r / own / "cgroup.procs").exists()
                                                   and not (r.parent / "cgroup.procs").exists()))  # fmt: skip
    persons = config.cgroup / "scope"
    persons.mkdir()
    shell = subprocess.Popen(["sleep", "60"])
    (persons / "cgroup.procs").write_text(str(shell.pid))
    agents = server.service.processes
    former = agents.borrow(shell.pid)
    assert former == persons and agents.contains(shell.pid)
    persons.rmdir()  # as systemd does with one that became empty
    agents.give_back(shell.pid, former)
    assert not agents.contains(shell.pid)
    agents.stop_all()
    assert shell.poll() is None
    shell.kill()
    shell.wait()
