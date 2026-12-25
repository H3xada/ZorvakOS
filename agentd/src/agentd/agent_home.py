"""What the agent home screen needs from the person's own account.

The screen lets a person sign in to Claude or pick an open model, and then hands
their task to that agent in a terminal they can see. Claude Code always runs as
Anthropic publishes it: it is installed by its own installer, signs in by itself
and keeps its sign-in to itself. This program only asks it whether it is signed in.

Runs as the person, never as root, and answers in lines of JSON.
"""

import argparse
import array
import contextlib
import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

CLAUDE, OPEN = "claude", "zorvak-agent"
INSTALLER = "https://claude.ai/install.sh"
CONFIG = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "zorvakos"
CHOICE = CONFIG / "agent-choice.json"  # other programs read this one too
OPEN_SETTINGS = CONFIG / "agent.json"  # belongs to zorvak-agent

# Whisper, which writes down speech in about a hundred languages, small enough for weak laptops.
SPEECH_MODEL = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "zorvakos/speech/base-q5_1.bin"
SPEECH_ADDRESS = (
    "https://huggingface.co/ggerganov/whisper.cpp/resolve/f281eb45af861ab5e5297d23694b7d46e090c02c/ggml-base-q5_1.bin"
)
SPEECH_SHA256 = "422f1ae452ade6f30a004d7e5c6a43195e4433bc370bf23fac9cc591f01a8898"
SPEECH_PYTHON = os.environ.get("ZORVAK_SPEECH_PYTHON", "/usr/libexec/agentd-read/bin/python3")
RATE = 16_000  # samples a second, two bytes each
LONGEST = 5 * 60  # seconds of speech
QUIET = 0.01  # the loudest moment of a recording without a voice in it stays under this


class HomeError(RuntimeError):
    pass


def _tell(**line) -> None:
    print(json.dumps(line, ensure_ascii=False), flush=True)


def _read(path: Path) -> dict:
    try:
        content = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return content if isinstance(content, dict) else {}


def _find_programs() -> None:
    """Claude Code's installer puts it in ~/.local/bin, which a desktop session may not look in."""
    own = str(Path.home() / ".local/bin")
    if own not in os.environ.get("PATH", "").split(":"):
        os.environ["PATH"] = f"{own}:{os.environ.get('PATH', os.defpath)}"


# Which agents are ready


def _claude() -> dict:
    if not shutil.which(CLAUDE):
        return {"installed": False, "signed_in": False, "account": ""}
    try:
        answer = subprocess.run([CLAUDE, "auth", "status"], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                timeout=20)  # fmt: skip
        status = json.loads(answer.stdout)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        status = {}
    return {"installed": True, "signed_in": status.get("loggedIn") is True, "account": status.get("email") or ""}


def state() -> dict:
    server = _read(OPEN_SETTINGS)
    return {
        "choice": _read(CHOICE).get("agent", ""),
        "claude": _claude(),
        # Models on this computer are agentd's; the screen asks it for them.
        "open": {
            "installed": shutil.which(OPEN) is not None,
            "server": server.get("server", ""), "model": server.get("model", "") if server.get("server") else "",
        },
        "speech_ready": SPEECH_MODEL.exists(),
        "skills": shutil.which("zorvak-skills") is not None,
    }  # fmt: skip


def choose(agent: str) -> None:
    CONFIG.mkdir(parents=True, exist_ok=True)
    new = CHOICE.with_suffix(".new")
    new.write_text(json.dumps({"agent": agent}) + "\n")
    new.replace(CHOICE)


def use_server(server: str, model: str, key: str) -> None:
    """Point zorvak-agent to a server. The key goes in its environment, where other accounts cannot see it."""
    _finish([OPEN, "--server", server, "--model", model, "--save"], {**os.environ, "ZORVAK_AGENT_KEY": key})


def use_this_computer() -> None:
    _finish([OPEN, "--local", "--save"], dict(os.environ))


def _finish(command: list[str], env: dict) -> None:
    done = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, text=True, env=env)
    if done.returncode:
        raise HomeError(done.stderr.strip() or f"{command[0]} failed")


# In a terminal


def open_terminal(*command: str) -> None:
    """Run a part of this program in a new window of the terminal."""
    window = subprocess.Popen(
        ["zorvak-terminal", sys.executable, "-m", "agentd.agent_home", *command], cwd=Path.home(),
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
    )  # fmt: skip
    # The first terminal stays as long as its windows; later ones hand over to it and end.
    with contextlib.suppress(subprocess.TimeoutExpired):
        if window.wait(timeout=1):
            raise HomeError("The terminal did not open")


def sign_in(console: bool) -> int:
    """Install Claude Code if it is missing, then let it sign the person in."""
    if not shutil.which(CLAUDE):
        print("Getting Claude Code from Anthropic. This can take a few minutes.\n", flush=True)
        with tempfile.NamedTemporaryFile(suffix=".sh") as installer:
            get = ["curl", "-fsSL", "--proto", "=https", "--retry", "3", "-o", installer.name, INSTALLER]
            if subprocess.run(get).returncode:
                print("\nCould not reach Anthropic. Is this computer online?")
                return 1
            if code := subprocess.run(["bash", installer.name]).returncode:
                return code
        if not shutil.which(CLAUDE):
            print("\nThe installer ended, but Claude Code is not there.")
            return 1
        print()
    return subprocess.run([CLAUDE, "auth", "login", "--console" if console else "--claudeai"]).returncode


def work(agent: str, task: str) -> int:
    """Hand the task to the agent, under the stop button."""
    command = ["aictl", "agent", CLAUDE] if agent == CLAUDE else [OPEN]
    # After -- a task is a task, also when it is one word or starts with a dash.
    code = subprocess.run([*command, *(["--", task] if task else [])], cwd=Path.home()).returncode
    if code == -signal.SIGKILL:
        print("\nThe agent was stopped.")
    return code


def _in_terminal(code: int) -> int:
    """Keep the window open after a failure, so that it can be read."""
    if code:
        with contextlib.suppress(EOFError, KeyboardInterrupt):
            input("\nPress Return to close this window. ")
    return code


# Speaking


def _get_speech_model() -> None:
    SPEECH_MODEL.parent.mkdir(parents=True, exist_ok=True)
    checksum, done, told = hashlib.sha256(), 0, -1
    with tempfile.NamedTemporaryFile(dir=SPEECH_MODEL.parent, suffix=".part") as part:
        try:
            with urllib.request.urlopen(SPEECH_ADDRESS, timeout=60) as source:
                size = int(source.headers.get("Content-Length") or 0)
                while piece := source.read(1 << 18):
                    part.write(piece)
                    checksum.update(piece)
                    done += len(piece)
                    percent = 100 * done // size if size else 0
                    if percent != told:
                        _tell(state="downloading", percent=percent)
                        told = percent
        except OSError as error:
            raise HomeError(f"The download did not work: {error}") from None
        if checksum.hexdigest() != SPEECH_SHA256:
            raise HomeError("The download arrived damaged. Try again.")
        part.flush()
        os.link(part.name, SPEECH_MODEL)


def _loudest(samples: bytes) -> float:
    values = array.array("h", samples[: len(samples) // 2 * 2])
    return max(map(abs, (max(values), min(values)))) / 32768 if values else 0.0


def listen() -> None:
    """Record until a line or the end arrives on stdin, then answer with what was said. Nothing leaves the computer."""
    if not SPEECH_MODEL.exists():
        _get_speech_model()
    # It gets ready while the person is still speaking.
    writer = subprocess.Popen([SPEECH_PYTHON, "-m", "agentd.speech", str(SPEECH_MODEL)], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE)  # fmt: skip
    try:
        microphone = subprocess.Popen(
            ["parec", "--format=s16le", f"--rate={RATE}", "--channels=1", "--latency-msec=50"],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )  # fmt: skip
        ended = threading.Event()

        def stop() -> None:
            ended.set()
            microphone.terminate()

        threading.Thread(target=lambda: (sys.stdin.readline(), stop()), daemon=True).start()
        limit = threading.Timer(LONGEST, stop)
        limit.daemon = True
        limit.start()
        _tell(state="listening", level=0)
        recording, loudest, told = bytearray(), 0.0, 0.0
        while piece := microphone.stdout.read1(1 << 16):
            recording += piece
            level = _loudest(piece)
            loudest = max(loudest, level)
            if time.monotonic() - told > 0.1:
                _tell(state="listening", level=round(level, 3))
                told = time.monotonic()
        limit.cancel()
        problem = microphone.stderr.read().decode(errors="replace").strip()
        microphone.wait()
        if not ended.is_set():
            raise HomeError(f"The microphone does not work: {problem or 'it stopped'}")
        if loudest < QUIET:
            raise HomeError("Nothing was heard. Check the microphone in Settings, under Sound.")
        _tell(state="writing")
        text, problem = writer.communicate(bytes(recording[: len(recording) // 2 * 2]))
        if writer.returncode:
            raise HomeError(f"Could not write that down: {problem.decode(errors='replace').strip()[-300:]}")
        _tell(state="done", text=text.decode().strip())
    finally:
        if writer.poll() is None:
            writer.kill()


def main() -> int:
    parser = argparse.ArgumentParser(prog="zorvak-agent-home-helper")
    parts = parser.add_subparsers(dest="part", required=True)
    parts.add_parser("state")
    parts.add_parser("listen")
    parts.add_parser("local")
    parts.add_parser("server")  # address, model and key come as JSON on stdin
    parts.add_parser("choose").add_argument("agent", choices=[CLAUDE, OPEN])
    for name in ("open-sign-in", "sign-in"):
        parts.add_parser(name).add_argument("--console", action="store_true")
    for name in ("start", "work"):
        part = parts.add_parser(name)
        part.add_argument("agent", choices=[CLAUDE, OPEN])
        part.add_argument("task", nargs="?", default="")
    options = parser.parse_args()
    _find_programs()
    if options.part in ("sign-in", "work"):  # these run in the terminal
        signal.signal(signal.SIGINT, lambda *_: None)  # Ctrl+C is for the agent, not for what holds its window
        print("\033]2;Agent\a", end="", flush=True)  # the window's name, until the agent gives it another
        return _in_terminal(sign_in(options.console) if options.part == "sign-in" else work(options.agent, options.task))
    try:
        if options.part == "state":
            _tell(**state())
        elif options.part == "listen":
            listen()
        elif options.part == "local":
            use_this_computer()
        elif options.part == "server":
            wanted = json.loads(sys.stdin.readline())
            use_server(wanted["server"], wanted["model"], wanted["key"])
        elif options.part == "choose":
            choose(options.agent)
        elif options.part == "open-sign-in":
            open_terminal("sign-in", *(["--console"] if options.console else []))
        else:
            open_terminal("work", options.agent, "--", options.task)
    except HomeError as error:
        _tell(error=str(error))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
