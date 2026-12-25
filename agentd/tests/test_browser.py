import http.server
import os
import shutil
import subprocess
import sys
import threading
import time

import pytest

from agentd import approvals, web
from agentd.client import AgentdError

CHROMIUM = os.environ.get("AGENTD_TEST_CHROMIUM") or shutil.which("chromium") or shutil.which("google-chrome")
SHOP = """<title>Shop</title><nav><a href="/two">Second page</a></nav><h1>My <b>orders</b></h1>
<table><tr><th>Item</th><th>Price</th></tr><tr><td>Cap</td><td>12</td></tr></table>
<form><label>Email <input></label><label>Country <select><option>Oman<option>Japan</select></label>
<label><input type=checkbox id=agree> Agree</label><input type=date aria-label=Day><input type=file aria-label=Photo id=f>
<button type=button onclick="fetch('/api').then(() => result.textContent = [...document.querySelectorAll('input,select')]
  .map(i => i.type == 'checkbox' ? i.checked : i.value).join(' '))">Pay</button></form><p id=result>Waiting</p>
<button onclick="result.textContent = confirm('Are you sure?')">Ask</button>
<button onclick="setTimeout(() => { throw new Error('boom') })">Break</button><button>Save</button><button>Save</button>
<iframe title=Inner srcdoc="<button onclick=&quot;this.textContent='Pressed!'&quot;>In frame</button>"></iframe>
<div style="position:fixed;inset:0;background:#fffa">Cookies</div>"""


class Site(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        pages = {"/": SHOP, "/two": "<title>Two</title><h1>Two</h1>", "/api": '{"total": 12}'}
        self.send_response(200 if self.path in pages else 404)
        self.send_header("Content-Type", "application/json" if self.path == "/api" else "text/html")
        self.end_headers()
        self.wfile.write(pages.get(self.path, "<h1>Nothing here</h1>").encode())

    def log_message(self, *_):
        pass


@pytest.fixture
def site():
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Site)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


@pytest.fixture
def browser(tmp_path, monkeypatch, server, call):
    if not CHROMIUM:
        pytest.skip("needs Chromium")
    runtime = tmp_path / "run/1000"
    runtime.mkdir(parents=True)
    monkeypatch.setattr(web, "RUNTIME_ROOT", tmp_path / "run")
    env = {**os.environ, "XDG_RUNTIME_DIR": str(runtime), "HOME": str(tmp_path),
           "ZORVAK_CHROMIUM": f"{CHROMIUM} --headless=new --no-sandbox --disable-gpu"}  # fmt: skip

    def start(*addresses):
        return subprocess.Popen([sys.executable, "-m", "agentd.browser_host", *addresses], env=env)

    host = start("about:blank")
    limit = time.monotonic() + 30
    while not call("browser_tabs"):
        assert time.monotonic() < limit and host.poll() is None
        time.sleep(0.05)
    yield start
    call("browser_command", method="Browser.close")
    assert host.wait(20) == 0
    assert call("browser_tabs") == []


def test_browser(browser, call, site, tmp_path):
    page = call("browser_open", url=site)["page"]
    for expected in ('heading "My orders"', "Item | Price", "Cap | 12", 'textbox "Email"', 'combobox "Country" = "Oman"'):
        assert expected in page

    # Filling and pressing by name, also through a notice that covers the page.
    filled = call("browser_fill", fields={"Email": "a@b.c", "Country": "japan", "Agree": "on", "Day": "2026-01-02"})
    assert any('"a@b.c"' in line for line in filled["appeared"])
    (tmp_path / "p.jpg").write_text("x")
    call("browser_upload", name="Photo", files=[str(tmp_path / "p.jpg")])
    assert "a@b.c Japan true 2026-01-02 C:\\fakepath\\p.jpg" in call("browser_press", name="Pay")["appeared"]
    assert call("browser_press", name="In frame")["appeared"][0].startswith('button "Pressed!"')
    with pytest.raises(AgentdError, match="2 controls match 'Save'.*\\[\\d+\\]"):
        call("browser_press", name="Save")

    # What the page asked the network for, and scripts.
    request = call("browser_requests", contains="/api")[-1]
    assert request["status"] == 200 and call("browser_response", request=request["id"]) == '{"total": 12}'
    assert call("browser_script", script="(await (await fetch('/api')).json()).total") == 12
    with pytest.raises(AgentdError, match="ReferenceError"):
        call("browser_script", script="nothing.here")

    # Messages and errors.
    assert call("browser_press", name="Ask")["page_asks"] == "Are you sure?"
    with pytest.raises(AgentdError, match="Use browser_dialog"):
        call("browser_read")
    call("browser_dialog", accept=True)
    assert "\ntrue\n" in call("browser_read")["page"]
    call("browser_press", name="Break")
    assert call("events", contains="boom") and call("events", contains="Are you sure?")

    # Moving around.
    assert call("browser_press", name="Second page")["page"] == 'heading "Two"'
    call("browser_tab", tab="Two", operation="back")
    assert call("browser_read")["title"] == "Shop"
    assert "Nothing here" in call("browser_open", url=f"{site}/none", new_tab=True)["page"]
    assert call("events", contains="error 404")
    assert browser(f"{site}/two").wait(20) == 0  # a second start uses the open browser
    assert [t["title"] for t in call("browser_tabs")].count("Two") == 1
    assert call("browser_picture", tab="Shop")["pictures"][0]["image_jpeg_base64"].startswith("/9j/")
    with pytest.raises(AgentdError, match="did not open"):
        call("browser_open", url="http://127.0.0.1:9/")


CHECKOUT = """<title>Checkout</title><form onsubmit="document.title = 'Paid'; return false"><label>Card <input autocomplete=cc-number></label>
<label>Login <input type=password></label><button>Continue</button></form><a href="#x">Terms</a>"""


def test_a_checkout_is_asked_about(browser, site, call, monkeypatch, tmp_path):
    monkeypatch.setattr(approvals, "WAIT", 0.1)
    page = tmp_path / "checkout.html"
    page.write_text(CHECKOUT)
    call("browser_open", url=str(page))
    call("permission_set", via="cli", level="ask")
    call("browser_press", name="Terms")
    for action, args in {"browser_press": {"name": "Continue"}, "browser_script": {"script": "document.forms[0].submit()"},
                         "browser_fill": {"fields": {"Login": "hunter2"}}, "browser_key": {"key": "Enter"}}.items():  # fmt: skip
        with pytest.raises(AgentdError, match="waits for the person"):
            call(action, **args)
    asked = {q["text"]: q for q in call("approval_list")}
    button = asked["Pressing on a web page: Continue"]
    assert button["kinds"] == ["payments"] and 'button "Continue"' in button["detail"] and "Checkout" in button["detail"]
    assert "hunter2" not in str(asked)
    call("approval_answer", via="cli", number=button["id"], answer="yes")
    call("browser_press", name="Continue")
    assert call("browser_tabs")[0]["title"] == "Paid"
    call("permission_set", via="cli", level="full")
