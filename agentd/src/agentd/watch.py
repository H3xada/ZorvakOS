"""What happens on this computer, as news for agents.

Every answer an agent gets carries what happened since its last one, so that
it never has to look at the screen just to find out whether something went
wrong. The news comes from screen_watcher.py in the desktop session, from the
system log, and from background jobs.

The current screen is always in screen.txt and everything that happened in
events.jsonl, next to agentd's socket. Any program an administrator runs can
read or follow them.
"""

import contextlib
import grp
import hashlib
import json
import logging
import os
import pwd
import re
import shutil
import subprocess
import threading
import time
from collections import deque
from pathlib import Path

from .config import Config
from .desktop import Desktop, current_desk, find_desktop, on
from .processes import Processes, environment

WATCHER = os.environ.get(
    "AGENTD_SCREEN_WATCHER", "/usr/libexec/agentd-screen/bin/python3 -m agentd.screen_watcher"
).split()
LOOK = Path(os.environ.get("AGENTD_LOOK", "/usr/share/zorvakos/look.exe"))
KEPT = 1000
MOST_NEWS = 12
LONGEST_NEWS = 3000
WORKING = 120  # an agent counts as working this long after its last action
SAY_WORKING = 5  # seconds between telling the watcher that an agent is working
COREDUMP = "fc2e22bc6ee647b6b90729ab34a250b1"
UNIT_FAILED = "d9b373ed55a64feb8242e02dbe79a49c"
log = logging.getLogger("agentd")


class News:
    def __init__(self, folder: Path, group: str):
        self._events: deque[dict] = deque(maxlen=KEPT)
        self._folder, self._group = folder, group
        self._number = 0
        self._read: dict[tuple, int] = {}
        self._lock = threading.Lock()
        self._written = 0
        self.listeners = []  # called with every event

    def file(self, name: str) -> Path:
        """A file for administrators only: a screen can show anything."""
        path = self._folder / name
        path.touch(mode=0o640)
        if os.getuid() == 0:
            os.chown(path, 0, grp.getgrnam(self._group).gr_gid)
        return path

    def add(self, text: str, kind: str, **more) -> None:
        """What only matters on one desktop carries its name, which is empty for the person's."""
        if "desk" not in more:
            desk = current_desk()
            more["desk"] = desk.name if desk is not None else ""
        elif more["desk"] is None:
            del more["desk"]
        with self._lock:
            self._number += 1
            event = {"number": self._number, "time": time.time(), "kind": kind, "text": text, **more}
            self._events.append(event)
            with contextlib.suppress(OSError):
                if self._written % KEPT == 0:
                    self.file("events.jsonl").write_text("")
                with open(self._folder / "events.jsonl", "a") as f:
                    f.write(json.dumps(event, ensure_ascii=False) + "\n")
                self._written += 1
        for listener in self.listeners:
            listener(event)

    @property
    def last(self) -> int:
        return self._number

    def after(self, number: int) -> list[dict]:
        """What happened since on the desktop this is for, and to the whole computer."""
        desk = current_desk()
        here = desk.name if desk is not None else ""
        with self._lock:
            return [e for e in self._events if e["number"] > number and e.get("desk", here) == here]

    def unread(self, reader: tuple, saw_screen: bool) -> list[str]:
        """What a reader was not told yet, as lines. The first time, that is nothing."""
        since = self._read.get(reader)
        new = [] if since is None else self.after(since)
        if len(self._read) > KEPT:
            self._read.clear()
        self._read[reader] = self._number
        # Of a window that keeps changing, only the latest matters; screen actions already answer with it.
        latest = {e["window"]: e["number"] for e in new if e["kind"] == "change"}
        new = [e for e in new if e["kind"] != "change"
               or (not saw_screen and latest[e["window"]] == e["number"])]  # fmt: skip
        lines, size = [], 0
        for event in sorted(new, key=lambda e: (e["kind"] == "change", -e["number"])):
            size += len(event["text"])
            if len(lines) == MOST_NEWS or (lines and size > LONGEST_NEWS):
                lines.append((0, f"... and {len(new) - len(lines)} more; the events action has them all"))
                break
            lines.append((event["number"], event["text"]))
        return [text for _, text in sorted(lines)]


class Watch:
    """Follows the person's desktop and the system, or with a desk only that hidden desktop."""

    def __init__(self, config: Config, processes: Processes, news: News | None = None, desk=None):
        self.news = news or News(config.socket.parent, config.socket_group)
        self._desk = desk
        self._screen_file = f"screen-{desk.name}.txt" if desk is not None else "screen.txt"
        self._processes = processes
        self._watcher: subprocess.Popen | None = None
        self._desktop: Desktop | None = None
        self._looks: dict[str, subprocess.Popen] = {}
        self._writing = threading.Lock()
        self._said_working = self._worked = 0.0
        self._ended = False
        self._problem = ""
        self.taught = None  # called with what the person does while they teach
        self.on_picture = None  # set by the service: takes the number of a step and a picture

    def start(self) -> None:
        for follow in (self._follow_screen, self._follow_log) if self._desk is None else (self._follow_screen,):
            threading.Thread(target=follow, daemon=True).start()

    def end(self) -> None:
        self._ended = True
        if self._watcher is not None:
            self._processes.end(self._watcher)

    def agent_works(self) -> None:
        """Pixels are only read while this keeps being called."""
        now = self._worked = time.monotonic()
        if now - self._said_working > SAY_WORKING and self._tell_watcher({"agent": True}):
            self._said_working = now

    @property
    def agent_is_working(self) -> bool:
        return self._worked > 0 and time.monotonic() - self._worked < WORKING

    def show_terminals(self, windows: list[dict] | None) -> bool:
        """Put what the ZorvakOS terminal shows in the live copy of the screen."""
        return self._tell_watcher({"terminals": windows or []})

    def teach(self, message: dict) -> bool:
        """Pass on what the person does while they teach. Only the watcher knows what is under the mouse."""
        return self._tell_watcher({"teach": message})

    def take_picture(self, step: int) -> None:
        """Ask for a picture of the screen for the timeline; it comes a moment later, or not at all."""
        self._tell_watcher({"picture": step})

    def _tell_watcher(self, message: dict) -> bool:
        watcher = self._watcher
        if watcher is None:
            return False
        with self._writing:
            try:
                watcher.stdin.write(json.dumps(message).encode() + b"\n")
                watcher.stdin.flush()
            except (OSError, ValueError):
                return False
        return True

    # The screen

    def _follow_screen(self) -> None:
        while not self._ended:
            with on(self._desk):
                try:
                    if not self._processes.stopped:
                        self._desktop = find_desktop()
                        self._run_watcher()
                except Exception as error:  # nobody is signed in yet, or the desktop is still starting
                    self._note(str(error))
            time.sleep(0.2 if self._ended else 2)
        if self._desk is not None:
            (self.news.file(self._screen_file)).unlink(missing_ok=True)

    def _note(self, problem: str) -> None:
        if problem != self._problem:
            self._problem = problem
            log.info("Watching the screen: %s", problem)

    def _run_watcher(self) -> None:
        watcher = self._processes.start(
            WATCHER, user=self._desktop.user, env=self._desktop.env,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        )  # fmt: skip
        self._watcher, self._said_working = watcher, 0.0
        try:
            for line in watcher.stdout:
                message = json.loads(line)
                if "event" in message:
                    text = message.pop("event")
                    self.news.add(text, **message)
                elif "taught" in message:
                    if self.taught is not None:
                        self.taught(message["taught"])
                elif "screen" in message:
                    self._save_screen(message["screen"])
                elif "windows_programs" in message:
                    self._look_into(message["windows_programs"])
                elif "picture" in message:
                    self.on_picture(message["picture"], message["jpeg"])
                elif "note" in message:
                    self._note(message["note"])
        finally:
            self._watcher = None
            self._processes.end(watcher)
            self._save_screen("")
            for look in self._looks.values():
                self._processes.end(look)

    @property
    def screen_file(self) -> Path:
        return self.news.file(self._screen_file)

    def _save_screen(self, text: str) -> None:
        file = self.news.file(f"{self._screen_file}.new")
        file.write_text(text + "\n")
        file.replace(file.with_name(self._screen_file))

    # Windows programs

    def _look_into(self, pids: list[int]) -> None:
        for pid in pids:
            try:
                env = environment(pid)
                folder = env.get("WINEPREFIX") or str(self._desktop.home / ".wine")
                look = self._looks.get(folder)
                if look is None or look.poll() is not None:
                    self._looks[folder] = self._start_look(pid, folder, env)
            except (OSError, RuntimeError) as error:
                self._note(f"cannot look into Windows program {pid}: {error}")

    def _start_look(self, pid: int, folder: str, env: dict[str, str]) -> subprocess.Popen:
        """Run look.exe where the program runs: with its Wine, in its container, on its Windows folder."""
        account = pwd.getpwnam(self._desktop.user)
        wine = os.readlink(f"/proc/{pid}/exe").removesuffix("-preloader")
        copy = Path(folder) / "drive_c/windows/temp" / f"zorvak-look-{_digest(LOOK)}.exe"
        if not copy.exists():
            command = ["install", "-D", "-m", "755", str(LOOK), str(copy)]
            done = self._processes.run(command, user=self._desktop.user)
            if done["exit_code"] != 0:
                raise RuntimeError(done["stderr"].strip())
        command = [wine, f"C:\\windows\\temp\\{copy.name}"]
        if os.getuid() == 0:
            command = ["nsenter", "--mount", "--root", f"--target={pid}", f"--setgid={account.pw_gid}",
                       f"--setuid={account.pw_uid}", "--", *command]  # fmt: skip
        look = self._processes.start(
            command, env={**env, "WINEDEBUG": "-all"}, cwd="/",
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        )  # fmt: skip
        threading.Thread(target=self._pass_on, args=(look, folder), daemon=True).start()
        return look

    def _pass_on(self, look: subprocess.Popen, folder: str) -> None:
        for line in look.stdout:
            with contextlib.suppress(ValueError):
                self._tell_watcher({"folder": folder, "windows": json.loads(line)["windows"]})
        self._tell_watcher({"folder": folder, "windows": None})

    # The system

    def _follow_log(self) -> None:
        """Crashes, services that fail, and errors, as the system log gets them."""
        if not shutil.which("journalctl"):
            return
        command = ["journalctl", "--follow", "--lines=0", "--output=json", "--quiet", "PRIORITY=0", "PRIORITY=1",
                   "PRIORITY=2", "PRIORITY=3", "+", f"MESSAGE_ID={COREDUMP}", f"MESSAGE_ID={UNIT_FAILED}"]  # fmt: skip
        told: set[str] = set()
        while not self._ended:
            follower = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL)  # fmt: skip
            for line in follower.stdout:
                with contextlib.suppress(ValueError, TypeError, KeyError):
                    text, same = describe(json.loads(line))
                    if same not in told:  # an error that repeats is told once
                        told.add(same)
                        self.news.add(text, "problem", desk=None)
            time.sleep(10)


def describe(entry: dict) -> tuple[str, str]:
    """One log entry as news, and what makes it the same news as another."""
    kind = entry.get("MESSAGE_ID")
    if kind == COREDUMP:
        name = entry.get("COREDUMP_EXE") or entry.get("COREDUMP_COMM", "a program")
        text = f"Program crashed: {name} ({entry.get('COREDUMP_SIGNAL_NAME', 'unknown signal')})"
        return text, f"{text} {entry['__REALTIME_TIMESTAMP']}"
    message = entry["MESSAGE"]
    if isinstance(message, list):  # bytes that are not text
        message = bytes(message).decode("utf-8", "replace")
    message = " ".join(message.split())[:300]
    if kind == UNIT_FAILED:
        return f"Service failed: {message}", f"{message} {entry['__REALTIME_TIMESTAMP']}"
    source = entry.get("SYSLOG_IDENTIFIER") or entry.get("_COMM") or "system"
    return f"Error in the system log: {source}: {message}", f"{source} {re.sub(r'[0-9a-fx]{2,}|[0-9]', '#', message)}"


def _digest(file: Path) -> str:
    return hashlib.sha256(file.read_bytes()).hexdigest()[:8]
