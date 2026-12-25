"""Installing Windows programs from winget's list, each in a Windows folder of its own.

A folder of its own means that programs cannot break each other, and that
removing one leaves nothing behind. Proton, started by umu-run, runs them.
"""

import contextlib
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import threading
import urllib.error
import urllib.request
import zipfile
from collections.abc import Callable
from pathlib import Path

from .base import ActionError
from .processes import environment

ABOUT = "zorvak-app.json"
GOOD_TYPES = {"exe", "inno", "nullsoft", "burn", "msi", "wix", "zip", "portable"}
QUIET = {"inno": "/SP- /VERYSILENT /SUPPRESSMSGBOXES /NORESTART", "nullsoft": "/S", "burn": "/quiet /norestart",
         "msi": "/qn /norestart", "wix": "/qn /norestart"}  # fmt: skip
NOT_THE_PROGRAM = re.compile(
    r"unins|remove|read ?me|help|manual|licen|website|home ?page|on the web|release notes|what.?s new|change ?log|"
    r"report|crash|update|setup|redist|documentation|faq|support", re.I)  # fmt: skip
FROM_WINDOWS = {"common files", "internet explorer", "windows media player", "windows nt"}
PROTON = Path("/usr/share/zorvakos/proton")  # has the packed Proton that comes with the system
UNPACK = """
set -e
mkdir -p "$1"
new=$(mktemp -d "$1/.proton-XXXXXX")
tar -xzf "$3" -C "$new" --strip-components=1
chmod 0755 "$new"
mv -T "$new" "$1/$2"
"""
_unpacking = threading.Lock()


def proton_env(prefix: Path, home: Path) -> dict[str, str]:
    """What umu-run needs to know to run a program in this Windows folder.

    Proton is unpacked in the person's home folder, where Steam keeps its own:
    it writes in its folder, and what it runs in cannot see /usr.
    """
    env = {"WINEPREFIX": str(prefix), "GAMEID": "umu-default"}
    for packed in PROTON.glob("*.tar.gz"):
        folder, name = home / ".local/share/Steam/compatibilitytools.d", packed.name.removesuffix(".tar.gz")
        with _unpacking:
            if not (folder / name / "proton").is_file():
                owner = home.stat()
                command = ["sh", "-c", UNPACK, "unpack", str(folder), name, str(packed)]
                result = subprocess.run(command, user=owner.st_uid, group=owner.st_gid, extra_groups=[], cwd="/",
                                        env={"PATH": "/usr/bin:/bin"}, capture_output=True, text=True)  # fmt: skip
                if result.returncode:
                    raise ActionError(f"Proton could not be unpacked: {result.stderr.strip()}")
        env["PROTONPATH"] = str(folder / name)
    return env


def choose_installer(manifest: dict) -> dict:
    """The installer that suits this computer, with what holds for all of them filled in."""
    found = []
    for installer in manifest.get("Installers") or []:
        shared = {k: v for k, v in manifest.items() if k != "Installers"}
        one = {**shared, **installer}
        one["InstallerSwitches"] = {**(manifest.get("InstallerSwitches") or {}), **(installer.get("InstallerSwitches") or {})}
        kind = one.get("InstallerType", "")
        if kind == "zip" and one.get("NestedInstallerType", "") not in GOOD_TYPES - {"zip"}:
            continue
        if kind in GOOD_TYPES and one.get("Architecture") in ("x64", "x86", "neutral"):
            found.append(one)
    if not found:
        raise ActionError("There is no installer for it that can run here; it may need the Microsoft Store or ARM")
    return min(found, key=lambda i: (
        i["Architecture"] != "x64", not str(i.get("InstallerLocale") or "en-US").startswith("en"),
        i["InstallerType"] in ("portable", "zip"), i.get("Scope") == "user",
    ))  # fmt: skip


def quiet_switches(installer: dict, kind: str) -> list[str] | None:
    """What makes an installer ask nothing, or None when it has no such way."""
    switches = installer["InstallerSwitches"]
    quiet = switches.get("Silent") or switches.get("SilentWithProgress") or QUIET.get(kind)
    if not quiet:
        return None
    return split_windows(f"{quiet} {switches.get('Custom') or ''}")


def split_windows(text: str) -> list[str]:
    """Split a command line as Windows does: quotes keep spaces together and backslashes stay."""
    return [part.replace('"', "") for part in re.findall(r'(?:[^\s"]|"[^"]*")+', text)]


def download(url: str, target: Path, sha256: str, tell: Callable[[int, int], None]) -> None:
    """Save a file, and refuse it when it is not exactly the one that winget's people checked."""
    if not url.lower().startswith(("https://", "http://")):
        raise ActionError(f"{url} is not a web address")
    request = urllib.request.Request(url, headers={"User-Agent": "ZorvakOS-store"})
    digest, done = hashlib.sha256(), 0
    try:
        with urllib.request.urlopen(request, timeout=60) as answer, open(target, "wb") as file:
            size = int(answer.headers.get("Content-Length") or 0)
            while part := answer.read(1 << 20):
                file.write(part)
                digest.update(part)
                done += len(part)
                tell(done, size)
    except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
        raise ActionError(f"{url} did not answer: {getattr(error, 'reason', error)}") from None
    if digest.hexdigest() != sha256.lower():
        target.unlink()
        raise ActionError("The download is not the file that winget lists, so it was not opened. "
                          "Its maker may have just put out a new version; try again tomorrow")  # fmt: skip


def linux_path(prefix: Path, windows_path: str) -> Path | None:
    """Where a path such as C:\\Program Files\\A.exe is; Windows does not mind upper and lower case."""
    if windows_path[1:3] != ":\\" or windows_path[0].lower() != "c":
        return None
    place = prefix / "drive_c"
    for name in windows_path[3:].split("\\"):
        if name in ("", "."):
            continue
        if name == "..":
            return None
        exact = place / name
        if not exact.exists():
            exact = next((p for p in place.iterdir() if p.name.lower() == name.lower()), None) if place.is_dir() else None
        if exact is None:
            return None
        place = exact
    return place


def read_shortcut(data: bytes) -> tuple[str, str]:
    """The program a Windows shortcut (.lnk) opens, and what it passes to it."""
    if len(data) < 76 or data[:4] != b"\x4c\0\0\0":
        return "", ""
    flags, place, target = struct.unpack_from("<I", data, 20)[0], 76, ""
    if flags & 1:  # the list of folders in Explorer's own form
        place += 2 + struct.unpack_from("<H", data, place)[0]
    if flags & 2:
        size, header, kind = struct.unpack_from("<3I", data, place)
        if kind & 1:
            wide = struct.unpack_from("<I", data, place + 28)[0] if header >= 36 else 0
            if wide:
                raw = data[place + wide : place + size]
                target = raw.decode("utf-16-le", "replace").split("\0")[0]
            else:
                start = place + struct.unpack_from("<I", data, place + 16)[0]
                target = data[start : place + size].split(b"\0")[0].decode("cp1252", "replace")
        place += size
    strings = {}
    for bit in (4, 8, 16, 32, 64):  # description, relative path, folder, arguments, icon
        if flags & bit:
            count = struct.unpack_from("<H", data, place)[0]
            width = 2 if flags & 128 else 1
            raw = data[place + 2 : place + 2 + count * width]
            strings[bit] = raw.decode("utf-16-le" if width == 2 else "cp1252", "replace")
            place += 2 + count * width
    return target, strings.get(32, "")


def find_programs(prefix: Path, name: str) -> list[dict]:
    """What the installer put in the Start menu or on the desktop, or else the most likely .exe."""
    drive = prefix / "drive_c"
    places = [drive / "ProgramData/Microsoft/Windows/Start Menu", drive / "users/Public/Desktop"]
    for user in (drive / "users").glob("*"):
        places += [user / "AppData/Roaming/Microsoft/Windows/Start Menu", user / "Desktop"]
    found: dict[Path, dict] = {}
    for place in places:
        for link in sorted(place.rglob("*.lnk")) if place.is_dir() and not place.is_symlink() else []:
            try:
                target, arguments = read_shortcut(link.read_bytes())
            except (struct.error, OSError):
                continue
            program = linux_path(prefix, target)
            if (program and program.suffix.lower() == ".exe" and program not in found
                    and drive / "windows" not in program.parents and not NOT_THE_PROGRAM.search(link.stem)):  # fmt: skip
                found[program] = {"name": link.stem, "path": str(program), "arguments": split_windows(arguments)}
    if found:
        return list(found.values())
    words = [w for w in re.findall(r"\w+", name.lower()) if len(w) > 2]
    others = []
    for folder in (drive / "Program Files", drive / "Program Files (x86)", *(drive / "users").glob("*/AppData/Local/*")):
        for program in folder.rglob("*") if folder.is_dir() else []:
            inside = program.relative_to(folder).parts[0].lower()
            if program.suffix.lower() == ".exe" and inside not in FROM_WINDOWS and not NOT_THE_PROGRAM.search(program.stem):
                others.append(program)
    others.sort(key=lambda p: (sum(w in p.stem.lower() for w in words), p.stat().st_size), reverse=True)
    return [{"name": name, "path": str(others[0]), "arguments": []}] if others else []


def unpack_program(archive: Path, installer: dict, target: Path) -> list[str]:
    """Take a program out of its archive, or put a single .exe in place. Gives the programs in it."""
    target.mkdir(parents=True, exist_ok=True)
    if installer["InstallerType"] == "portable":
        name = Path(urllib.request.unquote(installer["InstallerUrl"].split("?")[0])).name
        name = name if name.lower().endswith(".exe") else "program.exe"
        shutil.copy(archive, target / name)
        return [str(target / name)]
    try:
        with zipfile.ZipFile(archive) as bundle:
            bundle.extractall(target)
    except zipfile.BadZipFile:
        raise ActionError("The download is not a proper archive") from None
    programs = []
    for file in installer.get("NestedInstallerFiles") or []:
        path = target / file["RelativeFilePath"].replace("\\", "/")
        if target not in Path(os.path.normpath(path)).parents or not path.is_file():
            raise ActionError(f"{file['RelativeFilePath']} is missing in the download")
        programs.append(str(path))
    if not programs:
        raise ActionError("winget does not say which file in the download is the program")
    return programs


def save_icon(program: Path, target: Path) -> bool:
    """Take the largest icon out of a Windows program."""
    if not shutil.which("wrestool"):
        return False
    group = target.with_suffix(".ico")
    try:
        first = subprocess.run(["wrestool", "-l", "-t14", str(program)], capture_output=True, text=True, timeout=30)
        name = re.search(r"--name=('?)(.+?)\1 ", first.stdout)
        if not name:
            return False
        with open(group, "wb") as file:
            subprocess.run(["wrestool", "-x", "-t14", f"-n{name[2]}", str(program)], stdout=file,
                           stderr=subprocess.DEVNULL, timeout=30)  # fmt: skip
        sizes = subprocess.run(["icotool", "-l", str(group)], capture_output=True, text=True, timeout=30).stdout
        rows = [(int(w), int(d), int(i)) for i, w, d in re.findall(r"--index=(\d+) --width=(\d+) .*?--bit-depth=(\d+)", sizes)]
        if not rows:
            return False
        subprocess.run(["icotool", "-x", f"-i{max(rows)[2]}", "-o", str(target), str(group)],
                       capture_output=True, timeout=30)  # fmt: skip
        return target.exists()
    except subprocess.TimeoutExpired:
        return False
    finally:
        group.unlink(missing_ok=True)


def menu_entry(name: str, prefix: Path, home: Path, program: dict, icon: str) -> str:
    """What puts a Windows program in the menu, for people as well as agents."""

    def quoted(text: str) -> str:
        text = re.sub(r'(["`$\\])', r"\\\1", text).replace("\\", "\\\\").replace("%", "%%")
        return f'"{text}"'

    variables = [f"{name}={value}" for name, value in proton_env(prefix, home).items()]
    command = ["env", *variables, "umu-run", program["path"], *program["arguments"]]
    folder = str(Path(program["path"]).parent).replace("\\", "\\\\")
    return (f"[Desktop Entry]\nType=Application\nName={' '.join(name.split())}\nComment=Windows program\n"
            f"Exec={' '.join(quoted(c) for c in command)}\nPath={folder}\nIcon={icon or 'application-x-ms-dos-executable'}\n"
            f"Categories=Utility;\n")  # fmt: skip


def read_about(prefix: Path) -> dict | None:
    try:
        return json.loads((prefix / ABOUT).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def programs_in(prefix: Path) -> list[int]:
    """What runs in a Windows folder now."""
    pids = [int(p.name) for p in Path("/proc").glob("[0-9]*")]
    return [pid for pid in pids if environment(pid).get("WINEPREFIX") == str(prefix)]


def end_programs(prefix: Path) -> None:
    """End what still runs in a Windows folder, so that nothing writes into it any more."""
    for pid in programs_in(prefix):
        with contextlib.suppress(OSError):
            os.kill(pid, 9)
