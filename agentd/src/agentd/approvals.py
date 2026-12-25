"""Asking the person before an agent goes on, and choosing when to ask.

A question stays open for a while after the agent stopped waiting for it, so
that a person can still answer it from the desktop, the command line or a
phone. A yes counts for one step, exactly the one that was shown.
"""

import contextlib
import hashlib
import json
import threading
import time
from collections.abc import Callable
from typing import Literal

from .base import ActionError, Base
from .feed import agent_name
from .permissions import CONTROL, KINDS, Permissions, plain
from .processes import Stopped

WAIT = 45  # seconds an agent waits for an answer; Codex gives up on a tool after 60
PATIENT = 1800  # the same for an automation, which nobody waits for and which cannot come back later
STAYS = 300  # seconds a question stays open after its agent stopped waiting
REMEMBERED = 60  # seconds that a no also answers the same question asked again
HOUR = 3600
MOST_OPEN = 20
LONGEST_QUESTION = 300


class Refused(ActionError):
    pass


class Approvals:
    def __init__(self, stopped: Callable[[], bool], tell: Callable[[str, str], None], changed: Callable[[], None]):
        self._stopped, self._tell, self._changed = stopped, tell, changed
        self._questions: dict[int, dict] = {}
        self._allowed: dict[tuple, float] = {}  # agent and kinds, until when
        self._number = 0
        self._lock = threading.Condition()

    def open(self) -> list[dict]:
        """The questions without an answer, oldest first."""
        with self._lock:
            self._tidy()
            return [{k: q[k] for k in ("id", "agent", "text", "detail", "kinds", "asked")}
                    for q in self._questions.values() if not q["answer"]]  # fmt: skip

    def ask(self, who: tuple, agent: str, text: str, detail: str, kinds: set[str] = frozenset(), step: object = None,
            still_there: Callable[[], bool] = lambda: True, wait: float | None = None) -> bool:  # fmt: skip
        """Wait for a yes or no. The same agent with the same step comes back to the same question."""
        step = hashlib.sha256(json.dumps(step or [text, detail], sort_keys=True, default=str).encode()).hexdigest()
        limit = time.monotonic() + (wait or WAIT)
        with self._lock:
            while True:
                self._tidy()
                if kinds and all(self._allowed.get((who, kind), 0) > time.monotonic() for kind in kinds):
                    return True
                question = next((q for q in self._questions.values() if (q["who"], q["step"]) == (who, step)), None)
                question = question or self._add(who, agent, text, detail, kinds, step)
                question["waiting"] += 1
                try:
                    while not question["answer"]:
                        if self._stopped():
                            self._questions.pop(question["id"], None)
                            raise Stopped
                        if not still_there():
                            raise ActionError("The agent left before there was an answer")
                        if time.monotonic() > limit:
                            raise ActionError(
                                f"This waits for the person: question {question['id']}, {text!r}. Nothing was done yet. "
                                "Do other work and repeat exactly the same call later; events tell when there is an answer."
                            )
                        self._lock.wait(0.5)
                finally:
                    question["waiting"] -= 1
                    question["left"] = time.monotonic()
                if self._stopped():
                    raise Stopped
                if question["answer"] == "no":
                    return False
                # One yes is for one step, also when two threads wait for the same question.
                if self._questions.pop(question["id"], None):
                    return True

    def _add(self, who: tuple, agent: str, text: str, detail: str, kinds: set[str], step: str) -> dict:
        if sum(not q["answer"] for q in self._questions.values()) >= MOST_OPEN:
            raise ActionError(f"{MOST_OPEN} questions already wait for the person")
        self._number += 1
        question = {"id": self._number, "who": who, "agent": agent_name(agent), "text": text, "detail": detail, "step": step,
                    "kinds": sorted(kinds), "asked": time.time(), "answer": "", "waiting": 0,
                    "left": time.monotonic()}  # fmt: skip
        self._questions[self._number] = question
        self._changed()
        return question

    def answer(self, number: int, answer: str) -> dict:
        with self._lock:
            self._tidy()
            question = self._questions.get(number)
            if question is None or question["answer"]:
                raise ActionError(f"Question {number} is not open any more")
            question["answer"], question["left"] = answer, time.monotonic()
            if answer == "hour":
                for kind in set(question["kinds"]) - {CONTROL}:
                    self._allowed[question["who"], kind] = time.monotonic() + HOUR
            waited_for = question["waiting"] > 0
            self._lock.notify_all()
        self._changed()
        if not waited_for:
            says = "said no to" if answer == "no" else "allowed"
            self._tell(f"The person {says} question {number}: {question['text']}"
                       f"{'' if answer == 'no' else '. Repeat the call to do it'}", "approval")  # fmt: skip
        return question

    def forget(self) -> None:
        """After a stop or new permission levels, nothing that was allowed or asked before counts any more."""
        with self._lock:
            self._allowed.clear()
            for number in [n for n, q in self._questions.items() if q["answer"] or not q["waiting"]]:
                del self._questions[number]
            self._lock.notify_all()
        self._changed()

    def _tidy(self) -> None:
        now = time.monotonic()
        for number, question in list(self._questions.items()):
            stays = REMEMBERED if question["answer"] == "no" else STAYS
            if not question["waiting"] and now - question["left"] > stays:
                del self._questions[number]
        self._allowed = {k: until for k, until in self._allowed.items() if until > now}


class PermissionActions(Base):
    def __init__(self, *args):
        super().__init__(*args)
        self._permissions = Permissions(self._config.state)
        self._approvals: Approvals | None = None  # set by the service

    def permission_show(self) -> dict:
        """Say when agents have to ask the person first: never (full), for some kinds of steps (ask), or before
        everything that changes something (ask_all).
        """
        return {
            "level": self._permissions.level,
            "ask_about": self._permissions.kinds,
            "kinds": [{"kind": kind, "means": means} for kind, means in KINDS.items()],
        }

    def permission_set(self, level: Literal["full", "ask", "ask_all"], ask_about: list[str] | None = None) -> dict:
        """Choose when agents have to ask first. Only for the owner.

        With ask, ask_about names the kinds of steps, such as payments,
        passwords and delete; left out, they stay as they are.
        """
        kinds = ask_about or self._permissions.kinds
        unknown = set(kinds) - set(KINDS)
        if unknown:
            raise ActionError(f"There is no kind {', '.join(sorted(unknown))}, only {', '.join(KINDS)}")
        self._permissions.change(level, [k for k in KINDS if k in kinds])
        self._approvals.forget()
        return self.permission_show()

    def approval_list(self) -> list[dict]:
        """List the questions of agents that wait for the person's answer."""
        return self._approvals.open()

    def approval_answer(self, number: int, answer: Literal["yes", "hour", "no"]) -> str:
        """Answer an agent's question. Only for the owner.

        Yes allows this one step; hour also allows this agent the same kinds of steps for an hour.
        """
        question = self._approvals.answer(number, answer)
        return f"{'Not allowed' if answer == 'no' else 'Allowed'}: {question['text']}"

    def person_ask(self, question: str, detail: str = "") -> dict:
        """Ask the person a yes or no question, on the desktop and on their phone if they paired one.

        For a decision that is theirs, when they are not in your chat. Say what a yes leads to.
        """
        return {"answer": "yes" if self._ask_person(question, detail) else "no"}

    def _ask_person(self, question: str, detail: str = "") -> bool:
        """For any action that needs a yes from the person, whatever the permission level is."""
        caller = self._current.caller
        question = " ".join(plain(question).split())
        if len(question) > LONGEST_QUESTION:
            raise ActionError(f"Keep the question under {LONGEST_QUESTION} characters and put the rest in detail")
        return self._approvals.ask(self._who(caller), caller["agent"], question, plain(detail)[:6000])

    # What a step is about, for the person who is asked

    def _about(self, action: str, args: dict) -> dict:
        """What the names in a step stand for right now: the button behind a number, the file behind a link."""
        about = {}
        for name in ("path", "source", "target", "file"):
            value = str(args.get(name, ""))
            if action != "wait_for" and value.startswith(("/", "~")):
                with contextlib.suppress(ActionError):
                    about[name] = str(self._path(value))
        if action.startswith("browser_"):
            about |= self._about_page(action, args)
        elif action.startswith("screen_"):
            with contextlib.suppress(OSError):
                about["screen"] = (self._config.socket.parent / "screen.txt").read_text(errors="replace")
        return about
