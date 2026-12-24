import base64
import http.client
import json
import os
import socket
import ssl
import struct
import subprocess
import sys
import threading
import time

import pytest

from agentd import phone, phone_host
from agentd.client import AgentdError
from agentd.client import call as send


def owner(action, **args):
    return send(action, args, agent="owner", via="cli")


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def page(server, tmp_path, monkeypatch):
    """The page for phones as a program of its own, switched on the way the owner does it."""
    port, folder = free_port(), tmp_path / "phone"
    folder.mkdir()
    env = {**os.environ, "STATE_DIRECTORY": str(folder), "ZORVAK_PHONE_PORT": str(port)}
    running = []

    def service(operation):
        if operation == "start":
            running.append(subprocess.Popen([sys.executable, "-m", "agentd.phone_host"], env=env, stdout=subprocess.PIPE))
            assert b"can connect" in running[-1].stdout.readline()
        else:
            running.pop().kill()

    monkeypatch.setenv("AGENTD_PHONE_USER", "root")
    monkeypatch.setattr(phone, "PORT", port)
    monkeypatch.setattr(phone, "_own_address", lambda: "127.0.0.1")
    monkeypatch.setattr(server.service.actions, "_phone_service", service)
    owner("phone_on")
    yield port
    for host in running:
        host.kill()
    server.service.actions._phones.close()


class Phone:
    def __init__(self, port):
        self.port, self.cookie = port, ""

    def ask(self, path, body=None, method="POST", **headers):
        context = ssl.create_default_context()
        context.check_hostname, context.verify_mode = False, ssl.CERT_NONE
        line = http.client.HTTPSConnection("127.0.0.1", self.port, context=context, timeout=10)
        sent = {"X-Zorvak": "1", "Origin": f"https://127.0.0.1:{self.port}", "Cookie": self.cookie, **headers}
        line.request(method, path, json.dumps(body or {}) if method == "POST" else None, sent)
        answer = line.getresponse()
        if answer.getheader("Set-Cookie"):
            self.cookie = answer.getheader("Set-Cookie").split(";")[0]
            assert all(word in answer.getheader("Set-Cookie") for word in ("Secure", "HttpOnly", "SameSite=Strict"))
        self.answer = answer
        return answer.status, json.loads(answer.read()) if "json" in answer.getheader("Content-Type") else None

    def pair(self, name="Mine"):
        code = owner("phone_pair")["address"].partition("#")[2]
        assert self.ask("/pair", {"code": code, "name": name}) == (200, {"ok": True})
        return self

    def act(self, action, **args):
        return self.ask("/act", {"action": action, "args": args})


def test_phones_are_off_until_the_owner_wants_them(server, config):
    assert owner("phone_show") == {"on": False, "address": "", "anywhere": False, "phones": []}
    assert not (config.socket.parent / "phone.sock").exists()
    with pytest.raises(AgentdError, match="cannot connect yet"):
        owner("phone_pair")


def test_only_a_paired_phone_gets_in(page, config):
    stranger = Phone(page)
    assert (config.socket.parent / "phone.sock").stat().st_mode & 0o777 == 0o600
    for path in ("/act", "/leave", "/alerts"):
        assert stranger.ask(path, {"action": "stop"})[0] == 401
    assert stranger.ask("/events", method="GET")[0] == 401
    stranger.cookie = "zorvak=guess"
    assert stranger.act("stop")[0] == 401
    assert owner("status")["agents_stopped"] is False
    assert stranger.ask("/pair", {"code": "wrong", "name": "x"})[0] == 403


def test_a_code_pairs_one_phone_and_ends_after_wrong_tries(page):
    code = owner("phone_pair")["address"].partition("#")[2]
    first = Phone(page)
    assert first.ask("/pair", {"code": code, "name": "A\u202e\n<b>"})[0] == 200
    assert Phone(page).ask("/pair", {"code": code, "name": "B"})[0] == 403
    assert [p["name"] for p in owner("phone_show")["phones"]] == ["A <b>"]
    code = owner("phone_pair")["address"].partition("#")[2]
    for _ in range(phone.MOST_TRIES):
        Phone(page).ask("/pair", {"code": "guess", "name": ""})
    assert Phone(page).ask("/pair", {"code": code, "name": "C"})[0] == 403


def test_the_key_is_not_kept(page, config):
    mine = Phone(page).pair()
    key = mine.cookie.partition("=")[2]
    assert len(key) > 40 and key not in (config.state / "phones.json").read_text()
    assert (config.state / "phones.json").stat().st_mode & 0o777 == 0o600
    assert "key" not in owner("phone_show")["phones"][0]


def test_a_phone_answers_stops_and_can_do_nothing_else(page, home):
    mine = Phone(page).pair()
    (home / "a").write_text("x")
    owner("permission_set", level="ask")
    done = []
    step = threading.Thread(target=lambda: done.append(send("file_delete", {"path": f"{home}/a"}, "test", "mcp")))
    step.start()
    while not (asked := owner("approval_list")):
        time.sleep(0.01)
    assert mine.act("approval_answer", number=asked[0]["id"], answer="yes")[1]["ok"]
    step.join(5)
    assert done and not (home / "a").exists()
    for action in ("shell_run", "file_read", "permission_set", "phone_pair", "undo", "batch", "_run", ""):
        status, answer = mine.act(action, command="true")
        assert (status, answer["ok"]) == (200, False)
    assert mine.act("stop")[1]["ok"] and owner("status")["agents_stopped"]
    assert mine.act("resume")[1]["ok"] and not owner("status")["agents_stopped"]
    assert next(e for e in owner("log") if e["action"] == "resume")["phone"] == "Mine"


def events(mine):
    context = ssl.create_default_context()
    context.check_hostname, context.verify_mode = False, ssl.CERT_NONE
    line = context.wrap_socket(socket.create_connection(("127.0.0.1", mine.port), timeout=10))
    line.sendall(f"GET /events HTTP/1.1\r\nHost: x\r\nCookie: {mine.cookie}\r\n\r\n".encode())
    return line.makefile("rb")


def test_an_open_page_follows_and_ends_when_unpaired(page, home, call):
    mine = Phone(page).pair()
    stream = events(mine)
    call("file_write", path=f"{home}/holiday.txt", content="x")
    while b"holiday.txt" not in (line := stream.readline()):
        assert line
    owner("phone_remove", phone=1)
    started = time.monotonic()
    while stream.readline():
        assert time.monotonic() - started < 8
    assert mine.act("stop")[0] == 401


def test_switching_off_ends_access(page, config):
    mine = Phone(page).pair()
    owner("phone_off")
    assert not (config.socket.parent / "phone.sock").exists()
    with pytest.raises(OSError):
        mine.act("stop")
    owner("phone_on")
    assert mine.act("stop")[1]["ok"], "a paired phone is still known after switching on again"


def test_other_web_sites_get_nothing(page):
    mine = Phone(page).pair()
    assert mine.ask("/act", {"action": "stop"}, Origin="https://evil.example")[0] == 403
    assert mine.ask("/act", {"action": "stop"}, **{"X-Zorvak": ""})[0] == 403
    assert owner("status")["agents_stopped"] is False
    mine.ask("/", method="GET")
    assert "frame-ancestors 'none'" in mine.answer.getheader("Content-Security-Policy")
    assert mine.ask("/../../etc/passwd", method="GET")[0] == 404


def test_a_silent_caller_holds_up_nobody(page):
    silent = [socket.create_connection(("127.0.0.1", page)) for _ in range(5)]
    started = time.monotonic()
    assert Phone(page).ask("/act")[0] == 401
    assert time.monotonic() - started < 2
    for line in silent:
        line.close()


def test_alerts_go_only_to_push_services(page):
    mine = Phone(page).pair()
    key = mine.ask("/alerts")[1]["key"]
    assert len(phone_host._bytes(key)) == 65
    keys = {"p256dh": key, "auth": phone_host._text(b"a" * 16)}
    for endpoint in ("http://fcm.googleapis.com/x", "https://127.0.0.1/", "https://evil.example/fcm.googleapis.com",
                     "https://fcm.googleapis.com:8080/x", "https://fcm.googleapis.com.evil.example/x"):  # fmt: skip
        assert mine.ask("/alerts", {"place": {"endpoint": endpoint, "keys": keys}})[1]["ok"] is False
    good = {"endpoint": "https://fcm.googleapis.com/fcm/send/x", "keys": keys}
    assert mine.ask("/alerts", {"place": good})[1] == {"ok": True}


def test_a_new_question_wakes_a_closed_phone(server, page, tmp_path, monkeypatch, call):
    from agentd import approvals

    monkeypatch.setattr(approvals, "WAIT", 0.1)
    Phone(page).pair()
    (tmp_path / "alerts").mkdir()
    alerts = phone_host.Alerts(tmp_path / "alerts")
    alerts._places = {"1": {"endpoint": "x"}, "9": {"endpoint": "gone"}}
    woken = []
    monkeypatch.setattr(alerts, "send", lambda place, message: woken.append((place["endpoint"], message)))
    alerts._follow()
    with pytest.raises(AgentdError):
        call("person_ask", question="Secret plan?")
    limit = time.monotonic() + 5
    while not woken and time.monotonic() < limit:
        time.sleep(0.05)
    assert woken == [("x", b"question")]


def test_an_alert_can_be_opened_by_the_phone_alone():
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF

    private, secret = ec.generate_private_key(ec.SECP256R1()), os.urandom(16)
    receiver = phone_host._point(private.public_key())
    sealed = phone_host.sealed(b"question", receiver, secret)
    salt, (size, length) = sealed[:16], struct.unpack("!IB", sealed[16:21])
    sender, text = sealed[21 : 21 + length], sealed[21 + length :]
    shared = private.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), sender))
    start = HKDF(hashes.SHA256(), 32, secret, b"WebPush: info\0" + receiver + sender).derive(shared)
    key = HKDF(hashes.SHA256(), 16, salt, b"Content-Encoding: aes128gcm\0").derive(start)
    nonce = HKDF(hashes.SHA256(), 12, salt, b"Content-Encoding: nonce\0").derive(start)
    assert size == 4096 and AESGCM(key).decrypt(nonce, text, None) == b"question\2"
    assert b"question" not in base64.b64decode(base64.b64encode(sealed))


def test_the_square_holds_the_address(page):
    made = owner("phone_pair")
    assert made["address"].startswith(f"https://127.0.0.1:{page}/#")
    assert len({len(row) for row in made["square"]}) == 1 and set("".join(made["square"])) == {"0", "1"}


def test_from_anywhere_needs_a_signed_in_tailscale(server, monkeypatch):
    state, asked = {"BackendState": "NeedsLogin"}, []

    def tailscale(*command):
        asked.append(command)
        return subprocess.CompletedProcess(command, 0, json.dumps(state), "")

    monkeypatch.setattr(phone, "_tailscale", tailscale)
    monkeypatch.setattr(phone, "system", lambda *command, **_: "")
    monkeypatch.setenv("AGENTD_PHONE_USER", "root")
    with pytest.raises(AgentdError, match="not signed in"):
        owner("phone_on", anywhere=True)
    assert owner("phone_show")["on"] is False
    state.update(BackendState="Running", Self={"DNSName": "pc.tail1.ts.net."}, CertDomains=None)
    with pytest.raises(AgentdError, match="HTTPS switched off"):
        owner("phone_on", anywhere=True)
    state["CertDomains"] = ["pc.tail1.ts.net"]
    assert owner("phone_on", anywhere=True)["address"] == f"https://pc.tail1.ts.net:{phone.ANYWHERE_PORT}"
    assert asked[-1] == ("serve", "--bg", "--https=7434", f"https+insecure://localhost:{phone.PORT}")
    owner("phone_off")
    assert asked[-1] == ("serve", "--https=7434", "off") and owner("phone_show")["anywhere"] is False
