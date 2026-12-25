"""Keeping passwords and keys out of the log, the history and its pictures.

This goes by names, such as "password" or "token", and by the look of well
known keys. A secret that nothing marks as one cannot be recognised.
"""

import re

HIDDEN = "***"
# Such a word counts at the end of a longer name, as in PGPASSWORD; the short ones only on their own.
LONG = r"password|passwd|passphrase|secret|token|api[_-]?key|access[_-]?key|private[_-]?key"
WORD = r"pass(?:word|wd|phrase|code)?|pwd|secret|token|api[_-]?key|access[_-]?key|private[_-]?key|credentials?|pin|cvv|cvc|otp"
# What such a thing is called on a form or a window.
NAMED = re.compile(
    rf"(?<![a-z])(?:{WORD}|kennwort|passwort|mot de passe|contraseña|senha|security code|card number|"
    r"verification code|one[- ]time code|recovery (?:code|key|phrase)|seed phrase|كلمة (?:المرور|السر))(?![a-z])", re.I)  # fmt: skip
_VALUE = r"""(?:"[^"\n]*"|'[^'\n]*'|[^\s"'&;,|)}]+)"""
_RULES = [
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.S), HIDDEN),
    # DB_PASSWORD=x, "api_key": "x", --token x, --password=x
    (re.compile(rf"""((?:^|[^\w])["']?[\w.-]*?(?:{LONG}|(?:(?<![a-z])|_|-)(?:{WORD}))["']?\s*[:=]\s*){_VALUE}""", re.I), rf"\1{HIDDEN}"),
    (re.compile(rf"(--?[\w-]*(?:{WORD})\s+)(?!-){_VALUE}", re.I), rf"\1{HIDDEN}"),
    (re.compile(r"(\b(?:Bearer|Basic|Token)\s+)[\w.~+/=-]{8,}", re.I), rf"\1{HIDDEN}"),
    (re.compile(r"(Authorization\s*:\s*)[^\"'\n]+", re.I), rf"\1{HIDDEN}"),
    (re.compile(r"(\b\w[\w+.-]*://[^\s/:@]*:)[^\s/@]+(?=@)"), rf"\1{HIDDEN}"),
    (re.compile(rf"(\bsshpass\s+-p\s*){_VALUE}"), rf"\1{HIDDEN}"),
    (re.compile(rf"(\bcurl\b[^\n|;]*?\s(?:-u|--user)[ =]*[\"']?[^\s:\"']+:){_VALUE}"), rf"\1{HIDDEN}"),
    # echo x | sudo -S, echo user:x | chpasswd
    (re.compile(r"(\b(?:echo|printf)\s)[^|\n]+(?=\|\s*(?:sudo\b[^|\n]*\s(?:-\w*S|--stdin)|(?:sudo\s+)?chpasswd|"
                r"(?:sudo\s+)?passwd\b[^|\n]*--stdin|\S*\s*cryptsetup))"), rf"\1{HIDDEN} "),
    (re.compile(r"\b(?:sk-[\w-]{16,}|gh[pousr]_\w{20,}|github_pat_\w{20,}|glpat-[\w-]{16,}|xox[a-z]-[\w-]{10,}|"
                r"AKIA[A-Z0-9]{16}|AIza[\w-]{30,}|hf_\w{20,}|npm_\w{30,}|eyJ[\w-]{8,}\.[\w-]{8,}\.[\w-]*)"), HIDDEN),
]  # fmt: skip
# Files that hold secrets; that they changed is said, but never what is in them.
SECRET_FILE = re.compile(
    r"/(?:g?shadow-?|\.ssh/.*|\.gnupg/.*|kwalletd?/.*|keyrings/.*|\.env[^/]*|[^/]*\.(?:pem|key|p12|pfx|kdbx|kwl|gpg|ovpn)|"
    r"id_[a-z0-9]+|\.netrc|\.pgpass|\.git-credentials|[^/]*(?:cookies?|credentials?|passwords?|secrets?|tokens?)[^/]*|"
    r"system-connections/.*|\.aws/.*|\.kube/.*|\.docker/config\.json)$", re.I)  # fmt: skip
# Programs that show passwords; their windows are black in the timeline's pictures.
VAULTS = re.compile(r"keepass|kwallet|ksecret|bitwarden|1password|proton.?pass|enpass|seahorse|pinentry|polkit|kleopatra|"
                    r"authenticator|kscreenlocker|ksshaskpass", re.I)  # fmt: skip
SECRET_KEYS = {"password", "stdin"}
# What is typed into whatever has the keyboard focus: nobody can say whether that is a password field.
TYPED = {("screen_type", "text"), ("shell_session", "input"), ("browser_dialog", "text")}
MARKED = {"content", "old", "new", "text"}


def redact(text: str) -> str:
    """The text without what looks like a password or a key."""
    for pattern, instead in _RULES:
        text = pattern.sub(instead, text)
    return text


def is_secret_name(name: str) -> bool:
    return bool(NAMED.search(name.replace("_", " ")))


def _clean(value):
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, dict):
        return {k: HIDDEN if v and is_secret_name(str(k)) else _clean(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_clean(v) for v in value]
    return value


def _field(name: str, text) -> object:
    """What goes in a field; a field known only by its number may be a password field."""
    return HIDDEN if text and (is_secret_name(name) or name.strip("[] ").isdigit()) else _clean(text)


def hide(action: str, args: dict) -> dict:
    """The arguments of an action as they may be written down."""
    if not isinstance(args, dict):
        return {}
    secret_file = any(isinstance(args.get(k), str) and SECRET_FILE.search(args[k]) for k in ("path", "file"))
    if action.startswith("memory_"):
        # What the person deletes from the memory must not live on anywhere else.
        return {k: HIDDEN if isinstance(v, str) and v and k != "state" else v for k, v in args.items()}
    hidden = {}
    for key, value in args.items():
        if value in ("", None):
            hidden[key] = value
        elif key in SECRET_KEYS or (secret_file and key in MARKED):
            hidden[key] = HIDDEN
        elif (action, key) in TYPED and isinstance(value, str):
            hidden[key] = f"({len(value)} characters)"
        elif action == "screen_fill" and key == "text":
            hidden[key] = _field(str(args.get("name", "")), value)
        elif action == "browser_fill" and key == "fields" and isinstance(value, dict):
            hidden[key] = {name: _field(str(name), text) for name, text in value.items()}
        elif action in ("batch", "skill_save") and key == "steps" and isinstance(value, list):
            hidden[key] = [{**_clean(s), "args": hide(str(s.get("action")), s.get("args") or {})}
                           if isinstance(s, dict) and "args" in s else _clean(s) for s in value]  # fmt: skip
        else:
            hidden[key] = _clean(value)
    return hidden


def secret_places(windows: list[dict], programs: dict[str, list]) -> list[tuple[int, int, int, int]]:
    """Where passwords are, or may be, on the screen."""
    places = [tuple(w["frame"]) for w in windows
              if not w["deleted"] and not w["minimized"] and VAULTS.search(f'{w["app"]} {w["caption"]}')]  # fmt: skip
    for control in (c for found in programs.values() for c in found if c.area):
        shown = f"{control.name}\n{control.text}"
        filled = control.text or "editable" in control.states
        if control.role == "password text" or (filled and is_secret_name(control.name)) or redact(shown) != shown:
            places.append(control.area)
    return places


def blacken(picture, places: list[tuple], screen: list[float]):
    """Paint over places given in positions on the screen, with some room around them."""
    from PIL import ImageDraw  # only the desktop's side of agentd has it

    picture, scale = picture.copy(), picture.width / (screen[2] or picture.width)
    draw = ImageDraw.Draw(picture)
    for x, y, width, height in places:
        left, top = (x - screen[0]) * scale, (y - screen[1]) * scale
        draw.rectangle((left - 4, top - 4, left + width * scale + 4, top + height * scale + 4), fill="black")
    return picture
