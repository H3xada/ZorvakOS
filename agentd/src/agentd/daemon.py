"""The agentd service: takes actions over a Unix socket, logs them, carries them out."""

import contextlib
import grp
import inspect
import json
import logging
import os
import shutil
import socket
import socketserver
import struct
import subprocess
import threading
import time
from pathlib import Path

from .actions import ALWAYS_ALLOWED, APP_LOOKS, OWNER_ACTIONS, OWNER_ONLY, Actions, all_actions
from .approvals import PATIENT, Approvals, Refused
from .base import ActionError
from .config import Config
from .desks import Desks
from .desktop import current_desk, on
from .feed import HANDS, OWNER, Feed, words
from .hiding import hide, redact
from .journal import Journal
from .permissions import detail
from .processes import Processes, Stopped
from .watch import Watch

MAX_REQUEST = 64 * 1024 * 1024
# Actions that change what the Settings and Store apps show.
CHANGES = ("setting_", "memory_", "model_", "background_", "app_", "system_", "network_", "undo", "restore", "stop", "resume",
           "permission_", "approval_", "phone_", "timeline_", "skill_", "automation_", "teach_")  # fmt: skip
# An agent could press a button that is meant for the owner. So right after it used the mouse or
# the keyboard, such a press does not count.
HANDS_OFF = 1.5
SHELLS = {"bash", "sh", "zsh", "fish", "dash", "systemd", "init", "sudo", "su"}
# These are about the desktop of the person, also when an agent on a hidden one asks.
AT_THE_PERSON = {"teach_status", "teach_stop", "skill_suggest"}
log = logging.getLogger("agentd")


class Service:
    def __init__(self, config: Config):
        config.state.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.journal = Journal(config.state)
        self.processes = Processes(config)
        self.watch = Watch(config, self.processes)
        self.actions = Actions(config, self.journal, self.processes)
        self.actions._news = self.watch.news
        self.actions._person_watch = self.watch
        self.actions._run_step = self._run
        self.desks = self.actions._desks = Desks(config, self.processes, self.watch.news, self._desk_started)
        self.history = self.actions._history
        self.history._ask_picture = self._take_picture
        self.watch.on_picture = self.history.picture
        self.approvals = Approvals(lambda: self.processes.stopped, self.watch.news.add, lambda: self.feed.touch())
        self.actions._approvals = self.approvals
        self.actions._who = _reader
        self.feed = Feed(lambda: self.processes.stopped, self.actions._undo.records, self.approvals.open,
                         self.history.knows, self.actions._desk_states)
        self._hands, self._hands_used = 0, float("-inf")  # steps of agents with mouse or keyboard now, and the last one
        self._counting = threading.Lock()
        self._agents: set[int] = set()  # programs that started an MCP server, so what they start is theirs
        self.actions._phones.serve(self.feed, lambda action, args, phone: self._run(
            action, args, {"agent": "owner", "via": "phone", "phone": phone, "pid": os.getpid(), "uid": os.getuid()}))
        self._known = all_actions()
        # The Settings and Store apps watch this file, to show what an agent changed right away.
        self._changed = config.socket.parent / "changed"

    def _desk_started(self) -> None:
        self.actions._watch.on_picture = self.history.picture
        self._follow_programs()

    def _take_picture(self, step: int, desk: str) -> None:
        with contextlib.suppress(ActionError):  # it closed meanwhile
            watch = self.desks.get(desk).watch if desk else self.watch
            if watch is not None:
                watch.take_picture(step)

    def _follow_programs(self) -> None:
        """Hear what happens in ZorvakOS's own programs on this desktop."""
        self.actions._follow_browser()
        self.actions._follow_apps()
        self.actions._follow_files()

    def handle(self, request: dict, pid: int, uid: int) -> dict:
        if request["action"] == "adopt":
            return self._adopt(pid)
        caller = {"agent": request.get("agent", ""), "via": request.get("via", ""), "pid": pid, "uid": uid,
                  "desk": request.get("desk", "")}  # fmt: skip
        if caller["via"] == "phone":
            caller["via"] = "mcp"  # only the line for phones, which checks who it is, may say so
        if caller["via"] == "app":
            return self._run_for_app(request["action"], request.get("args", {}), caller)
        if caller["via"] == "mcp":
            self._remember_agent(pid)
        reply = self._run(request["action"], request.get("args", {}), caller)
        with on(self._where(caller)):
            news = self.watch.news.unread(_reader(caller), request["action"].startswith("screen_"))
        return {**reply, "news": news} if news else reply

    def _where(self, caller: dict):
        """The hidden desktop the caller works on, if any; also for what is only said about it."""
        try:
            return self.desks.of(caller)
        except ActionError:
            return None

    def _run(self, action: str, args: dict, caller: dict) -> dict:
        with on(None if action in AT_THE_PERSON else self._where(caller)):
            return self._run_there(action, args, caller)

    def _run_there(self, action: str, args: dict, caller: dict) -> dict:
        action_id = self.journal.new_id()
        desk = current_desk()
        shown, there = hide(action, args), desk.name if desk is not None else ""
        about = {k: v for k, v in caller.items() if k not in ("desk", "named_desk")}
        self.journal.write(action_id, "start", action=action, args=shown, **about, desk=there)
        self.feed.started(action_id, action, shown, caller["agent"], there)
        by_hand = caller["agent"] == OWNER and caller["via"] in ("cli", "app", "phone")
        owner = by_hand and not self.processes.contains(caller["pid"])
        self.history.started(action_id, action, shown, caller["agent"], owner)
        try:
            self._check(action, args, caller["via"], caller["pid"])
            self.desks.of(caller)  # says so when that desktop does not exist
            watch = self.actions._watch
            if watch is not None:
                watch.agent_works()
            self.actions._current.id, self.actions._current.caller = action_id, caller
            is_agent = self._is_agent(caller["via"], caller["pid"])
            if is_agent:
                self._ask_first(action, args, caller)
            # What the owner's buttons are on is the person's desktop, out of reach from a hidden one.
            uses_hands = is_agent and desk is None and action in HANDS
            with self._using_hands() if uses_hands else contextlib.nullcontext():
                result = getattr(self.actions, action)(**args)
        except Exception as error:
            message = str(error) or type(error).__name__
            self.journal.write(action_id, "failed", error=redact(message))
            self.history.ended(action_id, message)
            self.feed.ended(action_id, message)
            log.info("%s %s failed: %s", action_id, action, message)
            return {"ok": False, "id": action_id, "error": message}
        self.journal.write(action_id, "done")
        self.history.ended(action_id)
        self.feed.ended(action_id)
        if action not in APP_LOOKS and action.startswith(CHANGES):
            self._changed.write_text(str(action_id))
        log.info("%s %s done", action_id, action)
        return {"ok": True, "id": action_id, "result": result}

    def _run_for_app(self, action: str, args: dict, caller: dict) -> dict:
        """What a person does in the Settings and Store apps. What only looks is not worth a line in the log."""
        with on(self._where(caller)):
            return self._run_for_app_there(action, args, caller)

    def _run_for_app_there(self, action: str, args: dict, caller: dict) -> dict:
        if self.processes.contains(caller["pid"]):
            caller["via"] = "mcp"  # an agent opened the app itself, so it stops with the agents
        if action not in APP_LOOKS:
            return self._run(action, args, caller)
        try:
            self._check(action, args, caller["via"], caller["pid"])
            self.actions._current.caller = caller
            return {"ok": True, "result": getattr(self.actions, action)(**args)}
        except Exception as error:
            return {"ok": False, "error": str(error) or type(error).__name__}

    def _check(self, action: str, args: dict, via: str, pid: int) -> None:
        if action not in self._known:
            raise ValueError(f"Unknown action: {action}")
        inspect.signature(self._known[action]).bind(None, **args)
        is_agent = self._is_agent(via, pid)
        if action in OWNER_ONLY:
            if is_agent or (via != "phone" and action != "resume" and self._agents.intersection(self.processes.above(pid))):
                raise PermissionError(f"Only the owner can do this, with 'aictl {action.replace('_', ' ', 1)}' in "
                                      "their own terminal, or on the desktop")  # fmt: skip
            if via != "phone" and (self._hands or time.monotonic() - self._hands_used < HANDS_OFF):
                raise PermissionError("An agent used the mouse or keyboard just now, so this did not count. Try again")
        if self.processes.stopped and action not in ALWAYS_ALLOWED:
            if is_agent or not (action in OWNER_ACTIONS or via in ("app", "phone")):
                raise Stopped

    def _is_agent(self, via: str, pid: int) -> bool:
        return via not in ("cli", "app", "phone") or self.processes.contains(pid)

    @contextlib.contextmanager
    def _using_hands(self):
        with self._counting:
            self._hands += 1
        try:
            yield
        finally:
            with self._counting:
                self._hands, self._hands_used = self._hands - 1, time.monotonic()

    def _remember_agent(self, pid: int) -> None:
        """An agent can run commands of its own next to its MCP server; those are not the owner's."""
        with contextlib.suppress(OSError):
            parent = self.processes.above(pid)[:1]
            if parent and Path(f"/proc/{parent[0]}/comm").read_text().strip() not in SHELLS:
                self._agents = {p for p in self._agents if Path(f"/proc/{p}").exists()} | set(parent)

    def _ask_first(self, action: str, args: dict, caller: dict) -> None:
        """Wait for the person when they want to be asked about steps like this one."""
        if self.actions._permissions.level == "full":
            return
        while True:
            about = self.actions._about(action, args)
            kinds = self.actions._permissions.to_ask(action, args, about)
            if not kinds:
                return
            shown = detail(action, args, {**about, "kinds": kinds})
            # What was allowed must still be what happens: not another button with the same name.
            meant = {k: v for k, v in about.items() if k not in ("screen", "focus", "page")}
            if not self.approvals.ask(_reader(caller), caller["agent"], words(action, args, running=True), shown, kinds,
                                      [action, args, meant], lambda: Path(f"/proc/{caller['pid']}").exists(),
                                      wait=PATIENT if caller["via"] == "automation" else None):  # fmt: skip
                raise Refused("The person said no to this step. Do not try to do the same in another way")
            now = self.actions._about(action, args)
            if {k: now.get(k) for k in meant} == meant:
                return

    def _adopt(self, pid: int) -> dict:
        """Put the caller under the stop button; used by 'aictl agent'."""
        try:
            if self.processes.stopped:
                raise Stopped
            self.processes.adopt(pid)
            self.desks.adopted(pid)
            self._stay_awake(pid)
        except Exception as error:
            return {"ok": False, "error": str(error)}
        return {"ok": True, "result": None}

    @staticmethod
    def _stay_awake(pid: int) -> None:
        """Keep the computer from going to sleep for as long as an agent works."""
        if shutil.which("systemd-inhibit") and Path("/run/systemd/system").is_dir():
            hold = subprocess.Popen(
                ["systemd-inhibit", "--what=sleep:idle", "--who=ZorvakOS", "--why=An AI agent is working",
                 "tail", f"--pid={pid}", "-f", "/dev/null"],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )  # fmt: skip
            threading.Thread(target=hold.wait, daemon=True).start()


def _reader(caller: dict) -> tuple:
    """Tells agents apart: calls from one MCP server or one terminal are from the same agent."""
    try:
        session = os.getsid(caller["pid"])
    except ProcessLookupError:
        session = 0
    return caller["agent"], session


class _Handler(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        credentials = self.request.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
        pid, uid, _ = struct.unpack("3i", credentials)
        try:
            request = json.loads(self.rfile.readline(MAX_REQUEST))
            if request["action"] == "follow":
                return self._follow()
            reply = self.server.service.handle(request, pid, uid)
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            reply = {"ok": False, "error": f"Bad request: {error}"}
        try:
            self.wfile.write(json.dumps(reply, default=str).encode() + b"\n")
        except BrokenPipeError:
            pass  # the caller left; the log still has the outcome

    def _follow(self) -> None:
        """For the desktop: what agents do, for as long as the caller stays connected."""
        self.request.settimeout(10)
        with contextlib.suppress(OSError):
            for state in self.server.service.feed.follow():
                # An empty line only finds out whether the caller is still there.
                self.wfile.write((json.dumps(state, ensure_ascii=False) if state else "").encode() + b"\n")


class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True
    request_queue_size = 64

    def __init__(self, config: Config):
        config.socket.parent.mkdir(parents=True, exist_ok=True)
        self.service = Service(config)
        config.socket.unlink(missing_ok=True)
        previous = os.umask(0o177)
        try:
            super().__init__(str(config.socket), _Handler)
        finally:
            os.umask(previous)
        if os.getuid() == 0:
            os.chown(config.socket, 0, grp.getgrnam(config.socket_group).gr_gid)
            os.chmod(config.socket, 0o660)


    def server_close(self) -> None:
        super().server_close()
        self.service.history.close()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    with Server(Config()) as server:
        server.service.watch.start()
        server.service._follow_programs()
        server.service.actions._phones.start()
        server.service.actions._follow_automations()
        log.info("agentd is ready")
        server.serve_forever()


if __name__ == "__main__":
    main()
