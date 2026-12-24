"""MCP server over stdio. Each action of agentd is one tool.

It runs next to the AI agent that started it, holds no rights of its own, and
passes every call to agentd. Nothing listens on the network.
"""

import base64
import functools
import inspect
import os

from mcp.server.mcpserver import Image, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from .actions import all_actions
from .client import AgentdError, call

INSTRUCTIONS = """These tools control this whole computer, with full rights.
Most changes can be undone with the undo tool. What leaves the computer, such as
a sent message or an upload, cannot. Prefer the specific tools; shell_run does
everything else. To use a program, find its controls with screen_find or
screen_tree, and use screen_shot when those are not enough."""

READ_ONLY = {
    "file_read", "file_list", "file_search", "app_search", "app_list", "exe_prefixes", "screen_shot",
    "screen_windows", "screen_find", "screen_tree", "setting_get", "service_list", "network_status",
    "status", "log", "restore_points",
}  # fmt: skip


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
        if name == "screen_shot":
            return [Image(data=base64.b64decode(result["image_png_base64"]), format="png"), result["text"]]
        return result

    returns = inspect.Signature.empty if name == "screen_shot" else signature.return_annotation
    forward.__signature__ = inspect.Signature(parameters, return_annotation=returns)
    forward.__annotations__ = {p.name: p.annotation for p in parameters}
    if returns is not inspect.Signature.empty:
        forward.__annotations__["return"] = returns
    return forward


def build() -> MCPServer:
    server = MCPServer("zorvakos", instructions=INSTRUCTIONS)
    for name, function in all_actions().items():
        if name == "resume":
            continue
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
