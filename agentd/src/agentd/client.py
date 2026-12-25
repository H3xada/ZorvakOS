"""Sends one action to agentd and returns its answer."""

import json
import os
import socket

from .config import Config


class AgentdError(RuntimeError):
    def __init__(self, message: str, news: list[str] | None = None):
        super().__init__(message)
        self.news = news or []


def call(action: str, args: dict, agent: str, via: str) -> object:
    return ask(action, args, agent, via)[0]


def ask(action: str, args: dict, agent: str, via: str) -> tuple[object, list[str]]:
    """The answer to an action, and what happened on the computer since this agent's last one."""
    path = str(Config().socket)
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        try:
            connection.connect(path)
        except FileNotFoundError:
            raise AgentdError("agentd is not running") from None
        except PermissionError:
            raise AgentdError("This user may not control the system through agentd") from None
        request = {"action": action, "args": args, "agent": agent, "via": via, "desk": os.environ.get("AGENTD_DESK", "")}
        connection.sendall(json.dumps(request).encode() + b"\n")
        with connection.makefile("rb") as stream:
            line = stream.readline()
    if not line:
        raise AgentdError("agentd closed the connection without an answer")
    reply = json.loads(line)
    if not reply["ok"]:
        raise AgentdError(reply["error"], reply.get("news", []))
    return reply["result"], reply.get("news", [])
