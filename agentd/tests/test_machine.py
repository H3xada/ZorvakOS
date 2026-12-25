"""The system tools are stand-ins here that write down how they were called.

The real ones run in the booted system: see tests/boot.
"""

import json

import pytest

from agentd import machine
from agentd.client import AgentdError

TOOLS = {
    "rpm-ostree": """case "$1 $2" in
        "status --json") echo '{"deployments": [{"booted": true, "requested-packages": ["htop"]}]}';;
        "kargs ") echo "quiet rhgb";;
        *) echo "rpm-ostree $*" >> "$CALLS";; esac""",
    "sysctl": 'if [ "$1" = -n ]; then cat "$VALUE"; else echo "${2#*=}" > "$VALUE"; fi',
    "systemctl": 'echo "systemctl $*" >> "$CALLS"',
    "systemd-analyze": '[ "$2" != nonsense ]',
    "firewall-cmd": """echo "firewall-cmd $*" >> "$CALLS"
        case "$*" in
            *--permanent*) ;;
            *--query-port*) [ -e "$CALLS.open" ] ;;
            *--add-port*) touch "$CALLS.open" ;;
            *) rm "$CALLS.open" ;;
        esac""",
}


@pytest.fixture
def calls(tmp_path, monkeypatch):
    folder = tmp_path / "bin"
    folder.mkdir()
    for name, script in TOOLS.items():
        (folder / name).write_text(f"#!/bin/sh\n{script}\n")
        (folder / name).chmod(0o755)
    (tmp_path / "value").write_text("60\n")
    (tmp_path / "units").mkdir()
    monkeypatch.setenv("PATH", f"{folder}:/usr/bin:/usr/sbin:/bin")
    monkeypatch.setenv("CALLS", str(tmp_path / "calls"))
    monkeypatch.setenv("VALUE", str(tmp_path / "value"))
    monkeypatch.setattr(machine, "SYSCTL_FILE", tmp_path / "sysctl.conf")
    monkeypatch.setattr(machine, "UNITS", tmp_path / "units")

    def read():
        file = tmp_path / "calls"
        lines = file.read_text().splitlines() if file.exists() else []
        file.unlink(missing_ok=True)
        return lines

    return read


def test_boot_arguments_change_only_what_differs_and_undo(call, calls):
    call("boot_arguments", add="quiet nosmt=force", remove="rhgb absent")
    assert calls() == ["rpm-ostree kargs --append-if-missing=nosmt=force --delete-if-present=rhgb"]
    assert call("boot_arguments", add="quiet") == "Nothing to change"


def test_packages(call, calls):
    call("package_install", names="ncdu strace")
    call("undo")
    # The stand-in only knows htop as added, so ncdu counts as part of the system.
    assert calls() == ["rpm-ostree install --idempotent --apply-live --assumeyes ncdu strace",
                       "rpm-ostree override remove ncdu strace"]  # fmt: skip
    call("package_remove", names="htop")
    call("undo")
    assert calls() == ["rpm-ostree uninstall htop",
                       "rpm-ostree install --idempotent --apply-live --assumeyes htop"]  # fmt: skip
    with pytest.raises(AgentdError, match="separately"):
        call("package_remove", names="htop bash")
    with pytest.raises(AgentdError, match="not a valid package"):
        call("package_install", names="--unsafe")


def test_kernel_setting_is_kept_and_undone(call, calls, tmp_path):
    call("kernel_setting_set", name="vm.swappiness", value="10")
    assert (tmp_path / "sysctl.conf").read_text() == "vm.swappiness = 10\n"
    call("undo")
    assert (tmp_path / "value").read_text() == "60\n"
    assert (tmp_path / "sysctl.conf").read_text() == "vm.swappiness = 60\n"


def test_services(call, calls, tmp_path):
    call("service_create", name="hello", command='echo "$HOME" 100%\necho done')
    unit = (tmp_path / "units/hello.service").read_text()
    assert r'ExecStart=/bin/bash -c "echo \"$$HOME\" 100%%\necho done"' in unit
    assert calls()[-1] == "systemctl enable --now hello.service"
    call("service_delete", name="hello")
    call("undo")
    assert (tmp_path / "units/hello.service").read_text() == unit
    with pytest.raises(AgentdError):
        call("service_create", name="timed", command="true", schedule="nonsense")
    call("service_create", name="timed", command="true", schedule="daily")
    assert calls()[-1] == "systemctl enable --now timed.timer"
    call("undo")
    assert not list((tmp_path / "units").glob("timed*"))


def test_firewall(call, calls):
    call("network_firewall", port="8080/tcp", operation="open")
    call("undo")
    assert [c for c in calls() if "permanent" in c] == ["firewall-cmd --permanent --add-port=8080/tcp",
                                                       "firewall-cmd --permanent --remove-port=8080/tcp"]  # fmt: skip


def test_disk_format_refuses_what_is_not_a_free_disk(call, home):
    (home / "file").touch()
    with pytest.raises(AgentdError, match="not a disk"):
        call("disk_format", device=f"{home}/file", format="ext4")


def test_reading_actions(call):
    assert "PID" in call("process_list", count=3)
    assert all({"name", "admin"} <= set(u) for u in call("user_list"))
    json.dumps(call("disk_list"))
