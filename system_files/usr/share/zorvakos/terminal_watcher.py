"""Loaded by the ZorvakOS terminal: tells agents at once that a command ended, and helps with what it printed.

Asked for a command's output, kitty leaves out a last line that has no line
break at its end, because the prompt goes on in it. When that was all there
was, or the command printed nothing, it even gives an older command's output.
So this keeps that last line, and says whether kitty has the rest.
"""

import json

_started = {}


def _place(screen):
    history = screen.historybuf
    return history.count, str(history.line(0)) if history.count else "", screen.cursor.y


def on_cmd_startstop(boss, window, data):
    screen = window.screen
    if data["is_start"]:
        _started[window.id] = _place(screen)
        return
    row = screen.cursor.y
    printed = {
        "only": _started.pop(window.id, None) == _place(screen),
        "last": str(screen.line(row)) if screen.cursor.x else "",
        "goes_on": bool(screen.cursor.x) and screen.linebuf.is_continued(row),
    }
    window.set_user_var("zorvak_printed", json.dumps(printed))
    window.set_user_var("zorvak_ended", str(int(window.user_vars.get("zorvak_ended", 0)) + 1))


def on_close(boss, window, data):
    _started.pop(window.id, None)
