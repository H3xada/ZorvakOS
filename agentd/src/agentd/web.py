"""What agents do in the ZorvakOS browser. browser.py talks to it."""

import base64
import json
import threading
import time
from pathlib import Path
from typing import Literal

from .base import ActionError, Base
from .browser import FILLABLE, TICKED, Browser, Page
from .desktop import RUNTIME_ROOT

BROWSER = "zorvak-browser"
ABOUT_PAGE = {"browser_press", "browser_fill", "browser_key", "browser_script", "browser_command", "browser_dialog",
              "browser_upload"}  # fmt: skip
# Whether a page takes card details, also in the frames of payment services, and what Enter would press.
PAGE_FACTS = r"""(() => {
    const seen = e => { const r = e.getBoundingClientRect(); return r.width > 20 && r.height > 10; };
    const card = [...document.querySelectorAll(`input[autocomplete*="cc-"], input[name*="card" i], input[id*="card" i],
        iframe[src*="stripe" i], iframe[src*="paypal" i], iframe[src*="adyen" i], iframe[src*="braintree" i],
        iframe[src*="checkout" i], iframe[name*="card" i], iframe[title*="card" i], iframe[title*="payment" i]`)].some(seen);
    const at = document.activeElement, form = at && at.form;
    const press = form && (form.querySelector("button:not([type=button]):not([type=reset]), input[type=submit]"));
    const words = e => e ? (e.innerText || e.value || e.ariaLabel || e.title || "") : "";
    const editable = at && (at.isContentEditable || at.matches("input:not([type=submit]):not([type=button]), textarea, select"));
    return {card, focus: (editable ? words(press) : words(at === document.body ? null : at)).slice(0, 200)};
})()"""
MOST_TEXT = 20_000


class WebActions(Base):
    def __init__(self, *args):
        super().__init__(*args)
        self._browser = Browser(
            lambda: next(iter(RUNTIME_ROOT.glob("*/zorvak-browser.sock")), RUNTIME_ROOT / "none"),
            lambda text, kind, **more: self._news.add(text, kind, **more),
        )

    def _follow_browser(self) -> None:
        """Stay connected whenever the browser is open, so that agents hear what goes wrong in it."""

        def follow() -> None:
            while True:
                self._browser.connect()
                time.sleep(2)

        threading.Thread(target=follow, daemon=True).start()

    def _tab(self, tab: str) -> tuple[Browser, Page]:
        if not self._browser.connect():
            raise ActionError("The ZorvakOS browser is not open; browser_open opens it")
        return self._browser, self._browser.page(tab)

    def _page_text(self, browser: Browser, page: Page, limit: int = MOST_TEXT) -> dict:
        return {"title": page.target["title"], "url": page.target["url"],
                "page": self._short(browser.read(page).text, limit, "page")}  # fmt: skip

    def _cut(self, answer: dict) -> dict:
        return {**answer, "page": self._short(answer["page"], MOST_TEXT, "page")} if "page" in answer else answer

    def _about_page(self, action: str, args: dict) -> dict:
        """What a step in the browser would touch, for the person who may be asked about it."""
        if action not in ABOUT_PAGE or not self._browser.connect():
            return {}
        if action == "browser_dialog":
            page = self._browser.asking(args.get("tab", ""))
            return {"message": page.dialog_text, "page": page.target["url"]} if page else {}
        browser, page = self._tab(args.get("tab", ""))
        about = {"page": f"on {page.target['title']} at {page.target['url']}", "url": page.target["url"]}
        about |= browser.evaluate(page, PAGE_FACTS)["value"] or {}
        if action == "browser_press":
            item = browser.find(page, args["name"])
            about |= {"name": item.name, "role": item.role, "line": item.line}
        elif action == "browser_fill":
            about["fields"] = []
            for name in args["fields"]:
                item = browser.find(page, name, FILLABLE)
                kind = browser._call(item, "function() { return String(this.type || '') }")["value"]
                about["fields"].append({"name": item.name, "type": kind})
        return about

    def browser_open(self, url: str, new_tab: bool = False, tab: str = "") -> dict:
        """Open a web page in the ZorvakOS browser and read it. Starts the browser when it is not open.

        The answer is the page as text. Controls have a number in brackets, such
        as button "Buy" [57]; browser_press and browser_fill take the name or that number.
        """
        if "://" not in url and not url.startswith(("about:", "data:")):
            url = f"file://{self._path(url)}" if url.startswith(("/", "~")) else f"https://{url}"
        browser = self._browser
        if not browser.connect():
            self._open_in_desktop([BROWSER, "about:blank"])
            limit = time.monotonic() + 30
            while not (browser.connect() and browser.tabs()):
                if time.monotonic() > limit:
                    raise ActionError("The browser did not start")
                time.sleep(0.05)
        if new_tab or not browser.tabs():
            page = browser.open_tab(url)
        else:
            page = browser.page(tab)
            browser.go(page, url)
        return self._page_text(browser, page)

    def browser_read(self, tab: str = "", max_text: int = MOST_TEXT) -> dict:
        """Read an open web page as text, also the parts outside the window and tabs that are not in front."""
        browser, page = self._tab(tab)
        return self._page_text(browser, page, max_text)

    def browser_press(self, name: str, tab: str = "") -> dict:
        """Press a button, link or other control on a web page by its name or number, and see what changed."""
        browser, page = self._tab(tab)
        item = browser.find(page, name)
        return {"done": f"Pressed {item.line}", **self._cut(browser.act(page, lambda: browser.press(page, item)))}

    def browser_fill(self, fields: dict[str, str], submit: bool = False, tab: str = "") -> dict:
        """Fill in fields of a web page, all in one call, and see what changed.

        Give what to put in each field by its name or number, such as
        {"Email": "a@b.c", "Country": "Oman"}. It also chooses from lists and
        ticks boxes ("on" or "off"). Submit presses Enter after the last one.
        """
        browser, page = self._tab(tab)
        done = []

        def fill() -> None:
            for name, text in fields.items():
                item = browser.find(page, name, FILLABLE)
                if item.role in TICKED:
                    if browser.is_ticked(item) != (text.lower() in ("on", "true", "yes")):
                        browser.press(page, item)
                else:
                    browser.fill(page, item, text, submit and len(done) == len(fields) - 1)
                done.append(item.line)

        return {**self._cut(browser.act(page, fill)), "filled": done}

    def browser_key(self, key: str, tab: str = "") -> dict:
        """Press a key or combination in a web page, such as Enter, PageDown or ctrl+a, and see what changed."""
        browser, page = self._tab(tab)
        return self._cut(browser.act(page, lambda: browser.key(page.session, key)))

    def browser_script(self, script: str, tab: str = "") -> object:
        """Run JavaScript in a web page and get its result; await works. The fastest way to take data out of a page."""
        browser, page = self._tab(tab)
        value = browser.evaluate(page, script, wait=True)
        found = value["value"] if value["value"] is not None else value.get("description")
        text = found if isinstance(found, str) else json.dumps(found, ensure_ascii=False)
        return found if len(text) <= MOST_TEXT else self._short(text, MOST_TEXT, "script")

    def browser_tabs(self) -> list[dict]:
        """List the tabs of the ZorvakOS browser."""
        return self._browser.tabs() if self._browser.connect() else []

    def browser_tab(self, tab: str, operation: Literal["use", "close", "reload", "back", "forward"] = "use") -> str:
        """Work in another tab from now on, close or reload it, or go back or forward in it.

        Name a tab by its id from browser_tabs, or by words in its title or address.
        """
        browser, page = self._tab(tab)
        if operation == "use":
            browser.ask("Target.activateTarget", {"targetId": page.target["targetId"]})
        elif operation == "close":
            browser.ask("Target.closeTarget", {"targetId": page.target["targetId"]})
            return f"Closed {page.target['title']}"
        elif operation == "reload":
            browser.ask("Page.reload", {}, page.session)
            browser.settle(page, 20)
        else:
            history = browser.ask("Page.getNavigationHistory", {}, page.session)
            index = history["currentIndex"] + (1 if operation == "forward" else -1)
            if not 0 <= index < len(history["entries"]):
                raise ActionError(f"This tab cannot go {operation}")
            browser.ask("Page.navigateToHistoryEntry", {"entryId": history["entries"][index]["id"]}, page.session)
            browser.settle(page, 20)
        return f"{page.target['title']} at {page.target['url']}"

    def browser_dialog(self, accept: bool = True, text: str = "", tab: str = "") -> str:
        """Answer the message a page shows, such as "Leave this page?", with OK or Cancel, and with text if asked."""
        browser = self._browser
        page = browser.asking(tab) if browser.connect() else None
        if page is None:
            raise ActionError("No page is asking anything")
        message = page.dialog_text
        browser.ask("Page.handleJavaScriptDialog", {"accept": accept, "promptText": text}, page.session)
        return f"{'Accepted' if accept else 'Cancelled'}: {message}"

    def browser_requests(self, contains: str = "", failed: bool = False, count: int = 30, tab: str = "") -> list[dict]:
        """List what a page asked the network for, latest last; often its data comes ready to use from there."""
        browser, page = self._tab(tab)
        found = [r for r in list(browser.requests) if r["tab"] == page.target["targetId"] and contains in r["url"]
                 and (not failed or r.get("failed") or r.get("status", 0) >= 400)]  # fmt: skip
        return [{k: v for k, v in r.items() if k not in ("session", "tab") and v != ""} for r in found[-count:]]

    def browser_response(self, request: str) -> str:
        """Read what the network answered to a request from browser_requests, by its id."""
        browser = self._browser
        found = next((r for r in list(browser.requests) if r["id"] == request), None)
        if found is None:
            raise ActionError(f"There is no request {request}")
        answer = browser.ask("Network.getResponseBody", {"requestId": request}, found["session"])
        body = base64.b64decode(answer["body"]).decode("utf-8", "replace") if answer["base64Encoded"] else answer["body"]
        return self._short(body, MOST_TEXT, "response")

    def browser_upload(self, name: str, files: list[str], tab: str = "") -> str:
        """Choose files for an upload field of a web page, named by its name or number."""
        browser, page = self._tab(tab)
        paths = [str(self._path(f)) for f in files]
        for path in paths:
            if not Path(path).is_file():
                raise ActionError(f"{path} is not a file")
        item = browser.find(page, name)
        browser.ask("DOM.setFileInputFiles", {"files": paths, "backendNodeId": item.number}, item.session)
        return f"Chose {', '.join(paths)}"

    def browser_picture(self, whole_page: bool = False, tab: str = "") -> dict:
        """Take a picture of a web page, also of a tab that is not in front. The text from browser_read is faster."""
        browser, page = self._tab(tab)
        params = {"format": "jpeg", "quality": 80, "captureBeyondViewport": whole_page}
        if whole_page:
            size = browser.ask("Page.getLayoutMetrics", {}, page.session)["cssContentSize"]
            params["clip"] = {"x": 0, "y": 0, "width": size["width"], "height": min(size["height"], 8000), "scale": 1}
        picture = browser.ask("Page.captureScreenshot", params, page.session)["data"]
        return {"text": f"{page.target['title']} at {page.target['url']}", "pictures": [{"image_jpeg_base64": picture}]}

    def browser_command(self, method: str, params: str = "{}", tab: str = "") -> dict:
        """Send any command of the Chrome DevTools Protocol, with params as JSON, for what no other action does.

        For example Network.getCookies, Emulation.setDeviceMetricsOverride or
        Page.printToPDF. Methods of Browser and Target go to the whole browser.
        """
        whole = method.startswith(("Browser.", "Target.", "Storage.", "SystemInfo."))
        browser, page = self._tab(tab)
        return browser.ask(method, json.loads(params), "" if whole else page.session, timeout=60)
