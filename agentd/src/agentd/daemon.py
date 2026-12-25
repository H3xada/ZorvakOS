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

from .actions import (
    ALWAYS_ALLOWED,
    APP_LOOKS,
    OWNER_ACTIONS,
    OWNER_ONLY,
    Actions,
    all_actions,
)
from .config import Config
from .feed import HANDS, Feed
from .journal import Journal
from .processes import Processes, Stopped
from .watch import Watch

MAX_REQUEST = 64 * 1024 * 1024
# Actions that change what the Settings and Store apps show.
CHANGES = ("setting_", "background_", "app_", "system_", "network_", "undo", "restore", "stop", "resume",
           "skill_", "automation_", "teach_")
HANDS_REST = 1.5  # seconds after which a press on the screen is surely not an agent's
log = logging.getLogger("agentd")


class Service:
    def __init__(self, config: Config):
        config.state.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.journal = Journal(config.state)
        self.processes = Processes(config)
        self.watch = Watch(config, self.processes)
        self.actions = Actions(config, self.journal, self.processes)
        self.actions._news = self.watch.news
        self.actions._watch = self.watch
        self.actions._run_step = self._run
        self.feed = Feed(lambda: self.processes.stopped, self.actions._undo.records)
        self._known = all_actions()
        self._hands_used = -HANDS_REST
        # The Settings and Store apps watch this file, to show what an agent changed right away.
        self._changed = config.socket.parent / "changed"

    def handle(self, request: dict, pid: int, uid: int) -> dict:
        if request["action"] == "adopt":
            return self._adopt(pid)
        caller = {"agent": request.get("agent", ""), "via": request.get("via", ""), "pid": pid, "uid": uid}
        if caller["via"] == "app":
            return self._run_for_app(request["action"], request.get("args", {}), caller)
        self.watch.agent_works()
        reply = self._run(request["action"], request.get("args", {}), caller)
        news = self.watch.news.unread(_reader(caller), request["action"].startswith("screen_"))
        return {**reply, "news": news} if news else reply

    def _run(self, action: str, args: dict, caller: dict) -> dict:
        action_id = self.journal.new_id()
        self.journal.write(action_id, "start", action=action, args=args, **caller)
        self.feed.started(action_id, action, args, caller["agent"])
        try:
            self._check(action, args, caller["via"], caller["pid"])
            self.actions._current.id, self.actions._current.caller = action_id, caller
            try:
                result = getattr(self.actions, action)(**args)
            finally:
                if action in HANDS:
                    self._hands_used = time.monotonic()
        except Exception as error:
            message = str(error) or type(error).__name__
            self.journal.write(action_id, "failed", error=message)
            self.feed.ended(action_id, message)
            log.info("%s %s failed: %s", action_id, action, message)
            return {"ok": False, "id": action_id, "error": message}
        self.journal.write(action_id, "done")
        self.feed.ended(action_id)
        if action not in APP_LOOKS and action.startswith(CHANGES):
            self._changed.write_text(str(action_id))
        log.info("%s %s done", action_id, action)
        return {"ok": True, "id": action_id, "result": result}

    def _run_for_app(self, action: str, args: dict, caller: dict) -> dict:
        """What a person does in the Settings and Store apps. What only looks is not worth a line in the log."""
        if self.processes.contains(caller["pid"]):
            caller["via"] = "mcp"  # an agent opened the app itself, so it stops with the agents
        if action not in APP_LOOKS:
            return self._run(action, args, caller)
        try:
            self._check(action, args, caller["via"], caller["pid"])
            return {"ok": True, "result": getattr(self.actions, action)(**args)}
        except Exception as error:
            return {"ok": False, "error": str(error) or type(error).__name__}

    def _check(self, action: str, args: dict, via: str, pid: int) -> None:
        if action not in self._known:
            raise ValueError(f"Unknown action: {action}")
        inspect.signature(self._known[action]).bind(None, **args)
        is_agent = via not in ("cli", "app") or self.processes.contains(pid)
        if action in OWNER_ONLY and is_agent:
            raise PermissionError(OWNER_ONLY[action])
        if action == "skill_install" and via == "app" and time.monotonic() - self._hands_used < HANDS_REST:
            raise PermissionError("An agent used the mouse or keyboard just now. Press Install again yourself")
        if self.processes.stopped and action not in ALWAYS_ALLOWED:
            if is_agent or not (action in OWNER_ACTIONS or via == "app"):
                raise Stopped

    def _adopt(self, pid: int) -> dict:
        """Put the caller under the stop button; used by 'aictl agent'."""
        try:
            if self.processes.stopped:
                raise Stopped
            self.processes.adopt(pid)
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


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    with Server(Config()) as server:
        server.service.watch.start()
        server.service.actions._follow_browser()
        server.service.actions._follow_apps()
        server.service.actions._follow_files()
        server.service.actions._follow_automations()
        log.info("agentd is ready")
        server.serve_forever()


if __name__ == "__main__":
    main()
