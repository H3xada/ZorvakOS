"""The ZorvakOS browser: Chromium with a direct line to agentd.

Starts Chromium with its control channel on two pipes that only this program
holds, and passes that on through a socket that only the person's own account
and root can open. So agents control the browser from the inside, while other
programs, websites and the network cannot. Opened a second time, it hands the
addresses to the browser that is already open.
"""

import asyncio
import contextlib
import json
import os
import shutil
import sys
from pathlib import Path

CHROMIUM = os.environ.get("ZORVAK_CHROMIUM", "chromium-browser").split()
# Of the person's browser, not taken to a hidden desktop: caches, its lock, and which tabs were open.
LEFT_OUT = ["*Cache*", "Singleton*", "Sessions", "Service Worker", "Crash Reports", "component_crx_cache",
            "optimization_guide*", "OnDeviceHeadSuggestModel", "Safe Browsing*", "Snapshots"]  # fmt: skip
LIMIT = 256 * 1024 * 1024  # a page's pictures and answers can be large
OPTIONS = [
    "--class=zorvak-browser", "--no-first-run", "--no-default-browser-check", "--ozone-platform-hint=auto",
    # KDE's wallet would stop the first start with questions that nobody but a person can answer.
    "--password-store=basic",
    # Pages behind other windows keep working for agents.
    "--disable-backgrounding-occluded-windows", "--disable-renderer-backgrounding",
]  # fmt: skip


def socket_path(runtime: str | None = None) -> Path:
    return Path(runtime or os.environ["XDG_RUNTIME_DIR"]) / "zorvak-browser.sock"


def profile() -> Path:
    """The browser's own folder. On a hidden desktop that is a copy, because Chromium lets only one use a folder."""
    usual = Path.home() / ".local/share/zorvak-browser"
    own = os.environ.get("ZORVAK_BROWSER_PROFILE")
    if own is None:
        return usual
    if not Path(own).exists():
        Path(own).parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        if usual.is_dir():  # with the person's sign-ins, without what it can fetch again
            shutil.copytree(usual, own, symlinks=True, ignore=shutil.ignore_patterns(*LEFT_OUT),
                            copy_function=_copy, ignore_dangling_symlinks=True)  # fmt: skip
    return Path(own)


def _copy(source: str, target: str) -> None:
    with contextlib.suppress(FileNotFoundError):  # the person's browser is open and just deleted it
        shutil.copy2(source, target)


class Host:
    """Shares Chromium's one control channel between several programs."""

    def __init__(self, to_browser: asyncio.StreamWriter):
        self._to_browser = to_browser
        self._clients: set[asyncio.StreamWriter] = set()
        self._waiting: dict[int, tuple[asyncio.StreamWriter, int]] = {}
        self._number = 0

    async def serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self._clients.add(writer)
        try:
            while line := await reader.readline():
                message = json.loads(line)
                self._number += 1
                self._waiting[self._number] = (writer, message["id"])
                message["id"] = self._number
                self._to_browser.write(json.dumps(message).encode() + b"\0")
                await self._to_browser.drain()
        except (ConnectionError, ValueError, KeyError):
            pass
        finally:
            self._clients.discard(writer)
            writer.close()

    def close(self) -> None:
        for client in self._clients:
            client.close()

    async def pass_on(self, from_browser: asyncio.StreamReader) -> None:
        with contextlib.suppress(asyncio.IncompleteReadError):
            while True:
                message = json.loads((await from_browser.readuntil(b"\0"))[:-1])
                if "id" in message:
                    client, message["id"] = self._waiting.pop(message["id"], (None, 0))
                    receivers = [client] if client in self._clients else []
                else:
                    receivers = list(self._clients)
                line = json.dumps(message).encode() + b"\n"
                for receiver in receivers:
                    receiver.write(line)


async def hand_over(addresses: list[str]) -> bool:
    """Open the addresses in the browser that is already open, if there is one."""
    try:
        reader, writer = await asyncio.open_unix_connection(socket_path(), limit=LIMIT)
    except OSError:
        return False
    for number, address in enumerate(addresses or ["chrome://newtab/"], 1):
        request = {"id": number, "method": "Target.createTarget", "params": {"url": address}}
        writer.write(json.dumps(request).encode() + b"\n")
        while "id" not in json.loads(await reader.readline()):
            pass
    writer.close()
    return True


def _as_address(argument: str) -> str:
    return Path(argument).resolve().as_uri() if Path(argument).exists() else argument


async def run(arguments: list[str]) -> int:
    addresses = [_as_address(a) for a in arguments if not a.startswith("-")]
    if await hand_over(addresses):
        return 0
    command = shutil.which(CHROMIUM[0])
    if command is None:
        print(f"{CHROMIUM[0]} is not installed", file=sys.stderr)
        return 1
    commands_out, commands_in = os.pipe()
    answers_out, answers_in = os.pipe()
    child = os.fork()
    if child == 0:
        # Chromium reads commands on descriptor 3 and answers on 4.
        spare = [os.dup(fd) if fd < 5 else fd for fd in (commands_out, answers_in)]
        os.dup2(spare[0], 3)
        os.dup2(spare[1], 4)
        own = [f"--user-data-dir={profile()}", "--remote-debugging-pipe"]
        if "ZORVAK_BROWSER_PROFILE" in os.environ:  # a copy of an open browser looks like one that crashed
            own.append("--hide-crash-restore-bubble")
        options = [a for a in arguments if a.startswith("-")]
        os.execv(command, [command, *CHROMIUM[1:], *OPTIONS, *own, *options, *addresses])
    os.close(commands_out)
    os.close(answers_in)
    loop = asyncio.get_running_loop()
    transport, protocol = await loop.connect_write_pipe(asyncio.streams.FlowControlMixin, os.fdopen(commands_in, "wb"))
    host = Host(asyncio.StreamWriter(transport, protocol, None, loop))
    from_browser = asyncio.StreamReader(limit=LIMIT)
    await loop.connect_read_pipe(lambda: asyncio.StreamReaderProtocol(from_browser), os.fdopen(answers_out, "rb"))
    path = socket_path()
    path.unlink(missing_ok=True)
    previous = os.umask(0o177)
    try:
        server = await asyncio.start_unix_server(host.serve, path, limit=LIMIT)
    finally:
        os.umask(previous)
    async with server:
        await host.pass_on(from_browser)  # until the browser closes
        host.close()
    path.unlink(missing_ok=True)
    _, status = os.waitpid(child, 0)
    return os.waitstatus_to_exitcode(status)


def main() -> None:
    sys.exit(abs(asyncio.run(run(sys.argv[1:]))))


if __name__ == "__main__":
    main()
