"""Finding the desktop an action is for, so agents can open programs in it.

That is the person's own, or the hidden desktop of the agent that asked (desks.py).
"""

import contextlib
import pwd
import shlex
import stat
import subprocess
from collections.abc import Iterator
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path

RUNTIME_ROOT = Path("/run/user")
SESSION_KEYS = {
    "DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY", "XDG_CURRENT_DESKTOP", "XDG_DATA_DIRS",
    "XDG_CONFIG_DIRS", "XDG_SESSION_TYPE", "KDE_FULL_SESSION", "KDE_SESSION_VERSION", "LANG",
}  # fmt: skip


@dataclass
class Desktop:
    user: str
    home: Path
    env: dict[str, str]


def _is_socket(path: Path) -> bool:
    try:
        return stat.S_ISSOCK(path.stat().st_mode)
    except OSError:
        return False


_desk: ContextVar = ContextVar("desk", default=None)


def current_desk():
    """The hidden desktop that what runs now is for, or None for the person's."""
    return _desk.get()


@contextlib.contextmanager
def on(desk) -> Iterator[None]:
    """Everything inside is for this hidden desktop, or for the person's with None. Threads do not take it over."""
    before = _desk.set(desk)
    try:
        yield
    finally:
        _desk.reset(before)


def sockets(root: Path, pattern: str) -> list[Path]:
    """Where ZorvakOS's own programs on this desktop answer; root holds the folders of signed-in people."""
    desk = current_desk()
    return sorted(root.glob(f"*/{pattern}") if desk is None else desk.runtime.glob(pattern))


def find_desktop() -> Desktop:
    desk = current_desk()
    return find_person() if desk is None else desk.desktop()


def find_person() -> Desktop:
    for runtime in sorted(RUNTIME_ROOT.glob("*")):
        if not runtime.name.isdigit() or int(runtime.name) < 1000:
            continue
        displays = [p for p in sorted(runtime.glob("wayland-*")) if _is_socket(p)]
        if not displays:
            continue
        try:
            account = pwd.getpwuid(int(runtime.name))
        except KeyError:
            continue
        env = {
            "XDG_RUNTIME_DIR": str(runtime),
            "DBUS_SESSION_BUS_ADDRESS": f"unix:path={runtime}/bus",
            "WAYLAND_DISPLAY": displays[0].name,
        }
        env.update(_session_environment(account, env))
        return Desktop(account.pw_name, Path(account.pw_dir), env)
    raise RuntimeError("Nobody is signed in to the desktop, so there is no screen to use")


def _session_environment(account: pwd.struct_passwd, env: dict[str, str]) -> dict[str, str]:
    """What the desktop told systemd about itself, such as the X11 display."""
    try:
        result = subprocess.run(
            ["systemctl", "--user", "show-environment"],
            env={**env, "HOME": account.pw_dir, "PATH": "/usr/bin"},
            user=account.pw_uid, group=account.pw_gid, extra_groups=[],
            capture_output=True, text=True, timeout=5,
        )  # fmt: skip
    except (OSError, subprocess.SubprocessError):
        return {}
    found = {}
    for line in result.stdout.splitlines():
        key, _, value = line.partition("=")
        if key in SESSION_KEYS and value:
            if value.startswith("$'"):
                value = value[1:]
            found[key] = "".join(shlex.split(value))
    return found
