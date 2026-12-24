"""Loaded by the ZorvakOS terminal: counts the commands that ended in each terminal, so agents know at once."""


def on_cmd_startstop(boss, window, data):
    if not data["is_start"]:
        window.set_user_var("zorvak_ended", str(int(window.user_vars.get("zorvak_ended", 0)) + 1))
