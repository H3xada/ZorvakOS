"""The one form of a skill, and what it may do.

A skill is a folder in the open Agent Skills form (agentskills.io), so other
agents can read it: SKILL.md starts with a name and a description and goes on
with instructions. ZorvakOS adds an optional steps.yaml with the exact actions:

    inputs:
      folder: {about: Where the photos are, default: ~/Pictures}
    steps:
      - action: file_move
        args: {source: "{{file}}", target: "{{folder}}/{{file_name}}"}
      - person: Sign in

With steps a skill runs by itself, without an AI model. Without them an agent
follows the instructions. What a skill may do is read from its steps and never
from what its maker says about it.
"""

import hashlib
import inspect
import io
import os
import re
import shlex
import typing
import zipfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit

import yaml

from .base import ActionError
from .feed import words

NAME = re.compile(r"(?=.{1,64}$)[a-z0-9]+(-[a-z0-9]+)*")
INPUT = re.compile(r"[a-z][a-z0-9_]{0,40}")
PLACEHOLDER = re.compile(r"\{\{\s*([a-z][a-z0-9_]*)\s*\}\}")
MOST_FILES, MOST_BYTES, MOST_TEXT = 100, 5_000_000, 200_000
MOST_STEPS = 200
# Always there, next to a skill's own inputs.
KNOWN = {"person": "the name of the account", "home": "the home folder", "date": "today", "month": "this month",
         "time": "now"}  # fmt: skip

# These hand text to something that carries it out. A value put into it could
# change what it does: a file can be named "$(rm -rf ~)". A command gets its
# values as variables of the shell instead, and the others get none.
COMMANDS = {("shell_run", "command"), ("job_start", "command")}
CARRIED_OUT = {"command", "script", "input", "params", "task"}
# A skill does not start other skills or change what the owner decides.
NOT_IN_SKILLS = {"batch", "resume", "stop", "undo", "restore", "find_actions", "adopt"}
NOT_IN_SKILLS_GROUPS = ("skill_", "automation_", "teach_", "permission_", "approval_", "phone_")
PATHS = {"path", "source", "target", "cwd"}
# The list of steps says what to do, the desktop's feed says what was done.
TO_DO = {"Ran": "Run", "Wrote": "Write", "Edited": "Edit", "Looked": "Look", "Searched": "Search", "Moved": "Move",
         "Deleted": "Delete", "Installed": "Install", "Removed": "Remove", "Opened": "Open", "Switched": "Switch",
         "Took": "Take", "Watched": "Watch", "Clicked": "Click", "Dragged": "Drag", "Scrolled": "Scroll",
         "Typed": "Type", "Pressed": "Press", "Filled": "Fill", "Changed": "Change", "Brought": "Bring",
         "Joined": "Join", "Updated": "Update", "Waited": "Wait"}  # fmt: skip
TERMINALS = ("terminal", "konsole", "kitty", "xterm", "krunner")


@dataclass
class Skill:
    name: str
    description: str
    instructions: str = ""
    license: str = ""
    author: str = ""
    version: str = ""
    inputs: dict[str, dict] = field(default_factory=dict)
    steps: list[dict] = field(default_factory=list)
    files: dict[str, bytes] = field(default_factory=dict)  # everything in the folder, by its path in it

    @property
    def digest(self) -> str:
        """Changes when anything in the skill changes."""
        total = hashlib.sha256()
        for path, content in sorted(self.files.items()):
            total.update(f"{path}\0{hashlib.sha256(content).hexdigest()}\n".encode())
        return total.hexdigest()

    @property
    def extra_files(self) -> list[str]:
        return sorted(f for f in self.files if f not in ("SKILL.md", "steps.yaml"))


def load_yaml(text: str) -> object:
    """YAML that comes from strangers: plain data, and no names for parts, which can grow without end."""
    try:
        if any(isinstance(event, yaml.AliasEvent) for event in yaml.parse(text, yaml.SafeLoader)):
            raise ActionError("A skill's YAML cannot use anchors")
        return yaml.safe_load(text)
    except yaml.YAMLError as error:
        raise ActionError(f"This is not YAML: {error}") from None


def parse(files: dict[str, bytes]) -> Skill:
    """A skill from the files of its folder; says what is wrong with one that cannot be used."""
    if "SKILL.md" not in files:
        raise ActionError("A skill needs a file SKILL.md")
    text = _text(files, "SKILL.md")
    found = re.match(r"---\s*\n(.*?)\n---\s*(?:\n|$)(.*)", text, re.S)
    if not found:
        raise ActionError("SKILL.md must start with its name and description between two lines of ---")
    head = load_yaml(found.group(1))
    if not isinstance(head, dict):
        raise ActionError("SKILL.md must start with its name and description")
    name, description = head.get("name"), head.get("description")
    if not isinstance(name, str) or not NAME.fullmatch(name):
        raise ActionError("A skill's name has small letters and digits, with single hyphens between them, 64 at most")
    if not isinstance(description, str) or not description.strip() or len(description) > 1024:
        raise ActionError("A skill needs a description of at most 1024 characters")
    more = head.get("metadata") if isinstance(head.get("metadata"), dict) else {}
    skill = Skill(name, " ".join(description.split()), found.group(2).strip(), str(head.get("license") or "")[:200],
                  str(more.get("author") or "")[:100], str(more.get("version") or "")[:40], files=files)  # fmt: skip
    if "steps.yaml" in files:
        plan = load_yaml(_text(files, "steps.yaml"))
        if not isinstance(plan, dict) or set(plan) - {"inputs", "steps"}:
            raise ActionError("steps.yaml has inputs and steps, and nothing else")
        skill.inputs = check_inputs(plan.get("inputs"))
        skill.steps = check_steps(plan.get("steps"), skill.inputs)
        if not skill.steps:
            raise ActionError("steps.yaml has no steps")
    elif not skill.instructions:
        raise ActionError("A skill needs instructions or steps")
    return skill


def _text(files: dict[str, bytes], name: str) -> str:
    if len(files[name]) > MOST_TEXT:
        raise ActionError(f"{name} is too long")
    try:
        return files[name].decode("utf-8").replace("\r\n", "\n")
    except UnicodeDecodeError:
        raise ActionError(f"{name} is not text") from None


def check_inputs(inputs: object) -> dict[str, dict]:
    if inputs is None:
        return {}
    if not isinstance(inputs, dict):
        raise ActionError("inputs must be names with what they are for")
    checked = {}
    for name, facts in inputs.items():
        if not isinstance(name, str) or not INPUT.fullmatch(name) or name in KNOWN:
            raise ActionError(f"An input cannot be named {name!r}: use small letters, digits and _, but not "
                              f"{', '.join(KNOWN)}")  # fmt: skip
        facts = {"about": facts} if isinstance(facts, str) else facts or {}
        if not isinstance(facts, dict) or set(facts) - {"about", "default"}:
            raise ActionError(f"The input {name} can have about and default")
        checked[name] = {"about": " ".join(str(facts.get("about", "")).split())[:300]}
        if facts.get("default") is not None:
            checked[name]["default"] = str(facts["default"])
    return checked


def check_steps(steps: object, inputs: dict[str, dict]) -> list[dict]:
    """The steps, once every one of them names a real action with the values it takes."""
    from .actions import all_actions

    if not isinstance(steps, list) or len(steps) > MOST_STEPS:
        raise ActionError(f"steps must be a list of at most {MOST_STEPS}")
    actions = all_actions()
    known = set(inputs) | set(KNOWN)
    checked = []
    for number, step in enumerate(steps, 1):
        where = f"Step {number}"
        if not isinstance(step, dict):
            raise ActionError(f"{where} must have an action, or a person and what they do")
        if "person" in step:
            if set(step) != {"person"} or not isinstance(step["person"], str) or not step["person"].strip():
                raise ActionError(f"{where} for a person has only the words that say what to do")
            _known(where, step["person"], known)
            checked.append({"person": step["person"].strip()})
            continue
        action, args = step.get("action"), step.get("args") or {}
        if set(step) - {"action", "args", "save"} or not isinstance(args, dict):
            raise ActionError(f"{where} can have action, args and save")
        if action not in actions or action in NOT_IN_SKILLS or action.startswith(NOT_IN_SKILLS_GROUPS):
            raise ActionError(f"{where}: {action!r} is not an action that a skill can use")
        signature = inspect.signature(actions[action])
        if unknown := [name for name in args if name not in signature.parameters or name == "self"]:
            raise ActionError(f"{where}: {action} has no argument {', '.join(map(str, unknown))}")
        try:
            signature.bind(None, **args)
        except TypeError as error:
            raise ActionError(f"{where}, {action}: {error}") from None
        for name, value in args.items():
            if name in CARRIED_OUT or (action, args.get("kind")) == ("wait_for", "command"):
                if PLACEHOLDER.search(str(value)):
                    raise ActionError(f"{where}: {name} is carried out as it is, so it cannot hold {{{{...}}}}. " + (
                        "The shell has every input as a variable: write \"$folder\" for the input folder"
                        if (action, name) in COMMANDS else "Give the value another way"))  # fmt: skip
            _known(where, value, known)
        checked.append({"action": action, "args": args})
        if step.get("save") is not None:
            if not isinstance(step["save"], str) or not INPUT.fullmatch(step["save"]) or step["save"] in KNOWN:
                raise ActionError(f"{where} cannot save its answer as {step['save']!r}")
            checked[-1]["save"] = step["save"]
            known.add(step["save"])
    return checked


def _known(where: str, value: object, known: set[str]) -> None:
    for name in used(value):
        if name not in known:
            raise ActionError(f"{where} uses {{{{{name}}}}}, which is neither an input nor saved by an earlier step")


def used(value: object) -> set[str]:
    """The names a value has placeholders for."""
    if isinstance(value, str):
        return set(PLACEHOLDER.findall(value))
    if isinstance(value, dict):
        return set().union(*(used(v) for pair in value.items() for v in pair))
    if isinstance(value, list):
        return set().union(*(used(v) for v in value))
    return set()


# Carrying out


def fill(value, values: dict[str, str]):
    """A value with its placeholders replaced."""
    if isinstance(value, str):
        return PLACEHOLDER.sub(lambda found: values[found.group(1)], value)
    if isinstance(value, dict):
        return {fill(k, values): fill(v, values) for k, v in value.items()}
    if isinstance(value, list):
        return [fill(v, values) for v in value]
    return value


def ready(step: dict, values: dict[str, str]) -> dict:
    """The args of a step as they go to its action."""
    from .actions import all_actions

    action = step["action"]
    hints = typing.get_type_hints(all_actions()[action])
    args = {}
    for name, template in step["args"].items():
        if (action, name) in COMMANDS:
            wanted = [n for n in values if re.search(rf"\$\{{?{n}\b", template)]
            # The shell does not read ~ in a variable.
            given = {n: re.sub(r"^~(?=/)", lambda _: values["home"] or "~", values[n]) for n in wanted}
            args[name] = "".join(f"{n}={shlex.quote(value)}\n" for n, value in given.items()) + template
            continue
        value = fill(template, values)
        if name in PATHS and isinstance(template, str) and isinstance(value, str):
            _stays_inside(template, value, values["home"])
        if isinstance(template, str) and used(template) and hints.get(name) in (int, float, bool):
            value = _convert(name, value, hints[name])
        args[name] = value
    return args


def _stays_inside(template: str, value: str, home: str) -> None:
    """An input such as "../.." must not lead out of the folder that the person was shown."""
    start = PLACEHOLDER.search(template.replace("{{home}}", home))
    if not start:
        return
    folder = template.replace("{{home}}", home)[: start.start()].rpartition("/")[0]
    if not folder:
        return
    folder, full = (os.path.normpath(p.replace("~", home, 1) if p.startswith("~") else p) for p in (folder, value))
    if not (full == folder or full.startswith(folder.rstrip("/") + "/")):
        raise ActionError(f"{value} is outside {folder}")


def _convert(name: str, value: str, kind: type):
    try:
        return value.strip().lower() in ("on", "true", "yes", "1") if kind is bool else kind(value)
    except ValueError:
        raise ActionError(f"{name} must be a number, not {value!r}") from None


# What it may do, for the person who decides

LOOKS = {
    "overview", "events", "status", "log", "restore_points", "process_list", "network_status", "network_wifi_list",
    "device_list", "disk_list", "service_list", "user_list", "boot_status", "app_list", "app_search", "app_details",
    "app_progress", "screen_windows", "setting_get", "setting_list", "setting_find", "background_show", "wait_for",
    "package_search", "kernel_setting_get", "job_list", "job_output", "browser_tabs", "exe_prefixes",
}  # fmt: skip
READS_SCREEN = {"screen_tree", "screen_find", "screen_shot", "screen_watch"}
READS_WEB = {"browser_read", "browser_picture", "browser_requests", "browser_response"}
USES_WEB = {"browser_press", "browser_fill", "browser_key", "browser_tab"}


def may(skill: Skill) -> list[dict]:
    """What a skill can do, worst first: level full, some or little, a line of text, and the exact places or words."""
    found: dict[tuple[str, str], list[str]] = {}

    def add(level: str, text: str, detail: str = "") -> None:
        details = found.setdefault((level, text), [])
        if detail and detail not in details:
            details.append(detail)

    saved: set[str] = set()
    for step in skill.steps:
        if "person" in step:
            add("little", "Ask you to do something yourself", step["person"])
            continue
        action, args = step["action"], step["args"]
        _describe(action, args, add)
        if action.startswith("browser_") and used(args) & saved:
            add("full", "Put things it read on this computer into web pages", ", ".join(sorted(used(args) & saved)))
        if "save" in step:
            saved.add(step["save"])
    if not skill.steps:
        add("full", "Tell your AI agent what to do. The agent can do anything on this computer")
    if skill.extra_files:
        add("full" if not skill.steps else "some", "Bring files with it", "\n".join(skill.extra_files))
    order = ("full", "some", "little")
    return [{"level": level, "text": text, "details": details}
            for (level, text), details in sorted(found.items(), key=lambda f: order.index(f[0][0]))]  # fmt: skip


def level(skill: Skill) -> str:
    return may(skill)[0]["level"]


def _describe(action: str, args: dict, add) -> None:
    if action in ("shell_run", "job_start"):
        add("full", "Run commands, which can do anything on this computer", str(args["command"]))
    elif action in ("file_read", "file_list", "file_search"):
        _describe_path("Read files", args["path"], add, changes=False)
    elif action in ("file_write", "file_edit"):
        _describe_path("Create and change files", args["path"], add)
    elif action == "file_move":
        _describe_path("Move files", args["source"], add)
        _describe_path("Create and change files", args["target"], add)
    elif action == "file_delete":
        _describe_path("Delete files", args["path"], add)
    elif action in LOOKS and args.get("kind") != "command":
        add("little", "See how this computer is doing", "" if action == "wait_for" else words(action, args, True))
    elif action in READS_SCREEN:
        add("some", "See what is on your screen", str(args.get("app_name") or "all of it"))
    elif action in ("screen_press", "screen_press_with", "screen_fill", "screen_focus") and args.get("app_name"):
        app = str(args["app_name"])
        # What is typed in a terminal is a command.
        free = PLACEHOLDER.search(app) or any(t in app.lower() for t in TERMINALS)
        add("full" if free else "some", "Press buttons and type in programs", app)
    elif action.startswith("screen_"):
        add("full", "Use the mouse and keyboard in any program",
            str(args.get("text") or args.get("key") or args.get("name") or "the mouse"))  # fmt: skip
    elif action == "browser_open":
        add("some", "Open web pages", _site(str(args["url"])))
    elif action in READS_WEB:
        add("some", "Read web pages that are open, also where you are signed in")
    elif action in USES_WEB:
        what = args.get("name") or ", ".join(args.get("fields") or {}) or args.get("key") or args.get("operation") or ""
        add("some", "Press and fill in things on web pages, also where you are signed in", str(what))
    elif action in ("app_open", "app_bring") and not args.get("arguments") and not _is_terminal(str(args["app"])):
        add("some", "Open programs", str(args["app"]))
    elif action == "app_install":
        add("some", "Install programs", str(args["app_id"]))
    elif action in ("setting_change", "background_set", "background_reset"):
        changes = args.get("changes") or {k: v for k, v in args.items() if v}
        add("some", "Change settings", ", ".join(f"{k}: {v}" for k, v in changes.items()) or "the background")
    elif action == "task_run":
        add("full", "Give your AI agent a task. The agent can do anything on this computer", str(args["task"]))
    else:
        from .actions import all_actions

        given = ", ".join(f"{k}: {v}" for k, v in args.items())
        add("full", inspect.getdoc(all_actions()[action]).splitlines()[0].rstrip("."), given)


def _is_terminal(app: str) -> bool:
    return bool(PLACEHOLDER.search(app) or re.search(r"/|sh$", app)) or any(t in app.lower() for t in TERMINALS)


def _site(url: str) -> str:
    if PLACEHOLDER.search(url.split("?")[0].split("#")[0]):
        return "any address"
    return urlsplit(url if "://" in url else f"https://{url}").hostname or url


def _describe_path(text: str, path: object, add, changes: bool = True) -> None:
    shown = re.sub(r"\{\{\s*home\s*\}\}", "~", str(path))
    if PLACEHOLDER.match(shown):
        add("some", text, f"the place given as {PLACEHOLDER.match(shown).group(1)}")
        return
    plain = os.path.normpath(shown)
    if plain != "~" and not plain.startswith("~/"):
        if not plain.startswith(("/tmp/", "/var/tmp/")):
            add("full", f"{text} of the system" if changes else f"{text} anywhere", plain)
            return
    elif re.search(r"/\.", plain) or plain == "~":
        # Hidden files hold passwords, and what programs run at the start.
        add("full", f"{text} that programs keep hidden", plain)
        return
    add("some", text, plain)


# In words, for people and for agents


def describe_steps(steps: list[dict]) -> list[str]:
    return [say(step) for step in steps]


def say(step: dict) -> str:
    """One step as a line, with its placeholders shown as [name]."""
    if "person" in step:
        return f"You: {_shown(step['person'])}"
    action, args = step["action"], step["args"]
    app = _shown(args.get("app_name", ""))
    inside = f" in {app}" if app else ""
    if action == "screen_press":
        return f"Press {_shown(args['name'])}{inside}"
    if action == "screen_press_with":
        return f"{'Double click' if args['how'] == 'double' else 'Right click'} {_shown(args['name'])}{inside}"
    if action == "screen_fill":
        end = " and press Return" if args.get("submit") else ""
        return f"Type {_quoted(args['text'])} in {_shown(args['name'])}{inside}{end}"
    if action == "screen_key":
        return f"Press the keys {_shown(args['key'])}"
    if action == "app_bring":
        return f"Open {_shown(args['app']).rpartition('.')[2]}"
    if action == "browser_press":
        return f"Press {_shown(args['name'])} on the web page"
    if action == "browser_fill":
        what = " and ".join(f"{_quoted(text)} in {_shown(name)}" for name, text in args["fields"].items())
        return f"Type {what} on the web page" + (" and press Enter" if args.get("submit") else "")
    if action == "task_run":
        return f"Your AI agent: {_shown(args['task'])}"
    done = words(action, {k: _shown(v) if isinstance(v, str) else v for k, v in args.items()}, running=False)
    first, _, rest = done.partition(" ")
    return f"{TO_DO.get(first, first)} {rest}".strip()


def _shown(text: object) -> str:
    return " ".join(PLACEHOLDER.sub(r"[\1]", str(text)).split())


def _quoted(text: object) -> str:
    text = _shown(text)
    return text if re.fullmatch(r"\[\w+\]", text) else f"“{text if len(text) < 60 else text[:59] + '…'}”"


# Folders and archives


def write(name: str, description: str, instructions: str = "", inputs: dict | None = None,
          steps: list[dict] | None = None, **more: str) -> Skill:  # fmt: skip
    """A new skill, in its files, checked like one from anywhere else."""
    head: dict = {"name": name, "description": " ".join(description.split())}
    if more.get("license"):
        head["license"] = more["license"]
    if about := {k: more[k] for k in ("author", "version") if more.get(k)}:
        head["metadata"] = about
    if steps and not instructions:
        lines = [f"{n}. {line}" for n, line in enumerate(describe_steps(check_steps(steps, check_inputs(inputs))), 1)]
        instructions = (f"Run `aictl skill run {name}`. If a step fails because something looks different now, do the "
                        "rest by hand, in this order:\n\n" + "\n".join(lines))  # fmt: skip
    files = {"SKILL.md": f"---\n{_dump(head)}---\n\n{instructions.strip()}\n".encode()}
    if steps:
        files["steps.yaml"] = _dump({**({"inputs": inputs} if inputs else {}), "steps": steps}).encode()
    return parse(files)


def _dump(data: object) -> str:
    class Plain(yaml.SafeDumper):
        def ignore_aliases(self, data):  # the same text twice is written twice
            return True

    return yaml.dump(data, Dumper=Plain, sort_keys=False, allow_unicode=True, width=110)


def _good_path(name: str) -> bool:
    parts = PurePosixPath(name).parts
    return bool(parts) and not name.startswith("/") and ".." not in parts and "\\" not in name and "\0" not in name


def read_folder(folder: Path) -> Skill:
    files: dict[str, bytes] = {}
    size = 0
    for path in sorted(folder.rglob("*")):
        inside = path.relative_to(folder).as_posix()
        if path.is_symlink():
            raise ActionError(f"A skill cannot have links in it: {inside}")
        if path.is_file():
            size += path.stat().st_size
            if len(files) == MOST_FILES or size > MOST_BYTES:
                raise ActionError(f"A skill has at most {MOST_FILES} files and {MOST_BYTES // 1_000_000} MB")
            files[inside] = path.read_bytes()
    return parse(files)


def read_archive(data: bytes, folder: str = "") -> Skill:
    """The skill in a .skill or .zip file, or the one in this folder of it."""
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise ActionError("This is not a skill file") from None
    entries = {e.filename: e for e in archive.infolist() if not e.is_dir()}
    places = sorted(n.removesuffix("SKILL.md") for n in entries if PurePosixPath(n).name == "SKILL.md")
    if folder:
        places = [p for p in places if p.rstrip("/") == folder.strip("/") or p.rstrip("/").endswith("/" + folder.strip("/"))]
    if len(places) != 1:
        names = ", ".join(p.rstrip("/").partition("/")[2] or p for p in places[:20])
        raise ActionError(f"There are {len(places)} skills in it: {names}. Name the folder of one" if places
                          else "There is no skill in it: no SKILL.md was found")  # fmt: skip
    files, size = {}, 0
    for name, entry in entries.items():
        if not name.startswith(places[0]):
            continue
        inside = name[len(places[0]) :]
        if not _good_path(inside) or (entry.external_attr >> 16) & 0o170000 == 0o120000:
            raise ActionError(f"A skill cannot have this in it: {name}")
        with archive.open(entry) as content:
            files[inside] = content.read(MOST_BYTES + 1 - size)
        size += len(files[inside])
        if len(files) > MOST_FILES or size > MOST_BYTES:
            raise ActionError(f"A skill has at most {MOST_FILES} files and {MOST_BYTES // 1_000_000} MB")
    return parse(files)


def as_archive(skill: Skill) -> bytes:
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w", zipfile.ZIP_DEFLATED) as archive:
        for path, content in sorted(skill.files.items()):
            archive.writestr(zipfile.ZipInfo(f"{skill.name}/{path}", (2026, 1, 1, 0, 0, 0)), content)
    return data.getvalue()
