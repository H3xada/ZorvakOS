"""The settings of this computer by name, each with its value and what it can be.

The ZorvakOS Settings app shows this list to people, and the setting actions
give it to agents, so both always see and change the same things. KDE keeps and
applies most of them. KDE also describes its other settings in files, and those
can be found and changed here too, by an id such as kwinrc/Windows/FocusPolicy.
"""

import configparser
import json
import math
import os
import pwd
import re
import subprocess
import threading
import xml.etree.ElementTree as ElementTree
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

from .base import ActionError, system
from .desktop import Desktop, find_desktop, on

SCHEMAS = Path("/usr/share/config.kcfg")
PROGRAMS = [Path("/usr/share/applications"), Path("/var/lib/flatpak/exports/share/applications")]
BATTERIES = Path("/sys/class/power_supply")
KCFG = "{http://www.kde.org/standards/kcfg/1.0}"
COLORS = {"red": "#e5132b", "orange": "#e9643a", "yellow": "#e8cb2d", "green": "#3bb566", "blue": "#3daee9",
          "purple": "#926ee4", "pink": "#e93a9a", "gray": "#686b6f"}  # fmt: skip
YES, NO = {"on", "true", "yes", "1"}, {"off", "false", "no", "0"}
RESET = "default"
BACKGROUND = "/usr/libexec/zorvak-background"
# The name of each page, and the pages of KDE's own settings that go further.
PAGES = {
    "look": ("Look", {"kcm_lookandfeel": "Themes", "kcm_colors": "Colors", "kcm_wallpaper": "Wallpaper",
                      "kcm_fonts": "Fonts", "kcm_cursortheme": "Pointer", "kcm_animations": "Animations"}),
    "screen": ("Screen", {"kcm_kscreen": "Arrange screens", "kcm_nightlight": "Night light",
                          "kcm_access": "Accessibility"}),
    "sound": ("Sound", {"kcm_pulseaudio": "Volume of each program", "kcm_notifications": "Notifications",
                        "kcm_soundtheme": "System sounds"}),
    "network": ("Network", {"kcm_networkmanagement": "Connections and VPN", "kcm_bluetooth": "Bluetooth devices"}),
    "power": ("Power", {"kcm_powerdevilprofilesconfig": "Energy saving", "kcm_screenlocker": "Screen locking"}),
    "input": ("Mouse and keyboard", {"kcm_mouse": "Mouse", "kcm_touchpad": "Touchpad", "kcm_keyboard": "Keyboard",
                                     "kcm_keys": "Shortcuts", "kcm_gamecontroller": "Game controllers"}),
    "time": ("Time and language", {"kcm_clock": "Date and time", "kcm_regionandlang": "Region and language"}),
    "apps": ("Default apps", {"kcm_componentchooser": "Default programs", "kcm_filetypes": "File types",
                              "kcm_autostart": "Autostart"}),
    "system": ("System", {"kcm_users": "Users", "kcm_about-distro": "About this system"}),
}  # fmt: skip
OPENS = {
    "browser": ("Web browser", ["x-scheme-handler/https", "x-scheme-handler/http", "text/html"]),
    "files": ("File manager", ["inode/directory"]),
    "editor": ("Text editor", ["text/plain"]),
    "pictures": ("Pictures", ["image/png", "image/jpeg", "image/webp", "image/gif"]),
    "video": ("Videos", ["video/mp4", "video/x-matroska", "video/webm"]),
    "music": ("Music", ["audio/mpeg", "audio/flac", "audio/x-vorbis+ogg"]),
    "documents": ("PDF documents", ["application/pdf"]),
}
MINUTES = [(0, "Never"), (1, "1 minute"), (2, "2 minutes"), (5, "5 minutes"), (10, "10 minutes"), (15, "15 minutes"),
           (30, "30 minutes"), (60, "1 hour"), (120, "2 hours")]  # fmt: skip


@dataclass
class Setting:
    id: str
    label: str
    page: str
    kind: str  # switch, choice, number, picture, color or text
    read: Callable[[], object]
    write: Callable[[str], object]
    choices: Callable[[], list[tuple[object, str]]] | None = None
    low: float = 0
    high: float = 100
    step: float = 1
    unit: str = ""
    help: str = ""
    accepts: str = ""  # for agents, where the kind alone does not say it

    def described(self) -> dict:
        about = {"id": self.id, "label": self.label, "page": self.page, "kind": self.kind}
        if self.help:
            about["help"] = self.help
        if self.accepts:
            about["accepts"] = self.accepts
        try:
            about["value"] = as_text(self.read())
            if self.choices:
                about["choices"] = [{"value": as_text(v), "label": label} for v, label in self.choices()]
        except (ActionError, OSError, ValueError, KeyError, IndexError, TypeError, AttributeError) as error:
            return {**about, "unavailable": str(error) or type(error).__name__}
        if self.kind == "number":
            about |= {"low": self.low, "high": self.high, "step": self.step, "unit": self.unit}
        return about

    def meant(self, value: str) -> str:
        """The exact value for what was asked, which may be a label or in other words."""
        value, asked = value.strip(), value.strip().casefold()
        if self.kind == "switch":
            if asked not in YES | NO:
                raise ActionError(f"{self.label} can be on or off, not {value!r}")
            return "on" if asked in YES else "off"
        if self.kind == "number":
            try:
                number = float(value.removesuffix(self.unit).strip())
            except ValueError:
                raise ActionError(f"{self.label} is a number, not {value!r}") from None
            if not self.low <= number <= self.high:  # also refuses "nan"
                raise ActionError(f"{self.label} goes from {self.low:g} to {self.high:g}{self.unit}")
            return f"{number:g}"
        if self.kind == "picture" and value != RESET and not Path(value).is_file():
            raise ActionError(f"There is no picture {value!r}; give its full path")
        if self.kind == "color":
            value = COLORS.get(asked, asked)
            if value not in ("none", RESET) and not re.fullmatch("#[0-9a-f]{6}", value):
                raise ActionError(f"{value!r} is not a color such as #3daee9, nor one of none, {', '.join(COLORS)}")
            return value
        if self.choices:
            choices = [(as_text(v), label) for v, label in self.choices()]
            for matches in (lambda v, label: asked in (v.casefold(), label.casefold()),
                            lambda v, label: asked and asked in label.casefold()):  # fmt: skip
                found = [v for v, label in choices if matches(v, label)]
                if len(found) == 1 or (found and matches(found[0], "")):
                    return found[0]
            if not choices:
                raise ActionError(f"{self.label} has nothing to choose from on this computer")
            some = "; ".join(f"{v} ({label})" if v != label else v for v, label in choices[:40])
            raise ActionError(f"{self.label} cannot be {value!r}. It can be: {some}{' ...' * (len(choices) > 40)}")
        return value


def as_text(value: object) -> str:
    if isinstance(value, bool):
        return "on" if value else "off"
    return f"{value:g}" if isinstance(value, float) else str(value)


@dataclass
class KdeEntry:
    """One setting as KDE describes it in its own files."""

    file: str
    group: str
    key: str
    type: str
    label: str
    default: str
    choices: list[str] = field(default_factory=list)

    @property
    def id(self) -> str:
        return f"{self.file}/{self.group}/{self.key}"


class Settings:
    """Everything that can be set, as it is now. Made anew for each action, because it remembers answers."""

    def __init__(self):
        self._desktop: Desktop | None = None
        self._answers: dict[tuple, str] = {}
        self._files: dict[str, configparser.RawConfigParser] = {}
        self._lock = threading.RLock()

    @property
    def desktop(self) -> Desktop:
        with self._lock:
            if self._desktop is None:
                try:
                    with on(None):  # the settings are the person's, wherever the agent works
                        self._desktop = find_desktop()
                except RuntimeError as error:
                    raise ActionError(str(error)) from None
            return self._desktop

    # Asking and telling the desktop

    def person(self, *command: str, timeout: float = 30) -> str:
        """Run a tool as the person at the desktop."""
        account = pwd.getpwnam(self.desktop.user)
        identity = {}
        if account.pw_uid != os.getuid():
            identity = {"user": account.pw_uid, "group": account.pw_gid,
                        "extra_groups": os.getgrouplist(account.pw_name, account.pw_gid)}  # fmt: skip
        env = {"PATH": "/usr/bin:/usr/sbin", "HOME": account.pw_dir, "USER": account.pw_name, **self.desktop.env}
        try:
            result = subprocess.run(command, env=env, cwd="/", capture_output=True, text=True, timeout=timeout,
                                    stdin=subprocess.DEVNULL, **identity)  # fmt: skip
        except FileNotFoundError:
            raise ActionError(f"This system has no {command[0]}") from None
        except subprocess.TimeoutExpired:
            raise ActionError(f"{command[0]} did not answer") from None
        if result.returncode != 0:
            raise ActionError((result.stderr or result.stdout).strip() or f"{command[0]} failed")
        return result.stdout.strip()

    def ask(self, *command: str, person: bool = True) -> str:
        """The answer of a tool, asked once however many settings need it."""
        with self._lock:
            if command not in self._answers:
                self._answers[command] = (self.person if person else system)(*command)
            return self._answers[command]

    def ask_json(self, *command: str) -> object:
        return json.loads(self.ask(*command))

    def bus(self, *call: str) -> str:
        return self.person("busctl", "--user", "--no-pager", *call)

    # KDE's settings files

    def _file(self, name: str) -> configparser.RawConfigParser:
        with self._lock:
            if name not in self._files:
                parser = configparser.RawConfigParser(strict=False, delimiters=("=",), comment_prefixes=("#",),
                                                      default_section="\0", allow_no_value=True)  # fmt: skip
                parser.optionxform = str
                own = self.desktop.home / ".config"
                shared = self.desktop.env.get("XDG_CONFIG_DIRS") or f"{own}/kdedefaults:/etc/xdg"
                for folder in [*reversed(shared.split(":")), own]:
                    try:
                        text = Path(folder, name).read_text(encoding="utf-8", errors="replace")
                        parser.read_string("[<default>]\n" + re.sub(r"(?m)^\s+", "", text))
                    except (OSError, configparser.Error):
                        continue
                self._files[name] = parser
            return self._files[name]

    def kde(self, file: str, group: str, key: str, default: object = None) -> str | None:
        """A value from a KDE settings file. Groups inside groups are written Group][Inner, as in the file."""
        parser = self._file(file)
        value = next((parser.get(group, k) for k in (key, f"{key}[$e]", f"{key}[$i]") if parser.has_option(group, k)), None)
        if value is None:
            return None if default is None else as_text(default)
        return re.sub(r"\\([sntr\\])", lambda m: {"s": " ", "n": "\n", "t": "\t", "r": "\r"}.get(m[1], m[1]), value)

    def set_kde(self, file: str, group: str, key: str, value: str | None) -> None:
        """Change a value in a KDE settings file, or take it out, and tell the desktop."""
        groups = [part for name in group.split("][") for part in ("--group", name)]
        what = ["--delete"] if value is None else []
        self.person("kwriteconfig6", "--notify", "--file", file, *groups, "--key", key, *what, "--", value or "")
        with self._lock:
            self._files.pop(file, None)
        self._tell(file)

    def _tell(self, file: str) -> None:
        """Programs that do not notice a changed file by themselves."""
        calls = {
            "kwinrc": ("org.kde.KWin", "/KWin", "org.kde.KWin", "reconfigure"),
            "powerdevilrc": ("org.kde.Solid.PowerManagement", "/org/kde/Solid/PowerManagement",
                             "org.kde.Solid.PowerManagement", "reparseConfiguration"),
            "kscreenlockerrc": ("org.kde.screensaver", "/ScreenSaver", "org.kde.screensaver", "configure"),
        }  # fmt: skip
        signals = {
            "kxkbrc": ("/Layouts", "org.kde.keyboard", "reloadConfig"),
            "kdeglobals": ("/KGlobalSettings", "org.kde.KGlobalSettings", "notifyChange", "ii", "3", "0"),
        }
        try:
            if file in calls:
                self.bus("call", *calls[file])
            elif file in signals:
                self.bus("emit", *signals[file])
        except ActionError:
            pass  # that part of the desktop is not running, and reads the file when it starts

    def kde_entries(self) -> Iterator[KdeEntry]:
        """What KDE's own files say can be set."""
        seen = set()
        for path in sorted(SCHEMAS.glob("*.kcfg")):
            try:
                root = ElementTree.parse(path).getroot()
            except ElementTree.ParseError:
                continue
            named = root.find(f"{KCFG}kcfgfile")
            file = (named.get("name") if named is not None else "") or f"{path.stem}rc"
            if path.stem == "nightlightsettings":
                file = "kwinrc"
            for group in root.findall(f"{KCFG}group"):
                for entry in group.findall(f"{KCFG}entry"):
                    key = entry.get("key") or entry.get("name", "")
                    if "$(" in group.get("name", "") + key:
                        continue
                    label = entry.findtext(f"{KCFG}label") or entry.findtext(f"{KCFG}whatsthis") or ""
                    label = " ".join(label.split()) or re.sub(r"(?<=[a-z])(?=[A-Z])", " ", key).capitalize()
                    default = entry.find(f"{KCFG}default")
                    given = default is not None and default.get("code") != "true"
                    found = KdeEntry(file, group.get("name", ""), key, entry.get("type", "String").lower(), label,
                                     (default.text or "").rpartition("::")[2] if given else "",
                                     [c.get("value") or c.get("name", "") for c in entry.iter(f"{KCFG}choice")])  # fmt: skip
                    if found.id not in seen:
                        seen.add(found.id)
                        yield found

    def _from_kde(self, entry: KdeEntry) -> Setting:
        kind = "switch" if entry.type == "bool" else "number" if entry.type in ("int", "uint", "double") else "text"

        def read() -> str:
            value = self.kde(entry.file, entry.group, entry.key, entry.default)
            return as_text(value.lower() in YES) if kind == "switch" else value

        def write(value: str) -> None:
            if value == RESET:
                self.set_kde(entry.file, entry.group, entry.key, None)
            else:
                self.set_kde(entry.file, entry.group, entry.key,
                             {"on": "true", "off": "false"}[value] if kind == "switch" else value)  # fmt: skip

        return Setting(entry.id, entry.label, "kde", kind, read, write, low=-math.inf, high=math.inf,
                       choices=(lambda: [(c, c) for c in entry.choices]) if entry.choices and kind == "text" else None)  # fmt: skip

    # Finding settings

    def find(self, name: str) -> Setting:
        wanted = name.strip().casefold()
        own = list(self.own())
        found = [s for s in own if wanted in (s.id, s.label.casefold())]
        if not found:
            found = [self._from_kde(e) for e in self.kde_entries() if e.id.casefold() == wanted]
        if not found and name.count("/") >= 2:
            # KDE does not describe it, but some program may still read it.
            file, _, rest = name.partition("/")
            group, _, key = rest.rpartition("/")
            if not re.fullmatch(r"\w[\w.-]*", file):
                raise ActionError(f"{file!r} is not the name of a settings file")
            found = [self._from_kde(KdeEntry(file, group, key, "string", key, ""))]
        if not found:
            near = [s.id for s in own if set(re.findall(r"\w+", wanted)) & set(re.findall(r"\w+", f"{s.id} {s.label}".casefold()))]
            raise ActionError(f"There is no setting {name!r}. "
                              + (f"Close: {', '.join(near)}" if near else "setting_find searches all of them"))  # fmt: skip
        return found[0]

    def search(self, query: str) -> list[Setting]:
        words = query.casefold().split()

        def score(setting: Setting) -> int:
            name = f"{setting.id} {setting.label}".casefold()
            more = f"{PAGES.get(setting.page, ('',))[0]} {setting.help}".casefold()
            return sum(3 * (w in name) + (w in more) for w in words) * (10 if setting.page != "kde" else 1)

        everything = [*self.own(), *(self._from_kde(e) for e in self.kde_entries())]
        ranked = sorted((s for s in everything if score(s)), key=score, reverse=True)
        complete = [s for s in ranked if all(w in f"{s.id} {s.label} {s.page} {s.help}".casefold() for w in words)]
        return complete or ranked

    def own(self) -> Iterable[Setting]:
        """The settings in the Settings app, page by page."""
        yield from self._look()
        yield from self._screen()
        yield from self._sound()
        yield from self._network()
        yield from self._power()
        yield from self._input()
        yield from self._time()
        yield from self._apps()
        yield from self._system()

    def _stored(self, id: str, label: str, page: str, kind: str, file: str, group: str, key: str, default: object,
                **more) -> Setting:  # fmt: skip
        """A setting that is no more than a value in a KDE settings file."""
        entry = KdeEntry(file, group, key, "bool" if kind == "switch" else "string", label, as_text(default))
        plain = self._from_kde(entry)
        return Setting(id, label, page, kind, plain.read, plain.write, **more)

    # Look

    def _look(self) -> Iterator[Setting]:
        def schemes() -> list[tuple[str, str]]:
            lines = re.findall(r"^ \* (\S.*?)(?: \(current.*\))?$", self.ask("plasma-apply-colorscheme", "--list-schemes"), re.M)
            return [(line, re.sub(r"(?<=[a-z])(?=[A-Z])", " ", line)) for line in lines]

        yield Setting(
            "color-scheme", "Colors", "look", "choice", choices=schemes, help="Light, dark and other color schemes",
            read=lambda: re.search(r"^ \* (.*?) \(current", self.ask("plasma-apply-colorscheme", "--list-schemes"), re.M)[1],
            write=lambda v: self.person("plasma-apply-colorscheme", v),
        )  # fmt: skip

        def accent() -> str:
            stored = self.kde("kdeglobals", "General", "AccentColor", "")
            parts = [p for p in stored.split(",") if p.isdigit()]
            return "#" + "".join(f"{int(p):02x}" for p in parts[:3]) if len(parts) >= 3 else stored or "none"

        yield Setting("accent-color", "Accent color", "look", "color", accent, self.set_accent,
                      lambda: [("none", "That of the theme"), *((v, name.capitalize()) for name, v in COLORS.items())],
                      accepts="A color such as #3daee9 or blue, or none for that of the theme")  # fmt: skip
        for where, label in (("desktop", "Desktop background"), ("lock", "Lock screen background")):
            yield Setting(
                "background" if where == "desktop" else "lock-background", label, "look", "picture",
                read=lambda where=where: self.ask_json(BACKGROUND, "show")[where],
                write=lambda v, where=where: self.person(
                    BACKGROUND, *(["reset"] if v == RESET else ["set", v]), "--where", where),
                accepts="The full path of any picture, or default",
            )  # fmt: skip

        def icon_themes() -> list[tuple[str, str]]:
            found = []
            for folder in (Path("/usr/share/icons"), self.desktop.home / ".local/share/icons"):
                for index in sorted(folder.glob("*/index.theme")):
                    text = index.read_text(encoding="utf-8", errors="replace")
                    name = re.search(r"^Name=(.*)", text, re.M)
                    if name and re.search(r"^Directories=.", text, re.M) and "Hidden=true" not in text:
                        found.append((index.parent.name, name[1]))
            return found

        def set_icons(value: str) -> None:
            changer = next(Path("/usr").glob("lib*/**/plasma-changeicons"), None)
            if changer:
                self.person(str(changer), value)
            else:
                self.set_kde("kdeglobals", "Icons", "Theme", value)

        yield Setting("icons", "Icons", "look", "choice", lambda: self.kde("kdeglobals", "Icons", "Theme", "breeze"),
                      set_icons, icon_themes)  # fmt: skip
        yield self._stored("animations", "Animations", "look", "choice", "kdeglobals", "KDE", "AnimationDurationFactor",
                           "1", choices=lambda: [("0", "Off, fastest"), ("0.5", "Fast"), ("1", "Normal"), ("2", "Slow")],
                           help="How long movements on the screen take")  # fmt: skip
        yield self._stored("single-click", "Open files with one click", "look", "switch", "kdeglobals", "KDE",
                           "SingleClick", False)  # fmt: skip

    def set_accent(self, value: str) -> None:
        if value in ("none", RESET):
            self.set_kde("kdeglobals", "General", "AccentColor", None)
            scheme = self.kde("kdeglobals", "General", "ColorScheme", "BreezeLight")
            # Applying the scheme that is in use does nothing, so go through another one.
            other = "BreezeLight" if scheme != "BreezeLight" else "BreezeDark"
            for name in (other, scheme):
                self.person("plasma-apply-colorscheme", name)
        else:
            # The tool only paints with the color; the setting is what keeps it when the scheme changes.
            parts = (str(int(value[i : i + 2], 16)) for i in (1, 3, 5))
            self.set_kde("kdeglobals", "General", "AccentColor", ",".join(parts))
            self.person("plasma-apply-colorscheme", "--accent-color", value)

    # Screen

    def _screen(self) -> Iterator[Setting]:
        try:
            screens = [o for o in self.ask_json("kscreen-doctor", "-j")["outputs"] if o["connected"] and o["enabled"]]
        except (ActionError, ValueError):
            screens = []
        for number, screen in enumerate(screens):
            more, name = (f" of {screen['name']}", f"-{screen['name']}") if number else ("", "")
            output = f"output.{screen['name']}"

            def sizes(screen: dict = screen) -> list[tuple[str, str]]:
                rows = {(m["size"]["width"], m["size"]["height"], round(m["refreshRate"])) for m in screen["modes"]}
                return [(f"{w}x{h}@{r}", f"{w} x {h}, {r} Hz") for w, h, r in sorted(rows, reverse=True)]

            def size(screen: dict = screen) -> str:
                mode = next(m for m in screen["modes"] if m["id"] == screen["currentModeId"])
                return f"{mode['size']['width']}x{mode['size']['height']}@{round(mode['refreshRate'])}"

            def set_size(value: str, screen: dict = screen, output: str = output) -> None:
                mode = next(m["id"] for m in screen["modes"]
                            if f"{m['size']['width']}x{m['size']['height']}@{round(m['refreshRate'])}" == value)  # fmt: skip
                self.person("kscreen-doctor", f"{output}.mode.{mode}")

            yield Setting(f"resolution{name}", f"Resolution{more}", "screen", "choice", size, set_size, sizes)
            yield Setting(f"scale{name}", f"Size of text and windows{more}", "screen", "number",
                          lambda screen=screen: float(screen["scale"] * 100),
                          lambda v, output=output: self.person("kscreen-doctor", f"{output}.scale.{float(v) / 100:g}"),
                          low=50, high=300, step=25, unit="%")  # fmt: skip
        yield from self._brightness()
        yield self._stored("night-light", "Night light", "screen", "switch", "kwinrc", "NightColor", "Active", False,
                           help="Warmer colors after dark")  # fmt: skip
        yield self._stored("night-light-warmth", "Night light color", "screen", "number", "kwinrc", "NightColor",
                           "NightTemperature", 4500, low=1000, high=6500, step=100, unit="K",
                           help="Lower is warmer")  # fmt: skip

    def _brightness(self) -> Iterator[Setting]:
        service = ("org.kde.ScreenBrightness", "/org/kde/ScreenBrightness")
        try:
            names = json.loads(self.bus("--json=short", "get-property", *service, "org.kde.ScreenBrightness", "DisplaysDBusNames"))
        except (ActionError, ValueError):
            return
        for number, name in enumerate(names["data"]):
            place = (service[0], f"{service[1]}/{name}", "org.kde.ScreenBrightness.Display")

            def value(place: tuple = place, what: str = "Brightness") -> int:
                return json.loads(self.bus("--json=short", "get-property", *place, what))["data"]

            def read(value: Callable = value) -> int:
                return round(100 * value() / value(what="MaxBrightness"))

            def write(percent: str, place: tuple = place, value: Callable = value) -> None:
                steps = round(float(percent) * value(what="MaxBrightness") / 100)
                self.bus("call", *place, "SetBrightness", "iu", str(steps), "0")

            more = f"-{number + 1}" if number else ""
            yield Setting(f"brightness{more}", f"Brightness{f' of screen {number + 1}' if number else ''}", "screen",
                          "number", read, write, low=1, unit="%")  # fmt: skip

    # Sound

    def _sound(self) -> Iterator[Setting]:
        for kind, place, label, prefix in (("sink", "@DEFAULT_SINK@", "Volume", ""),
                                           ("source", "@DEFAULT_SOURCE@", "Microphone volume", "microphone-")):  # fmt: skip

            def devices(kind: str = kind) -> list[dict]:
                return [d for d in self.ask_json("pactl", "-f", "json", "list", f"{kind}s")
                        if not d["name"].endswith(".monitor")]  # fmt: skip

            def current(kind: str = kind, devices: Callable = devices) -> dict:
                name = self.ask_json("pactl", "-f", "json", "info")[f"default_{kind}_name"]
                found = next((d for d in devices() if d["name"] == name), None)
                if found is None:
                    raise ActionError("There is no " + ("speaker" if kind == "sink" else "microphone"))
                return found

            yield Setting(
                f"{prefix}volume", label, "sound", "number", unit="%",
                read=lambda current=current: int(next(iter(current()["volume"].values()))["value_percent"].rstrip("%")),
                write=lambda v, kind=kind, place=place: self.person("pactl", f"set-{kind}-volume", place, f"{v}%"),
                high=150 if kind == "sink" else 100,
            )  # fmt: skip
            yield Setting(
                f"{prefix}mute", "Mute" if kind == "sink" else "Mute the microphone", "sound", "switch",
                read=lambda current=current: current()["mute"],
                write=lambda v, kind=kind, place=place: self.person("pactl", f"set-{kind}-mute", place, str(int(v == "on"))),
            )  # fmt: skip
            yield Setting(
                "speaker" if kind == "sink" else "microphone", "Play sound on" if kind == "sink" else "Microphone",
                "sound", "choice", read=lambda current=current: current()["name"],
                write=lambda v, kind=kind: self.person("pactl", f"set-default-{kind}", v),
                choices=lambda devices=devices: [(d["name"], d["description"]) for d in devices()],
            )  # fmt: skip

        def quiet() -> bool:
            until = self.kde("plasmanotifyrc", "DoNotDisturb", "Until", "")
            return until.startswith("2999")

        yield Setting("do-not-disturb", "Do not disturb", "sound", "switch", quiet,
                      lambda v: self.set_kde("plasmanotifyrc", "DoNotDisturb", "Until",
                                             "2999,1,1,0,0,0" if v == "on" else None),
                      help="Keeps notifications from popping up")  # fmt: skip

    # Network

    def _network(self) -> Iterator[Setting]:
        def wifi() -> bool:
            if "wifi" not in system("nmcli", "-t", "-f", "TYPE", "device").splitlines():
                raise ActionError("This computer has no Wi-Fi")
            return system("nmcli", "radio", "wifi") == "enabled"

        def bluetooth() -> bool:
            if not any(Path("/sys/class/bluetooth").glob("hci*")):
                raise ActionError("This computer has no Bluetooth")
            return "Powered: yes" in system("bluetoothctl", "show", timeout=5)

        yield Setting("wifi", "Wi-Fi", "network", "switch", wifi, lambda v: system("nmcli", "radio", "wifi", v))
        yield Setting("bluetooth", "Bluetooth", "network", "switch", bluetooth, self._set_bluetooth)
        yield Setting("firewall", "Firewall", "network", "switch",
                      lambda: _unit("is-active", "firewalld.service"),
                      lambda v: system("systemctl", "enable" if v == "on" else "disable", "--now", "firewalld.service"),
                      help="Keeps other computers out of programs you did not open to them")  # fmt: skip
        yield Setting("remote-login", "Remote login", "network", "switch", lambda: _unit("is-enabled", "sshd.service"),
                      lambda v: system("systemctl", "enable" if v == "on" else "disable", "--now", "sshd.service"),
                      help="Lets other computers sign in over SSH")  # fmt: skip

    @staticmethod
    def _set_bluetooth(value: str) -> None:
        if value == "on":
            system("rfkill", "unblock", "bluetooth")
        system("bluetoothctl", "power", value, timeout=10)

    # Power

    def _power(self) -> Iterator[Setting]:
        profiles = ("net.hadess.PowerProfiles", "/net/hadess/PowerProfiles", "net.hadess.PowerProfiles", "ActiveProfile")
        yield Setting(
            "power-mode", "Power mode", "power", "choice", help="Power saving also makes a laptop quieter",
            read=lambda: json.loads(system("busctl", "--json=short", "get-property", *profiles, timeout=10))["data"],
            write=lambda v: system("busctl", "set-property", *profiles, "s", v),
            choices=lambda: [("power-saver", "Power saving"), ("balanced", "Balanced"), ("performance", "Performance")],
        )  # fmt: skip
        has_battery = any(self._is_battery(p) for p in BATTERIES.glob("*"))
        for profile, name, more, screen_off, sleep in (("AC", "", " when plugged in" if has_battery else "", 10, 15),
                                                       ("Battery", "-battery", " on battery", 5, 10)):  # fmt: skip
            if profile == "Battery" and not has_battery:
                continue
            yield self._minutes(f"screen-off{name}", f"Turn off the screen{more} after", f"{profile}][Display",
                                "TurnOffDisplayIdleTimeoutSec", "TurnOffDisplayWhenIdle", ("true", "false"), screen_off)  # fmt: skip
            yield self._minutes(f"sleep{name}", f"Go to sleep{more} after", f"{profile}][SuspendAndShutdown",
                                "AutoSuspendIdleTimeoutSec", "AutoSuspendAction", ("1", "0"), sleep)  # fmt: skip
        if has_battery:
            yield self._stored("lid", "When the lid closes", "power", "choice", "powerdevilrc", "AC][SuspendAndShutdown",
                               "LidAction", "1", choices=lambda: [("1", "Sleep"), ("64", "Turn off the screen"),
                                                                  ("8", "Shut down"), ("0", "Do nothing")])  # fmt: skip

        def lock() -> str:
            on = self.kde("kscreenlockerrc", "Daemon", "Autolock", True).lower() in YES
            return self.kde("kscreenlockerrc", "Daemon", "Timeout", 5) if on else "0"

        def set_lock(value: str) -> None:
            self.set_kde("kscreenlockerrc", "Daemon", "Autolock", "false" if value == "0" else "true")
            if value != "0":
                self.set_kde("kscreenlockerrc", "Daemon", "Timeout", value)

        yield Setting("lock", "Ask for the password after", "power", "choice", lock, set_lock,
                      lambda: _with_current(MINUTES, lock()))  # fmt: skip

    @staticmethod
    def _is_battery(supply: Path) -> bool:
        def read(name: str) -> str:
            try:
                return (supply / name).read_text().strip()
            except OSError:
                return ""

        return read("type") == "Battery" and read("scope") != "Device"  # not the battery of a mouse

    def _minutes(self, id: str, label: str, group: str, seconds_key: str, on_key: str, on_off: tuple[str, str],
                 default: int) -> Setting:  # fmt: skip
        def read() -> str:
            if self.kde("powerdevilrc", group, on_key, on_off[0]) == on_off[1]:
                return "0"
            return as_text(int(self.kde("powerdevilrc", group, seconds_key, default * 60)) / 60)

        def write(value: str) -> None:
            self.set_kde("powerdevilrc", group, on_key, on_off[value == "0"])
            if value != "0":
                self.set_kde("powerdevilrc", group, seconds_key, str(round(float(value) * 60)))

        return Setting(id, label, "power", "choice", read, write, lambda: _with_current(MINUTES, read()))

    # Mouse and keyboard

    def _input(self) -> Iterator[Setting]:
        def layouts() -> list[tuple[str, str]]:
            text = Path("/usr/share/X11/xkb/rules/base.lst").read_text(encoding="utf-8")
            section = text.partition("! layout\n")[2].partition("\n!")[0]
            rows = [line.split(None, 1) for line in section.splitlines() if line.strip()]
            return _with_current(sorted(((r[0], r[1]) for r in rows), key=lambda r: r[1]), layout())

        def layout() -> str:
            return self.kde("kxkbrc", "Layout", "LayoutList", "") or "us"

        def set_layout(value: str) -> None:
            self.set_kde("kxkbrc", "Layout", "Use", "true")
            self.set_kde("kxkbrc", "Layout", "LayoutList", value)

        yield Setting("keyboard-layout", "Keyboard", "input", "choice", layout, set_layout, layouts)
        yield self._stored("num-lock", "Num Lock at the start", "input", "choice", "kcminputrc", "Keyboard", "NumLock",
                           "2", choices=lambda: [("0", "On"), ("1", "Off"), ("2", "As it was")])  # fmt: skip
        pointers = self._pointers()
        for name, title, is_kind in (("mouse", "Mouse", lambda d: d["pointer"] and not d["touchpad"]),
                                     ("touchpad", "Touchpad", lambda d: d["touchpad"])):  # fmt: skip
            devices = [d for d in pointers if is_kind(d)]
            if not devices:
                continue
            yield Setting(f"{name}-speed", f"{title} speed", "input", "number",
                          lambda devices=devices: round(float(devices[0]["pointerAcceleration"]), 2),
                          lambda v, devices=devices: self._set_pointers(devices, "pointerAcceleration", "d", v),
                          low=-1, high=1, step=0.1)  # fmt: skip
            switches = [("natural-scrolling", "scrolls like a touch screen", "naturalScroll")]
            if name == "touchpad":
                switches += [("tap", "tap to click", "tapToClick"),
                             ("off-while-typing", "off while typing", "disableWhileTyping")]  # fmt: skip
            else:
                switches += [("left-handed", "for the left hand", "leftHanded")]
            for more, words, key in switches:
                yield Setting(f"{name}-{more}", f"{title}: {words}", "input", "switch",
                              lambda devices=devices, key=key: devices[0][key],
                              lambda v, devices=devices, key=key: self._set_pointers(
                                  devices, key, "b", "true" if v == "on" else "false"))  # fmt: skip

    def _pointers(self) -> list[dict]:
        """The mice and touchpads as KWin sees them. KWin also remembers what is changed on them."""
        place = ("org.kde.KWin", "/org/kde/KWin/InputDevice")
        try:
            names = json.loads(self.bus("--json=short", "get-property", *place, "org.kde.KWin.InputDeviceManager",
                                        "devicesSysNames"))["data"]  # fmt: skip
            found = []
            for name in names:
                answer = self.bus("--json=short", "call", place[0], f"{place[1]}/{name}",
                                  "org.freedesktop.DBus.Properties", "GetAll", "s", "org.kde.KWin.InputDevice")  # fmt: skip
                values = {k: v["data"] for k, v in json.loads(answer)["data"][0].items()}
                found.append({"sys_name": name, **values})
            return found
        except (ActionError, ValueError, LookupError):
            return []

    def _set_pointers(self, devices: list[dict], key: str, kind: str, value: str) -> None:
        for device in devices:
            # A negative number would be taken for an option.
            self.bus("--", "set-property", "org.kde.KWin", f"/org/kde/KWin/InputDevice/{device['sys_name']}",
                     "org.kde.KWin.InputDevice", key, kind, value)  # fmt: skip

    # Time and language

    def _time(self) -> Iterator[Setting]:
        def shown(name: str) -> str:
            return system("timedatectl", "show", "--value", "-p", name)

        def languages() -> list[tuple[str, str]]:
            return [(name, name) for name in system("localectl", "list-locales").splitlines()]

        def language() -> str:
            return re.search(r"LANG=(\S+)", system("localectl", "status"))[1]

        yield Setting("timezone", "Time zone", "time", "choice", lambda: shown("Timezone"),
                      lambda v: system("timedatectl", "set-timezone", v),
                      lambda: [(z, z.replace("_", " ")) for z in system("timedatectl", "list-timezones").splitlines()])  # fmt: skip
        yield Setting("time-from-internet", "Set the clock from the internet", "time", "switch",
                      lambda: shown("NTP") == "yes",
                      lambda v: system("timedatectl", "set-ntp", "true" if v == "on" else "false"))  # fmt: skip
        yield Setting("language", "Language", "time", "choice", language,
                      lambda v: system("localectl", "set-locale", v), languages,
                      help="Takes effect after you sign in again")  # fmt: skip

    # Default apps

    def programs(self) -> dict[str, dict]:
        """The programs in the menu, by the name of their file."""
        found = {}
        for folder in [*PROGRAMS, self.desktop.home / ".local/share/applications"]:
            for path in sorted(folder.rglob("*.desktop")):
                try:
                    text = path.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                main = text.partition("[Desktop Entry]")[2].partition("\n[")[0]
                entry = dict(re.findall(r"^([A-Za-z]+)=(.*)", main, re.M))
                if entry.get("Type", "Application") == "Application" and entry.get("Hidden") != "true":
                    found["-".join(path.relative_to(folder).parts)] = {**entry, "path": str(path)}
        return found

    def _apps(self) -> Iterator[Setting]:
        programs = None

        def choices(types: list[str]) -> list[tuple[str, str]]:
            nonlocal programs
            programs = programs or self.programs()
            rows = [(id, entry.get("Name", id)) for id, entry in programs.items()
                    if types[0] in entry.get("MimeType", "").split(";") and entry.get("NoDisplay") != "true"]  # fmt: skip
            return sorted(rows, key=lambda r: r[1].casefold())

        for name, (label, types) in OPENS.items():
            yield Setting(
                f"default-{name}", label, "apps", "choice", choices=lambda types=types: choices(types),
                read=lambda types=types: self.person("xdg-mime", "query", "default", types[0]) or "none",
                write=lambda v, types=types: self.person("xdg-mime", "default", v, *types),
            )  # fmt: skip

    # System

    def _system(self) -> Iterator[Setting]:
        def set_name(value: str) -> None:
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,62}", value):
                raise ActionError("The name may only have letters, digits and -")
            system("hostnamectl", "hostname", "--", value)

        yield Setting("computer-name", "Name of this computer", "system", "text",
                      lambda: Path("/proc/sys/kernel/hostname").read_text().strip(), set_name)  # fmt: skip


def _unit(question: str, unit: str) -> bool:
    if subprocess.run(["systemctl", "cat", "--", unit], capture_output=True).returncode != 0:
        raise ActionError(f"{unit} is not installed")
    return subprocess.run(["systemctl", question, "--quiet", "--", unit], capture_output=True).returncode == 0


def _with_current(choices: Iterable[tuple[object, str]], current: str) -> list[tuple[str, str]]:
    """The choices, and also what is set now when it is none of them."""
    rows = [(as_text(value), label) for value, label in choices]
    if current not in [value for value, _ in rows]:
        rows.append((current, f"{current} minutes" if re.fullmatch(r"[\d.]+", current) else current))
    return rows
