"""MCP server over stdio. The most used actions of agentd are tools; batch reaches all of them.

AGENTD_TOOLS=all makes every action a tool, for an agent that searches tools itself.

It runs next to the AI agent that started it, holds no rights of its own, and
passes every call to agentd. Nothing listens on the network.
"""

import base64
import functools
import inspect
import json
import os

from mcp.server.mcpserver import Image, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from .actions import all_actions
from .client import AgentdError, call

INSTRUCTIONS = """These tools control this whole computer with root rights: boot, kernel, drivers,
packages, services, users, disks, network, desktop and programs, Linux and Windows.

Work in few steps:
- Start with overview.
- Put everything you already know you need into one batch, with wait_for between steps that need time.
- The tools you see are the most used ones. find_actions finds the rest, and batch runs them.
- On the screen, use screen_press and screen_fill with names; they answer with what changed. Use
  screen_shot only when names are not enough.
- For loops and conditions, write a script for shell_run; it can call aictl for every action.

Most changes can be undone with undo. What leaves the computer, such as a sent message, cannot."""

# Shown to every agent; the rest is found through find_actions, because a long
# list of tools costs an agent time and accuracy on every step.
CORE = [
    "overview", "batch", "find_actions", "wait_for", "shell_run", "shell_session", "file_read", "file_write",
    "file_edit", "file_search", "app_open", "exe_run", "screen_tree", "screen_press", "screen_fill",
    "screen_key", "screen_shot", "undo",
]  # fmt: skip

READ_ONLY = {
    "file_read", "file_list", "file_search", "app_search", "app_list", "exe_prefixes", "screen_shot",
    "screen_windows", "screen_find", "screen_tree", "setting_get", "service_list", "network_status",
    "status", "log", "restore_points", "boot_status", "kernel_setting_get", "device_list", "package_search",
    "user_list", "disk_list", "process_list", "system_log", "overview", "find_actions", "job_list", "job_output",
}  # fmt: skip


def _picture(result: dict) -> list:
    return [Image(data=base64.b64decode(result["image_png_base64"]), format="png"), result["text"]]


def _batch(steps: list[dict]) -> list:
    """The outcome of every step as text, with pictures after it as real pictures."""
    pictures = []
    for step in steps:
        if isinstance(step.get("result"), dict) and "image_png_base64" in step["result"]:
            image, step["result"] = _picture(step["result"])
            pictures.append(image)
    return [json.dumps(steps, ensure_ascii=False), *pictures]


def _tool(name: str, function):
    signature = inspect.signature(function)
    parameters = [p for p in signature.parameters.values() if p.name != "self"]

    @functools.wraps(function)
    def forward(*args, **kwargs):
        bound = signature.bind(None, *args, **kwargs).arguments
        bound.pop("self")
        try:
            result = call(name, bound, agent=os.environ.get("AGENTD_AGENT", "mcp"), via="mcp")
        except AgentdError as error:
            raise ToolError(str(error)) from None  # any other type hides the reason from the agent
        return shape(result) if shape else result

    shape = {"screen_shot": _picture, "batch": _batch}.get(name)
    returns = inspect.Signature.empty if shape else signature.return_annotation
    forward.__signature__ = inspect.Signature(parameters, return_annotation=returns)
    forward.__annotations__ = {p.name: p.annotation for p in parameters}
    if returns is not inspect.Signature.empty:
        forward.__annotations__["return"] = returns
    return forward


def build() -> MCPServer:
    server = MCPServer("zorvakos", instructions=INSTRUCTIONS)
    actions = all_actions()
    names = [n for n in actions if n != "resume"] if os.environ.get("AGENTD_TOOLS") == "all" else CORE
    for name in names:
        function = actions[name]
        server.add_tool(
            _tool(name, function),
            name=name,
            description=inspect.getdoc(function),
            annotations=ToolAnnotations(read_only_hint=name in READ_ONLY),
        )
    return server


def main() -> None:
    build().run("stdio")


if __name__ == "__main__":
    main()
