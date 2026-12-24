"""Sends one action to agentd and returns its answer."""

import json
import socket

from .config import Config


class AgentdError(RuntimeError):
    pass


def call(action: str, args: dict, agent: str, via: str) -> object:
    path = str(Config().socket)
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        try:
            connection.connect(path)
        except FileNotFoundError:
            raise AgentdError("agentd is not running") from None
        except PermissionError:
            raise AgentdError("This user may not control the system through agentd") from None
        request = {"action": action, "args": args, "agent": agent, "via": via}
        connection.sendall(json.dumps(request).encode() + b"\n")
        with connection.makefile("rb") as stream:
            line = stream.readline()
    if not line:
        raise AgentdError("agentd closed the connection without an answer")
    reply = json.loads(line)
    if not reply["ok"]:
        raise AgentdError(reply["error"])
    return reply["result"]
