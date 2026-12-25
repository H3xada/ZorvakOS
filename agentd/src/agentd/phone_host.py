"""Serves the page for phones. Runs as a user without rights, only while phones are switched on.

It knows nothing itself: every request goes to agentd, which checks the
phone's key. A phone on the same network sees a certificate made here, which
its browser asks about once; through Tailscale it sees a real one, and only
then can the browser be woken by an alert when an agent asks something.
"""

import base64
import contextlib
import http.server
import json
import os
import re
import secrets
import socket
import ssl
import struct
import sys
import threading
import time
import urllib.error
import urllib.request
from http.cookies import CookieError, SimpleCookie
from importlib.resources import files
from pathlib import Path
from urllib.parse import urlsplit

from .config import Config
from .phone import LONGEST_LINE, PORT

COOKIE = "zorvak"
YEAR = 365 * 24 * 3600
MOST_CONNECTIONS = 48
QUIET = 15  # seconds after which an open page hears that the line still works
PAGES = {"/": ("phone.html", "text/html; charset=utf-8"), "/worker.js": ("phone_worker.js", "text/javascript"),
         "/icon.svg": ("phone.svg", "image/svg+xml")}  # fmt: skip
MANIFEST = {"name": "ZorvakOS", "short_name": "ZorvakOS", "start_url": "/", "display": "standalone",
            "background_color": "#070708", "theme_color": "#070708",
            "icons": [{"src": "/icon.svg", "sizes": "any", "type": "image/svg+xml", "purpose": "any"}]}  # fmt: skip
# Alerts go through the service that belongs to the phone's browser, and to no other address.
ALERT_HOSTS = re.compile(
    r"(fcm\.googleapis\.com|android\.googleapis\.com|updates\.push\.services\.mozilla\.com|[\w.-]+\.push\.apple\.com"
    r"|[\w.-]+\.notify\.windows\.com)"
)


def ask(request: dict):
    """Everything agentd answers to one request, line by line."""
    with socket.socket(socket.AF_UNIX) as line:
        line.settimeout(60)
        line.connect(str(Config().socket.parent / "phone.sock"))
        line.sendall(json.dumps(request).encode() + b"\n")
        with line.makefile("rb") as answers:
            for answer in answers:
                yield json.loads(answer)


def one(request: dict) -> dict:
    try:
        return next(ask(request), None) or {"ok": False, "error": "The computer did not answer"}
    except (OSError, ValueError):
        return {"ok": False, "error": "The control service of ZorvakOS does not answer"}


class Page(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version, sys_version = "ZorvakOS", ""
    timeout = 20

    def setup(self) -> None:
        self.request.settimeout(self.timeout)
        self.request.do_handshake()  # here and not while accepting, so that a silent caller holds up nobody
        super().setup()

    def log_message(self, *_) -> None:
        pass

    @property
    def key(self) -> str:
        with contextlib.suppress(CookieError, KeyError):
            return SimpleCookie(self.headers.get("Cookie", ""))[COOKIE].value
        return ""

    def _send(self, status: int, body: bytes, kind: str, **headers: str) -> None:
        self.send_response(status)
        policy = ("default-src 'none'; script-src 'self' 'nonce-{n}'; style-src 'nonce-{n}'; img-src 'self' data:; "
                  "connect-src 'self'; manifest-src 'self'; worker-src 'self'; base-uri 'none'; form-action 'none'; "
                  "frame-ancestors 'none'").format(n=headers.pop("nonce", "none"))  # fmt: skip
        for name, value in {
            "Content-Type": kind, "Content-Length": str(len(body)), "Cache-Control": "no-store",
            "Content-Security-Policy": policy, "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
            **{k.replace("_", "-"): v for k, v in headers.items()},
        }.items():  # fmt: skip
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, answer: dict, status: int = 200, **headers: str) -> None:
        self._send(status, json.dumps(answer, ensure_ascii=False).encode(), "application/json", **headers)

    def do_GET(self) -> None:  # noqa: N802
        path = urlsplit(self.path).path
        if path == "/events":
            self._events()
        elif path == "/manifest.json":
            self._json(MANIFEST)
        elif path in PAGES:
            name, kind = PAGES[path]
            nonce = secrets.token_urlsafe(16)
            body = (files("agentd") / name).read_bytes().replace(b"NONCE", nonce.encode())
            self._send(200, body, kind, nonce=nonce)
        else:
            self._send(404, b"Not here", "text/plain")

    def do_POST(self) -> None:  # noqa: N802
        # Another web site open on the phone can neither set this header nor use the cookie.
        origin = urlsplit(self.headers.get("Origin", "")).netloc
        if self.headers.get("X-Zorvak") != "1" or origin != self.headers.get("Host"):
            self.close_connection = True
            return self._json({"ok": False, "error": "Not from this page"}, 403)
        try:
            size = int(self.headers.get("Content-Length", ""))
            if not 0 <= size <= LONGEST_LINE // 2:
                raise ValueError
            given = json.loads(self.rfile.read(size) or b"{}")
            if not isinstance(given, dict):
                raise ValueError
        except ValueError:
            self.close_connection = True
            return self._json({"ok": False, "error": "Bad request"}, 400)
        what = urlsplit(self.path).path
        if what == "/pair":
            answer = one({"do": "pair", "code": given.get("code", ""), "name": given.get("name", "")})
            if not answer["ok"]:
                return self._json(answer, 403)
            cookie = f"{COOKIE}={answer['key']}; Max-Age={YEAR}; Path=/; Secure; HttpOnly; SameSite=Strict"
            return self._json({"ok": True}, Set_Cookie=cookie)
        if what == "/act":
            answer = one({"do": "act", "key": self.key, "action": given.get("action"), "args": given.get("args", {})})
        elif what == "/leave":
            answer = one({"do": "leave", "key": self.key})
        elif what == "/alerts":
            answer = self.server.alerts.add(self.key, given)
        else:
            return self._json({"ok": False, "error": "Not here"}, 404)
        return self._json(answer, 401 if answer.get("unknown") else 200)

    def _events(self) -> None:
        """What agents do, sent on for as long as the page is open."""
        self.close_connection = True
        try:
            answers = ask({"do": "follow", "key": self.key})
            first = next(answers, None)
            if not first or not first["ok"]:
                return self._json(first or {"ok": False, "error": "No answer"}, 401 if first and "unknown" in first else 503)
            self.send_response(200)
            for name, value in {"Content-Type": "text/event-stream", "Cache-Control": "no-store",
                                "Connection": "close"}.items():  # fmt: skip
                self.send_header(name, value)
            self.end_headers()
            said = 0.0
            while first:
                if "state" in first:
                    self.wfile.write(f"data: {json.dumps(first['state'], ensure_ascii=False)}\n\n".encode())
                    said = time.monotonic()
                elif time.monotonic() - said > QUIET:
                    self.wfile.write(b"data: {}\n\n")
                    said = time.monotonic()
                first = next(answers, None)
        except (OSError, ValueError):
            pass  # the phone or agentd went away; the page connects again


class Alerts:
    """Wakes phones through the push service of their browser. An alert says only that there is a question."""

    def __init__(self, folder: Path):
        self._file, self._key_file = folder / "alerts.json", folder / "alerts.pem"
        self._lock = threading.Lock()
        self._places: dict[str, dict] = {}
        with contextlib.suppress(OSError, ValueError):
            self._places = json.loads(self._file.read_text())
        self._following = False
        if self._places:
            self._follow()

    def _own_key(self):
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ec

        if not self._key_file.exists():
            key = ec.generate_private_key(ec.SECP256R1())
            _write(self._key_file, key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                     serialization.NoEncryption()))  # fmt: skip
        return serialization.load_pem_private_key(self._key_file.read_bytes(), None)

    def add(self, phone_key: str, given: dict) -> dict:
        """Remember where to reach a phone. Without a place, it only answers with our public key."""
        phone = one({"do": "who", "key": phone_key})
        if not phone["ok"]:
            return phone
        place = given.get("place")
        if place is None:
            return {"ok": True, "key": _text(_point(self._own_key().public_key()))}
        address = urlsplit(str(place.get("endpoint", "")) if isinstance(place, dict) else "")
        if address.scheme != "https" or address.port not in (None, 443) or not ALERT_HOSTS.fullmatch(address.hostname or ""):
            return {"ok": False, "error": "This browser's alerts are not supported"}
        keys = place.get("keys") or {}
        if len(_bytes(str(keys.get("p256dh", "")))) != 65 or len(_bytes(str(keys.get("auth", "")))) != 16:
            return {"ok": False, "error": "This browser's alerts are not supported"}
        with self._lock:
            self._places[str(phone["id"])] = {"endpoint": place["endpoint"], "p256dh": keys["p256dh"], "auth": keys["auth"]}
            self._save()
        self._follow()
        return {"ok": True}

    def _save(self) -> None:
        _write(self._file, json.dumps(self._places).encode())

    def _follow(self) -> None:
        with self._lock:
            if not self._following:
                self._following = True
                threading.Thread(target=self._watch, daemon=True).start()

    def _watch(self) -> None:
        told: set[int] = set()
        while True:
            with contextlib.suppress(OSError, ValueError, KeyError):
                for answer in ask({"do": "waiting"}):
                    state = answer.get("state")
                    if not state:
                        continue
                    self._forget_others({str(p) for p in state["phones"]})
                    new = set(state["open"]) - told
                    told = set(state["open"])
                    if new:
                        self.wake()
            time.sleep(3)

    def _forget_others(self, phones: set[str]) -> None:
        with self._lock:
            if set(self._places) - phones:
                self._places = {p: place for p, place in self._places.items() if p in phones}
                self._save()

    def wake(self) -> None:
        for phone, place in list(self._places.items()):
            try:
                self.send(place, b"question")
            except urllib.error.HTTPError as error:
                if error.code in (404, 410):  # the phone took its permission back
                    with self._lock:
                        self._places.pop(phone, None)
                        self._save()
            except (OSError, ValueError) as error:
                print(f"An alert did not go out: {error}", file=sys.stderr, flush=True)

    def send(self, place: dict, message: bytes) -> None:
        import jwt

        address = urlsplit(place["endpoint"])
        key = self._own_key()
        claims = {"aud": f"https://{address.netloc}", "exp": int(time.time()) + 12 * 3600,
                  "sub": "https://github.com/H3xada/ZorvakOS"}  # fmt: skip
        signed = jwt.encode(claims, key, algorithm="ES256")
        headers = {"Authorization": f"vapid t={signed}, k={_text(_point(key.public_key()))}", "TTL": "300",
                   "Urgency": "high", "Topic": "question", "Content-Encoding": "aes128gcm",
                   "Content-Type": "application/octet-stream"}  # fmt: skip
        body = sealed(message, _bytes(place["p256dh"]), _bytes(place["auth"]))
        request = urllib.request.Request(place["endpoint"], body, headers, method="POST")
        with urllib.request.build_opener(_Straight).open(request, timeout=20):
            pass


class _Straight(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_):
        return None


def sealed(message: bytes, receiver: bytes, secret: bytes) -> bytes:
    """A message only the phone's browser can open, as RFC 8291 describes."""
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF

    def derive(salt: bytes, start: bytes, info: bytes, length: int) -> bytes:
        return HKDF(hashes.SHA256(), length, salt, info).derive(start)

    own, salt = ec.generate_private_key(ec.SECP256R1()), os.urandom(16)
    sender = _point(own.public_key())
    shared = own.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), receiver))
    start = derive(secret, shared, b"WebPush: info\0" + receiver + sender, 32)
    key = derive(salt, start, b"Content-Encoding: aes128gcm\0", 16)
    nonce = derive(salt, start, b"Content-Encoding: nonce\0", 12)
    return salt + struct.pack("!IB", 4096, len(sender)) + sender + AESGCM(key).encrypt(nonce, message + b"\2", None)


def _point(public) -> bytes:
    from cryptography.hazmat.primitives import serialization

    return public.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)


def _text(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _bytes(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _write(file: Path, data: bytes) -> None:
    new = file.with_suffix(".new")
    new.touch(mode=0o600)
    new.write_bytes(data)
    new.replace(file)


def certificate(folder: Path) -> Path:
    """This computer's own certificate, made once. A phone's browser asks about it the first time only."""
    file = folder / "certificate.pem"
    if file.exists():
        return file
    import datetime

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "ZorvakOS")])
    now = datetime.datetime.now(datetime.UTC)
    made = (
        x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1)).not_valid_after(now + datetime.timedelta(days=3650))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(f"{socket.gethostname()}.local")]), False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), True)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), False)
        .sign(key, hashes.SHA256())
    )  # fmt: skip
    _write(file, key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                   serialization.NoEncryption()) + made.public_bytes(serialization.Encoding.PEM))  # fmt: skip
    return file


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 32

    def __init__(self, address: tuple[str, int], folder: Path):
        super().__init__(address, Page)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(certificate(folder))
        self.socket = context.wrap_socket(self.socket, server_side=True, do_handshake_on_connect=False)
        self.alerts = Alerts(folder)
        self._room = threading.BoundedSemaphore(MOST_CONNECTIONS)

    def process_request(self, request, client_address) -> None:
        if not self._room.acquire(blocking=False):
            return self.shutdown_request(request)
        return super().process_request(request, client_address)

    def process_request_thread(self, request, client_address) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._room.release()

    def handle_error(self, request, client_address) -> None:
        pass  # a phone that left or did not accept the certificate


def main() -> None:
    folder = Path(os.environ.get("STATE_DIRECTORY", "/var/lib/zorvak-phone"))
    with Server(("0.0.0.0", int(os.environ.get("ZORVAK_PHONE_PORT", PORT))), folder) as server:
        print("Phones can connect", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
