"""Actions that let an agent finish in fewer steps.

An agent spends most of its time waiting for its AI model between steps. So
these do many things in one step, wait inside the system instead of asking
again and again, and answer with what changed.
"""

import contextvars
import inspect
import re
import shutil
import socket
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Literal

from .base import ActionError, Base, PerDesktop, system
from .desktop import current_desk, on
from .hiding import redact
from .processes import Stopped
from .shell_session import ShellSession

FORK = re.compile(r"\.(.+)\.fork\d+-\d+")


class WorkActions(Base):
    # Each hidden desktop has its own, because agents that work side by side choose the same names.
    _sessions: dict[str, ShellSession] = PerDesktop(lambda _: {})
    _session_lock = PerDesktop(lambda _: threading.Lock())

    def __init__(self, *args):
        super().__init__(*args)
        self._jobs: dict[int, dict] = {}
        self._run_step = None  # set by the service: carries out one logged action

    def batch(self, steps: list[dict], parallel: bool = False, stop_on_error: bool = True, desk: str = "") -> list[dict]:
        """Do many actions in one call. This is the fastest way to work.

        Each step is {"action": NAME, "args": {...}} and can be any action,
        also one that is not in your list of tools; find_actions names them.
        Steps run in order and end at the first failure, or all at once when
        parallel is true. Put a wait_for step where something needs time.
        With desk they happen on that hidden desktop, see desk_open.
        """
        for step in steps:
            if not isinstance(step.get("action"), str) or step["action"] == "batch":
                raise ActionError('Each step needs an "action" by name, and a batch cannot hold a batch')
        own, caller = self._id, self._current.caller
        where = {**caller, "named_desk": desk} if desk else caller

        def run(step: dict) -> dict:
            self._current.caller = caller
            started = time.monotonic()
            reply = self._run_step(step["action"], step.get("args") or {}, where)
            self._current.id, self._current.caller = own, caller
            outcome = {"result": reply["result"]} if reply["ok"] else {"error": reply["error"]}
            return {"action": step["action"], "id": reply["id"], **outcome,
                    "seconds": round(time.monotonic() - started, 2)}  # fmt: skip

        if parallel:
            with ThreadPoolExecutor(min(len(steps), 16) or 1) as pool:
                return list(pool.map(run, steps))
        done = []
        for step in steps:
            done.append(run(step))
            if "error" in done[-1] and stop_on_error:
                break
        return done

    def find_actions(self, query: str = "") -> str:
        """Find what this computer can do by words such as "firewall" or "user password". Empty lists all.

        Use what you find through batch.
        """
        from .actions import all_actions

        actions = all_actions()
        words = query.lower().split()
        if not words:
            return "\n".join(f"{n}: {inspect.getdoc(f).splitlines()[0]}" for n, f in actions.items())

        def score(name: str) -> int:
            text = inspect.getdoc(actions[name]).lower()
            return sum(3 * (word in name) + (word in text) for word in words)

        best = sorted((n for n in actions if score(n)), key=score, reverse=True)[:8]
        return "\n\n".join(f"{n}{_signature(actions[n])}\n{inspect.getdoc(actions[n])}" for n in best) or "Nothing found"

    def wait_for(self, kind: Literal["file", "file_gone", "port", "process_end", "service", "log", "job", "command",
                                     "control", "control_gone", "event"],
                 target: str, timeout: float = 60, app_name: str = "") -> dict:  # fmt: skip
        """Wait until something happens, and answer as soon as it does.

        The target is a path; a port or host:port that accepts connections; a
        process number; a service that is running; text that newly appears in
        the system log; a job number; a command that succeeds; the name of a
        control on the screen, such as a button, that appears or goes away; or
        words of an event, such as a window title or a notification.
        """
        started = time.monotonic()
        since, last_event = f"@{time.time():.6f}", self._news.last
        checks = {
            "file": lambda: self._path(target).exists(),
            "file_gone": lambda: not self._path(target).exists(),
            "port": lambda: _accepts(target),
            "process_end": lambda: not _alive(int(target)),
            "service": lambda: subprocess.run(["systemctl", "is-active", "-q", "--", target]).returncode == 0,
            "log": lambda: subprocess.run(
                ["journalctl", "-q", "-n1", f"--since={since}", f"--grep={re.escape(target)}"], capture_output=True
            ).stdout != b"",
            "job": lambda: self._job(int(target))["process"].poll() is not None,
            "command": lambda: self._processes.run(["/bin/bash", "-c", target], timeout=30)["exit_code"] == 0,
            "control": lambda: bool(self.screen_find(target, app_name)),
            "control_gone": lambda: not self.screen_find(target, app_name),
            "event": lambda: any(target.lower() in e["text"].lower() for e in self._news.after(last_event)),
        }  # fmt: skip
        pause = 0.05 if kind in ("file", "file_gone", "port", "process_end", "job", "event") else 0.25
        while True:
            if self._processes.stopped:
                raise Stopped
            happened = checks[kind]()
            waited = time.monotonic() - started
            if happened or waited >= timeout:
                return {"happened": happened, "seconds": round(waited, 2)}
            time.sleep(pause)

    def events(self, count: int = 50, contains: str = "") -> list[dict]:
        """List what happened on this computer, latest last: windows, messages in them, notifications, crashes,
        failed services, errors and finished jobs. What is new also comes with every answer.
        """
        found = [e for e in self._news.after(0) if contains.lower() in e["text"].lower()]
        return found[-count:] if count > 0 else []

    def overview(self) -> dict:
        """See the whole computer in one call: system, what to remember about the person, disks, memory, network, problems, windows."""
        memory = dict(re.findall(r"(\w+):\s+(\d+) kB", Path("/proc/meminfo").read_text()))
        person, by_agent = self._memory_person(), self._memory_by_agent()
        questions = {
            "shared_memory": lambda: self._memory_overview(person, by_agent),
            "system": lambda: dict(
                re.findall(r'^(PRETTY_NAME|VERSION_ID|BUILD_ID)="?([^"\n]*)', Path("/etc/os-release").read_text(), re.M)
            ),
            "kernel": lambda: system("uname", "-r"),
            "running_for": lambda: system("uptime", "-p"),
            "processor": lambda: re.search(r"model name\s*: (.*)", Path("/proc/cpuinfo").read_text()).group(1),
            "graphics": lambda: re.findall(r"(?:VGA|3D|Display).*?: (.*)", system("lspci")),
            "memory_free_gb": lambda: round(int(memory["MemAvailable"]) / 1e6, 1),
            "memory_total_gb": lambda: round(int(memory["MemTotal"]) / 1e6, 1),
            "disks": lambda: system("df", "-h", "-x", "tmpfs", "-x", "devtmpfs", "-x", "overlay", "-x", "efivarfs",
                                    "--output=source,size,avail,target").splitlines()[1:],
            "network": lambda: system("ip", "-brief", "address").splitlines(),
            "failed_services": lambda: system("systemctl", "--failed", "--plain", "--no-legend").splitlines(),
            "users": lambda: self.user_list(),
            "busiest": lambda: self.process_list(count=5).splitlines(),
            "programs": lambda: self._installed(),
            "skills": lambda: {s["name"]: s["description"][:200] for s in self.skill_list()},
            "agents": lambda: self.status(),
            "windows": lambda: self.screen_windows(),
        }  # fmt: skip

        def ask(question) -> object:
            try:
                return question()
            except Exception as error:
                return f"unknown: {error}"

        with ThreadPoolExecutor(8) as pool:
            asked = [pool.submit(contextvars.copy_context().run, ask, question) for question in questions.values()]
            return dict(zip(questions, (answer.result() for answer in asked), strict=True))

    # Terminals and background work

    def shell_session(self, name: str, command: str = "", input: str = "", timeout: float = 60,
                      user: str = "", cwd: str = "", on_screen: bool = False) -> dict:  # fmt: skip
        """Work in a named terminal that stays open, keeping its folder, variables and running program.

        It opens on first use. Give a command to run it. When the answer says
        still_running, call again with input to type into that program (end a
        line with a newline; \\u0003 is Ctrl+C), or with neither to read more.

        With on_screen it opens in the ZorvakOS terminal, where the person sees
        it and can type too. Terminals the person opened work the same way, by
        their name from shell_list. Those run as the person, others as root
        unless another user is named.
        """
        shared = None
        with self._session_lock:
            session = self._sessions.get(name)
            if session is None or not session.open:
                shared = self._shared_terminal(name, on_screen, user, cwd)
                if shared is None:
                    session = self._sessions[name] = ShellSession(self._processes, user or "root", cwd or None)
        if shared is not None:
            return self._work_on_screen(shared, command, input, timeout)
        if command:
            if session.busy:
                raise ActionError("A program is still running in this terminal; use input, or another terminal")
            self._checkpoint(command)
            result = session.run(command, timeout)
        elif input:
            result = session.type(input, timeout)
        else:
            result = session.read(timeout)
        if self._processes.stopped:
            raise Stopped
        return {**result, "output": self._short(result["output"], 20_000, "session")}

    def shell_close(self, name: str) -> str:
        """Close a terminal and what runs in it."""
        with self._session_lock:
            session = self._sessions.pop(name, None)
        if session is None:
            self._close_on_screen(name)
            return f"Closed {name}"
        session.close()
        return f"Closed {name}"

    def job_start(self, command: str, user: str = "root", cwd: str = "") -> dict:
        """Start a long command in the background and go on with other work. Creates a restore point first."""
        self._checkpoint(command)
        self._history.goes_on(self._id)
        folder = self._config.state / "jobs"
        folder.mkdir(exist_ok=True, mode=0o700)
        file = folder / f"{self._id}.log"
        with open(file, "wb") as output:
            process = self._processes.start(
                ["/bin/bash", "-c", command], user=user, cwd=cwd or None,
                stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT,
            )  # fmt: skip
        self._jobs[self._id] = {"process": process, "command": command, "file": file, "started": time.time()}
        threading.Thread(target=self._tell_end, args=(self._id, command, process, current_desk()), daemon=True).start()
        return {"job": self._id, "pid": process.pid}

    def _tell_end(self, job: int, command: str, process: subprocess.Popen, desk) -> None:
        code = process.wait()
        with on(desk):
            self._history.finished(job)
            self._news.add(f"Job {job} ended with exit code {code}: {redact(command)[:100]}", "job")

    def _job(self, job: int) -> dict:
        if job not in self._jobs:
            raise ActionError(f"There is no job {job}")
        return self._jobs[job]

    def job_list(self) -> list[dict]:
        """List background jobs and whether they are still running."""
        return [{"job": number, "command": job["command"][:200], "exit_code": job["process"].poll(),
                 "started": job["started"]} for number, job in list(self._jobs.items())]  # fmt: skip

    def job_output(self, job: int, offset: int = 0, limit: int = 20_000) -> dict:
        """Read what a job has printed, from an offset on. Pass next_offset to read only what is new."""
        found = self._job(job)
        exit_code = found["process"].poll()
        with open(found["file"], "rb") as f:
            f.seek(offset)
            data = f.read(limit)
        return {"output": data.decode("utf-8", "replace"), "next_offset": offset + len(data),
                "size": found["file"].stat().st_size, "exit_code": exit_code}  # fmt: skip

    def job_stop(self, job: int) -> str:
        """End a background job and what it started."""
        self._processes.end(self._job(job)["process"])
        return f"Ended job {job}"

    # Trying things out side by side

    def fork_create(self, path: str, count: int = 1) -> list[str]:
        """Copy a folder, so that several ways of doing something can be tried at once.

        On Btrfs the copies share space until they change. Work in them, for
        example with a parallel batch, then fork_keep the best one.
        """
        folder = self._changeable(path)
        if not folder.is_dir() or folder.is_symlink():
            raise ActionError(f"{folder} is not a folder")
        copies = [folder.parent / f".{folder.name}.fork{self._id}-{n}" for n in range(1, count + 1)]
        for copy in copies:
            system("cp", "-a", "--reflink=auto", "--", str(folder), str(copy))
        return [str(copy) for copy in copies]

    def _fork(self, fork: str) -> tuple[Path, Path]:
        copy = self._path(fork)
        match = FORK.fullmatch(copy.name)
        if not match or not copy.is_dir():
            raise ActionError(f"{fork} is not a copy made by fork_create")
        return copy, copy.parent / match.group(1)

    def fork_keep(self, fork: str) -> str:
        """Make the original folder the same as this copy, and delete all its copies. Can be undone."""
        copy, original = self._fork(fork)
        self._keep(f"keep {copy.name}", [original])
        original.mkdir(exist_ok=True)
        system("rsync", "-aAXH", "--checksum", "--delete", f"{copy}/", f"{original}/")
        for other in original.parent.iterdir():
            match = FORK.fullmatch(other.name)
            if match and match.group(1) == original.name:
                shutil.rmtree(other)
        return f"{original} now has what was in {copy.name}"

    def fork_discard(self, fork: str) -> str:
        """Delete a copy made by fork_create."""
        copy, _ = self._fork(fork)
        shutil.rmtree(copy)
        return f"Deleted {copy.name}"


def _signature(function) -> str:
    parameters = list(inspect.signature(function).parameters.values())[1:]
    return str(inspect.Signature(parameters)).replace("typing.", "")


def _accepts(target: str) -> bool:
    host, _, port = target.rpartition(":")
    try:
        with socket.create_connection((host or "localhost", int(port)), timeout=1):
            return True
    except OSError:
        return False


def _alive(pid: int) -> bool:
    try:
        return Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[0] != "Z"
    except OSError:
        return False
