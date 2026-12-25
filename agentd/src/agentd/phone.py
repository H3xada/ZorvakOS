"""Phones that may watch the agents, answer their questions and stop them.

Off until the owner switches it on, and then only phones that were paired with
a code from this computer's screen get in. The web page is served by a program
without any rights (phone_host.py). It passes on what phones ask over a socket
that knows only the few things in ALLOWED, and it is agentd that checks every
phone's key, so taking over that program does not give control of the computer.
"""

import contextlib
import hashlib
import hmac
import json
import os
import pwd
import secrets
import shutil
import socketserver
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path

import segno

from .base import ActionError, Base, system
from .config import Config

PORT = 7433
SERVICE = "zorvak-phone.service"
USER = "zorvak-phone"
CODE_LASTS = 300
MOST_TRIES = 5
ALLOWED = {"approval_answer", "stop", "resume", "screen_shot"}
LONGEST_LINE = 65536
ANYWHERE_PORT = 7434


def _digest(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


class Phones:
    def __init__(self, config: Config):
        self._file = config.state / "phones.json"
        self.socket = config.socket.parent / "phone.sock"
        self._lock = threading.RLock()
        self._saved = {"on": False, "anywhere": "", "phones": []}
        with contextlib.suppress(OSError, ValueError):
            self._saved |= json.loads(self._file.read_text())
        self._code, self._code_ends, self._tries = "", 0.0, 0
        self._line: _Line | None = None
        self._feed = self._run = None

    def serve(self, feed, run: Callable[[str, dict, str], dict]) -> None:
        self._feed, self._run = feed, run

    # Kept on the disk: who is paired. Of a key only its digest, which opens nothing.

    @property
    def on(self) -> bool:
        return self._saved["on"]

    @property
    def anywhere(self) -> str:
        """The address through Tailscale, when that is switched on."""
        return self._saved["anywhere"]

    @property
    def phones(self) -> list[dict]:
        return [dict(p) for p in self._saved["phones"]]

    def save(self, **changes) -> None:
        with self._lock:
            self._saved |= changes
            new = self._file.with_suffix(".new")
            new.touch(mode=0o600)
            new.write_text(json.dumps(self._saved))
            new.replace(self._file)

    # The line to the web page

    def start(self) -> None:
        if not self.on:
            return
        try:
            self.listen()
            system("systemctl", "start", "--no-block", SERVICE)
        except (ActionError, OSError, KeyError) as error:
            print(f"Phones cannot connect: {error}", flush=True)

    def listen(self) -> None:
        with self._lock:
            if self._line is None:
                self._line = _Line(self)
                threading.Thread(target=self._line.serve_forever, daemon=True).start()

    def close(self) -> None:
        with self._lock:
            line, self._line, self._code = self._line, None, ""
        if line is not None:
            line.shutdown()
            line.server_close()
            self.socket.unlink(missing_ok=True)

    @property
    def is_listening(self) -> bool:
        return self._line is not None

    # Pairing

    def new_code(self) -> str:
        with self._lock:
            self._code, self._code_ends, self._tries = secrets.token_urlsafe(16), time.monotonic() + CODE_LASTS, 0
            return self._code

    def pair(self, code: str, name: str) -> dict:
        with self._lock:
            current = self._code if time.monotonic() < self._code_ends else ""
            if not current or not hmac.compare_digest(current.encode(), code.encode()):
                self._tries += 1
                if self._tries >= MOST_TRIES:
                    self._code = ""
                raise PermissionError("This code is not valid any more. Make a new one on the computer")
            self._code = ""
            key = secrets.token_urlsafe(32)
            name = " ".join("".join(c if c.isprintable() else " " for c in name).split())[:40] or "Phone"
            number = max((p["id"] for p in self._saved["phones"]), default=0) + 1
            phone = {"id": number, "name": name, "key": _digest(key), "added": time.time(), "seen": time.time()}
            self.save(phones=[*self._saved["phones"], phone])
        return {"key": key, "id": number}

    def find(self, key: str) -> dict:
        """The phone this key belongs to."""
        digest = _digest(key)
        with self._lock:
            for phone in self._saved["phones"] if self.on else []:
                if hmac.compare_digest(phone["key"], digest):
                    if time.time() - phone["seen"] > 60:
                        phone["seen"] = time.time()
                        self.save()
                    return phone
        raise PermissionError("This phone is not paired")

    def remove(self, number: int) -> str:
        with self._lock:
            name = next((p["name"] for p in self._saved["phones"] if p["id"] == number), None)
            if name is None:
                raise ActionError(f"There is no phone {number}")
            self.save(phones=[p for p in self._saved["phones"] if p["id"] != number])
        return name

    # What a phone may ask

    def answer(self, request: dict) -> dict:
        if request["do"] == "pair":
            return self.pair(str(request["code"]), str(request["name"]))
        phone = self.find(str(request["key"]))
        if request["do"] == "who":
            return {"id": phone["id"]}
        if request["do"] == "leave":
            self.remove(phone["id"])
            return {}
        if request["do"] == "act" and request["action"] in ALLOWED:
            reply = self._run(request["action"], request.get("args") or {}, phone["name"])
            if not reply["ok"]:
                raise ActionError(reply["error"])
            return {"result": reply["result"]}
        raise ActionError("Phones cannot do this")

    def follow(self, key: str):
        """What agents do, for as long as this phone stays paired."""
        self.find(key)
        for state in self._feed.follow():
            try:
                self.find(key)
            except PermissionError:
                return
            yield state

    def waiting(self):
        """Only which questions are open and who is paired, so that a closed phone can be told to look."""
        last = None
        for state in self._feed.follow():
            now = {"open": [q["id"] for q in state["asking"]] if state else (last or {}).get("open", []),
                   "phones": [p["id"] for p in self.phones] if self.on else []}  # fmt: skip
            yield now if now != last else None
            last = now


class _Line(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True
    request_queue_size = 32

    def __init__(self, phones: Phones):
        self.phones = phones
        phones.socket.unlink(missing_ok=True)
        previous = os.umask(0o177)
        try:
            super().__init__(str(phones.socket), _Asked)
        finally:
            os.umask(previous)
        user = os.environ.get("AGENTD_PHONE_USER", USER)
        if os.getuid() == 0:
            os.chown(phones.socket, pwd.getpwnam(user).pw_uid, 0)


class _Asked(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        self.request.settimeout(30)
        phones = self.server.phones
        with contextlib.suppress(OSError):
            try:
                request = json.loads(self.rfile.readline(LONGEST_LINE))
                if request["do"] in ("follow", "waiting"):
                    states = phones.follow(str(request["key"])) if request["do"] == "follow" else phones.waiting()
                    for state in states:
                        if not phones.is_listening:
                            return
                        self._say({"ok": True, "state": state} if state else {"ok": True})
                    return
                self._say({"ok": True, **phones.answer(request)})
            except PermissionError as error:
                self._say({"ok": False, "error": str(error), "unknown": True})
            except (ActionError, ValueError, KeyError, TypeError, AttributeError) as error:
                self._say({"ok": False, "error": str(error) or "Bad request"})

    def _say(self, answer: dict) -> None:
        self.wfile.write(json.dumps(answer, ensure_ascii=False).encode() + b"\n")


def _tailscale(*command: str) -> subprocess.CompletedProcess:
    if not shutil.which("tailscale"):
        raise ActionError("Tailscale is not installed on this computer")
    return subprocess.run(["tailscale", *command], capture_output=True, text=True, timeout=30)


class PhoneActions(Base):
    def __init__(self, *args):
        super().__init__(*args)
        self._phones = Phones(self._config)

    def phone_show(self) -> dict:
        """Say whether phones may connect, at which address, and which ones are paired."""
        phones = [{k: v for k, v in p.items() if k != "key"} for p in self._phones.phones]
        return {"on": self._phones.on, "address": self._phone_address() if self._phones.on else "",
                "anywhere": bool(self._phones.anywhere), "phones": phones}  # fmt: skip

    def phone_on(self, anywhere: bool = False) -> dict:
        """Let paired phones watch agents, answer their questions and stop them. Only for the owner.

        A phone has to be on the same network. With anywhere it also works from
        elsewhere, through Tailscale: a service of another company that needs
        an account and its app on the phone.
        """
        address = self._open_tailscale() if anywhere else ""
        if not anywhere and self._phones.anywhere:
            self._close_tailscale()
        self._phones.listen()
        self._phones.save(on=True, anywhere=address)
        self._phone_service("start")
        return self.phone_show()

    def phone_off(self) -> str:
        """Let no phone connect any more. Paired phones stay known for the next time. Only for the owner."""
        self._phones.save(on=False)
        self._phones.close()
        self._phone_service("stop")
        if self._phones.anywhere:
            self._close_tailscale()
            self._phones.save(anywhere="")
        return "Phones cannot connect any more"

    def phone_pair(self) -> dict:
        """Make a code that pairs one phone within five minutes. Only for the owner.

        The phone's camera reads the square; its rows are given as text of 0 and 1.
        """
        if not self._phones.on:
            raise ActionError("Phones cannot connect yet; phone_on allows it")
        address = f"{self._phone_address()}/#{self._phones.new_code()}"
        rows = ["".join(str(int(dark)) for dark in row) for row in segno.make(address, error="m", micro=False).matrix]
        return {"address": address, "square": rows, "seconds": CODE_LASTS}

    def phone_remove(self, phone: int) -> str:
        """Unpair a phone by its number from phone_show. It loses access right away. Only for the owner."""
        return f"{self._phones.remove(phone)} has no access any more"

    @staticmethod
    def _phone_service(operation: str) -> None:
        system("systemctl", operation, SERVICE)

    def _phone_address(self) -> str:
        return self._phones.anywhere or f"https://{_own_address()}:{PORT}"

    # From anywhere. Tailscale runs on this computer, opens the connection itself and brings a real certificate.

    @staticmethod
    def _open_tailscale() -> str:
        if Path("/run/systemd/system").is_dir():
            system("systemctl", "enable", "--now", "tailscaled.service")
        state = json.loads(_tailscale("status", "--json").stdout or "{}")
        if state.get("BackendState") != "Running":
            raise ActionError("This computer is not signed in to Tailscale yet. Run 'sudo tailscale up' in a terminal, "
                              "sign in, and try again")  # fmt: skip
        name = state["Self"]["DNSName"].rstrip(".")
        if not state.get("CertDomains"):
            raise ActionError("Tailscale has HTTPS switched off. Switch on MagicDNS and HTTPS Certificates at "
                              "https://login.tailscale.com/admin/dns and try again")  # fmt: skip
        done = _tailscale("serve", "--bg", f"--https={ANYWHERE_PORT}", f"https+insecure://localhost:{PORT}")
        if done.returncode:
            raise ActionError((done.stderr or done.stdout).strip() or "Tailscale did not open the connection")
        return f"https://{name}:{ANYWHERE_PORT}"

    @staticmethod
    def _close_tailscale() -> None:
        with contextlib.suppress(ActionError, subprocess.TimeoutExpired):
            _tailscale("serve", f"--https={ANYWHERE_PORT}", "off")


def _own_address() -> str:
    """This computer's address in the network that leads out."""
    asked = subprocess.run(["ip", "-j", "-4", "route", "get", "1.1.1.1"], capture_output=True, text=True)
    with contextlib.suppress(ValueError, KeyError, IndexError):
        return json.loads(asked.stdout)[0]["prefsrc"]
    found = json.loads(system("ip", "-j", "-4", "address", "show", "up", "scope", "global") or "[]")
    for device in found:
        for address in device.get("addr_info", []):
            return address["local"]
    raise ActionError("This computer is not in any network")
