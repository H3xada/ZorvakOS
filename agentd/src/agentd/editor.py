"""Controlling the ZorvakOS editor from the inside.

The editor is Kate, with a plugin of our own (editor/agents.cpp) that answers
on a socket only the person's own account and root can open. An agent works on
the text as it is in the editor, unsaved changes included, while the person
goes on typing in it.
"""

import json
import socket
from collections.abc import Callable, Iterable
from pathlib import Path

from .base import ActionError


class Editor:
    def __init__(self, paths: Callable[[], Iterable[Path]]):
        self.paths = paths  # one for each editor that is open

    @staticmethod
    def ask(editor: Path, method: str, /, **params) -> dict | list:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as line:
            line.settimeout(15)
            try:
                line.connect(str(editor))
                line.sendall(json.dumps({"id": 1, "method": method, "params": params}).encode() + b"\n")
                with line.makefile("rb") as stream:
                    for text in stream:
                        reply = json.loads(text)
                        if "id" in reply:
                            break
                    else:
                        raise ActionError("The editor closed")
            except TimeoutError:
                raise ActionError("The editor does not answer; it may be asking something, see screen_tree") from None
            except OSError:
                raise ActionError("The ZorvakOS editor is not open") from None
        if "error" in reply:
            raise ActionError(reply["error"])
        return reply["result"]

    def files(self) -> list[dict]:
        """What is open, in every editor. Each has the socket of its editor as "editor"."""
        found = []
        for path in self.paths():
            try:
                found += [{**file, "editor": path} for file in self.ask(path, "list")]
            except ActionError:
                pass  # it closed just now, or ended without cleaning up
        return found

    def find(self, name: str = "") -> dict:
        """An open file by its path, its name or its number; by default the one in front."""
        files = self.files()
        if not files:
            raise ActionError("No file is open in the ZorvakOS editor; editor_open opens one")
        if not name:
            return next((f for f in files if f["in_front"]), files[0])
        for matches in ([f for f in files if f["path"] == name], [f for f in files if str(f["file"]) == name],
                        [f for f in files if f["name"] == name]):  # fmt: skip
            if len(matches) == 1:
                return matches[0]
        raise ActionError(f"{name} is not open in the editor, or more than one file has that name; "
                          "editor_list gives their numbers")  # fmt: skip

    def follow(self, path: Path, heard: Callable[[str], None]) -> None:
        """Pass on what the person does in one editor, until it closes."""
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as line:
            line.connect(str(path))
            with line.makefile("rb") as stream:
                for text in stream:
                    heard(json.loads(text)["event"])
