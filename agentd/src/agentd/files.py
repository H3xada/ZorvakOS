"""What agents do in ZorvakOS Files, the file manager. file_window.py talks to it.

The file actions in actions.py work on files directly. These work in the
window the person sees, and on every place it can reach, such as phones,
network folders and the trash.
"""

import fnmatch
import os
import time
from pathlib import Path
from typing import Literal
from urllib.parse import quote, unquote, urlsplit

from .base import ActionError, Base, PerDesktop
from .desktop import RUNTIME_ROOT, current_desk, on, sockets
from .file_window import FileWindow, FileWindows
from .processes import Stopped

FILES = "zorvak-files"
READ_LIMIT = 200
COMPARED = 1000  # items looked at to say what appeared and went away
MAX_CHANGES = 60
ANSWER_WITHIN = 30  # seconds after which a long copy goes on in the background
KEPT_WHEN_ASKED = ("folder", "filter", "loading", "messages", "dialog", "summary")
Conflict = Literal["stop", "replace", "skip", "keep_both", "ask"]


def _address(path: str | Path) -> str:
    return "file://" + quote(str(path))


def _name(address: str) -> str:
    """A path for files on this computer, and the address for anything else."""
    parts = urlsplit(address)
    return (unquote(parts.path) if parts.scheme == "file" else address).rstrip("/") or "/"


def _first_missing(address: str) -> str:
    """Of a folder that is made together with the folders above it, the topmost new one."""
    if not address.startswith("file:"):
        return address
    path = Path(_name(address))
    while not path.parent.exists():
        path = path.parent
    return _address(path)


def _line(item: dict) -> str:
    return (f"{item['name']}{'/' if item.get('kind') == 'folder' else ''}{' (link)' if item.get('kind') == 'link' else ''}"
            f"{', ' + _size(item['size']) if 'size' in item else ''}{' (selected)' if item.get('selected') else ''}")  # fmt: skip


def _size(size: float) -> str:
    for unit in ("bytes", "KB", "MB", "GB"):
        if size < 1000:
            return f"{size:.0f} {unit}" if unit == "bytes" else f"{size:.1f} {unit}"
        size /= 1000
    return f"{size:.1f} TB"


class FilesActions(Base):
    def _connect_files(self) -> FileWindows:
        desk = current_desk()

        def tell(text: str) -> None:
            with on(desk):
                self._news.add(text, "files")

        return FileWindows(lambda: sockets(RUNTIME_ROOT, "zorvak-files-*.sock"), tell)

    _file_windows = PerDesktop(_connect_files)

    def _follow_files(self) -> None:
        """Stay connected to every window, so that agents hear what happens in it and a stop reaches it."""
        was_stopped = False

        def look() -> None:
            nonlocal was_stopped
            windows, is_stopped = self._file_windows.open(), self._processes.stopped
            if is_stopped and not was_stopped:
                self._cancel_changes(windows)
            was_stopped = is_stopped

        self._follow(look, 1)

    @staticmethod
    def _cancel_changes(windows: list[FileWindow]) -> None:
        """A window the person opened is not closed by a stop, but what agents copy in it ends."""
        for window in windows:
            try:
                window.ask("cancel", timeout=5)
            except ActionError:
                pass  # it closed

    def _file_window(self) -> FileWindow:
        """The window agents worked in last, or else the one the person has in front."""
        windows = self._file_windows.open()
        if not windows:
            raise ActionError("The files app is not open; files_open opens it")
        window = max(windows, key=lambda w: w.used)
        if not window.used:
            window = max(windows, key=lambda w: w.ask("read", limit=0)["active"])
        window.used = time.monotonic()
        return window

    def _place(self, path: str) -> str:
        """The address of a path, or of a place such as trash:/ or smb://server/folder."""
        return path if ":/" in path.split("/")[0] + "/" and not path.startswith(("/", "~")) else _address(self._path(path))

    # Answers

    def _described(self, state: dict, limit: int) -> dict:
        answer = {"folder": _name(state["folder"])}
        items = state["items"][:limit]
        answer["items"] = [_line(i) for i in items]
        if state["count"] > len(items):
            answer["more_items"] = state["count"] - len(items)
        if state["selected"]:
            answer["selected"] = [_name(s) for s in state["selected"][:limit]]
        if len(state["tabs"]) > 1 or len(state["tabs"][0]["folders"]) > 1:
            answer["tabs"] = [{"tab": t["index"], "folders": [_name(f) for f in t["folders"]],
                               **({"current": True} if t["current"] else {})} for t in state["tabs"]]  # fmt: skip
        answer["switched_on"] = state["on"]
        return {**answer, **{k: state[k] for k in KEPT_WHEN_ASKED[1:] if state.get(k)}}

    def _changed(self, before: dict, after: dict) -> dict:
        """What is different, so that an agent need not read the folder again."""
        if before["folder"] != after["folder"]:
            return self._described(after, READ_LIMIT)
        old, new = ({i.get("url", i["name"]): i for i in s["items"]} for s in (before, after))
        answer = {
            "appeared": [_line(new[k]) for k in new if k not in old],
            "went_away": [old[k]["name"] for k in old if k not in new],
            "switched_on": [o for o in after["on"] if o not in before["on"]],
            "switched_off": [o for o in before["on"] if o not in after["on"]],
        }
        if after["selected"] != before["selected"]:
            answer["selected"] = [_name(s) for s in after["selected"]] or "nothing"
        answer = {k: v[:MAX_CHANGES] if isinstance(v, list) else v for k, v in answer.items() if v}
        if after["tabs"] != before["tabs"]:
            answer["tabs"] = [[_name(f) for f in t["folders"]] for t in after["tabs"]]
        for key in ("loading", "messages", "dialog", "filter"):
            if after.get(key) and (key == "dialog" or after.get(key) != before.get(key)):
                answer[key] = after[key]
        return answer or {"changed": "nothing in the window"}

    def _act_in_files(self, do: str, **request) -> dict:
        window = self._file_window()
        before = window.ask("read", limit=COMPARED)
        try:
            after = window.ask(do, limit=COMPARED, **request)
        except ActionError:
            if window.is_open:
                raise
            return {"changed": "the window closed"}
        return self._changed(before, after)

    # Actions

    def files_open(self, path: str, new_tab: bool = False) -> dict:
        """Show a folder in the ZorvakOS files app and read it. Starts the app when it is not open.

        A file is shown selected in its folder. Places such as trash:/,
        remote:/, smb://server/folder and sftp://user@server/ work too, and
        filenamesearch:/?search=WORDS&url=file:///home finds files. To only
        read or change files without showing them, file_list and the other
        file actions are quicker.
        """
        address, chosen = self._place(path), ""
        if address.startswith("file:"):
            target = self._path(path)
            if not target.exists():
                raise ActionError(f"{target} does not exist")
            if not target.is_dir():
                chosen, address = address, _address(target.parent)
        if not self._file_windows.open():
            self._open_in_desktop([FILES, address])
            limit = time.monotonic() + 30
            while not self._file_windows.open():
                if time.monotonic() > limit:
                    raise ActionError("The files app did not start")
                time.sleep(0.05)
        window = self._file_window()
        state = window.ask("open", url=address, new_tab=new_tab, limit=READ_LIMIT)
        if chosen:
            state = window.ask("select", urls=[chosen], limit=READ_LIMIT)
        return self._described(state, READ_LIMIT)

    def files_read(self, max_items: int = READ_LIMIT) -> dict:
        """Read the files app: the folder in it, its files in the order the person sees, what is selected,
        tabs, view settings, messages and open dialogs.
        """
        return self._described(self._file_window().ask("read", limit=max_items), max_items)

    def files_select(self, items: list[str]) -> dict:
        """Select files in the folder that is open, by name, by pattern such as *.jpg, or by full path.

        An empty list selects nothing. Commands and the person's own copy and
        paste work on what is selected. Takes a filter away.
        """
        window = self._file_window()
        return self._changed(window.ask("read", limit=COMPARED),
                             window.ask("select", urls=self._chosen(window, items), limit=COMPARED))  # fmt: skip

    def _chosen(self, window: FileWindow, items: list[str]) -> list[str]:
        names, found = window.ask("names"), []
        for item in filter(None, items):
            path = _name(self._place(item)) if item.startswith(("/", "~")) or ":/" in item else ""
            matching = [url for name, url in names if item == name or (path and _name(url) == path)] or [
                url for name, url in names if fnmatch.fnmatchcase(name.lower(), item.lower())
            ]
            if not matching:
                raise ActionError(f"Nothing in the open folder matches {item!r}")
            found += matching
        return list(dict.fromkeys(found))

    def files_filter(self, text: str = "") -> dict:
        """Show only files whose name contains some text in the files app; no text shows all again."""
        return self._act_in_files("filter", text=text)

    def files_commands(self, contains: str = "") -> list[str]:
        """List what the files app can do now: everything in its menus, and what fits the selected files,
        such as extracting an archive or opening them with a program.
        """
        return [
            f"{c['name'] or c['text']}{': ' + c['text'] if c['name'] else ''}"
            f"{' (' + c['keys'] + ')' if 'keys' in c else ''}{' [on]' if c.get('on') else ''}"
            for c in self._file_window().ask("commands") if contains.lower() in f"{c['name']} {c['text']}".lower()
        ]  # fmt: skip

    def files_command(self, name: str) -> dict:
        """Use a command of the files app by its name or menu text, and see what changed.

        For example details, icons, show_hidden_files, sort_by_size, go_back,
        split_view, edit_undo, properties or "Extract here"; files_commands
        lists them. It works on the selected files.
        """
        return self._act_in_files("command", name=name)

    def files_tab(self, tab: int, close: bool = False) -> dict:
        """Go to a tab of the files app by its number from files_read, or close it."""
        return self._act_in_files("tab", index=tab, close=close)

    def files_answer(self, button: str = "", fields: dict[str, str] | None = None) -> dict:
        """Answer a dialog of the files app: fill in its fields by name, then press a button by name."""
        return self._act_in_files("answer", button=button, fields=fields or {})

    def files_change(self, operation: Literal["copy", "move", "link", "rename", "trash", "delete", "restore",
                                              "new_folder", "empty_trash"],
                     items: list[str], to: str = "", conflict: Conflict = "stop") -> dict:  # fmt: skip
        """Copy, move, link, rename, trash or delete many files at once, or make folders, in the files app.

        The person sees the progress and can undo it with Ctrl+Z. Items are
        full paths, addresses such as smb://server/a.txt, or names and patterns
        in the open folder. To is the folder to copy, move or link into, or
        the new name for rename. Conflict says what to do when a name is
        taken. Restore takes items out of trash:/. Can be undone with undo on
        this computer's files, except empty_trash.
        """
        if operation in ("copy", "move", "link", "rename") and not to:
            raise ActionError(f"Say where to with to; {operation} needs it")
        window = self._file_window()
        if operation == "new_folder":
            for item in items:
                folder = item if item.startswith(("/", "~")) or ":/" in item else f"{_name(self._now(window))}/{item}"
                self._keep_places(f"make folder {folder}", [_first_missing(self._place(folder))])
                self._change(window, "new_folder", [], self._place(folder), conflict)
            return {"finished": True}
        sources = [] if operation == "empty_trash" else self._sources(window, items)
        target = ""
        if operation == "rename":
            if len(sources) != 1:
                raise ActionError("Rename one item at a time")
            if "/" in to:
                raise ActionError("Rename takes a name, not a path; use move for that")
            target = f"{sources[0].rstrip('/').rpartition('/')[0]}/{quote(to)}"
        elif to:
            target = self._place(to)
            if target.startswith("file:") and not Path(_name(target)).is_dir():
                raise ActionError(f"{_name(target)} is not a folder")
        touched = [] if operation in ("copy", "link", "empty_trash", "restore") else list(sources)
        if operation == "rename":
            touched.append(target)
        elif target:
            touched += [f"{target.rstrip('/')}/{s.rstrip('/').rpartition('/')[2]}" for s in sources]
        self._keep_places(f"{operation} {', '.join(_name(s) for s in sources[:3])}", touched)
        return self._change(window, operation, sources, target, conflict)

    @staticmethod
    def _now(window: FileWindow) -> str:
        return window.ask("read", limit=0)["folder"]

    def _sources(self, window: FileWindow, items: list[str]) -> list[str]:
        found = []
        for item in items:
            if item.startswith(("/", "~")):
                target = self._changeable(item)
                if not os.path.lexists(target):
                    raise ActionError(f"{target} does not exist")
                found.append(_address(target))
            else:
                found += [item] if ":/" in item else self._chosen(window, [item])
        if not found:
            raise ActionError("Say which items")
        return list(dict.fromkeys(found))

    def _keep_places(self, label: str, addresses: list[str]) -> None:
        paths = [self._changeable(_name(a)) for a in addresses if a.startswith("file:")]
        if paths:
            self._keep(label, paths)

    def _change(self, window: FileWindow, operation: str, sources: list[str], target: str, conflict: str) -> dict:
        try:
            answer = window.ask("change", timeout=ANSWER_WITHIN + 10, stopped=lambda: self._processes.stopped,
                                operation=operation, urls=sources, to=target, conflict=conflict,
                                wait=ANSWER_WITHIN * 1000)  # fmt: skip
        except ActionError:
            if self._processes.stopped:
                self._cancel_changes([window])
                raise Stopped from None
            raise
        if not answer["finished"]:
            answer["note"] = "It goes on in the background; how it ends will be in the news and in events"
        return answer
