"""Everything an agent can do.

Each public method of Actions is one action. The MCP server and the command
line are both generated from these signatures and docstrings, so the two always
offer the same things.
"""

import base64
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Literal

from .config import Config
from .desktop import find_desktop
from .journal import Journal
from .processes import Processes
from .screen import Screen
from .undo import UndoStore

# Copying one of these to make it undoable would copy most of the disk.
TOO_BROAD = {"/", "/boot", "/etc", "/home", "/ostree", "/sysroot", "/usr", "/var", "/var/home"}
PREFIXES = ".local/share/agentd/prefixes"
FLATHUB = "https://dl.flathub.org/repo/flathub.flatpakrepo"

# May run while agents are stopped, but only when asked for on the command line.
OWNER_ACTIONS = {"undo", "restore", "resume"}
ALWAYS_ALLOWED = {"status", "log", "restore_points", "stop"}


class ActionError(RuntimeError):
    pass


def _system(*command: str, timeout: float = 1800) -> str:
    """Run a system tool to its end; a stop does not cut it off halfway."""
    result = subprocess.run(
        command, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        raise ActionError(f"{command[0]} failed ({result.returncode}): {detail}")
    return result.stdout.strip()


class Actions:
    def __init__(self, config: Config, journal: Journal, processes: Processes):
        self._config = config
        self._journal = journal
        self._processes = processes
        self._undo = UndoStore(config)
        self._screen = Screen(processes)
        self._current = threading.local()

    # Internal helpers

    @property
    def _id(self) -> int:
        """The log number of the action this thread is carrying out."""
        return self._current.id

    def _checkpoint(self, label: str) -> None:
        self._undo.checkpoint(self._id, label)

    def _path(self, path: str) -> Path:
        if path == "~" or path.startswith("~/"):
            path = str(find_desktop().home) + path[1:]
        if not path.startswith("/"):
            raise ActionError(f"Use a full path that starts with / or ~/, not {path!r}")
        return Path(os.path.normpath(path))

    def _changeable(self, path: str) -> Path:
        target = self._path(path)
        if str(target) in TOO_BROAD:
            raise ActionError(f"{target} is too broad for a file action; use shell_run")
        return target

    @staticmethod
    def _make_parents(path: Path) -> None:
        """Create missing folders, owned like the folder they are created in."""
        missing = []
        while not path.exists():
            missing.append(path)
            path = path.parent
        owner = path.stat()
        for folder in reversed(missing):
            folder.mkdir()
            os.chown(folder, owner.st_uid, owner.st_gid)

    def _open_in_desktop(self, command: list[str], env: dict | None = None) -> dict:
        desktop = find_desktop()
        logs = self._config.state / "apps"
        logs.mkdir(exist_ok=True, mode=0o700)
        log = logs / f"{self._id}.log"
        with open(log, "wb") as output:
            child = self._processes.start(
                command, user=desktop.user, env={**desktop.env, **(env or {})},
                stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT,
            )  # fmt: skip
        time.sleep(1)
        if child.poll() not in (None, 0):
            raise ActionError(f"It closed with an error: {log.read_text(errors='replace')[-2000:]}")
        return {"pid": child.pid, "output_file": str(log)}

    # Shell

    def shell_run(self, command: str, user: str = "root", timeout: float = 120,
                  cwd: str = "", stdin: str = "") -> dict:  # fmt: skip
        """Run a shell command, as root unless another user is named. Creates a restore point first."""
        self._checkpoint(command)
        return self._processes.run(
            ["/bin/bash", "-c", command], user=user, timeout=timeout, cwd=cwd or None, stdin=stdin or None
        )

    # Files

    def file_read(self, path: str, offset: int = 0, limit: int = 200_000) -> dict:
        """Read part of a file. Contents that are not text come back as base64."""
        target = self._path(path)
        with open(target, "rb") as f:
            f.seek(offset)
            data = f.read(limit)
        result = {"size": target.stat().st_size, "offset": offset, "bytes_read": len(data)}
        try:
            return {**result, "text": data.decode("utf-8")}
        except UnicodeDecodeError:
            return {**result, "base64": base64.b64encode(data).decode()}

    def file_write(self, path: str, content: str, append: bool = False) -> dict:
        """Write text to a file, creating it and its folders when missing. Can be undone."""
        target = self._changeable(path)
        self._undo.save_paths(self._id, f"write {target}", [target])
        is_new = not target.exists()
        self._make_parents(target.parent)
        with open(target, "a" if append else "w", encoding="utf-8", newline="") as f:
            f.write(content)
        if is_new:
            owner = target.parent.stat()
            os.chown(target, owner.st_uid, owner.st_gid)
        return {"path": str(target), "size": target.stat().st_size}

    def file_list(self, path: str) -> list[dict]:
        """List what is in a folder."""
        entries = []
        for item in sorted(self._path(path).iterdir()):
            info = item.lstat()
            kind = "link" if item.is_symlink() else "folder" if item.is_dir() else "file"
            entries.append({"name": item.name, "kind": kind, "size": info.st_size,
                            "modified": info.st_mtime})  # fmt: skip
        return entries

    def file_search(self, path: str, name: str = "*", contains: str = "", limit: int = 200) -> list[str]:
        """Find files under a folder by name pattern, and optionally by text inside them."""
        found = []
        for folder, folders, files in os.walk(self._path(path)):
            folders[:] = [f for f in folders if f != ".agentd-snapshots"]
            for file in files:
                item = Path(folder, file)
                if not item.match(name) or (contains and not _file_contains(item, contains)):
                    continue
                found.append(str(item))
                if len(found) >= limit:
                    return found
        return found

    def file_move(self, source: str, target: str) -> dict:
        """Move or rename a file or folder. Can be undone."""
        old, new = self._changeable(source), self._changeable(target)
        old.lstat()
        if new.exists():
            raise ActionError(f"{new} already exists")
        self._undo.save_paths(self._id, f"move {old} to {new}", [old, new])
        self._make_parents(new.parent)
        shutil.move(old, new)
        return {"path": str(new)}

    def file_delete(self, path: str) -> dict:
        """Delete a file or folder. Can be undone."""
        target = self._changeable(path)
        target.lstat()
        self._undo.save_paths(self._id, f"delete {target}", [target])
        if target.is_dir() and not target.is_symlink():
            shutil.rmtree(target)
        else:
            target.unlink()
        return {"path": str(target)}

    # Linux programs

    def app_search(self, query: str) -> str:
        """Search Flathub for programs; the answer has the ids that app_install needs."""
        self._add_flathub()
        return _system("flatpak", "search", "--columns=application,name,description", query)

    def app_install(self, app_id: str) -> str:
        """Install a program from Flathub by id, such as org.mozilla.firefox. Can be undone."""
        self._add_flathub()
        if app_id in self._installed():
            return f"{app_id} is already installed"
        _system("flatpak", "install", "--system", "-y", "--noninteractive", "flathub", "--", app_id)
        self._undo.save_reverse(self._id, f"install {app_id}", "app_remove", {"app_id": app_id})
        return f"Installed {app_id}"

    def app_remove(self, app_id: str) -> str:
        """Remove an installed program but keep its data. Can be undone."""
        _system("flatpak", "uninstall", "--system", "-y", "--noninteractive", "--", app_id)
        self._undo.save_reverse(self._id, f"remove {app_id}", "app_install", {"app_id": app_id})
        return f"Removed {app_id}"

    def app_list(self) -> list[str]:
        """List the ids of installed programs."""
        return self._installed()

    def app_open(self, app: str, arguments: list[str] | None = None) -> dict:
        """Open a program on the desktop: a Flathub id, or a command such as dolphin."""
        command = ["flatpak", "run", app] if app in self._installed() else [app]
        return self._open_in_desktop([*command, *(arguments or [])])

    @staticmethod
    def _installed() -> list[str]:
        if not shutil.which("flatpak"):
            return []
        return _system("flatpak", "list", "--app", "--columns=application").splitlines()

    @staticmethod
    def _add_flathub() -> None:
        _system("flatpak", "remote-add", "--system", "--if-not-exists", "flathub", FLATHUB)

    # Windows programs

    def _prefix(self, name: str) -> Path:
        if not re.fullmatch(r"[\w-]+", name):
            raise ActionError("A Windows folder name may only have letters, digits, - and _")
        return find_desktop().home / PREFIXES / name

    def exe_run(self, path: str, arguments: list[str] | None = None, prefix: str = "default") -> dict:
        """Open a Windows .exe on the desktop.

        Each prefix is a separate Windows folder with its own C: drive. Use the
        same prefix for an installer and the program it installs. The first run
        downloads Proton. Creates a restore point first.
        """
        target = self._path(path)
        if not target.is_file():
            raise ActionError(f"{target} does not exist")
        folder = self._prefix(prefix)
        self._checkpoint(f"run {target.name}")
        self._make_parents(folder)
        started = self._open_in_desktop(
            ["umu-run", str(target), *(arguments or [])],
            {"WINEPREFIX": str(folder), "GAMEID": "umu-default"},
        )
        return {**started, "c_drive": str(folder / "drive_c")}

    def exe_prefixes(self) -> list[str]:
        """List the Windows folders that exist."""
        root = find_desktop().home / PREFIXES
        return sorted(p.name for p in root.iterdir()) if root.is_dir() else []

    def exe_reset(self, prefix: str) -> str:
        """Delete a Windows folder and everything installed in it. Can be undone."""
        folder = self._prefix(prefix)
        if not folder.is_dir():
            raise ActionError(f"There is no Windows folder named {prefix}")
        self._undo.save_paths(self._id, f"reset {prefix}", [folder])
        shutil.rmtree(folder)
        return f"Deleted {prefix}"

    # Screen

    def screen_shot(self, max_edge: int = 1600) -> dict:
        """Take a picture of the screen. The answer says how picture pixels map to click positions."""
        return self._screen.call("screenshot", max_edge=max_edge)

    def screen_windows(self) -> str:
        """List open windows."""
        return self._screen.call("list_windows")["text"]

    def screen_focus(self, app_name: str) -> str:
        """Bring a program's window to the front."""
        return self._screen.call("focus_window", app_name=app_name)["text"]

    def screen_find(self, query: str, app_name: str = "") -> str:
        """Find buttons, fields and other controls by name, with their positions."""
        return self._screen.call("find_ui_elements", query=query, app_name=app_name)["text"]

    def screen_tree(self, app_name: str = "", max_depth: int = 15) -> str:
        """Read the controls of open programs as a tree of names, kinds and positions."""
        return self._screen.call("accessibility_tree", app_name=app_name, max_depth=max_depth)["text"]

    def screen_click(self, x: int, y: int, button: Literal["left", "right", "middle"] = "left",
                     double: bool = False) -> str:  # fmt: skip
        """Click at a position on the screen."""
        return self._screen.call("mouse_click", x=x, y=y, button=button, double=double)["text"]

    def screen_drag(self, from_x: int, from_y: int, to_x: int, to_y: int) -> str:
        """Drag from one position to another."""
        return self._screen.call("mouse_drag", from_x=from_x, from_y=from_y, to_x=to_x, to_y=to_y)["text"]

    def screen_scroll(self, x: int, y: int, amount: int) -> str:
        """Scroll at a position; a positive amount scrolls down."""
        return self._screen.call("mouse_scroll", x=x, y=y, delta=amount)["text"]

    def screen_type(self, text: str) -> str:
        """Type text into whatever has the keyboard focus."""
        method = "keyboard_type" if text.isascii() else "keyboard_type_unicode"
        return self._screen.call(method, text=text)["text"]

    def screen_key(self, key: str) -> str:
        """Press a key or a combination, such as Return or ctrl+s."""
        return self._screen.call("keyboard_key", key=key)["text"]

    # Settings, services, network

    def setting_get(self, file: str, group: str, key: str) -> str:
        """Read a KDE setting, for example file kdeglobals, group General, key ColorScheme."""
        return self._as_desktop_user("kreadconfig6", "--file", file, "--group", group, "--key", key)

    def setting_set(self, file: str, group: str, key: str, value: str) -> str:
        """Change a KDE setting. Some programs only notice after a restart. Can be undone."""
        path = Path(file) if file.startswith("/") else find_desktop().home / ".config" / file
        self._undo.save_paths(self._id, f"set {file} {key}", [path])
        self._as_desktop_user(
            "kwriteconfig6", "--notify", "--file", file, "--group", group, "--key", key, "--", value
        )
        return f"{key} is now {value}"

    def _as_desktop_user(self, *command: str) -> str:
        desktop = find_desktop()
        result = self._processes.run(list(command), user=desktop.user, env=desktop.env, timeout=30)
        if result["exit_code"] != 0:
            raise ActionError(result["stderr"].strip() or f"{command[0]} failed")
        return result["stdout"].strip()

    def service_list(self) -> str:
        """List system services and their state."""
        return _system("systemctl", "list-units", "--type=service", "--all", "--no-pager", "--plain",
                       "--no-legend")  # fmt: skip

    def service_control(self, name: str,
                        operation: Literal["start", "stop", "restart", "enable", "disable"]) -> str:  # fmt: skip
        """Start, stop, restart, enable or disable a system service. All but restart can be undone."""
        reverse = {"start": "stop", "stop": "start", "enable": "disable", "disable": "enable"}.get(operation)
        before = _service_state(name, operation)
        _system("systemctl", operation, "--", name)
        if reverse and _service_state(name, operation) != before:
            self._undo.save_reverse(
                self._id, f"{operation} {name}", "service_control", {"name": name, "operation": reverse}
            )
        return f"{operation} {name}: done"

    def network_status(self) -> str:
        """Show network devices, connections and addresses."""
        return _system("nmcli", "--colors", "no")

    def network_wifi_connect(self, name: str, password: str = "") -> str:
        """Join a Wi-Fi network."""
        # The password goes in through stdin: anyone can read a command's arguments.
        result = subprocess.run(["nmcli", "--ask", "device", "wifi", "connect", name],
                                input=password + "\n", capture_output=True, text=True, timeout=90)  # fmt: skip
        if result.returncode != 0:
            raise ActionError((result.stderr or result.stdout).strip())
        return f"Connected to {name}"

    # The whole system

    def status(self) -> dict:
        """Say whether agents are stopped, what a restore point covers, and how full the disk is."""
        disk = shutil.disk_usage(self._config.state)
        return {
            "agents_stopped": self._processes.stopped,
            "stop_reaches_child_processes": self._processes.has_cgroup,
            "restore_points_cover_home": self._undo.home_can_snapshot(),
            "disk_free_gb": round(disk.free / 1e9, 1),
            "disk_total_gb": round(disk.total / 1e9, 1),
        }

    def system_update(self) -> str:
        """Download the newest system version. It takes effect after a restart."""
        return _system("bootc", "upgrade")

    def system_rollback(self) -> str:
        """Go back to the previous system version. It takes effect after a restart."""
        return _system("bootc", "rollback")

    def system_power(self, operation: Literal["reboot", "poweroff"]) -> str:
        """Restart the computer or turn it off."""
        return _system("systemctl", operation)

    # Owner controls

    def log(self, count: int = 20) -> list[dict]:
        """Show the latest actions, newest first."""
        return self._journal.recent(count)

    def restore_points(self) -> list[dict]:
        """List what can be undone, newest first."""
        return self._undo.records()

    def undo(self, steps: int = 1) -> list[str]:
        """Undo the latest actions, newest first.

        Undoing a command or a Windows program puts home folders and /etc back
        to how they were before it, so it also reverts anything you changed
        there since. A restore point is made first, so restore can reverse it.
        """
        pending = [r for r in self._undo.records() if not r["undone"] and not r.get("safety")][:steps]
        if not pending:
            raise ActionError("There is nothing to undo")
        self._safety_checkpoint("before undo")
        done = []
        for record in pending:
            self._put_back(record)
            self._undo.mark_undone(record["id"])
            done.append(f"{record['id']}: {record['label']}")
        return done

    def restore(self, action_id: int) -> str:
        """Put home folders and /etc back to a restore point. A new one is made first."""
        record = self._undo.get(action_id)
        if record["kind"] != "checkpoint":
            raise ActionError(f"Action {action_id} has no full restore point; use undo")
        self._safety_checkpoint(f"before restoring {action_id}")
        self._put_back(record)
        return f"Restored {', '.join(record['covers'])} from before action {action_id}"

    def _safety_checkpoint(self, label: str) -> None:
        self._undo.checkpoint(self._id, label, safety=True)

    def _put_back(self, record: dict) -> None:
        if record["kind"] == "reverse":
            self._reverse(record["action"], record["args"])
            return
        self._undo.restore(record)
        if record["kind"] == "checkpoint" and Path("/run/systemd/system").is_dir():
            # Let services notice that their files in /etc changed.
            for command in (["systemctl", "daemon-reload"], ["nmcli", "connection", "reload"]):
                if shutil.which(command[0]):
                    subprocess.run(command, capture_output=True)

    @staticmethod
    def _reverse(action: str, args: dict) -> None:
        if action == "app_remove":
            _system("flatpak", "uninstall", "--system", "-y", "--noninteractive", "--", args["app_id"])
        elif action == "app_install":
            _system("flatpak", "install", "--system", "-y", "--noninteractive", "flathub", "--", args["app_id"])
        else:
            _system("systemctl", args["operation"], "--", args["name"])

    def stop(self) -> str:
        """Stop every agent and everything they started, until the owner resumes."""
        self._processes.stop_all()
        return "Agents are stopped"

    def resume(self) -> str:
        """Let agents work again after a stop. Only for the owner."""
        self._processes.resume()
        return "Agents can work again"


def _service_state(name: str, operation: str) -> str:
    question = "is-enabled" if operation in ("enable", "disable") else "is-active"
    return subprocess.run(["systemctl", question, "--", name], capture_output=True, text=True).stdout.strip()


def _file_contains(path: Path, text: str) -> bool:
    try:
        return path.stat().st_size < 10_000_000 and text.encode() in path.read_bytes()
    except OSError:
        return False


def all_actions() -> dict[str, object]:
    """Every action by name, in the order they are written above."""
    return {n: f for n, f in vars(Actions).items() if callable(f) and not n.startswith("_")}
