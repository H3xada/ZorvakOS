"""The app store: finding, installing, opening and removing programs, Linux and Windows alike.

The ZorvakOS Store app and agents both use these actions. catalog.py has the
list of programs and windows_apps.py installs the Windows ones.
"""

import contextlib
import json
import os
import pwd
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Literal

from .base import ActionError, Base, system
from .catalog import CATEGORIES, WINDOWS, Catalog, add_flathub
from .desktop import find_desktop
from .processes import Stopped
from .windows_apps import (
    ABOUT, choose_installer, download, end_programs, find_programs, menu_entry, quiet_switches, read_about,
    proton_env, save_icon, unpack_program,
)  # fmt: skip

STORE_APP = "zorvak-store"
EXPORTS = Path("/var/lib/flatpak/exports/share")
INSTALL_LIMIT = 3600
LINGERS = 20  # seconds that an installer may stay open after its program is in place


class StoreActions(Base):
    def __init__(self, *args):
        super().__init__(*args)
        self._catalog = Catalog(self._config.state / "catalog")
        self._installing: dict[str, dict] = {}
        self._catalog_lock = threading.Lock()

    def _list(self) -> Catalog:
        with self._catalog_lock:
            self._catalog.ready()
        return self._catalog

    # Finding

    def app_search(self, query: str, source: Literal["any", "linux", "windows"] = "any", category: str = "",
                   count: int = 20) -> list[dict]:  # fmt: skip
        """Search the store: Linux programs from Flathub and Windows programs from winget. The ids go to app_install.

        With an empty query it lists programs to start with, or those of a category:
        AudioVideo, Development, Education, Game, Graphics, Network, Office,
        Science, System or Utility. Windows programs have no categories, and
        not every one of them works here, so take the Linux one when both exist.
        """
        if category and category not in CATEGORIES:
            raise ActionError(f"There is no category {category!r}, only: {', '.join(CATEGORIES)}")
        found = self._list().search(query, category, source, count)
        installed = {app["id"] for app in self.app_list()}
        return [{"id": app["id"], "name": app["name"], "summary": app["summary"] or app["words"][:120],
                 "source": _source(app["id"]), "installed": app["id"] in installed, "icon": app["icon"]}
                for app in found]  # fmt: skip

    def app_details(self, app_id: str) -> dict:
        """Read about a program in the store: what it does, who makes it, its version, license and website."""
        app = self._known(app_id)
        facts = {"id": app["id"], "name": app["name"], "summary": app["summary"], "source": _source(app["id"]),
                 "installed": app["id"] in {a["id"] for a in self.app_list()}, "version": app["version"],
                 "icon": app["icon"]}  # fmt: skip
        if facts["source"] == "linux":
            return facts | {k: app[k] for k in ("description", "publisher", "license", "homepage", "verified", "pictures")}
        manifest = self._list().manifest(app)
        facts |= {
            "summary": manifest.get("ShortDescription") or "", "description": manifest.get("Description") or "",
            "publisher": manifest.get("Publisher") or "", "license": manifest.get("License") or "",
            "homepage": manifest.get("PackageUrl") or manifest.get("PublisherUrl") or "",
            "version": manifest["PackageVersion"], "verified": False, "pictures": [],
        }  # fmt: skip
        try:
            installer = choose_installer(manifest)
            facts["asks_questions"] = _is_interactive(installer)
            facts["download"] = installer["InstallerUrl"]
        except ActionError as error:
            facts["cannot_install"] = str(error)
        return facts

    def _known(self, app_id: str) -> dict:
        found = self._list().get(app_id) or self._list().get(WINDOWS + app_id)
        if found is None:
            raise ActionError(f"The store has no program with the id {app_id!r}; app_search finds ids")
        return found

    # Installing

    def app_install(self, app_id: str) -> str:
        """Install a program from the store by id, such as org.mozilla.firefox or windows:7zip.7zip. Can be undone.

        A Windows program gets a Windows folder of its own. The first one also
        downloads Proton, which takes some minutes. If its installer asks
        questions, they are on the screen to be answered.
        """
        if not app_id.startswith(WINDOWS) and app_id in self._installed():
            return f"{app_id} is already installed"
        try:
            app = self._known(app_id)
        except ActionError:
            if app_id.startswith(WINDOWS) or not re.fullmatch(r"[\w-]+(\.[\w-]+){2,}", app_id):
                raise
            app = {"id": app_id}  # flatpak knows best what is on Flathub
        app_id = app["id"]
        with self._at_work(app_id, "Installing"):
            if _source(app_id) == "windows":
                return self._install_windows(app)
            self._flatpak(app_id, "install", "flathub", app_id)
            self._reversible(f"install {app_id}", "app_remove", app_id=app_id)
        return f"Installed {app_id}"

    @contextlib.contextmanager
    def _at_work(self, app_id: str, step: str):
        with self._catalog_lock:
            if app_id in self._installing:
                raise ActionError(f"{app_id} is being worked on already")
            self._installing[app_id] = {"step": step, "percent": -1}
        try:
            yield
        finally:
            self._installing.pop(app_id, None)

    def _tell_progress(self, app_id: str, step: str, percent: int = -1) -> None:
        if app_id in self._installing:
            self._installing[app_id] = {"step": step, "percent": percent}

    def app_progress(self) -> dict:
        """See how far the installs, updates and removals are that run now. A percent of -1 is unknown."""
        return dict(self._installing)

    def _flatpak(self, app_id: str, operation: str, *what: str) -> None:
        """Change Flathub programs, and follow how far it is."""
        if operation == "install":
            add_flathub()
        command = ["flatpak", operation, "--system", "-y", *(what[:1] if operation == "install" else ()), "--",
                   *(what[1:] if operation == "install" else what)]  # fmt: skip
        env = {**os.environ, "LC_ALL": "C.UTF-8"}
        with subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              text=True, errors="replace", env=env) as work:  # fmt: skip
            last = []
            for line in work.stdout:
                if part := re.search(r"^\s*(\w+)(?: (\d+)/(\d+))?….*?(\d+)%", line):
                    number, total = int(part[2] or 1), int(part[3] or 1)
                    self._tell_progress(app_id, part[1], ((number - 1) * 100 + int(part[4])) // total)
                elif line.strip():
                    last = [*last[-9:], line.strip()]
        if work.returncode != 0:
            raise ActionError(f"flatpak could not {operation} {app_id}: {' '.join(last)}")

    def _install_windows(self, app: dict) -> str:
        name = app["id"].removeprefix(WINDOWS)
        prefix = self._prefix(_folder_name(name))
        about = read_about(prefix)
        if about and about["version"] == app["version"]:
            return f"{app['id']} is already installed"
        manifest = self._list().manifest(app)
        installer = choose_installer(manifest)
        if about is None and prefix.is_dir():  # left by an install that was cut off, such as by a power loss
            end_programs(prefix)
            shutil.rmtree(prefix)
        is_new = about is None
        if not is_new:
            self._keep(f"update {app['id']}", [prefix, *self._menu_files(prefix)])
        desktop = find_desktop()
        account = pwd.getpwnam(desktop.user)
        # Next to the Windows folder, because Proton shows programs only a part of the disk.
        self._make_parents(prefix)
        cache = prefix.parent / f".{prefix.name}.download"
        cache.mkdir(exist_ok=True)
        try:
            url = installer["InstallerUrl"]
            ending = {"msi": ".msi", "wix": ".msi", "zip": ".zip"}.get(installer["InstallerType"], ".exe")
            file = cache / f"installer{ending}"

            def tell(done: int, size: int) -> None:
                self._stop_check()
                self._tell_progress(app["id"], "Downloading", 100 * done // size if size else -1)

            download(url, file, installer["InstallerSha256"], tell)
            os.chown(cache, account.pw_uid, account.pw_gid)
            programs = self._run_installer(app, installer, file, prefix, account)
        except BaseException:
            if is_new:
                end_programs(prefix)
                shutil.rmtree(prefix, ignore_errors=True)
            raise
        finally:
            shutil.rmtree(cache, ignore_errors=True)
        if not programs:
            shutil.rmtree(prefix, ignore_errors=True) if is_new else None
            raise ActionError(f"The installer of {app['name']} ended, but left no program behind")
        self._put_in_menu(app, manifest, prefix, programs, account)
        if is_new:
            self._reversible(f"install {app['id']}", "app_remove", app_id=app["id"])
        return f"Installed {app['id']}: {', '.join(p['name'] for p in programs)}"

    def _run_installer(self, app: dict, installer: dict, file: Path, prefix: Path, account: pwd.struct_passwd) -> list[dict]:
        kind = installer["InstallerType"]
        self._tell_progress(app["id"], "Preparing Windows")
        if not (prefix / "drive_c/windows").is_dir():
            # Makes the Windows folder, and gets what Proton runs in the first time.
            self._umu(prefix, ["wineboot"])
        if kind in ("zip", "portable"):
            nested = installer.get("NestedInstallerType", "portable") if kind == "zip" else "portable"
            home = prefix / "drive_c/Program Files" / (re.sub(r"[^\w .+-]", "", app["name"]).strip(" .") or "Program")
            place = home if nested == "portable" else file.parent / "unpacked"
            unpacked = unpack_program(file, installer, place)
            for path in (place, *place.rglob("*")):
                os.chown(path, account.pw_uid, account.pw_gid, follow_symlinks=False)
            if nested == "portable":
                many = len(unpacked) > 1
                return [{"name": Path(p).stem if many else app["name"], "path": p, "arguments": []} for p in unpacked]
            file, kind = Path(unpacked[0]), nested
        else:
            os.chown(file, account.pw_uid, account.pw_gid)
        switches = quiet_switches(installer, kind)
        self._tell_progress(app["id"], "Installing" if switches is not None else "Answer the installer on the screen")
        command = ["msiexec", "/i", "Z:" + str(file).replace("/", "\\")] if kind in ("msi", "wix") else [str(file)]
        self._umu(prefix, [*command, *(switches or [])], done=lambda: bool(find_programs(prefix, app["name"])))
        return find_programs(prefix, app["name"])

    def _umu(self, prefix: Path, command: list[str], done=None) -> None:
        """Run something in a Windows folder as the person at the desktop, and wait for its end.

        Some installers open their program at the end and wait for it. So when
        the program is in place and nothing changed for a while, that is the end.
        """
        log = self._config.state / "apps" / f"{self._id}.log"
        log.parent.mkdir(exist_ok=True, mode=0o700)
        with open(log, "ab") as output:
            work = self._start_installer(["umu-run", *command], proton_env(prefix, find_desktop().home), output)
        started, settled = time.monotonic(), None
        while work.poll() is None:
            self._stop_check()
            if time.monotonic() - started > INSTALL_LIMIT:
                end_programs(prefix)
                raise ActionError("The installer did not finish within an hour")
            if done and done():
                settled = settled or time.monotonic()
                if time.monotonic() - settled > LINGERS:
                    return
            time.sleep(0.5)
        if work.returncode != 0 and not (done and done()):
            raise ActionError(f"{command[0] or 'Proton'} failed ({work.returncode}): "
                              f"{log.read_text(errors='replace')[-1500:]}")  # fmt: skip

    def _start_installer(self, command: list[str], variables: dict, output) -> subprocess.Popen:
        """Start something on the desktop. What a person began in the Store is not ended by stopping the agents."""
        desktop = find_desktop()
        io = {"stdin": subprocess.DEVNULL, "stdout": output, "stderr": subprocess.STDOUT}
        if self._by_person and Path("/run/systemd/system").is_dir():
            settings = [f"--setenv={k}={v}" for k, v in {**desktop.env, **variables}.items()]
            session = [f"{k}={desktop.env[k]}" for k in ("XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS")]
            return subprocess.Popen(["runuser", "-u", desktop.user, "--", "env", *session, "systemd-run", "--user",
                                     "--quiet", "--collect", "--wait", "--pipe", *settings, "--", *command], **io)  # fmt: skip
        return self._processes.start(command, user=desktop.user, env={**desktop.env, **variables}, **io)

    @property
    def _by_person(self) -> bool:
        return self._current.caller["via"] == "app"

    def _stop_check(self) -> None:
        if self._processes.stopped and not self._by_person:
            raise Stopped

    def _put_in_menu(self, app: dict, manifest: dict, prefix: Path, programs: list[dict], account: pwd.struct_passwd) -> None:
        folder = find_desktop().home / ".local/share/applications"
        self._make_parents(folder)
        for old in self._menu_files(prefix):
            old.unlink(missing_ok=True)
        entries = []
        for number, program in enumerate(programs, 1):
            icon = prefix / f"zorvak-icon-{number}.png"
            has_icon = save_icon(Path(program["path"]), icon)
            entry = folder / f"zorvak-{prefix.name}{f'-{number}' if number > 1 else ''}.desktop"
            entry.write_text(menu_entry(program["name"], prefix, find_desktop().home, program, str(icon) if has_icon else ""), encoding="utf-8")
            entries.append({**program, "menu": str(entry), "icon": str(icon) if has_icon else ""})
            for path in (entry, icon) if has_icon else (entry,):
                os.chown(path, account.pw_uid, account.pw_gid)
        about = {"id": app["id"], "name": app["name"], "version": app["version"], "programs": entries,
                 "publisher": manifest.get("Publisher") or ""}  # fmt: skip
        (prefix / ABOUT).write_text(json.dumps(about, ensure_ascii=False, indent=1), encoding="utf-8")
        os.chown(prefix / ABOUT, account.pw_uid, account.pw_gid)

    def _menu_files(self, prefix: Path) -> list[Path]:
        folder = find_desktop().home / ".local/share/applications"
        return [f for f in folder.glob(f"zorvak-{prefix.name}*.desktop") if re.fullmatch(r"(-\d+)?", f.stem[7 + len(prefix.name) :])]

    def app_remove(self, app_id: str) -> str:
        """Remove an installed program. A Linux program's own data stays, a Windows one goes whole. Can be undone."""
        if not app_id.startswith(WINDOWS):
            with self._at_work(app_id, "Removing"):
                self._flatpak(app_id, "uninstall", app_id)
            self._reversible(f"remove {app_id}", "app_install", app_id=app_id)
            return f"Removed {app_id}"
        prefix = self._prefix(_folder_name(app_id.removeprefix(WINDOWS)))
        if read_about(prefix) is None:
            raise ActionError(f"{app_id} is not installed")
        with self._at_work(app_id, "Removing"):
            end_programs(prefix)
            files = [prefix, *self._menu_files(prefix)]
            self._keep(f"remove {app_id}", files)
            shutil.rmtree(prefix)
            for file in files[1:]:
                file.unlink(missing_ok=True)
        return f"Removed {app_id}"

    def app_update(self, app_id: str = "") -> str:
        """Bring one program up to date, or all of them. For Linux programs this cannot be undone."""
        if app_id.startswith(WINDOWS):
            return self.app_install(app_id)
        with self._at_work(app_id or "all", "Updating"):
            self._flatpak(app_id or "all", "update", *([app_id] if app_id else []))
        if app_id:
            return f"{app_id} is up to date"
        done = ["Linux programs are up to date"]
        newer = [a for a in self.app_list() if a["update"]]
        for app in newer:
            try:
                done.append(self._install_windows_logged(app["id"]))
            except ActionError as error:
                done.append(f"{app['id']} could not be updated: {error}")
        return ". ".join(done)

    def _install_windows_logged(self, app_id: str) -> str:
        """Each program gets a step of its own in the log, so that each can be undone by itself."""
        own = self._id
        reply = self._run_step("app_install", {"app_id": app_id}, self._current.caller)
        self._current.id = own
        if not reply["ok"]:
            raise ActionError(reply["error"])
        return reply["result"]

    # What is installed

    def app_list(self) -> list[dict]:
        """List the programs installed from the store, Linux and Windows. An update names the newer version."""
        found = []
        if shutil.which("flatpak"):
            rows = system("flatpak", "list", "--app", "--columns=application,name,version")
            for row in rows.splitlines():
                app_id, name, version = (*row.split("\t"), "", "")[:3]
                menu = EXPORTS / f"applications/{app_id}.desktop"
                icon = next((i for size in ("128x128", "scalable", "256x256", "64x64")
                             for i in EXPORTS.glob(f"icons/hicolor/{size}/apps/{app_id}.*")), "")  # fmt: skip
                found.append({"id": app_id, "name": name or app_id, "source": "linux", "version": version, "update": "",
                              "menu": str(menu) if menu.exists() else "", "icon": str(icon)})  # fmt: skip
        with contextlib.suppress(RuntimeError, OSError):  # nobody at the desktop has no Windows programs
            for prefix in self._prefix("x").parent.glob("*"):
                if about := read_about(prefix):
                    first = about["programs"][0]
                    newest = self._catalog.get(about["id"]) if self._catalog.file.exists() else None
                    update = newest["version"] if newest and newest["version"] != about["version"] else ""
                    found.append({"id": about["id"], "name": about["name"], "source": "windows",
                                  "version": about["version"], "update": update, "menu": first["menu"],
                                  "icon": first["icon"]})  # fmt: skip
        return sorted(found, key=lambda a: a["name"].casefold())

    def app_open(self, app: str, arguments: list[str] | None = None) -> dict:
        """Open a program on the desktop: an id from app_list, or a command such as dolphin."""
        arguments = arguments or []
        if app.startswith(WINDOWS):
            prefix = self._prefix(_folder_name(app.removeprefix(WINDOWS)))
            about = read_about(prefix)
            if about is None:
                raise ActionError(f"{app} is not installed")
            program = about["programs"][0]
            self._check_free(prefix)
            return self._open_in_desktop(["umu-run", program["path"], *program["arguments"], *arguments],
                                         proton_env(prefix, find_desktop().home))  # fmt: skip
        command = ["flatpak", "run", app] if app in self._installed() else [app]
        return self._open_in_desktop([*command, *arguments])

    def app_show(self, app_id: str = "") -> dict:
        """Open the ZorvakOS Store for the person at the screen, at a program if one is named."""
        return self._open_in_desktop([STORE_APP, *([self._known(app_id)["id"]] if app_id else [])])

    @staticmethod
    def _installed() -> list[str]:
        if not shutil.which("flatpak"):
            return []
        return system("flatpak", "list", "--app", "--columns=application").splitlines()


def _source(app_id: str) -> str:
    return "windows" if app_id.startswith(WINDOWS) else "linux"


def _folder_name(name: str) -> str:
    return "store-" + re.sub(r"[^\w-]", "-", name)


def _is_interactive(installer: dict) -> bool:
    kind = installer["InstallerType"]
    if kind == "zip":
        kind = installer.get("NestedInstallerType", "portable")
    return kind != "portable" and quiet_switches(installer, kind) is None
