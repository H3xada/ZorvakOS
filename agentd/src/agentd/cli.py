"""aictl: the command line form of every agentd action.

An action's required values are given in order and the others as options:
file_write(path, content, append) becomes: aictl file write PATH CONTENT --append
"""

import argparse
import base64
import inspect
import json
import os
import sys
import time
import typing
from pathlib import Path

from .actions import all_actions
from .client import AgentdError, ask, call


def _json(text: str):
    return json.loads(sys.stdin.read() if text == "-" else text)


# What an agent needs to be told to find the tools; the others read a file in /etc.
CONNECT = {"claude": ["--mcp-config=/usr/share/zorvakos/mcp.json"]}


def _add_arguments(parser: argparse.ArgumentParser, function) -> None:
    hints = typing.get_type_hints(function)
    for name, parameter in inspect.signature(function).parameters.items():
        if name == "self":
            continue
        kind = hints[name]
        required = parameter.default is parameter.empty
        flag = name if required else f"--{name.replace('_', '-')}"
        if kind is bool:
            parser.add_argument(flag, action="store_true")
        elif typing.get_origin(kind) is typing.Literal:
            parser.add_argument(flag, choices=typing.get_args(kind), default=parameter.default)
        elif kind == list[dict]:
            parser.add_argument(flag, type=_json, help="JSON, or - to read it from stdin")
        elif {dict, list[dict]} & set(typing.get_args(kind)):
            parser.add_argument(flag, type=_json, default=parameter.default, help="JSON, or - to read it from stdin")
        elif dict[str, str] in (kind, *typing.get_args(kind)):
            parser.add_argument(flag, type=_json, help='JSON, such as {"Name": "text"}')
        elif kind == list[str]:
            parser.add_argument(flag, nargs="+")
        elif list[str] in typing.get_args(kind):
            # Everything after the action's own values belongs to the program it opens.
            parser.add_argument(name, nargs=argparse.REMAINDER)
        else:
            parser.add_argument(flag, type=kind, default=parameter.default)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="aictl", description="Control this computer.")
    areas = parser.add_subparsers(dest="area", required=True, metavar="COMMAND")
    groups: dict[str, argparse._SubParsersAction] = {}
    names = list(all_actions())
    for name, function in all_actions().items():
        area, _, verb = name.partition("_")
        summary = inspect.getdoc(function).splitlines()[0]
        if name != "shell_run" and verb and sum(n.startswith(f"{area}_") for n in names) > 1:
            if area not in groups:
                group = areas.add_parser(area, help=f"{area} actions")
                groups[area] = group.add_subparsers(dest="verb", required=True, metavar="ACTION")
            command = groups[area].add_parser(verb.replace("_", "-"), help=summary)
        else:
            command = areas.add_parser("run" if name == "shell_run" else name.replace("_", "-"), help=summary)
        command.description = inspect.getdoc(function)
        command.set_defaults(action=name)
        command.add_argument("--json", action="store_true", help="print the raw answer")
        _add_arguments(command, function)
        if name == "shell_run":
            command.set_defaults(max_output=0)  # a person or a script wants all of it
        if name in ("screen_shot", "screen_watch", "browser_picture", "timeline_picture"):
            command.add_argument("--output", default="screenshot.jpg", help="where to save the picture")
    agent = areas.add_parser("agent", help="Start an AI agent under the stop button")
    agent.add_argument("command", nargs=argparse.REMAINDER)
    agent.set_defaults(action="agent")
    return parser


def _connected(command: list[str]) -> list[str]:
    """Add the options that give an agent these tools, except to subcommands such as "claude mcp list"."""
    program, *rest = command
    if rest and not rest[0].startswith("-") and " " not in rest[0]:
        return command
    options = CONNECT.get(Path(program).name, [])
    return [program, *[o for o in options if Path(o.partition("=")[2]).exists()], *rest]


def _start_agent(command: list[str]) -> int:
    if command[:1] == ["--"]:
        command = command[1:]
    if not command:
        print("aictl: name the agent to start, such as: aictl agent claude", file=sys.stderr)
        return 2
    call("adopt", {}, agent="", via="cli")
    os.environ.setdefault("AGENTD_AGENT", Path(command[0]).name)
    try:
        os.execvp(command[0], _connected(command))
    except FileNotFoundError:
        print(f"aictl: {command[0]} was not found", file=sys.stderr)
        return 127


def _print_news(news: list[str]) -> None:
    """Tell an agent what happened since its last step; a person at the keyboard saw it."""
    if news and "AGENTD_AGENT" in os.environ:
        print("Since your last step:", *(f"- {line}" for line in news), sep="\n", file=sys.stderr)


def _print_log(entries: list[dict]) -> None:
    for entry in reversed(entries):
        when = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(entry["time"]))
        outcome = entry.get("error") or {"start": "running", "done": "ok"}.get(entry["event"], entry["event"])
        args = json.dumps(entry.get("args", {}), ensure_ascii=False)
        print(f"{entry['id']:>5}  {when}  {entry.get('agent') or '-'}  {entry.get('action')} {args}  {outcome}")


def _print_square(result: dict) -> None:
    """The square for a phone's camera, two rows to a line, light around it also on a dark terminal."""
    width = len(result["square"][0]) + 4
    rows = ["0" * width] * 2 + [f"00{row}00" for row in result["square"]] + ["0" * width] * 3
    for upper, lower in zip(rows[::2], rows[1::2], strict=False):
        print("".join({"00": "█", "01": "▀", "10": "▄", "11": " "}[a + b] for a, b in zip(upper, lower, strict=True)))
    print(f"Point your phone's camera at this, or open {result['address']}")


def _print_timeline(steps: list[dict]) -> None:
    says = {"yes": "", "files": "files only", "no": "can't be taken back", "gone": "too old to take back", "look": "",
            "running": "running", "unknown": "not known what it changed"}  # fmt: skip
    for step in reversed(steps):
        when = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(step["time"]))
        taken = f"taken back by {step['taken_back_by']}" if "taken_back_by" in step else says[step["back"]]
        files = f"{step['files']} files changed" if step.get("files") else ""
        notes = ", ".join(n for n in (files, step.get("error") and "failed", taken) if n)
        print(f"{step['step']:>5}  {when}  {step['agent']}  {step['text']}" + (f"  ({notes})" if notes else ""))


def _save_pictures(result: dict, output: Path) -> dict:
    pictures, files = result["pictures"], []
    for number, picture in enumerate(pictures, 1):
        file = output if len(pictures) == 1 else output.with_stem(f"{output.stem}-{number}")
        file.write_bytes(base64.b64decode(picture["image_jpeg_base64"]))
        files.append(str(file))
    return {"text": result["text"], "saved_to": files[0] if len(files) == 1 else files}


def main() -> int:
    options = vars(build_parser().parse_args())
    action = options.pop("action")
    for unused in ("area", "verb"):
        options.pop(unused, None)
    try:
        if action == "agent":
            return _start_agent(options["command"])
        raw, output = options.pop("json"), options.pop("output", None)
        if (options.get("arguments") or [])[:1] == ["--"]:
            options["arguments"] = options["arguments"][1:]
        result, news = ask(action, options, agent=os.environ.get("AGENTD_AGENT", "owner"), via="cli")
    except AgentdError as error:
        print(f"aictl: {error}", file=sys.stderr)
        _print_news(error.news)
        return 1
    _print_news(news)
    if output:
        result = _save_pictures(result, Path(output))
    if raw:
        print(json.dumps(result, ensure_ascii=False))
    elif action == "log":
        _print_log(result)
    elif action == "phone_pair":
        _print_square(result)
    elif action == "timeline_list":
        _print_timeline(result["steps"])
    elif action == "shell_run":
        sys.stdout.write(result["stdout"])
        sys.stderr.write(result["stderr"])
        if result["timed_out"]:
            print("aictl: the command ran out of time", file=sys.stderr)
            return 124
        return result["exit_code"] if result["exit_code"] >= 0 else 128 - result["exit_code"]
    elif action == "file_read" and "text" in result:
        sys.stdout.write(result["text"])
    elif isinstance(result, str):
        print(result)
    elif isinstance(result, dict) and isinstance(result.get("page"), str):
        print(*(f"{key}: {value}" for key, value in result.items() if key != "page"), "", result["page"], sep="\n")
    else:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
