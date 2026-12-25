import os
import shutil
import subprocess
import threading
from pathlib import Path

import pytest

from agentd.client import call as send
from agentd.config import Config
from agentd.daemon import Server


@pytest.fixture
def home(tmp_path):
    """A plain folder, or a Btrfs subvolume when AGENTD_TEST_BTRFS names a Btrfs folder."""
    btrfs = os.environ.get("AGENTD_TEST_BTRFS")
    if not btrfs:
        folder = tmp_path / "home"
        folder.mkdir()
        yield folder
        return
    folder = Path(btrfs) / tmp_path.name
    subprocess.run(["btrfs", "subvolume", "create", str(folder)], check=True, capture_output=True)
    yield folder
    for snapshot in (folder / ".agentd-snapshots").glob("*"):
        subprocess.run(["btrfs", "subvolume", "delete", str(snapshot)], check=True, capture_output=True)
    subprocess.run(["btrfs", "subvolume", "delete", str(folder)], check=True, capture_output=True)


@pytest.fixture
def config(tmp_path, home, monkeypatch):
    """AGENTD_TEST_CGROUP names a cgroup v2 folder to test the stop button for real."""
    cgroup = Path(os.environ.get("AGENTD_TEST_CGROUP", tmp_path / "no-cgroup")) / tmp_path.name
    if "AGENTD_TEST_CGROUP" in os.environ:
        cgroup.mkdir()
    etc = tmp_path / "etc"
    etc.mkdir()
    (etc / "hosts").write_text("original")
    values = {"SOCKET": tmp_path / "s", "STATE": tmp_path / "state", "HOME": home, "ETC": etc,
              "CGROUP": cgroup, "GROUP": "root", "SKILLS": tmp_path / "skills"}  # fmt: skip
    for name, value in values.items():
        monkeypatch.setenv(f"AGENTD_{name}", str(value))
    yield Config()
    if (cgroup / "agents").is_dir():
        (cgroup / "agents").rmdir()
    if cgroup.is_dir():
        cgroup.rmdir()


@pytest.fixture
def server(config):
    with Server(config) as server:
        # The tests are the owner and the agent in one program, which would make the owner an agent.
        server.service._remember_agent = lambda pid: None
        threading.Thread(target=server.serve_forever, daemon=True).start()
        yield server
        server.service.processes.stop_all()
        server.shutdown()
        server.service.history._writers.close()


@pytest.fixture
def call(server):
    def run(action, via="mcp", **args):
        return send(action, args, agent="test", via=via)

    return run


@pytest.fixture
def root():
    if os.getuid() != 0:
        pytest.skip("needs root")


needs_btrfs = pytest.mark.skipif(
    not (os.environ.get("AGENTD_TEST_BTRFS") and shutil.which("btrfs")), reason="needs AGENTD_TEST_BTRFS"
)
