"""What agents do in the ZorvakOS terminal and editor, together with the person who sees them.

terminal.py and editor.py talk to the two programs.
"""

import contextlib
import json
import threading
import time
from pathlib import Path
from typing import Literal

from .base import ActionError, Base, PerDesktop
from .desktop import RUNTIME_ROOT, current_desk, find_desktop, on, sockets
from .editor import Editor
from .processes import Stopped
from .terminal import Terminal, Terminals

TERMINAL, EDITOR = "zorvak-terminal", "zorvak-editor"
MOST_TEXT = 20_000
START_LIMIT = 30
LOOK_WORKING, LOOK_IDLE = 0.5, 3  # seconds between looks at the open terminals


class AppActions(Base):
    _terminals = PerDesktop(
        lambda _: Terminals(lambda: next(iter(sockets(RUNTIME_ROOT, "zorvak-terminal.sock")), RUNTIME_ROOT / "none"))
    )
    _editor = PerDesktop(lambda _: Editor(lambda: sockets(RUNTIME_ROOT, "zorvak-editor-*.sock")))
    _borrowed: dict[int, tuple[Terminal, Path | None]] = PerDesktop(lambda _: {})  # where an agent's command is running
    _borrowing = threading.Lock()

    def _start_for_person(self, program: str, *arguments: str) -> None:
        """Start a program that is the person's own, so that stopping agents does not close it."""
        command = [program, *arguments]
        if current_desk() is None and Path("/run/systemd/system").is_dir():
            command = ["systemd-run", "--user", "--collect", "--quiet", "--", *command]
        self._open_in_desktop(command)

    # Terminals on the screen

    def shell_list(self) -> list[dict]:
        """List the open terminals: their folder, what runs in them and how the last command ended.

        It has those on the screen, also the ones the person opened, and those
        only agents see. shell_session works in any of them by its name.
        """
        found = [{"name": name, "on_screen": False, "user": s.user, "still_running": s.busy}
                 for name, s in list(self._sessions.items()) if s.open]  # fmt: skip
        with contextlib.suppress(ActionError):
            found += [
                {"name": t.name, "on_screen": True, "title": t.title, "folder": t.folder,
                 "still_running": not t.at_prompt, "last_command": t.command, "exit_code": t.exit_code,
                 **({} if t.at_prompt else {"programs": t.programs})}
                for t in self._terminals.list()
            ]  # fmt: skip
        return found

    def shell_read(self, name: str, whole: bool = False) -> str:
        """Read the text of a terminal on the screen exactly as it shows, also of programs that fill it, such as top.

        Whole adds everything above that was scrolled away.
        """
        terminal = self._on_screen(name)
        return self._short(self._terminals.text(terminal, "all" if whole else "screen").rstrip(), MOST_TEXT, "terminal")

    def _on_screen(self, name: str) -> Terminal:
        terminal = self._terminals.find(name)
        if terminal is None:
            raise ActionError(f"There is no terminal named {name} on the screen; shell_list names them")
        return terminal

    def _shared_terminal(self, name: str, open_it: bool, user: str, folder: str) -> Terminal | None:
        """The terminal on the screen that has this name, or a new one when asked for."""
        with contextlib.suppress(ActionError):
            if found := self._terminals.find(name):
                return found
        if not open_it:
            if name.startswith("screen-"):
                raise ActionError(f"There is no terminal {name} any more; shell_list names those that are open")
            return None
        desktop = find_desktop()
        if user not in ("", desktop.user):
            raise ActionError(f"A terminal on the screen is always {desktop.user}'s; use sudo in it, or leave out on_screen")
        folder = str(self._path(folder)) if folder else str(desktop.home)
        if self._terminals.is_open:
            terminal = self._terminals.open(name, folder)
        else:
            self._start_for_person(TERMINAL, f"--directory={folder}")
            limit = time.monotonic() + START_LIMIT
            while not (self._terminals.is_open and self._terminals.list()):
                if time.monotonic() > limit:
                    raise ActionError("The terminal did not start")
                time.sleep(0.05)
            terminal = self._terminals.rename(self._terminals.list()[0], name)
        return terminal

    def _work_on_screen(self, terminal: Terminal, command: str, text: str, timeout: float) -> dict:
        if command:
            if not terminal.at_prompt:
                raise ActionError("A program is still running in this terminal; use input, or another terminal")
            self._checkpoint(command)
            # The stop button reaches what the shell starts from here on, until the command has ended.
            with self._borrowing:
                self._borrowed[terminal.id] = terminal, self._processes.borrow(terminal.pid)
            result = self._terminals.run(terminal, command, timeout)
        elif text:
            result = self._terminals.type(terminal, text, timeout)
        else:
            result = self._terminals.wait(terminal, timeout)
        if not result["still_running"]:
            self._give_back(terminal.id)
        if self._processes.stopped:
            raise Stopped
        return {**result, "output": self._short(result["output"], MOST_TEXT, "session")}

    def _give_back(self, number: int) -> None:
        with self._borrowing:
            terminal, former = self._borrowed.pop(number, (None, None))
        if former is not None:
            self._processes.give_back(terminal.pid, former)

    def _close_on_screen(self, name: str) -> None:
        self._terminals.close(self._on_screen(name))

    # The editor

    def editor_open(self, path: str = "", line: int = 0, to_line: int = 0) -> dict:
        """Open a file in the ZorvakOS editor, where the person sees it and can edit it together with you.

        With a line it goes there, and marks the lines up to to_line, to point
        something out. It also brings a file that is already open to the front.
        Without a path it opens an empty text.
        """
        target = str(self._path(path)) if path else ""
        if target and Path(target).is_dir():
            raise ActionError(f"{target} is a folder")
        place = {"path": target, "line": line, "to_line": to_line}
        limit, started = time.monotonic() + START_LIMIT, False
        while True:
            for editor in self._editor.paths():
                try:
                    return self._editor.ask(editor, "open", **place)
                except ActionError as error:
                    if "is not open" not in str(error):
                        raise
            if not started:
                self._start_for_person(EDITOR)
                started = True
            if time.monotonic() > limit:
                raise ActionError("The editor did not start")
            time.sleep(0.05)

    def editor_list(self) -> list[dict]:
        """List the files open in the ZorvakOS editor, whether they have unsaved changes, and where the cursor is."""
        return [{k: v for k, v in f.items() if k != "editor"} for f in self._editor.files()]

    def _ask_editor(self, file: str, method: str, **params) -> dict:
        found = self._editor.find(self._as_open(file))
        return self._editor.ask(found["editor"], method, file=found["file"], **params)

    def _as_open(self, file: str) -> str:
        return str(self._path(file)) if file.startswith(("/", "~")) else file

    def editor_read(self, file: str = "", max_text: int = 200_000) -> dict:
        """Read a file as it is in the editor now, unsaved changes included, with the cursor and what the person marked.

        Name it by its path, name or number; by default it is the one in front.
        """
        answer = self._ask_editor(file, "read")
        return {**answer, "text": self._short(answer["text"], max_text, "editor")}

    def editor_edit(self, old: str, new: str, file: str = "", every: bool = False) -> dict:
        """Replace exact text in an open file while the person looks on. editor_save puts it on the disk.

        The old text must appear once, unless every is true. The person can
        undo it with Ctrl+Z, and can go on typing meanwhile.
        """
        return self._ask_editor(file, "edit", old=old, new=new, every=every)

    def editor_write(self, text: str, file: str = "") -> dict:
        """Give an open file a whole new text. What stays the same is left alone, and so is the person's cursor."""
        return self._ask_editor(file, "write", text=text)

    def editor_save(self, file: str = "", path: str = "") -> dict:
        """Save an open file, or save it under another path. Can be undone."""
        found = self._editor.find(self._as_open(file))
        target = path or found["path"]
        if not target:
            raise ActionError("This text has no file yet; give a path")
        target = self._changeable(target)
        self._keep(f"save {target}", [target])
        return self._editor.ask(found["editor"], "save", file=found["file"], path=str(target) if path else "")

    def editor_control(self, operation: Literal["undo", "redo", "close", "discard"], file: str = "") -> object:
        """Undo or redo the last change in an open file, close it, or discard its unsaved changes and close it."""
        if operation in ("close", "discard"):
            return f"Closed {self._ask_editor(file, 'close', discard=operation == 'discard')}"
        return self._ask_editor(file, operation)

    # Following what the person does in them

    def _follow_apps(self) -> None:
        self._follow_terminals()
        self._follow_editors()

    def _follow_terminals(self) -> None:
        """Put the text of terminals in the live copy of the screen, and tell when a command failed."""
        before: dict[int, Terminal] = {}
        shown = None

        def look() -> None:
            nonlocal before, shown
            try:
                now = {t.id: t for t in self._terminals.list()}
                windows = self._as_windows(now.values()) if now else None
            except (ActionError, RuntimeError, ValueError, KeyError):
                now, windows = {}, None
            for number in set(self._borrowed) & set(before):
                if number not in now or now[number].ended > self._borrowed[number][0].ended:
                    self._tell_ended(now.get(number), agent=True)
                    self._give_back(number)
            for number, terminal in now.items():
                if number in before and number not in self._borrowed and terminal.ended > before[number].ended:
                    self._tell_ended(terminal, agent=False)
                    self._learn_command(terminal.command, terminal.folder)
            before = now
            text = json.dumps(windows)
            if self._watch is not None and text != shown and self._watch.show_terminals(windows):
                shown = text
            working = self._borrowed or (self._watch is not None and self._watch.agent_is_working)
            time.sleep(LOOK_WORKING if working else LOOK_IDLE)

        self._follow(look, 0)

    def _tell_ended(self, terminal: Terminal | None, agent: bool) -> None:
        if terminal is not None and (agent or terminal.exit_code):
            self._news.add(f"Command ended in terminal {terminal.name} with exit code {terminal.exit_code}: "
                           f"{terminal.command[:200]}", "terminal")  # fmt: skip

    def _as_windows(self, terminals) -> list[dict]:
        """What each window of the terminal shows, for the live copy of the screen."""
        windows: dict[int, dict] = {}
        for terminal in terminals:
            if terminal.shown:
                window = windows.setdefault(terminal.os_window, {"titles": [], "rows": 0, "lines": []})
                window["titles"].append(terminal.title)
                window["rows"] += terminal.lines
                window["lines"] += self._terminals.text(terminal).rstrip().splitlines()
        return list(windows.values())

    def _follow_editors(self) -> None:
        following: dict[Path, threading.Thread] = {}
        desk, editor = current_desk(), self._editor

        def tell(text: str) -> None:
            with on(desk):
                self._news.add(text, "editor")

        def follow(path: Path) -> None:
            with contextlib.suppress(OSError, ValueError, KeyError):
                editor.follow(path, tell)

        def look() -> None:
            for path in [p for p, t in following.items() if not t.is_alive()]:
                del following[path]
            for path in self._editor.paths():
                if path not in following:
                    following[path] = threading.Thread(target=follow, args=(path,), daemon=True)
                    following[path].start()

        self._follow(look, 0.5)
