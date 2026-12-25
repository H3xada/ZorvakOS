"""Everything an agent can do.

Each public method of Actions is one action. The MCP server and the command
line are both generated from these signatures and docstrings, so the two always
offer the same things. This file holds files, Windows programs, the screen and
the owner's controls; store.py the app store, settings_actions.py settings,
web.py the browser, memory.py what agents remember, skills.py, automations.py and
teaching.py what is done again, timeline.py the time machine, apps.py the terminal and
editor that people see, files.py the file manager, approvals.py what agents have to ask a
person first, phone.py the paired phones, machine.py the layers under the desktop,
models.py open AI models, work.py what makes agents need fewer steps, and teams.py
several agents at once.
"""

import base64
import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Literal

from .approvals import PermissionActions
from .apps import AppActions
from .automations import AutomationActions
from .base import ActionError, PerDesktop, system
from .desktop import find_desktop
from .files import FilesActions
from .machine import MachineActions
from .memory import MemoryActions
from .models import ModelActions
from .phone import PhoneActions
from .processes import environment
from .screen import Screen
from .settings_actions import SettingsActions
from .skills import SkillActions
from .store import StoreActions
from .teaching import TeachActions
from .teams import TeamActions
from .timeline import TimelineActions
from .way_back import plan
from .web import WebActions
from .windows_apps import programs_in, proton_env
from .work import WorkActions

PREFIXES = ".local/share/agentd/prefixes"
BACKGROUND = "/usr/libexec/zorvak-background"

# May run while agents are stopped, but only when asked for on the command line.
OWNER_ACTIONS = {"undo", "restore", "resume", "permission_set", "approval_answer", "phone_on", "phone_off", "phone_pair",
                 "phone_remove", "timeline_go_back", "timeline_settings", "timeline_clear"}  # fmt: skip
# Never for agents. Teaching watches the person, and a skill can come from a stranger.
OWNER_ONLY = {"resume", "permission_set", "approval_answer", "phone_on", "phone_off", "phone_pair", "phone_remove",
              "teach_start", "skill_install"}
# What our own apps ask to show their pages.
APP_LOOKS = {"phone_show", "setting_list", "setting_find", "network_wifi_list", "app_search", "app_details", "app_list",
             "app_progress", "background_show", "memory_find", "model_list", "status", "log", "restore_points", "boot_status",
             "permission_show", "approval_list", "timeline_list", "timeline_show", "timeline_picture",
             "timeline_preview", "timeline_status", "skill_list", "skill_read", "skill_search", "skill_details",
             "automation_list", "teach_status"}  # fmt: skip
ALWAYS_ALLOWED = {"status", "log", "restore_points", "stop", "permission_show", "approval_list", "phone_show",
                  "timeline_list", "timeline_show", "timeline_picture", "timeline_preview", "timeline_status"}  # fmt: skip


class Actions(
    MachineActions, WorkActions, TeamActions, WebActions, AppActions, FilesActions, SettingsActions, StoreActions,
    MemoryActions, PermissionActions, PhoneActions, TimelineActions, ModelActions, SkillActions, AutomationActions,
    TeachActions,
):  # fmt: skip
    _screen = PerDesktop(lambda actions: Screen(actions._processes))

    # Shell

    def shell_run(self, command: str, user: str = "root", timeout: float = 120,
                  cwd: str = "", stdin: str = "", max_output: int = 20_000) -> dict:  # fmt: skip
        """Run a shell command, as root unless another user is named. Creates a restore point first.

        A script here can use aictl for every other action. Output longer than
        max_output characters is shortened, and all of it is kept in a file.
        """
        self._checkpoint(command)
        result = self._processes.run(
            ["/bin/bash", "-c", command], user=user, timeout=timeout, cwd=cwd or None, stdin=stdin or None
        )
        for stream in ("stdout", "stderr"):
            result[stream] = self._short(result[stream], max_output, stream)
        return result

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
        self._keep(f"write {target}", [target])
        is_new = not target.exists()
        self._make_parents(target.parent)
        with open(target, "a" if append else "w", encoding="utf-8", newline="") as f:
            f.write(content)
        if is_new:
            owner = target.parent.stat()
            os.chown(target, owner.st_uid, owner.st_gid)
        return {"path": str(target), "size": target.stat().st_size}

    def file_edit(self, path: str, old: str, new: str, every: bool = False) -> dict:
        """Replace exact text in a file without sending the rest of it. Can be undone.

        The old text must appear once, unless every is true.
        """
        target = self._changeable(path)
        with open(target, encoding="utf-8", newline="") as f:
            text = f.read()
        count = text.count(old) if old else 0
        if count == 0 or (count > 1 and not every):
            raise ActionError(f"The old text appears {count} times in {target}")
        self._keep(f"edit {target}", [target])
        with open(target, "w", encoding="utf-8", newline="") as f:
            f.write(text.replace(old, new))
        return {"path": str(target), "replaced": count}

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
        """Find files under a folder by name pattern, or the lines in them that contain some text."""
        command = ["rg", "--hidden", "--no-ignore", "--no-messages", "--glob", name, "--glob", "!.agentd-snapshots"]
        if contains:
            command += ["--line-number", "--no-heading", "--with-filename", "--max-columns=300", "--fixed-strings"]
            command += ["--regexp", contains]
        else:
            command += ["--files"]
        found = self._processes.run([*command, "--", str(self._path(path))])
        if found["exit_code"] not in (0, 1, 2):  # 1 is nothing found, 2 is some unreadable files
            raise ActionError(found["stderr"].strip() or "The search failed")
        return sorted(found["stdout"].splitlines()[: limit * 50])[:limit]

    def file_move(self, source: str, target: str) -> dict:
        """Move or rename a file or folder. Can be undone."""
        old, new = self._changeable(source), self._changeable(target)
        old.lstat()
        if new.exists():
            raise ActionError(f"{new} already exists")
        self._keep(f"move {old} to {new}", [old, new])
        self._make_parents(new.parent)
        shutil.move(old, new)
        return {"path": str(new)}

    def file_delete(self, path: str) -> dict:
        """Delete a file or folder. Can be undone."""
        target = self._changeable(path)
        target.lstat()
        self._keep(f"delete {target}", [target])
        if target.is_dir() and not target.is_symlink():
            shutil.rmtree(target)
        else:
            target.unlink()
        return {"path": str(target)}

    # Windows programs

    def _prefix(self, name: str) -> Path:
        if not re.fullmatch(r"[\w-]+", name):
            raise ActionError("A Windows folder name may only have letters, digits, - and _")
        return find_desktop().home / PREFIXES / name

    def exe_run(self, path: str, arguments: list[str] | None = None, prefix: str = "default") -> dict:
        """Open a Windows .exe on the desktop.

        Each prefix is a separate Windows folder with its own C: drive. Use the
        same prefix for an installer and the program it installs. The first run
        takes longer, because it unpacks Proton and downloads what it runs in.
        Creates a restore point first.
        """
        target = self._path(path)
        if not target.is_file():
            raise ActionError(f"{target} does not exist")
        folder = self._prefix(prefix)
        proton = proton_env(folder, find_desktop().home)
        self._check_free(folder)
        self._checkpoint(f"run {target.name}")
        self._make_parents(folder)
        self._history.goes_on(self._id)
        started = self._open_in_desktop(["umu-run", str(target), *(arguments or [])], proton, self._history.finished)
        return {**started, "c_drive": str(folder / "drive_c")}

    @staticmethod
    def _check_free(folder: Path) -> None:
        """One Windows folder shows its windows on one desktop: that of the first program in it."""
        here = find_desktop().env["XDG_RUNTIME_DIR"]
        for pid in programs_in(folder):
            there = environment(pid).get("XDG_RUNTIME_DIR", here)
            if there != here:
                raise ActionError(f"A program in the Windows folder {folder.name} is open on another desktop; "
                                  "use another prefix, or close it there")  # fmt: skip

    def exe_prefixes(self) -> list[str]:
        """List the Windows folders that exist."""
        root = find_desktop().home / PREFIXES
        return sorted(p.name for p in root.iterdir()) if root.is_dir() else []

    def exe_reset(self, prefix: str) -> str:
        """Delete a Windows folder and everything installed in it. Can be undone."""
        folder = self._prefix(prefix)
        if not folder.is_dir():
            raise ActionError(f"There is no Windows folder named {prefix}")
        self._keep(f"reset {prefix}", [folder])
        shutil.rmtree(folder)
        return f"Deleted {prefix}"

    # Screen

    def screen_shot(self, app_name: str = "", area: str = "", max_edge: int = 1600) -> dict:
        """Take a picture: of the whole screen, of one program's window, or of an area such as "100,200,640,480".

        A window is shown whole, also when others cover it. The answer says how
        picture pixels map to click positions. Text is faster to get from screen_tree.
        """
        return self._pictures(1, 0, app_name, area, max_edge)

    def screen_watch(self, seconds: float = 2, pictures: int = 4, app_name: str = "", area: str = "",
                     max_edge: int = 1000) -> dict:  # fmt: skip
        """See movement: take several pictures over some seconds, of the screen, one window or an area."""
        if not (1 <= pictures <= 20 and 0 <= seconds <= 30):
            raise ActionError("Take 1 to 20 pictures over at most 30 seconds")
        return self._pictures(pictures, seconds, app_name, area, max_edge)

    def _pictures(self, count: int, seconds: float, app_name: str, area: str, max_edge: int) -> dict:
        place = [round(float(n)) for n in area.split(",")] if area else []
        return self._screen.call("pictures", count=count, seconds=seconds, app_name=app_name, area=place,
                                 max_edge=max_edge)["answer"]  # fmt: skip

    def screen_windows(self) -> str:
        """List open windows."""
        return self._screen.call("list_windows")["text"]

    def screen_focus(self, app_name: str) -> str:
        """Bring a program's window to the front."""
        return self._screen.call("focus_window", app_name=app_name)["text"]

    def screen_find(self, query: str, app_name: str = "") -> list[str]:
        """Find buttons, fields and other controls on the screen by name, with their click positions."""
        return self._screen.call("find", query=query, app_name=app_name)["answer"]

    def screen_tree(self, app_name: str = "") -> str:
        """Read what is on the screen as text: the name, kind and click position of everything in open programs.

        It also covers Windows programs, and text in games and other programs that
        draw everything themselves. The file /run/agentd/screen.txt always has the same.
        """
        return self._screen.call("tree", app_name=app_name)["answer"]

    def screen_press(self, name: str, app_name: str = "") -> dict:
        """Press a button, menu item or link by its name, and see what changed on the screen.

        An item in a closed menu can be pressed without opening the menu.
        """
        return self._screen.call("press", name=name, app_name=app_name)["answer"]

    def screen_fill(self, name: str, text: str, app_name: str = "", submit: bool = False) -> dict:
        """Replace the text in a field, found by its name, and see what changed. Submit presses Return after."""
        return self._screen.call("fill", name=name, text=text, app_name=app_name, submit=submit)["answer"]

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
        path = Path(file) if file.startswith("/") else self._person_desktop().home / ".config" / file
        self._keep(f"set {file} {key}", [path])
        self._as_desktop_user(
            "kwriteconfig6", "--notify", "--file", file, "--group", group, "--key", key, "--", value
        )
        return f"{key} is now {value}"

    def background_show(self) -> dict:
        """Say which pictures are behind the desktop and the lock screen, and which ones ZorvakOS came with."""
        return json.loads(self._as_desktop_user(BACKGROUND, "show"))

    def background_set(self, desktop: str = "", lock: str = "") -> dict:
        """Put a picture behind the desktop, the lock screen or both; one left out stays as it is. Can be undone.

        Takes the full path of any picture the person at the computer may read.
        """
        chosen = {"desktop": desktop, "lock": lock}
        chosen = {where: str(self._path(picture)) for where, picture in chosen.items() if picture}
        if not chosen:
            raise ActionError("Name a picture for the desktop, the lock screen or both")
        before = self.background_show()
        self._reversible("change the background", "background_set", **{where: before[where] for where in chosen})
        for where, picture in chosen.items():
            self._as_desktop_user(BACKGROUND, "set", picture, "--where", where)
        return self.background_show()

    def background_reset(self) -> dict:
        """Bring back the backgrounds ZorvakOS came with. Can be undone."""
        now = self.background_show()
        return self.background_set(now["default"], now["default_lock"])

    def _as_desktop_user(self, *command: str) -> str:
        desktop = self._person_desktop()  # settings and backgrounds are not those of a hidden desktop
        result = self._processes.run(list(command), user=desktop.user, env=desktop.env, timeout=30)
        if result["exit_code"] != 0:
            raise ActionError(result["stderr"].strip() or f"{command[0]} failed")
        return result["stdout"].strip()

    def service_list(self) -> str:
        """List system services and their state."""
        return system("systemctl", "list-units", "--type=service", "--all", "--no-pager", "--plain",
                       "--no-legend")  # fmt: skip

    def service_control(self, name: str,
                        operation: Literal["start", "stop", "restart", "enable", "disable"]) -> str:  # fmt: skip
        """Start, stop, restart, enable or disable a system service. All but restart can be undone."""
        reverse = {"start": "stop", "stop": "start", "enable": "disable", "disable": "enable"}.get(operation)
        before = _service_state(name, operation)
        system("systemctl", operation, "--", name)
        if reverse and _service_state(name, operation) != before:
            self._reversible(f"{operation} {name}", "service_control", name=name, operation=reverse)
        return f"{operation} {name}: done"

    def network_status(self) -> str:
        """Show network devices, connections and addresses."""
        return system("nmcli", "--colors", "no")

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
        # bootc refuses once a package was added to the system; rpm-ostree handles both.
        return system("rpm-ostree", "upgrade")

    def system_rollback(self) -> str:
        """Go back to the previous system version. It takes effect after a restart."""
        return system("rpm-ostree", "rollback")

    def system_power(self, operation: Literal["reboot", "poweroff"]) -> str:
        """Restart the computer or turn it off."""
        return system("systemctl", operation)

    # Owner controls

    def log(self, count: int = 20) -> list[dict]:
        """Show the latest actions, newest first."""
        return self._journal.recent(count)

    def restore_points(self) -> list[dict]:
        """List what can be undone, newest first."""
        self._history.settle()
        return self._undo.records()

    def undo(self, steps: int = 1) -> list[str]:
        """Undo the latest actions, newest first.

        Undoing a command puts back the files it changed in home folders and
        /etc. Files that somebody changed since stay as they are, and the
        answer names them. timeline_go_back goes back further.

        While several agents work at once, each undoes only its own actions.
        The owner's undo takes the latest of everyone.
        """
        pending = [r for r in self._undo.records() if not r["undone"] and not r.get("safety") and self._is_own(r.get("desk", ""))][:steps]
        if not pending:
            raise ActionError("There is nothing to undo")
        self._history.settle()
        numbers = [r["id"] for r in pending]
        self._safety_checkpoint("before undo")
        if all(self._history.knows(n) for n in numbers):
            return self._undo_known(pending)
        done = []
        for record in pending:
            self._put_back(record)
            self._undo.mark_undone(record["id"])
            done.append(f"{record['id']}: {record['label']}")
        return done

    def _undo_known(self, records: list[dict]) -> list[str]:
        """Take back exactly what these steps changed."""
        made = plan(self._history, sorted((self._history.step(r["id"]) for r in records), key=lambda s: s["id"]))
        outcome = self._carry_out(made, "with undo")
        for record in records:
            self._undo.mark_undone(record["id"])
        lines = [f"{r['id']}: {r['label']}" for r in records]
        lines += [f"Not changed: {k.get('path') or k['setting']}. {k['why']}" for k in outcome.get("kept", [])]
        lines += [f"Failed: {problem}" for problem in outcome.get("problems", [])]
        return lines

    def restore(self, action_id: int) -> str:
        """Put home folders and /etc back to a restore point. A new one is made first."""
        record = self._undo.get(action_id)
        if record["kind"] != "checkpoint":
            raise ActionError(f"Action {action_id} has no full restore point; use undo")
        self._safety_checkpoint(f"before restoring {action_id}")
        self._put_back(record, whole=True)
        return f"Restored {', '.join(record['covers'])} from before action {action_id}"

    def _safety_checkpoint(self, label: str) -> None:
        self._undo.checkpoint(self._id, label, safety=True)

    def _put_back(self, record: dict, whole: bool = False) -> None:
        if record["kind"] == "reverse":
            self._current.collecting = []
            try:
                getattr(self, record["action"])(**record["args"])
            finally:
                self._current.collecting = None
            return
        if record["kind"] == "checkpoint" and not whole and self._undo.is_shared(record):
            raise ActionError(
                f"Others worked since action {record['id']}, and what it changed cannot be told from what they did. "
                f"'restore {record['id']}' puts everything back to before it, also their work"
            )
        covered = self._undo.restore(record)
        self._notice_files(["/etc/systemd/"] if record["kind"] == "checkpoint" else covered)

    def _notice_files(self, changed: list[str]) -> None:
        """After going back put these files back."""
        if any(p.startswith(f"{self._config.skills}/") for p in changed):
            self._link_skills()
        if any(p.startswith(("/etc/systemd/", "/etc/NetworkManager/")) for p in changed) and Path("/run/systemd/system").is_dir():
            # Let services notice that their files in /etc changed.
            for command in (["systemctl", "daemon-reload"], ["nmcli", "connection", "reload"]):
                if shutil.which(command[0]):
                    subprocess.run(command, capture_output=True)

    def stop(self, desk: str = "") -> str:
        """Stop every agent and everything they started, until the owner resumes.

        With the name of a hidden desktop, only the agent there and what it started.
        """
        if desk:
            self._stop_desk(desk)
            return f"The agent on {desk} is stopped"
        self._processes.stop_all()
        self._approvals.forget()
        return "Agents are stopped"

    def resume(self, desk: str = "") -> str:
        """Let agents work again after a stop, or only the one of a hidden desktop. Only for the owner."""
        if desk and desk not in self._processes.stopped_desks:
            raise ActionError(f"No agent on {desk} is stopped")
        self._processes.resume(desk)
        return "Agents can work again"


def _service_state(name: str, operation: str) -> str:
    question = "is-enabled" if operation in ("enable", "disable") else "is-active"
    return subprocess.run(["systemctl", question, "--", name], capture_output=True, text=True).stdout.strip()


def all_actions() -> dict[str, object]:
    """Every action by name, grouped the way they are written."""
    return {
        name: function
        for group in (Actions, StoreActions, SettingsActions, WebActions, AppActions, FilesActions, MachineActions,
                      WorkActions, TeamActions, MemoryActions, PermissionActions, PhoneActions, TimelineActions,
                      ModelActions, SkillActions, AutomationActions, TeachActions)  # fmt: skip
        for name, function in vars(group).items()
        if callable(function) and not name.startswith("_")
    }
