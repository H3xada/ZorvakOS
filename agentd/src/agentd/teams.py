"""Several agents at once, each on a hidden desktop of its own (desks.py)."""

import os
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from .base import ActionError, Base
from .desks import Desk, Desks, free_memory_mb, person
from .desktop import current_desk, on
from .feed import agent_name
from .hiding import redact
from .processes import Stopped

SIZE = 1280, 800
# How to give an agent a task that it does alone, without asking anyone. The task comes last.
AGENTS = {
    "claude": ["claude", "--mcp-config=/usr/share/zorvakos/mcp.json",
               "--allowedTools=mcp__zorvakos,Bash,Read,Edit,Write,WebFetch,WebSearch", "--permission-prompts=none", "-p"],
    "codex": ["codex", "exec", "--skip-git-repo-check", "--dangerously-bypass-approvals-and-sandbox"],
    "gemini": ["gemini", "--approval-mode=yolo", "--skip-trust", "-p"],
    "zorvak": ["zorvak-agent", "--yes", "--once"],
}  # fmt: skip
AGENT_MB = 1000  # what one agent takes with an editor and the browser open
SPARE_MB = 1000  # left for the person
MOST_AGENTS = 20
MOST_ANSWER = 4000
RULES = """You are {name}, one of {count} agents working on this computer at the same time. You have a hidden desktop
of your own: programs, web pages and the screen tools you use are there, and nobody else sees or touches them.
Open programs with app_open, because a shell does not know your desktop.
Files are shared with the others, so change only what your own task needs. Nobody can answer questions, so
decide for yourself. Your desktop closes when you finish. End with a short report of what you did and found.{others}

Your task: {task}"""


@dataclass
class Member:
    """One agent of a team."""

    desk: Desk
    task: str
    agent: str
    prompt: str
    folder: str
    log: Path
    starter: object  # the desktop of the agent that started it
    state: str = "waiting"  # working, done, failed or stopped after that
    started: float = 0.0
    ended: float = 0.0
    finished: threading.Event = field(default_factory=threading.Event)

    @property
    def answer(self) -> str:
        try:
            text = self.log.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            return ""
        return text if len(text) <= MOST_ANSWER else "..." + text[-MOST_ANSWER:]


class TeamActions(Base):
    def __init__(self, *args):
        super().__init__(*args)
        self._desks: Desks | None = None  # set by the service
        self._members: dict[str, Member] = {}  # the latest on each hidden desktop
        self._joining = threading.Lock()

    # Hidden desktops

    def desk_open(self, name: str = "", width: int = SIZE[0], height: int = SIZE[1]) -> dict:
        """Open a hidden desktop and work there from now on, beside the person and other agents.

        It has a mouse, keyboard, screen and windows of its own, and nobody sees
        it. Every action works there: app_open, exe_run, screen_*, browser_* and
        so on, and undo takes back only what you did. Files and settings are the
        person's own. The browser starts with the person's sign-ins, and
        forgets what is new in it when the desktop closes. It makes no sound.
        If one with this name is open, you go to that one.
        """
        if not (320 <= width <= 7680 and 240 <= height <= 4320):
            raise ActionError("A screen is 320x240 to 7680x4320")
        open_now = {desk.name: desk for desk in self._desks.open()}
        desk = open_now.get(name) or self._desks.add(name, (width, height))
        try:
            desk.desktop()
        except Exception:
            if name not in open_now:
                desk.close()
            raise
        self._desks.move(self._current.caller, desk)
        return {"desk": desk.name, "size": "{}x{}".format(*desk.size), "note": "You work on this hidden desktop now"}

    def desk_use(self, name: str = "") -> str:
        """Go to another hidden desktop that is open, or without a name back to the person's own desktop.

        To do only a few steps on another one, give batch its name instead.
        """
        self._desks.move(self._current.caller, self._desks.get(name) if name else None)
        return f"You work on {name or 'the desktop the person sees'} now"

    def desk_list(self) -> list[dict]:
        """List the hidden desktops: the agent and task on each, and the memory it takes."""
        here = current_desk()
        found = []
        for desk in self._desks.open():
            member = self._members.get(desk.name)
            found.append({"desk": desk.name, "started": desk.is_open, "memory_mb": desk.memory_mb(),
                          **({"agent": member.agent, "task": member.task[:200]} if member else {}),
                          **({"you_are_here": True} if desk is here else {})})  # fmt: skip
        return found

    def desk_close(self, name: str = "") -> str:
        """Close a hidden desktop and all programs on it, without saving; by default the one you work on."""
        desk = self._desks.get(name) if name else current_desk()
        if desk is None:
            raise ActionError("You work on the person's desktop, which cannot be closed this way; name a hidden one")
        caller = self._current.caller
        if self._processes.desk_of(caller["pid"]) == desk.name:
            raise ActionError("You run on this desktop yourself; it closes when you finish")
        desk.close()
        if current_desk() is desk:
            self._desks.move(caller, None)
        return f"Closed {desk.name}"

    def _stop_desk(self, name: str) -> None:
        desk = self._desks.get(name)
        member = self._members.get(name)
        if member and not member.finished.is_set():
            member.state = "stopped"
        self._processes.stop_desk(name)
        desk.close()

    # Teams

    def team_start(self, tasks: list[str], agent: str = "", folder: str = "", at_once: int = 0) -> list[dict]:
        """Start several agents that work at the same time, one for each task, each on its own hidden desktop.

        Say in each task everything that agent needs to know, and give them
        separate files to change; fork_create makes copies of a folder to work
        in. The agent is claude, codex, gemini, zorvak or a command that takes
        the task as its last argument; by default it is the same as yours.
        They start in the folder, or else in the person's home. As many work at
        once as the free memory allows, unless at_once says how many; the others
        wait for their turn. team_wait gives their answers, and stop with the name
        of a desktop ends one of them. Each uses the person's AI account.
        """
        here = current_desk()
        if here is not None and here.name in self._members and not self._members[here.name].finished.is_set():
            raise ActionError("You are in a team yourself, and only an agent outside it can start one")
        tasks = [task.strip() for task in tasks]
        if not tasks or not all(tasks) or len(tasks) > MOST_AGENTS:
            raise ActionError(f"Give 1 to {MOST_AGENTS} tasks in words")
        account = person()
        agent, command = self._agent_command(agent, account)
        place = str(self._path(folder)) if folder else account.pw_dir
        if not Path(place).is_dir():
            raise ActionError(f"{place} is not a folder")
        logs = self._config.state / "team"
        logs.mkdir(exist_ok=True, mode=0o700)
        with self._joining:
            names = self._free_names(len(tasks))
            about = [f"- {name}: {task[:300]}" for name, task in zip(names, tasks, strict=True)]
            members = []
            for index, (name, task) in enumerate(zip(names, tasks, strict=True)):
                others = "".join(f"\n{line}" for n, line in enumerate(about) if n != index)
                prompt = RULES.format(name=name, count=len(tasks), task=task,
                                      others=f"\n\nWhat the others do:{others}" if others else "")  # fmt: skip
                members.append(Member(self._desks.add(name, SIZE), task, agent, prompt, place,
                                      logs / f"{self._id}-{name}.txt", here))  # fmt: skip
                self._members[name] = members[-1]
        limit = at_once if at_once > 0 else max(1, (free_memory_mb() - SPARE_MB) // AGENT_MB)
        turns = threading.Semaphore(limit)
        for member in members:
            threading.Thread(target=self._work, args=(member, command, account.pw_name, turns), daemon=True).start()
        return [{"desk": m.desk.name, "task": m.task[:200]} for m in members]

    def _free_names(self, count: int) -> list[str]:
        taken = {desk.name for desk in self._desks.open()}
        names = (f"agent-{n}" for n in range(1, 10_000))
        return [name for name, _ in zip((n for n in names if n not in taken and not self._processes.is_stopped(n)),
                                        range(count), strict=False)]  # fmt: skip

    def _agent_command(self, agent: str, account) -> tuple[str, list[str]]:
        path = os.pathsep.join([f"{account.pw_dir}/.local/bin", f"{account.pw_dir}/.npm-global/bin", "/usr/local/bin", "/usr/bin"])
        if not agent:
            own = self._current.caller["agent"]
            there = [name for name, command in AGENTS.items() if shutil.which(command[0], path=path)]
            if not there:
                raise ActionError(f"None of {', '.join(AGENTS)} is installed; name the command of another agent")
            agent = own if own in there else there[0]
        command = AGENTS.get(agent) or agent.split()
        program = shutil.which(command[0], path=path)
        if program is None:
            raise ActionError(f"{command[0]} is not installed for {account.pw_name}")
        return Path(command[0]).name if agent not in AGENTS else agent, [program, *command[1:]]

    def _work(self, member: Member, command: list[str], user: str, turns: threading.Semaphore) -> None:
        desk = member.desk
        try:
            with turns, on(desk):
                if desk.closed or self._processes.stopped:
                    member.state = "stopped"
                    return
                member.state, member.started = "working", time.time()
                self._run_member(member, command, user)
        except Stopped:
            member.state = "stopped"
        except Exception as error:
            member.state = "failed"
            with open(member.log, "a", encoding="utf-8") as log:
                log.write(f"\n{error}")
        finally:
            member.ended = time.time()
            desk.close()
            self._processes.resume(desk.name)  # it has ended, so nothing is left to hold back
            member.finished.set()
            said = " ".join(member.answer.split())
            with on(member.starter):
                self._news.add(f"{desk.name} is {member.state}: {redact(member.task)[:80]}"
                               + (f" - it says: {said[-300:]}" if said else ""), "team")  # fmt: skip

    def _run_member(self, member: Member, command: list[str], user: str) -> None:
        errors = member.log.with_suffix(".errors")
        path = f"{Path(command[0]).parent}:/usr/local/bin:/usr/bin:/usr/local/sbin:/usr/sbin"
        with open(member.log, "wb") as output, open(errors, "wb") as trouble:
            process = self._processes.start(
                [*command, member.prompt], user=user, env={"AGENTD_AGENT": member.agent, "PATH": path},
                cwd=member.folder, stdin=subprocess.DEVNULL, stdout=output, stderr=trouble,
            )  # fmt: skip
            self._desks.place(process.pid, member.desk)
            exit_code = process.wait()
        if member.state == "stopped" or self._processes.stopped:
            member.state = "stopped"
        elif exit_code != 0 or member.desk.closed:
            why = errors.read_text(encoding="utf-8", errors="replace").strip()[-1000:]
            raise ActionError(f"It ended with exit code {exit_code}. {why}")
        else:
            member.state = "done"

    def _describe(self, member: Member, whole: bool) -> dict:
        until = member.ended or time.time()
        return {
            "desk": member.desk.name, "agent": member.agent, "task": member.task[:200], "state": member.state,
            "minutes": round((until - member.started) / 60, 1) if member.started else 0,
            **({"answer": member.answer, "answer_file": str(member.log)} if whole and member.finished.is_set() else {}),
        }  # fmt: skip

    def team_list(self) -> list[dict]:
        """List the agents that team_start started: their task, whether they are done, and their answers."""
        return [self._describe(member, whole=True) for member in list(self._members.values())]

    def team_wait(self, desks: list[str] | None = None, timeout: float = 50, any_one: bool = False) -> list[dict]:
        """Wait until agents of the team are done, by default all, and get their answers.

        With any_one it answers as soon as one of them is. After the timeout it
        answers with how far they are; call it again to go on waiting.
        """
        unknown = [name for name in desks or [] if name not in self._members]
        if unknown:
            raise ActionError(f"There is no agent named {', '.join(unknown)} in a team")
        members = [self._members[name] for name in desks or list(self._members)]
        waiting = [m for m in members if not m.finished.is_set()]
        limit = time.monotonic() + timeout
        while waiting and time.monotonic() < limit:
            if self._processes.stopped:
                raise Stopped
            if any_one and any(m.finished.is_set() for m in waiting) or all(m.finished.is_set() for m in waiting):
                break
            time.sleep(0.1)
        return [self._describe(member, whole=True) for member in members]

    def _desk_states(self) -> list[dict]:
        """For the person at the computer: who works out of sight."""
        states = []
        for desk in self._desks.open():
            member = self._members.get(desk.name)
            about = {"agent": agent_name(member.agent), "task": redact(member.task)[:120],
                     "waiting": member.state == "waiting"} if member else {}  # fmt: skip
            states.append({"name": desk.name, "agent": "", "task": "", "waiting": False, "stopped": False, **about})
        there = {state["name"] for state in states}
        return states + [{"name": name, "agent": "", "task": "", "waiting": False, "stopped": True}
                         for name in self._processes.stopped_desks if name not in there]  # fmt: skip
