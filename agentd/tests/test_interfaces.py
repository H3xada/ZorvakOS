import inspect
import json
import os
import subprocess
import sys

import anyio
import pytest
from mcp import Client, StdioServerParameters
from mcp.client.stdio import stdio_client

from agentd.actions import all_actions
from agentd.cli import build_parser

USER = "root" if os.getuid() == 0 else __import__("getpass").getuser()


def aictl(*args):
    return subprocess.run([sys.executable, "-m", "agentd.cli", *args], capture_output=True, text=True)


def test_every_action_is_documented_and_typed():
    for name, function in all_actions().items():
        assert inspect.getdoc(function), name
        for parameter in list(inspect.signature(function).parameters.values())[1:]:
            assert parameter.annotation is not parameter.empty, (name, parameter)


def test_command_line_reaches_every_action():
    parser = build_parser()
    assert parser.parse_args(["run", "ls"]).action == "shell_run"
    assert parser.parse_args(["exe", "run", "a.exe", "/S", "--x"]).arguments == ["/S", "--x"]
    assert parser.parse_args(["screen", "click", "1", "2", "--double"]).double is True
    assert parser.parse_args(["restore-points"]).action == "restore_points"


def test_command_line_runs_actions(server, home):
    done = aictl("run", "--user", USER, "echo hi; exit 4")
    assert (done.stdout, done.returncode) == ("hi\n", 4)
    assert aictl("file", "write", f"{home}/a", "text").returncode == 0
    assert aictl("file", "read", f"{home}/a").stdout == "text"
    assert "file_write" in aictl("log").stdout
    failed = aictl("file", "read", f"{home}/none")
    assert failed.returncode == 1 and "No such file" in failed.stderr


def test_command_line_explains_a_missing_service(config):
    assert "not running" in aictl("status").stderr


def test_mcp_server_offers_and_runs_the_actions(server, home):
    async def session():
        parameters = StdioServerParameters(
            command=sys.executable, args=["-m", "agentd.mcp_server"], env=dict(os.environ)
        )
        async with Client(stdio_client(parameters)) as client:
            tools = {t.name: t for t in (await client.list_tools()).tools}
            assert set(tools) == set(all_actions()) - {"resume"}
            assert tools["file_write"].input_schema["required"] == ["path", "content"]
            written = await client.call_tool("file_write", {"path": f"{home}/m", "content": "from mcp"})
            assert not written.is_error, written
            missing = await client.call_tool("file_read", {"path": f"{home}/none"})
            assert missing.is_error and "No such file" in missing.content[0].text
            read = await client.call_tool("file_read", {"path": f"{home}/m"})
            assert json.loads(read.content[0].text)["text"] == "from mcp"

    anyio.run(session)


@pytest.mark.parametrize("name", ["resume", "adopt"])
def test_owner_only_requests_are_not_tools(name):
    from agentd.mcp_server import build

    assert name not in {t.name for t in anyio.run(build().list_tools)}
