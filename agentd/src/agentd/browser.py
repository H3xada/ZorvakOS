"""Controlling the ZorvakOS browser from the inside.

browser_host.py passes Chromium's own control channel on through a socket. With
it an agent reads a page as the browser understands it, not as it looks, also
in tabs that are not in front, and hears about everything that goes wrong.
"""

import itertools
import json
import re
import socket
import threading
import time
from collections import OrderedDict, deque
from collections.abc import Callable, Iterable
from concurrent.futures import Future
from pathlib import Path

from .base import ActionError

KEPT_REQUESTS = 500
QUIET = 0.3  # seconds without network traffic that count as finished
SETTLE_LIMIT = 4
LOAD_LIMIT = 20
MAX_CHANGES = 60

# What an agent can act on. Each gets its number, which names it exactly.
ACTIVE = {"button", "link", "textbox", "searchbox", "combobox", "checkbox", "radio", "switch", "menuitem",
          "menuitemcheckbox", "menuitemradio", "tab", "option", "slider", "spinbutton", "treeitem", "listbox",
          "DisclosureTriangle", "Date", "DateTime", "InputTime", "ColorWell", "PopUpButton"}  # fmt: skip
FIELDS = {"textbox", "searchbox", "combobox", "spinbutton", "Date", "DateTime", "InputTime"}
TICKED = {"checkbox", "radio", "switch"}
FILLABLE = FIELDS | TICKED | {"PopUpButton", "listbox", "slider"}
WITH_NAME = ACTIVE | {"heading", "image", "alert", "dialog", "alertdialog", "progressbar", "meter", "status", "img",
                      "tooltip", "Video", "Audio", "Canvas", "form", "region", "navigation", "table", "figure"}  # fmt: skip
STATES = ("checked", "pressed", "selected", "expanded", "disabled", "focused", "required", "invalid", "readonly")
SKIPPED = {"InlineTextBox", "LineBreak", "ListMarker"}


class Page:
    """One open tab, or one frame of it that runs in a process of its own."""

    def __init__(self, session: str, target: dict, parent: str = ""):
        self.session, self.target, self.parent = session, target, parent
        self.frame = target["targetId"]
        self.loading = False
        self.busy: set[str] = set()
        self.last_traffic = 0.0
        self.navigated = 0
        self.dialog: dict | None = None

    @property
    def dialog_text(self) -> str:
        return self.dialog["message"] if self.dialog else ""


class Browser:
    def __init__(self, path: Callable[[], Path], tell: Callable[..., None]):
        self._path, self._tell = path, tell
        self._socket: socket.socket | None = None
        self._lock = threading.Lock()
        self._connecting = threading.Lock()
        self._numbers = itertools.count(1)
        self._waiting: dict[int, Future] = {}
        self._pages: OrderedDict[str, Page] = OrderedDict()  # by session
        self._current = ""  # the tab agents work in, by target
        self._downloads: dict[str, str] = {}
        self.requests: deque[dict] = deque(maxlen=KEPT_REQUESTS)

    # The line to the browser

    @property
    def is_open(self) -> bool:
        return self._socket is not None

    def connect(self) -> bool:
        """Connect to the browser if one is open."""
        with self._connecting:
            if self.is_open:
                return True
            line = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                line.connect(str(self._path()))
            except (OSError, RuntimeError):
                line.close()
                return False
            self._socket = line
            threading.Thread(target=self._listen, args=(line,), daemon=True).start()
            try:
                self.ask("Target.setDiscoverTargets", {"discover": True})
                self.ask("Target.setAutoAttach", {"autoAttach": True, "waitForDebuggerOnStart": False, "flatten": True})
                self.ask("Browser.setDownloadBehavior", {"behavior": "default", "eventsEnabled": True})
            except ActionError:
                return False
            return True

    def ask(self, method: str, params: dict | None = None, session: str = "", timeout: float = 30) -> dict:
        number, answer = next(self._numbers), Future()
        message = {"id": number, "method": method, "params": params or {}, **({"sessionId": session} if session else {})}
        self._waiting[number] = answer
        try:
            with self._lock:
                if self._socket is None:
                    raise ActionError("The browser is not open")
                self._socket.sendall(json.dumps(message).encode() + b"\n")
            reply = self._answer(answer, session, timeout)
        except TimeoutError:
            raise ActionError(f"The browser did not answer {method} within {timeout:.0f} seconds") from None
        except OSError as error:
            raise ActionError(f"The browser closed: {error}") from None
        finally:
            self._waiting.pop(number, None)
        if "error" in reply:
            raise ActionError(f"{method}: {reply['error'].get('message')} {reply['error'].get('data', '')}".strip())
        return reply["result"]

    def _answer(self, answer: Future, session: str, timeout: float) -> dict:
        """Wait for an answer, but not for a page that stands still until its message is answered."""
        page, limit = self._pages.get(session), time.monotonic() + timeout
        asked_before = page is not None and page.dialog is not None
        while True:
            try:
                return answer.result(min(0.1, max(0, limit - time.monotonic())))
            except TimeoutError:
                if asked_before:
                    raise ActionError(f"The page waits for its message to be answered: {page.dialog_text!r}. "
                                      "Use browser_dialog") from None  # fmt: skip
                if page is not None and page.dialog:
                    return {"result": {"result": {"value": None}}}  # what was just done made it ask
                if time.monotonic() >= limit:
                    raise

    def _listen(self, line: socket.socket) -> None:
        with line.makefile("rb") as stream:
            try:
                for text in stream:
                    message = json.loads(text)
                    if "id" in message:
                        if waiting := self._waiting.get(message["id"]):
                            waiting.set_result(message)
                    else:
                        self._heard(message["method"], message["params"], message.get("sessionId", ""))
            except OSError:
                pass
        with self._lock:
            self._socket = None
        line.close()
        self._pages.clear()
        for waiting in list(self._waiting.values()):
            if not waiting.done():
                waiting.set_result({"error": {"message": "The browser closed"}})

    def _send(self, method: str, session: str, params: dict | None = None) -> None:
        """Ask without waiting; the listening thread may not wait for itself."""
        message = {"id": next(self._numbers), "method": method, "params": params or {}, "sessionId": session}
        with self._lock:
            if self._socket is not None:
                self._socket.sendall(json.dumps(message).encode() + b"\n")

    # What happens in it

    def _heard(self, event: str, params: dict, session: str) -> None:
        if event == "Target.attachedToTarget":
            target = params["targetInfo"]
            if target["type"] in ("page", "iframe"):
                page = self._pages[params["sessionId"]] = Page(params["sessionId"], target, session)
                for method in ("Page.enable", "Runtime.enable", "Network.enable", "Log.enable"):
                    self._send(method, page.session)
                self._send("Target.setAutoAttach", page.session,
                           {"autoAttach": True, "waitForDebuggerOnStart": False, "flatten": True})  # fmt: skip
            return
        if event == "Target.detachedFromTarget":
            self._pages.pop(params["sessionId"], None)
            return
        if event == "Target.targetInfoChanged":
            for page in list(self._pages.values()):
                if page.target["targetId"] == params["targetInfo"]["targetId"]:
                    page.target = params["targetInfo"]
            return
        if event == "Browser.downloadWillBegin":
            self._downloads[params["guid"]] = params["suggestedFilename"]
            return
        if event == "Browser.downloadProgress":
            if params["state"] != "inProgress":
                name = self._downloads.pop(params["guid"], "a file")
                where = f" to {params['filePath']}" if params.get("filePath") else ""
                self._tell(f"Download {params['state']}: {name}{where}", "browser")
            return
        page = self._pages.get(session)
        if page is not None:
            self._heard_page(page, event, params)

    def _heard_page(self, page: Page, event: str, params: dict) -> None:
        where = f"in the browser at {page.target['url'][:100]}"
        if event == "Page.frameStartedLoading":
            page.loading = page.loading or params["frameId"] == page.frame
        elif event == "Page.frameStoppedLoading":
            page.loading = page.loading and params["frameId"] != page.frame
        elif event == "Page.frameNavigated" and "parentId" not in params["frame"]:
            page.navigated += 1
            page.busy.clear()
        elif event == "Page.javascriptDialogOpening":
            page.dialog = params
            self._tell(f"A page asks {where} ({params['type']}): {params['message'][:300]} "
                       "Answer with browser_dialog.", "browser")  # fmt: skip
        elif event == "Page.javascriptDialogClosed":
            page.dialog = None
        elif event == "Runtime.exceptionThrown":
            details = params["exceptionDetails"]
            text = details.get("exception", {}).get("description") or details["text"]
            self._tell(f"Script error {where}: {text[:300]}", "change", window=f"script {page.session}")
        elif event == "Network.requestWillBeSent":
            if params.get("type") in ("Document", "XHR", "Fetch"):
                page.busy.add(params["requestId"])
                page.last_traffic = time.monotonic()
            request = params["request"]
            if request["url"].startswith("data:"):
                return
            self.requests.append({
                "id": params["requestId"], "session": page.session, "tab": page.target["targetId"],
                "kind": params.get("type", ""), "method": request["method"], "url": request["url"],
                "sent": request.get("postData", "")[:2000],
            })  # fmt: skip
        elif event == "Network.responseReceived":
            status = params["response"]["status"]
            for request in self._request(params["requestId"]):
                request["status"], request["type"] = status, params["response"].get("mimeType", "")
            if status >= 400 and params.get("type") == "Document":
                self._tell(f"A page answered with error {status}: {params['response']['url'][:200]}", "browser")
        elif event in ("Network.loadingFinished", "Network.loadingFailed"):
            if params["requestId"] in page.busy:
                page.busy.discard(params["requestId"])
                page.last_traffic = time.monotonic()
            if event == "Network.loadingFailed" and not params.get("canceled"):
                for request in self._request(params["requestId"]):
                    request["failed"] = params["errorText"]
                if params.get("type") == "Document":
                    self._tell(f"A page did not load {where}: {params['errorText']}", "browser")

    def _request(self, number: str) -> Iterable[dict]:
        return [r for r in list(self.requests)[::-1] if r["id"] == number][:1]

    # Tabs

    def tabs(self) -> list[dict]:
        found = [p for p in list(self._pages.values()) if p.target["type"] == "page"
                 and not p.target["url"].startswith(("devtools://", "chrome-extension://"))]  # fmt: skip
        for page in found:
            self._update_title(page)
        return [{"tab": p.target["targetId"][:6], "title": p.target["title"], "url": p.target["url"],
                 "current": p.target["targetId"] == self._current} for p in found]  # fmt: skip

    def _update_title(self, page: Page) -> None:
        """Ask the page itself, because the browser reports a new title late."""
        if page.dialog is None:
            page.target["title"] = self.evaluate(page, "document.title")["value"] or page.target["title"]

    def page(self, tab: str = "") -> Page:
        """The tab with this id or with this text in its title or address; by default the one agents work in."""
        pages = [p for p in list(self._pages.values()) if p.target["type"] == "page"]
        if tab:
            exact = [p for p in pages if p.target["targetId"].startswith(tab.upper())]
            pages = exact or [p for p in pages if tab.lower() in f"{p.target['title']} {p.target['url']}".lower()]
            if len(pages) != 1:
                raise ActionError(f"{len(pages)} tabs match {tab!r}; browser_tabs lists them")
        else:
            pages = [p for p in pages if p.target["targetId"] == self._current] or [
                p for p in pages if p.dialog is None and self.evaluate(p, "document.visibilityState")["value"] == "visible"
            ] or pages  # fmt: skip
            if not pages:
                raise ActionError("The browser has no open tab")
        self._current = pages[0].target["targetId"]
        return pages[0]

    def asking(self, tab: str = "") -> Page | None:
        """The page that shows a message and waits for its answer."""
        pages = [self.page(tab)] if tab else list(self._pages.values())
        return next((p for p in pages[::-1] if p.dialog), None)

    def open_tab(self, url: str) -> Page:
        target = self.ask("Target.createTarget", {"url": "about:blank"})["targetId"]
        limit = time.monotonic() + 10
        while time.monotonic() < limit:
            for page in list(self._pages.values()):
                if page.target["targetId"] == target:
                    self._current = target
                    self.go(page, url)
                    return page
            time.sleep(0.02)
        raise ActionError("The browser did not open a tab")

    def go(self, page: Page, url: str) -> None:
        answer = self.ask("Page.navigate", {"url": url}, page.session, timeout=60)
        if answer.get("errorText") and not answer.get("isDownload"):
            raise ActionError(f"{url} did not open: {answer['errorText']}")
        self.settle(page, LOAD_LIMIT)

    def settle(self, page: Page, limit: float = SETTLE_LIMIT) -> None:
        """Wait until the page has loaded and stopped asking the network for more."""
        started = time.monotonic()
        time.sleep(0.1)
        while time.monotonic() - started < (LOAD_LIMIT if page.loading else limit) and page.dialog is None:
            if not page.loading and not page.busy and time.monotonic() - page.last_traffic > QUIET:
                return
            time.sleep(0.03)

    def evaluate(self, page: Page, script: str, wait: bool = False) -> dict:
        params = {"expression": script, "returnByValue": True, "awaitPromise": wait, "userGesture": True,
                  "replMode": True}  # fmt: skip
        answer = self.ask("Runtime.evaluate", params, page.session, timeout=60)
        if "exceptionDetails" in answer:
            details = answer["exceptionDetails"]
            raise ActionError(details.get("exception", {}).get("description") or details["text"])
        return {"value": None, **answer["result"]}

    # Reading a page

    def read(self, page: Page) -> "Reading":
        self._update_title(page)
        reading = Reading()
        self._read_frame(page, None, reading, 0)
        return reading

    def _read_frame(self, page: Page, frame: str | None, reading: "Reading", depth: int) -> None:
        params = {"frameId": frame} if frame else {}
        nodes = self.ask("Accessibility.getFullAXTree", params, page.session)["nodes"]
        by_id = {node["nodeId"]: node for node in nodes}

        def inside(node: dict, level: int) -> None:
            """A frame in the page: from the same process, or from a session of its own."""
            described = self.ask("DOM.describeNode", {"backendNodeId": node["backendDOMNodeId"]}, page.session)["node"]
            child = described.get("frameId") or described.get("contentDocument", {}).get("frameId")
            own = next((p for p in list(self._pages.values()) if p.target["targetId"] == child), None)
            try:
                self._read_frame(own or page, None if own else child, reading, level)
            except ActionError:
                pass  # it closed or was never loaded

        if nodes:
            reading.add(by_id, nodes[0], page.session, depth, inside)

    # Acting on a page

    def find(self, page: Page, name: str, kinds: set[str] | None = None) -> "Item":
        items = [i for i in self.read(page).items if kinds is None or i.role in kinds]
        if name.isdigit() and (numbered := [i for i in items if i.number == int(name)]):
            return numbered[0]
        wanted = " ".join(name.split()).casefold()
        found = [i for i in items if i.name.casefold().rstrip(" :*") == wanted.rstrip(" :*")] or [
            i for i in items if wanted in f"{i.role} {i.name} {i.value}".casefold()
        ]  # fmt: skip
        if not found:
            raise ActionError(f"There is no {'field' if kinds == FIELDS else 'control'} named {name!r} on this page")
        if len(found) > 1:
            options = "; ".join(i.line for i in found[:10])
            raise ActionError(f"{len(found)} controls match {name!r}; use the number of one: {options}")
        return found[0]

    def press(self, page: Page, item: "Item") -> None:
        where = {"backendNodeId": item.number}
        try:
            self.ask("DOM.scrollIntoViewIfNeeded", where, item.session)
            x, y = self._middle(item)
        except ActionError:  # it has no place on the page, such as a hidden checkbox behind a drawn one
            self._call(item, "function() { this.click(); }")
            return
        if item.session != page.session or not self._on_top(item, x, y):
            self._call(item, "function() { this.click(); }")
            return
        for kind in ("mouseMoved", "mousePressed", "mouseReleased"):
            button = {} if kind == "mouseMoved" else {"button": "left", "clickCount": 1}
            self.ask("Input.dispatchMouseEvent", {"type": kind, "x": x, "y": y, **button}, page.session, timeout=5)
            if page.dialog:
                return

    def _middle(self, item: "Item") -> tuple[float, float]:
        quads = self.ask("DOM.getContentQuads", {"backendNodeId": item.number}, item.session)["quads"]
        if not quads:
            raise ActionError("It is not visible")
        return sum(quads[0][::2]) / 4, sum(quads[0][1::2]) / 4

    def _on_top(self, item: "Item", x: float, y: float) -> bool:
        """Whether a click there reaches it, and not a cookie notice in front of it."""
        script = """function(x, y) {
            let top = this.ownerDocument.elementFromPoint(x, y);
            while (top && top.shadowRoot && top.shadowRoot.elementFromPoint(x, y) !== top)
                top = top.shadowRoot.elementFromPoint(x, y);
            return !!top && (this.contains(top) || top.contains(this) || [...(this.labels || [])].some(l => l.contains(top)));
        }"""
        return self._call(item, script, x, y)["value"]

    def _call(self, item: "Item", function: str, *arguments) -> dict:
        node = self.ask("DOM.resolveNode", {"backendNodeId": item.number}, item.session)["object"]
        params = {"objectId": node["objectId"], "functionDeclaration": function, "returnByValue": True,
                  "userGesture": True, "arguments": [{"value": a} for a in arguments]}  # fmt: skip
        answer = self.ask("Runtime.callFunctionOn", params, item.session)
        if "exceptionDetails" in answer:
            raise ActionError(answer["exceptionDetails"].get("exception", {}).get("description", "It failed"))
        return answer["result"]

    def is_ticked(self, item: "Item") -> bool:
        return self._call(item, 'function() { return !!this.checked || this.ariaChecked === "true"; }')["value"]

    def fill(self, page: Page, item: "Item", text: str, submit: bool) -> None:
        # Lists and date fields are set directly; everything else gets real typing, which pages listen to.
        choose = """function(text) {
            const changed = () => ["input", "change"].forEach(e => this.dispatchEvent(new Event(e, {bubbles: true})));
            if (this instanceof HTMLSelectElement) {
                const wanted = text.trim().toLowerCase(), all = [...this.options];
                const option = all.find(o => o.text.trim().toLowerCase() === wanted || o.value.toLowerCase() === wanted)
                    || all.find(o => o.text.toLowerCase().includes(wanted));
                if (!option) throw new Error("It has no such choice, only: " + all.map(o => o.text.trim()).join(", "));
                option.selected = true;
                changed();
                return true;
            }
            if (["date", "time", "datetime-local", "month", "week", "color", "range"].includes(this.type)) {
                Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set.call(this, text);
                changed();
                return true;
            }
            this.focus();
            if (this.select) this.select();
            else getSelection().selectAllChildren(this);
            return false;
        }"""
        if not self._call(item, choose, text)["value"]:
            if text:
                self.ask("Input.insertText", {"text": text}, item.session)
            else:
                self.key(item.session, "Delete")
        if submit:
            self.key(item.session, "Enter")

    def key(self, session: str, name: str) -> None:
        *held, key = name.replace(" ", "").split("+")
        bits = {"alt": 1, "ctrl": 2, "control": 2, "meta": 4, "shift": 8}
        keys = {"enter": ("Enter", 13, "\r"), "return": ("Enter", 13, "\r"), "tab": ("Tab", 9, ""),
                "escape": ("Escape", 27, ""), "backspace": ("Backspace", 8, ""), "delete": ("Delete", 46, ""),
                "space": (" ", 32, " "), "up": ("ArrowUp", 38, ""), "down": ("ArrowDown", 40, ""),
                "left": ("ArrowLeft", 37, ""), "right": ("ArrowRight", 39, ""), "home": ("Home", 36, ""),
                "end": ("End", 35, ""), "pageup": ("PageUp", 33, ""), "pagedown": ("PageDown", 34, "")}  # fmt: skip
        if key.lower() in keys:
            label, code, text = keys[key.lower()]
        elif len(key) == 1:
            label, code, text = key, ord(key.upper()), key
        else:
            raise ActionError(f"Unknown key {key!r}")
        modifiers = 0
        for held_key in held:
            if held_key.lower() not in bits:
                raise ActionError(f"Unknown key {held_key!r}")
            modifiers |= bits[held_key.lower()]
        params = {"key": label, "windowsVirtualKeyCode": code, "modifiers": modifiers}
        if modifiers & ~8:
            text = ""
        if modifiers & 2 and key.lower() == "a":
            params["commands"] = ["selectAll"]
        down = {"type": "keyDown" if text else "rawKeyDown", **({"text": text} if text else {})}
        self.ask("Input.dispatchKeyEvent", {**params, **down}, session)
        self.ask("Input.dispatchKeyEvent", {**params, "type": "keyUp"}, session)

    def act(self, page: Page, action: Callable[[], None]) -> dict:
        """Do something on a page and say what it changed, or give the new page."""
        before, navigated = self.read(page), page.navigated
        tabs = {t["tab"] for t in self.tabs()}
        action()
        self.settle(page)
        opened = [t for t in self.tabs() if t["tab"] not in tabs]
        more = {"new_tabs": opened} if opened else {}
        if page.dialog:
            return {**more, "page_asks": page.dialog["message"], "kind": page.dialog["type"]}
        after = self.read(page)
        if page.navigated != navigated:
            return {**more, "url": page.target["url"], "title": page.target["title"], "page": after.text}
        # That something has the focus now is no change worth reading.
        old, new = ([re.sub(r", focused|focused, | \(focused\)", "", line).strip() for line in reading.lines]
                    for reading in (before, after))  # fmt: skip
        changes = {"appeared": [line for line in new if line not in set(old)],
                   "went_away": [line for line in old if line not in set(new)]}  # fmt: skip
        return {**more, **{
            key: lines if len(lines) <= MAX_CHANGES
            else [*lines[:MAX_CHANGES], f"... and {len(lines) - MAX_CHANGES} more"]
            for key, lines in changes.items()
        }}  # fmt: skip


class Item:
    """Something on a page that can be pressed or filled."""

    def __init__(self, number: int, session: str, role: str, name: str, value: str):
        self.number, self.session, self.role, self.name, self.value = number, session, role, name, value

    @property
    def line(self) -> str:
        value = f" = {json.dumps(self.value, ensure_ascii=False)}" if self.value else ""
        return f"{self.role} {json.dumps(self.name, ensure_ascii=False)}{value} [{self.number}]"


def _value(node: dict, field: str) -> str:
    value = node.get(field, {}).get("value", "")
    return " ".join(str(value).split())


class Reading:
    """A page as lines of text, and what on it can be used."""

    def __init__(self):
        self.lines: list[str] = []
        self.items: list[Item] = []
        self._words: list[str] = []
        self._level = 0

    @property
    def text(self) -> str:
        return "\n".join(self.lines)

    def _flush(self) -> None:
        if self._words:
            text = re.sub(r"\s+([,.;:!?)])", r"\1", " ".join(self._words))
            self.lines.append("  " * self._level + text)
            self._words = []

    def add(self, nodes: dict[str, dict], node: dict, session: str, depth: int, frame: Callable, known: str = "") -> None:
        role, name = _value(node, "role"), _value(node, "name")
        children = [nodes[c] for c in node.get("childIds", []) if c in nodes]
        if role in SKIPPED:
            return
        if role == "StaticText":
            if name and name not in known:
                self._words.append(name)
            return
        if role == "Iframe" and "backendDOMNodeId" in node:
            self._flush()
            self.lines.append("  " * depth + f"frame {json.dumps(name, ensure_ascii=False)}:")
            frame(node, depth + 1)
            return
        shown = not node.get("ignored") and role in WITH_NAME and (name or role in ACTIVE)
        inline = role in ("none", "generic", "strong", "emphasis", "code", "mark", "subscript", "superscript", "", "time",
                          "LabelText", "Abbr")  # fmt: skip
        if shown:
            self._flush()
            self.lines.append("  " * depth + self._describe(node, role, name, session))
            depth, known = depth + 1, f"{known} {name}"
        elif not inline or node.get("ignored"):
            self._flush()
        if not self._words:
            self._level = depth
        if role in FIELDS:
            children = []  # its parts say what its value says
        elif role == "row":
            self._row(nodes, children, session, depth, frame, known)
            return
        for child in children:
            self.add(nodes, child, session, depth, frame, known)
        if shown or not inline or node.get("ignored"):
            self._flush()

    def _row(self, nodes: dict, cells: list[dict], session: str, depth: int, frame: Callable, known: str) -> None:
        """A row of a table on one line when it is only text."""
        self._flush()
        start, items = len(self.lines), len(self.items)
        for cell in cells:
            self.add(nodes, cell, session, depth, frame, known)
        self._flush()
        if len(self.items) == items and all(len(line) < 200 for line in self.lines[start:]) and self.lines[start:]:
            self.lines[start:] = ["  " * depth + " | ".join(line.strip() for line in self.lines[start:])]

    def _describe(self, node: dict, role: str, name: str, session: str) -> str:
        properties = {p["name"]: p["value"].get("value") for p in node.get("properties", [])}
        value = _value(node, "value")
        line = f"{role} {json.dumps(name, ensure_ascii=False)}"
        if role in ACTIVE and "backendDOMNodeId" in node:
            item = Item(node["backendDOMNodeId"], session, role, name, value)
            self.items.append(item)
            line = item.line
        elif value:
            line += f" = {value}"
        states = [state if properties[state] in (True, "true") else f"{state}: {properties[state]}"
                  for state in STATES if properties.get(state) not in (None, False, "false", "")]  # fmt: skip
        if properties.get("url") and role == "link" and not properties["url"].startswith("javascript:"):
            line += f" -> {properties['url'][:150]}"
        return line + (f" ({', '.join(states)})" if states else "")
