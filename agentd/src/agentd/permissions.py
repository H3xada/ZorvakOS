"""When an agent has to ask before a step, and what kind of step it is.

Full control is the default and asks nothing. A person can choose to be asked
first about some kinds of steps, or about everything that changes something.
This is a guard against mistakes and surprises. It knows the usual ways to do
these things, not every way there is: an agent with root rights that sets out to
get around it can.
"""

import json
import os
import re
from pathlib import Path

LEVELS = ("full", "ask", "ask_all")
KINDS = {
    "payments": "Pay, buy or subscribe",
    "passwords": "Read, type or change passwords",
    "delete": "Delete files or data",
    "send": "Send messages, post or upload",
    "install": "Install, remove or start programs from outside",
    "system": "Change the system, accounts or services",
    "commands": "Run any command",
}
CONTROL = "control"  # agentd itself and these very permissions: asked at every level but full
OTHER = "other"
FIRST_KINDS = ["payments", "passwords", "delete"]

READ_ONLY = {
    "file_read", "file_list", "file_search", "app_search", "app_list", "exe_prefixes", "screen_shot",
    "screen_windows", "screen_find", "screen_tree", "setting_get", "service_list", "network_status",
    "status", "log", "restore_points", "boot_status", "kernel_setting_get", "device_list", "package_search",
    "user_list", "disk_list", "process_list", "system_log", "overview", "find_actions", "job_list", "job_output",
    "screen_watch", "events", "browser_read", "browser_tabs", "browser_requests", "browser_response",
    "browser_picture", "background_show", "shell_list", "shell_read", "editor_list", "editor_read",
    "files_read", "files_commands", "desk_list", "team_list", "team_wait",
    "setting_list", "setting_find", "network_wifi_list", "app_details", "app_progress",
    "permission_show", "approval_list", "phone_show", "memory_find", "model_list",
    "timeline_list", "timeline_show", "timeline_picture", "timeline_preview", "timeline_status",
    "skill_list", "skill_read", "skill_search", "skill_details", "automation_list", "teach_status",
}  # fmt: skip
# These change nothing themselves. The steps of a batch, a skill and an automation are looked at one by one.
HARMLESS = READ_ONLY | {"batch", "stop", "wait_for", "person_ask", "screen_focus", "skill_run", "skill_suggest",
                        "automation_run", "teach_stop", "desk_open", "desk_use"}  # fmt: skip

KIND_OF = {
    "file_delete": {"delete"}, "exe_reset": {"delete"}, "fork_discard": {"delete"},
    "memory_forget": {"delete"}, "memory_forget_all": {"delete"}, "timeline_clear": {"delete"}, "model_remove": {"delete"},
    "skill_remove": {"delete"}, "automation_remove": {"delete"}, "teach_forget": {"delete"},
    "automation_add": {"system"}, "automation_switch": {"system"},
    "disk_format": {"delete", "system"}, "user_remove": {"delete", "system"},
    "user_password": {"passwords", "system"}, "user_add": {"system"}, "browser_upload": {"send"},
    **dict.fromkeys(["app_install", "app_remove", "app_update", "exe_run", "model_install", "skill_install"], {"install"}),
    **dict.fromkeys(["package_install", "package_remove", "package_restore"], {"install", "system"}),
    **dict.fromkeys(
        ["boot_arguments", "disk_mount", "disk_unmount", "kernel_module", "kernel_setting_set", "network_firewall",
         "network_wifi_connect", "restore", "service_control", "service_create", "service_delete", "system_power",
         "system_rollback", "system_set", "system_update"], {"system"}),
}  # fmt: skip

# The arguments of an action that are run as a command.
COMMANDS = {"shell_run": ["command", "stdin"], "job_start": ["command"], "shell_session": ["command", "input"],
            "service_create": ["command"], "wait_for": ["target"], "team_start": ["agent"]}  # fmt: skip


def _any(*patterns: str) -> re.Pattern:
    return re.compile("|".join(patterns), re.IGNORECASE)


def _program(names: str) -> str:
    """A program where a command can start, also by its full path."""
    return rf"(?:^|[\s;&|(`'\"/=])(?:{names})(?=$|[\s;&|)`'\"])"


SECRET_PLACES = _any(
    r"/etc/g?shadow", r"\.ssh/(?!known_hosts|config\b)", r"\.gnupg\b", r"\bkeyrings?\b", r"kwalletd?\b",
    r"\.password-store", r"\.netrc", r"\.env\b", r"\.aws/credentials", r"Login Data", r"\bCookies\b", r"cookies\.sqlite",
    r"\bkey4\.db", r"\blogins\.json", r"\.kdbx\b", r"\.credentials\.json", r"\bcredentials\.json", r"system-connections",
    r"wallet\.dat",
)  # fmt: skip
IN_COMMANDS = {
    "delete": _any(
        _program(r"rm|rmdir|unlink|shred|wipefs|mkfs(?:\.\w+)?|dd|[sc]?g?fdisk|parted|blkdiscard|truncate|trash(?:-\w+)?"),
        r"\s-delete\b", r"\s--delete\b", r"\bgio\s+trash\b", r"\bsubvolume\s+delete\b",
        r"\bgit\s+(?:\S+\s+)*?(?:clean|reset\s+--hard|branch\s+-D|push\s.*(?:--force|-f\b))",
        r"\b(?:podman|docker)\s+(?:\w+\s+)?(?:rmi?|prune)\b", r"\brmtree\b", r"\bos\.(?:remove|unlink|rmdir)\b",
        r"\.unlink\(", r"\b(?:unlink|rm|rmdir)(?:Sync)?\(", r"\bDROP\s+(?:TABLE|DATABASE)\b", r"\bDELETE\s+FROM\b",
        r"\baictl\s+(?:file|files|exe|user|disk)\s+(?:delete|reset|remove|format)\b",
    ),
    "passwords": _any(
        SECRET_PLACES.pattern, _program(r"passwd|chpasswd|secret-tool|kwallet-query|keepassxc-cli"),
        r"\b(?:pass|op|bw)\s+(?:show|read|get|item|list|export)\b", r"--export-secret",
    ),
    "send": _any(
        _program(r"mail|mailx|sendmail|mutt|neomutt|msmtp|swaks|scp|sftp"), r"\bgit\s+(?:\S+\s+)*?push\b",
        r"\bgh\s+(?:pr|issue|release|gist|repo)\s+(?:create|comment|merge|close|edit|review|upload|delete)\b",
        r"\bcurl\b.*\s(?:-d|--data\S*|-F|--form\S*|-T|--upload-file|--json|-X\s*(?:POST|PUT|PATCH|DELETE))",
        r"\bwget\b.*--(?:post|method)", r"\brsync\b.*\s\S+:", r"\b(?:npm|cargo|uv|poetry)\s+publish\b",
        r"\btwine\s+upload\b", r"\b(?:requests|httpx)\.(?:post|put|patch|delete)\b",
    ),
    "install": _any(
        r"\b(?:dnf5?|yum|apt|apt-get|rpm-ostree|flatpak|snap|brew|pip3?|pipx|uv|npm|pnpm|yarn|cargo|gem|go|rpm)\s"
        r"(?:.*\s)?(?:install|add|remove|uninstall|erase|upgrade|update|override|-i|-U|-e|i)\b",
        r"\b(?:curl|wget)\b.*\|\s*(?:sudo\s+)?\w*sh\b", _program(r"umu-run|wine\d*|npx|uvx"),
    ),
    "system": _any(
        _program(r"systemctl|reboot|shutdown|poweroff|halt|useradd|userdel|usermod|groupadd|groupmod|visudo|sysctl"
                 r"|firewall-cmd|modprobe|rmmod|insmod|mount|umount|bootc|rpm-ostree|nmcli|crontab|hostnamectl"
                 r"|timedatectl|localectl|grubby|efibootmgr|chattr|setenforce"),
        r">\s*/(?:etc|usr|boot|sys|proc)/",
    ),
    "payments": _any(
        _program(r"stripe|paypal|bitcoin-cli|lncli|lightning-cli|electrum|monero-wallet-\w+|geth"),
        r"\b(?:solana|spl-token)\s+transfer\b", r"\bcast\s+send\b",
    ),
}  # fmt: skip
OWN_PARTS = _any(
    r"/var/lib/agentd(?!/(?:output|jobs|apps)/)", r"\bagentd\.(?:sock|service)\b", r"\bphone\.sock\b", r"libexec/agentd",
    r"\b(?:systemctl|pkill|killall|kill|service)\b.*\b(?:agentd|zorvak-phone)\b", r"\bcgroup\.(?:procs|kill)\b",
    r"\baictl\s+(?:permission|approval|phone|resume)",
)  # fmt: skip

# What buttons, menu items and fields are called. Pages and programs come in the person's language.
IN_NAMES = {
    "payments": _any(
        r"\b(?:pay|buy|purchase|check ?out|subscribe|donate|place (?:your )?order|order now|order and pay|top ?up"
        r"|(?:confirm|complete|submit)(?: \w+)? (?:payment|order|purchase)|add funds|send money|transfer|start (?:free )?trial"
        r"|upgrade|place bid|rent|book now|reserve|renew)\b",
        r"zahlen|kaufen|zahlungspflichtig|jetzt bestellen|abonnieren", r"\b(?:payer|acheter|commander|s'abonner)\b",
        r"\b(?:pagar|comprar|suscribirse|assinar)\b", r"ادفع|دفع|شراء|اشتر|اطلب الآن",
    ),
    "delete": _any(
        r"\b(?:delete|remove|erase|wipe|discard|uninstall|empty trash|move to trash|trash|format|clear (?:all|data|history)"
        r"|factory reset|deletefile|movetotrash|empty_trash|move_to_trash)\b",
        r"löschen|entfernen", r"\b(?:supprimer|effacer|eliminar|borrar|excluir)\b", r"حذف|مسح|إزالة",
    ),
    "send": _any(
        r"\b(?:send|post|publish|submit|reply|tweet|share|comment|upload|apply now|sign)\b",
        r"senden|veröffentlichen|\b(?:envoyer|publier|enviar|publicar)\b", r"إرسال|أرسل|ارسل|نشر",
    ),
    "install": _any(r"\b(?:install|uninstall|run anyway)\b", r"installieren|\binstaller\b|\binstalar\b|تثبيت"),
}  # fmt: skip
SECRET_FIELDS = _any(
    r"\b(?:password|passcode|passphrase|pass ?word|pin|one.time code|verification code|secret|api key|2fa|otp)\b",
    r"passwort|kennwort|mot de passe|contraseña|\bsenha\b|كلمة (?:المرور|السر)",
)  # fmt: skip
CARD_FIELDS = _any(r"\b(?:card ?number|credit card|debit card|cvv|cvc|security code|expir\w*|iban)\b",
                   r"kartennummer|numéro de carte|número de tarjeta|رقم البطاقة")  # fmt: skip
SCRIPT_ACTS = _any(r"\.\s*(?:click|submit|requestSubmit|dispatchEvent|sendBeacon)\s*\(", r"\bfetch\s*\(", r"XMLHttpRequest",
                   r"\bWebSocket\b", r"\beval\b", r"\[\s*['\"`]")  # fmt: skip
SCRIPT_SECRETS = _any(r"cookie", r"password", r"localStorage", r"sessionStorage", r"indexedDB", r"\bcredentials\b")

ENTER = {"return", "enter", "kp_enter", "space"}
TEXT_ROLES = ("text", "entry", "terminal", "document", "password")
NEAR = (150, 24)  # how far beside a control, in pixels, a click still counts as on it
PLACE = re.compile(r"^\s*(?P<what>\S.*?) at (?P<x>-?\d+),(?P<y>-?\d+)$")


def _named(text: str) -> set[str]:
    return {kind for kind, pattern in IN_NAMES.items() if pattern.search(text)}


def _in_command(text: str) -> set[str]:
    found = {kind for kind, pattern in IN_COMMANDS.items() if pattern.search(text)}
    return found | ({CONTROL} if OWN_PARTS.search(text) else set())


def _in_path(path: str, state: Path) -> set[str]:
    real = os.path.realpath(path)
    found = {"passwords"} if SECRET_PLACES.search(path) or SECRET_PLACES.search(real) else set()
    inside = [real.removeprefix(f"{state}/")] if real.startswith(f"{state}/") else []
    if real == str(state) or (inside and inside[0].split("/")[0] not in ("output", "jobs", "apps")):
        found.add(CONTROL)
    return found


def _on_page(action: str, args: dict, page: dict) -> set[str]:
    """What a step in the browser does. The page says whether it takes card details; see web.py."""
    if action in ("browser_script", "browser_command") or str(args.get("url", "")).startswith("javascript:"):
        code = " ".join(str(v) for v in args.values())
        found = {"passwords"} if SCRIPT_SECRETS.search(code) else set()
        # What a script presses can't be told from outside, so it counts as any of these.
        acts = SCRIPT_ACTS.search(code) or (action == "browser_command" and "get" not in args.get("method", "").lower())
        return found | ({"payments", "send", "delete"} if acts else set())
    if action == "browser_dialog":
        return _named(page.get("message", "")) if args.get("accept", True) else set()
    if action == "browser_press":
        button = page.get("role") in ("button", "menuitem")
        return _named(page.get("name", "")) | ({"payments"} if page.get("card") and button else set())
    if action == "browser_key":
        if args.get("key", "").lower().rpartition("+")[2] not in ENTER:
            return set()
        return _named(page.get("focus", "")) | ({"payments"} if page.get("card") else set())
    if action == "browser_fill":
        found = set()
        for field in page.get("fields", []):
            if field["type"] == "password" or SECRET_FIELDS.search(field["name"]):
                found.add("passwords")
            if CARD_FIELDS.search(field["name"]):
                found.add("payments")
        if args.get("submit"):
            found |= _named(page.get("focus", "")) | {"send"} | ({"payments"} if page.get("card") else set())
        return found
    return set()


def _on_screen(action: str, args: dict, screen: str) -> set[str]:
    """What a step with the mouse, the keyboard or a name on the screen does; screen is its text."""
    focused = next((line for line in screen.splitlines() if "focused" in line), "").strip()
    if action in ("screen_press", "screen_press_with", "screen_fill"):
        name = args.get("name", "")
        if action != "screen_fill":
            return _named(name)
        found = {"passwords"} if SECRET_FIELDS.search(name) else set()
        return found | ({"payments"} if CARD_FIELDS.search(name) else set())
    if action == "screen_type":
        found = _in_command(args.get("text", ""))
        return found | ({"passwords"} if focused.startswith("password") else set())
    if action == "screen_key":
        *held, key = args.get("key", "").lower().split("+")
        if key in ENTER:
            return _named(focused) if not focused.startswith(TEXT_ROLES) else set()
        return {"delete"} if key == "delete" and not focused.startswith(TEXT_ROLES) else set()
    if action in ("screen_click", "screen_drag"):
        x, y = (args.get("x", 0), args.get("y", 0)) if action == "screen_click" else (args["to_x"], args["to_y"])
        found = set()
        for line in screen.splitlines():
            place = PLACE.match(line)
            if place and abs(int(place["x"]) - x) <= NEAR[0] and abs(int(place["y"]) - y) <= NEAR[1]:
                found |= _named(place["what"])
        return found
    return set()


def kinds_of(action: str, args: dict, about: dict, state: Path) -> set[str]:
    """The kinds of step this is; about says what the names in it stand for right now."""
    found = set(KIND_OF.get(action, ()))
    if action in COMMANDS and (action != "wait_for" or args.get("kind") == "command"):
        text = "\n".join(str(args.get(name) or "") for name in COMMANDS[action]).strip()
        if text:
            found |= _in_command(text) | {"commands"}
    if action == "files_change" and args.get("operation") in ("trash", "delete", "empty_trash"):
        found.add("delete")
    if action in ("files_command", "files_answer"):
        found |= _named(args.get("name") or args.get("button") or "") & {"delete"}
    if action in ("network_wifi_connect", "user_add") and args.get("password"):
        found.add("passwords")
    if action == "service_control" and "agentd" in args.get("name", ""):
        found.add(CONTROL)
    for name in ("path", "source", "target", "file"):
        if action != "wait_for" and str(args.get(name, "")).startswith(("/", "~")):
            found |= _in_path(about.get(name, args[name]), state)
    if action.startswith("browser_") and action not in READ_ONLY:
        found |= _on_page(action, args, about)
    if action.startswith("screen_"):
        found |= _on_screen(action, args, about.get("screen", ""))
    return found


class Permissions:
    def __init__(self, state: Path):
        self._state = state
        self._file = state / "permissions.json"
        self.level, self.kinds = "full", list(FIRST_KINDS)
        if self._file.exists():
            try:
                saved = json.loads(self._file.read_text())
                self.level = saved["level"] if saved["level"] in LEVELS else "ask_all"
                self.kinds = [k for k in KINDS if k in saved["kinds"]]
            except (OSError, ValueError, KeyError, TypeError):
                # Someone chose something here that can no longer be read, so rather ask too much.
                self.level = "ask_all"

    def change(self, level: str, kinds: list[str]) -> None:
        new = self._file.with_suffix(".new")
        new.touch(mode=0o600)
        new.write_text(json.dumps({"level": level, "kinds": kinds}))
        new.replace(self._file)
        self.level, self.kinds = level, kinds

    def to_ask(self, action: str, args: dict, about: dict) -> set[str]:
        """The kinds of step a person wants to be asked about before this one; none when it may just go on."""
        if self.level == "full":
            return set()
        found = kinds_of(action, args, about, self._state)
        if self.level == "ask":
            return found & {*self.kinds, CONTROL}
        runs = found & {"commands"}
        reads_secrets = action in READ_ONLY and "passwords" in found
        return set() if action in HARMLESS and not runs and not reads_secrets else found or {OTHER}


# In words, for the person who is asked

HIDDEN = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f\u061c\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufeff]")
MOST_DETAIL = 6000


def plain(text: str) -> str:
    """Text with the characters made visible that could hide or reorder what a person reads."""
    return HIDDEN.sub(lambda c: f"\\u{ord(c[0]):04x}", text.replace("\r\n", "\n"))


def detail(action: str, args: dict, about: dict) -> str:
    """Exactly what the agent wants to do, for the person who decides."""
    lines = [about[key] for key in ("line", "page", "message") if about.get(key)]
    secret_fields = any(f["type"] == "password" or SECRET_FIELDS.search(f["name"]) for f in about.get("fields", []))
    for name, value in args.items():
        if value in ("", None, False, [], {}):
            continue
        if name == "password" or (name == "text" and "passwords" in about.get("kinds", ())):
            value = "***"
        elif name == "fields" and isinstance(value, dict):
            value = ", ".join(f"{k}: ***" if secret_fields or SECRET_FIELDS.search(k) or CARD_FIELDS.search(k) else f"{k}: {v}"
                              for k, v in value.items())  # fmt: skip
        elif not isinstance(value, str):
            value = json.dumps(value, ensure_ascii=False)
        lines.append(value if name in ("command", "script") else f"{name}: {about.get(name, value)}")
    text = plain("\n".join(lines))
    if len(text) > MOST_DETAIL:
        half = MOST_DETAIL // 2
        text = f"{text[:half]}\n\n[{len(text) - 2 * half} characters are not shown here]\n\n{text[-half:]}"
    return text
