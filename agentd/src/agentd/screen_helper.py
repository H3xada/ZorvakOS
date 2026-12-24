"""Runs inside the desktop session and drives KWin through kwin-mcp's engine.

Reads one JSON request per line on stdin and answers each with one line.
"""

import base64
import json
import os
import re
import sys
from pathlib import Path

from . import controls

METHODS = {
    "focus_window", "keyboard_key", "keyboard_type", "keyboard_type_unicode", "list_windows", "mouse_click",
    "mouse_drag", "mouse_scroll", "screenshot",
}  # fmt: skip

CONTROLS = {
    "tree": lambda engine, args: controls.tree(**args),
    "find": lambda engine, args: controls.find(**args),
    "press": lambda engine, args: controls.press(engine, **args),
    "fill": lambda engine, args: controls.fill(engine, **args),
}


def handle(engine, request: dict) -> dict:
    method = request["method"]
    if method in CONTROLS:
        return {"answer": CONTROLS[method](engine, request["args"])}
    if method not in METHODS:
        raise ValueError(f"Unknown screen method: {method}")
    text = getattr(engine, method)(**request["args"])
    if method != "screenshot":
        return {"text": text}
    path = Path(re.search(r"Screenshot saved: (.+) \([\d.]+ KB\)", text).group(1))
    image = base64.b64encode(path.read_bytes()).decode()
    path.unlink()
    return {"text": text.partition("\n")[2], "image_png_base64": image}


def main() -> None:
    # Answers go out on the real stdout; anything a library prints goes to stderr.
    answers = os.fdopen(os.dup(1), "w", buffering=1)
    os.dup2(2, 1)

    def answer(message: dict) -> None:
        answers.write(json.dumps(message) + "\n")

    from kwin_mcp.core import AutomationEngine

    engine = AutomationEngine()
    try:
        answer({"result": engine.session_connect(enable_accessibility=True)})
    except Exception as error:
        answer({"error": str(error)})
        return
    try:
        for line in sys.stdin:
            try:
                answer({"result": handle(engine, json.loads(line))})
            except Exception as error:
                answer({"error": f"{type(error).__name__}: {error}"})
    finally:
        engine.session_stop()


if __name__ == "__main__":
    main()
