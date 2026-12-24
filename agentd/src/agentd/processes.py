"""Running commands for agents, and stopping all of them at once.

Everything an agent starts lives in one cgroup. Children cannot leave it by
forking or detaching, so killing the cgroup reaches all of them. A root process
can still move itself out: this is a stop button, not a sandbox.
"""

import contextlib
import os
import pwd
import signal
import subprocess
import threading
from pathlib import Path

from .config import Config


CGROUPS = Path("/sys/fs/cgroup")


class Stopped(RuntimeError):
    def __init__(self):
        super().__init__("Agents are stopped. The owner can run 'aictl resume' to let them continue.")


def _group_of(pid: int) -> Path:
    return CGROUPS / Path(f"/proc/{pid}/cgroup").read_text().rpartition("::")[2].strip().lstrip("/")


class Processes:
    def __init__(self, config: Config):
        self.group = config.cgroup / "agents"
        self._flag = config.state / "stopped"
        self._children: set[subprocess.Popen] = set()
        self._lock = threading.Lock()
        try:
            self.group.mkdir(exist_ok=True)
            self.has_cgroup = (self.group / "cgroup.kill").exists()
        except OSError:
            self.has_cgroup = False

    @property
    def stopped(self) -> bool:
        return self._flag.exists()

    def adopt(self, pid: int) -> None:
        if not self.has_cgroup:
            raise RuntimeError("This system has no agent cgroup, so a running process cannot be added")
        (self.group / "cgroup.procs").write_text(str(pid))

    def borrow(self, pid: int) -> Path | None:
        """Put a program of the person under the stop button for a while; give_back takes what this returns."""
        if not self.has_cgroup or self.contains(pid):
            return None
        former = _group_of(pid)
        self.adopt(pid)
        return former

    @staticmethod
    def give_back(pid: int, former: Path) -> None:
        """Take a program out again. systemd removes a group that became empty, so its parent's is the second choice."""
        with contextlib.suppress(OSError):  # it ended
            try:
                (former / "cgroup.procs").write_text(str(pid))
            except OSError:
                parent = Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[1]
                (_group_of(int(parent)) / "cgroup.procs").write_text(str(pid))

    def contains(self, pid: int) -> bool:
        if not self.has_cgroup:
            return False
        try:
            return str(pid) in (self.group / "cgroup.procs").read_text().split()
        except OSError:
            return False

    @staticmethod
    def above(pid: int) -> list[int]:
        """The programs that started this one, nearest first."""
        found = []
        with contextlib.suppress(OSError, ValueError):
            while pid > 1:
                pid = int(Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[1])
                found.append(pid)
        return found

    def start(self, command: list[str], user: str | None = None, env: dict | None = None,
              cwd: str | None = None, **popen) -> subprocess.Popen:  # fmt: skip
        account = pwd.getpwnam(user) if user else pwd.getpwuid(os.getuid())
        full_env = {
            "PATH": "/usr/local/bin:/usr/bin:/usr/local/sbin:/usr/sbin",
            "LANG": os.environ.get("LANG", "C.UTF-8"),
            "HOME": account.pw_dir,
            "USER": account.pw_name,
            "LOGNAME": account.pw_name,
            "SHELL": account.pw_shell,
            **(env or {}),
        }
        identity = {}
        if account.pw_uid != os.getuid():
            identity = {
                "user": account.pw_uid,
                "group": account.pw_gid,
                "extra_groups": os.getgrouplist(account.pw_name, account.pw_gid),
            }
        if self.has_cgroup:
            # The shell joins the cgroup before it becomes the command, so
            # nothing the command starts can be missed. The file is opened as
            # root here, because the command may run as someone else. agentd's
            # protection from running out of memory is not for its children.
            join = os.open(self.group / "cgroup.procs", os.O_WRONLY)
            script = f'echo 0 >&{join}; exec {join}>&-; echo 0 > /proc/self/oom_score_adj; exec "$@"'
            command = ["/bin/bash", "-c", script, "sh", *command]
            popen["pass_fds"] = (*popen.get("pass_fds", ()), join)
        try:
            # Hold the lock so a stop cannot fall between the check and the start.
            with self._lock:
                if self.stopped:
                    raise Stopped
                child = subprocess.Popen(
                    command, env=full_env, cwd=cwd or account.pw_dir,
                    start_new_session=True, **identity, **popen,
                )  # fmt: skip
                self._children.add(child)
        finally:
            if self.has_cgroup:
                os.close(join)
        threading.Thread(target=self._reap, args=(child,), daemon=True).start()
        return child

    def _reap(self, child: subprocess.Popen) -> None:
        child.wait()
        with self._lock:
            self._children.discard(child)

    def run(self, command: list[str], timeout: float = 120, stdin: str | None = None, **options) -> dict:
        child = self.start(
            command, stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, **options,
        )  # fmt: skip
        timed_out = False
        try:
            out, err = child.communicate(stdin.encode() if stdin is not None else None, timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            self.end(child)
            try:
                out, err = child.communicate(timeout=2)
            except subprocess.TimeoutExpired as late:  # a detached child holds the pipes
                out, err = late.stdout or b"", late.stderr or b""
        if self.stopped:
            raise Stopped
        return {
            "exit_code": child.returncode,
            "stdout": out.decode("utf-8", "replace"),
            "stderr": err.decode("utf-8", "replace"),
            "timed_out": timed_out,
        }

    @staticmethod
    def end(child: subprocess.Popen) -> None:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(child.pid, signal.SIGKILL)

    def stop_all(self) -> None:
        with self._lock:
            self._flag.touch()
            children = list(self._children)
        if self.has_cgroup:
            (self.group / "cgroup.kill").write_text("1")
        for child in children:
            self.end(child)

    def resume(self) -> None:
        self._flag.unlink(missing_ok=True)

