"""Where skills made by others come from: the open list in the ZorvakOS repository, a file, or a web address.

The list is a plain file next to the skills themselves, so there is no service
behind it, and nobody hears who installs what. A copy comes with the system.
"""

import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from .base import ActionError
from .skill_files import MOST_BYTES, Skill, parse, read_archive, read_folder

STORE = os.environ.get("AGENTD_SKILL_STORE", "https://raw.githubusercontent.com/H3xada/ZorvakOS/main/skills/")
BUILT_IN = os.environ.get("AGENTD_SKILL_BUILT_IN", "file:///usr/share/zorvakos/skills/")
FRESH = 3600  # seconds that the list is used without looking for a newer one
MOST_ARCHIVE = 60_000_000


def _get(address: str, limit: int, timeout: float = 20) -> bytes:
    try:
        with urllib.request.urlopen(address, timeout=timeout) as answer:
            if not answer.url.startswith(("https://", "file://")) and not address.startswith("http://127.0.0.1"):
                raise ActionError(f"{address} leads to an address that is not protected")
            data = answer.read(limit + 1)
    except (OSError, ValueError) as error:
        raise ActionError(f"{address} cannot be read: {error}") from None
    if len(data) > limit:
        raise ActionError(f"{address} is too large")
    return data


class SkillStore:
    def __init__(self, folder: Path):
        self._kept = folder / "skill-list.json"
        self._list: dict[str, dict] = {}
        self._base = ""
        self._read_at = 0.0

    def list(self) -> dict[str, dict]:
        """The skills of the store by name: the newest list, else the last one that was read, else the built-in one."""
        if self._list and time.monotonic() - self._read_at < FRESH:
            return self._list
        for base, read in (
            (STORE, lambda: _get(STORE + "index.json", MOST_BYTES)),
            (STORE, self._kept.read_bytes),
            (BUILT_IN, lambda: _get(BUILT_IN + "index.json", MOST_BYTES)),
        ):
            try:
                data = read()
                found = {s["name"]: s for s in json.loads(data)["skills"]}
            except (ActionError, OSError, ValueError, KeyError, TypeError):
                continue
            if base == STORE:
                self._kept.write_bytes(data)
            self._list, self._base, self._read_at = found, base, time.monotonic()
            return found
        raise ActionError("The list of skills cannot be read; is this computer online?")

    def get(self, name: str) -> Skill:
        entry = self.list()[name]
        files = {f: _get(f"{self._base}{name}/{urllib.parse.quote(f)}", MOST_BYTES) for f in entry["files"]}
        skill = parse(files)
        if skill.name != name or skill.digest != entry["digest"]:
            # Someone changed the files a moment ago, or on the way here.
            self._read_at = 0.0
            raise ActionError(f"The files of {name} are not the ones on the list. Try again in a minute")
        return skill


def fetch(source: str) -> Skill:
    """A skill from an address: a .skill or .zip file, or a folder on GitHub."""
    found = re.fullmatch(r"https://github\.com/([\w.-]+)/([\w.-]+?)(?:\.git)?/?(?:(?:tree|blob)/([^/]+)/?(.*))?", source)
    if found:
        owner, repo, branch, folder = found.groups()
        folder = re.sub(r"/?SKILL\.md$", "", folder or "")
        address = f"https://codeload.github.com/{owner}/{repo}/zip/{branch or 'HEAD'}"
        return read_archive(_get(address, MOST_ARCHIVE, 60), folder)
    if not source.startswith("https://"):
        raise ActionError("A skill's address starts with https://")
    return read_archive(_get(source, MOST_ARCHIVE, 60))


def read_path(path: Path) -> Skill:
    if path.is_dir():
        return read_folder(path)
    if path.name == "SKILL.md":
        return read_folder(path.parent)
    if path.stat().st_size > MOST_ARCHIVE:
        raise ActionError(f"{path} is too large")
    return read_archive(path.read_bytes())
