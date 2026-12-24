"""The list of programs the store offers: Linux ones from Flathub, Windows ones from winget.

Flathub describes its programs in one file that flatpak keeps on this computer.
winget is the open list of Windows programs that Microsoft hosts and anyone adds
to (github.com/microsoft/winget-pkgs). Both go into one small database, so a
search needs neither the network nor much memory. Windows ids start with
"windows:". Making the list takes a process of its own, which gives its memory
back when it is done.
"""

import gzip
import hashlib
import io
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ElementTree
import zipfile
import zlib
from pathlib import Path

import yaml

from .base import ActionError

APPSTREAM = Path("/var/lib/flatpak/appstream/flathub/x86_64/active")
WINGET = os.environ.get("ZORVAK_WINGET", "https://cdn.winget.microsoft.com/cache")
WINDOWS = "windows:"
DAY = 24 * 3600
FLATHUB = "https://dl.flathub.org/repo/flathub.flatpakrepo"
CATEGORIES = {"AudioVideo": "Music and video", "Development": "Programming", "Education": "Learning", "Game": "Games",
              "Graphics": "Pictures and design", "Network": "Internet", "Office": "Office", "Science": "Science",
              "System": "System", "Utility": "Tools"}  # fmt: skip
# Where to start, because neither list says what most people look for.
PICKS = [
    "org.mozilla.firefox", "org.libreoffice.LibreOffice", "org.videolan.VLC", "com.spotify.Client",
    "com.discordapp.Discord", "org.telegram.desktop", "org.gimp.GIMP", "org.kde.krita", "org.inkscape.Inkscape",
    "org.blender.Blender", "com.obsproject.Studio", "org.kde.kdenlive", "org.audacityteam.Audacity",
    "com.visualstudio.code", "md.obsidian.Obsidian", "org.mozilla.thunderbird_esr", "org.qbittorrent.qBittorrent",
    "com.bitwarden.desktop", "org.godotengine.Godot", "com.heroicgameslauncher.hgl", "org.prismlauncher.PrismLauncher",
    "windows:Notepad++.Notepad++", "windows:7zip.7zip", "windows:IrfanSkiljan.IrfanView",
    "windows:SumatraPDF.SumatraPDF", "windows:PeterPawlowski.foobar2000", "windows:WinSCP.WinSCP",
    "windows:HeidiSQL.HeidiSQL", "windows:PuTTY.PuTTY", "windows:RARLab.WinRAR", "windows:AIMP.AIMP",
]  # fmt: skip
TABLES = """
CREATE TABLE apps (id TEXT PRIMARY KEY, name TEXT, summary TEXT, words TEXT, icon TEXT, categories TEXT, more TEXT,
                   known_as TEXT);
CREATE VIRTUAL TABLE search USING fts5(name, id, words, summary, content='apps', prefix='2 3');
"""


def fetch(url: str, limit: int = 200_000_000) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "ZorvakOS-store"})
    try:
        with urllib.request.urlopen(request, timeout=60) as answer:
            data = answer.read(limit + 1)
    except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
        raise ActionError(f"{url} did not answer: {getattr(error, 'reason', error)}") from None
    if len(data) > limit:
        raise ActionError(f"{url} is too large")
    return data


# Reading the two lists


def flathub_apps(folder: Path):
    """Each program in Flathub's own description file, as a row for the database."""
    lang = "{http://www.w3.org/XML/1998/namespace}lang"
    with gzip.open(folder / "appstream.xml.gz") as file:
        for _, part in ElementTree.iterparse(file):
            if part.tag != "component":
                continue
            row = _flathub_app(part, folder, lang)
            part.clear()
            if row:
                yield (*row, known_as(row[1], row[0]))


def known_as(name: str, app_id: str, moniker: str = "") -> str:
    """The short names someone would type to get exactly this program, such as 7zip for 7-Zip."""
    names = {plain(name), plain(app_id.rpartition(".")[2]), plain(moniker)}
    return f" {' '.join(sorted(names - {''}))} "


def plain(text: str) -> str:
    return re.sub(r"[^\w+#]", "", text.lower())


def _flathub_app(part: ElementTree.Element, folder: Path, lang: str) -> tuple | None:
    bundle = part.findtext("bundle", "").split("/")
    if part.get("type") not in ("desktop-application", "desktop", "console-application") or bundle[0] != "app":
        return None
    app_id = bundle[1]

    def text(tag: str) -> str:
        return next((" ".join((e.text or "").split()) for e in part.findall(tag) if lang not in e.attrib), "")

    lines = []
    for description in part.findall("description"):
        if lang not in description.attrib:
            for block in description:
                items = [block] if block.tag == "p" else list(block)
                lines += [("" if block.tag == "p" else "- ") + " ".join("".join(i.itertext()).split())
                          for i in items if lang not in i.attrib]  # fmt: skip
    icons = [folder / "icons/flatpak" / size / f"{app_id}.png" for size in ("128x128", "64x64")]
    pictures = [i.text for s in part.iter("screenshot") for i in list(s.iter("image"))[:1] if i.text]
    release = part.find("releases/release")
    values = {v.get("key"): v.text for v in part.iter("value")}
    more = {
        "description": "\n".join(lines), "publisher": text("developer/name") or text("developer_name"),
        "license": text("project_license"), "version": release.get("version", "") if release is not None else "",
        "homepage": next((u.text for u in part.findall("url") if u.get("type") == "homepage"), ""),
        "verified": values.get("flathub::verification::verified") == "true", "pictures": pictures[:4],
    }  # fmt: skip
    categories = " ".join(c.text or "" for c in part.findall("categories/category"))
    words = " ".join(k.text or "" for k in part.findall("keywords/keyword") if lang not in k.attrib)
    return (app_id, text("name"), text("summary"), words, str(next((i for i in icons if i.exists()), "")),
            categories, json.dumps(more))  # fmt: skip


def winget_apps(archive: bytes, scratch: Path):
    """Each program in winget's index, which is a database inside a package."""
    index = scratch.with_suffix(".winget")
    try:
        index.write_bytes(zipfile.ZipFile(io.BytesIO(archive)).read("Public/index.db"))
        with sqlite3.connect(f"file:{index}?mode=ro", uri=True) as database:
            tags = dict(database.execute(
                "SELECT m.package, group_concat(t.tag, ' ') FROM tags2_map m JOIN tags2 t ON t.rowid = m.tag GROUP BY 1"
            ))  # fmt: skip
            rows = database.execute("SELECT rowid, id, name, moniker, latest_version, hash FROM packages")
            for number, app_id, name, moniker, version, digest in rows:
                more = {"version": version, "hash": bytes(digest).hex()}
                words = f"{moniker or ''} {tags.get(number, '')}".strip()
                yield WINDOWS + app_id, name, "", words, "", "", json.dumps(more), known_as(name, app_id, moniker or "")
        database.close()
    finally:
        index.unlink(missing_ok=True)


def unpack(data: bytes) -> bytes:
    """Undo the compression of Windows, in which each part of 32 KB builds on the ones before."""
    out, place = b"", data.find(b"\0\0CK")
    if place < 0:
        raise ActionError("winget answered with something unknown")
    while place >= 0:
        part = zlib.decompressobj(-15, zdict=out[-32768:])
        out += part.decompress(data[place + 4 :])
        place = data.find(b"\0\0CK", len(data) - len(part.unused_data))
    return out


# The database


class Catalog:
    def __init__(self, folder: Path):
        self.folder = folder
        self.file = folder / "apps.db"

    def _age(self) -> float:
        return time.time() - self.file.stat().st_mtime if self.file.exists() else float("inf")

    def ready(self, fresh: bool = False) -> None:
        """Make the list when there is none, and a new one in the background when it is over a day old."""
        self.folder.mkdir(exist_ok=True, mode=0o700)
        command = [sys.executable, "-m", "agentd.catalog", str(self.file)]
        if self.file.exists() and not fresh:
            if self._age() > DAY:
                self._refresh_later(command)
            return
        result = subprocess.run(command, capture_output=True, text=True)
        if result.returncode != 0:
            raise ActionError(result.stderr.strip().splitlines()[-1] if result.stderr.strip() else "No list of programs")

    def _refresh_later(self, command: list[str]) -> None:
        tried = self.folder / "tried"
        if not tried.exists() or time.time() - tried.stat().st_mtime > 3600:
            tried.touch()
            subprocess.Popen(["nice", *command], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)  # fmt: skip

    def _ask(self, query: str, *values: object) -> list[dict]:
        database = sqlite3.connect(f"file:{self.file}?mode=ro", uri=True)
        try:
            database.row_factory = sqlite3.Row
            return [dict(row) for row in database.execute(query, values)]
        finally:
            database.close()

    def get(self, app_id: str) -> dict | None:
        found = self._ask("SELECT * FROM apps WHERE id = ? COLLATE NOCASE", app_id)
        return {**found[0], **json.loads(found[0]["more"])} if found else None

    def search(self, words: str, category: str = "", source: str = "any", count: int = 20) -> list[dict]:
        columns = "a.id, a.name, a.summary, a.words, a.icon"
        limits, values = "", []
        if source != "any":
            limits += f" AND a.id {'LIKE' if source == 'windows' else 'NOT LIKE'} '{WINDOWS}%'"
        if category:
            limits += " AND ' ' || a.categories || ' ' LIKE ?"
            values.append(f"% {category} %")
        terms = re.findall(r"\w+", words)
        if terms:
            match = f"({' '.join(f'"{term}"*' for term in terms)}) OR \"{plain(words)}\"*"
            # What is known by exactly this name comes first, the Linux one before the one for Windows, and
            # short ids before long ones, which are mostly beta versions and translations.
            order = f"""(a.known_as LIKE ?) DESC, bm25(search, 10, 4, 3, 1) + length(a.id) / 10.0
                        - 5 * (a.id NOT LIKE '{WINDOWS}%')"""
            order += f" - 5 * (a.id IN ({','.join(repr(p) for p in PICKS)}))"
            query = f"""SELECT {columns} FROM search JOIN apps a ON a.rowid = search.rowid
                        WHERE search MATCH ? {limits} ORDER BY {order} LIMIT ?"""
            return self._ask(query, match, *values, f"% {plain(words)} %", count)
        if category:
            return self._ask(f"""SELECT {columns} FROM apps a WHERE 1 {limits}
                                 ORDER BY json_extract(a.more, '$.verified') DESC, lower(a.name) LIMIT ?""",
                             *values, count)  # fmt: skip
        marks = ",".join("?" * len(PICKS))
        found = self._ask(f"SELECT {columns} FROM apps a WHERE a.id IN ({marks}) {limits}", *PICKS)
        return sorted(found, key=lambda row: PICKS.index(row["id"]))[:count]

    def manifest(self, app: dict) -> dict:
        """What winget knows about the newest version of a Windows program, with where its installer is."""
        name = urllib.request.quote(app["id"].removeprefix(WINDOWS), safe="+")
        kept = self.folder / f"{app['hash'][:16]}.yaml"
        if not kept.exists():
            versions = yaml.load(unpack(fetch(f"{WINGET}/packages/{name}/{app['hash'][:8]}/versionData.mszyml")), LOADER)
            newest = versions["vD"][0]
            text = fetch(f"{WINGET}/{urllib.request.quote(newest['rP'], safe='/+')}")
            if hashlib.sha256(text).hexdigest() != str(newest["s256H"]).lower():
                raise ActionError(f"What winget says about {app['name']} is damaged")
            kept.write_bytes(text)
        return yaml.load(kept.read_bytes(), LOADER)


class LOADER(yaml.SafeLoader):
    """Keeps versions and hashes as written; YAML would read 1.10 as a number and lose the zero."""


LOADER.yaml_implicit_resolvers = {
    first: [(tag, pattern) for tag, pattern in rules if tag in ("tag:yaml.org,2002:null", "tag:yaml.org,2002:bool")]
    for first, rules in yaml.SafeLoader.yaml_implicit_resolvers.items()
}


def add_flathub() -> None:
    """flatpak's own --if-not-exists asks the network even when Flathub is there, so look first."""
    known = subprocess.run(["flatpak", "remotes", "--system", "--columns=name"], capture_output=True, text=True)
    if "flathub" not in known.stdout.split():
        done = subprocess.run(["flatpak", "remote-add", "--system", "--if-not-exists", "flathub", FLATHUB],
                              capture_output=True, text=True)  # fmt: skip
        if done.returncode:
            raise ActionError(f"Flathub could not be added: {done.stderr.strip()}")


def make(file: Path) -> list[str]:
    """Make the database anew. A list that cannot be had now stays as it was."""
    problems = []
    new = file.with_suffix(f".{os.getpid()}")
    new.unlink(missing_ok=True)
    database = sqlite3.connect(new)
    database.executescript(TABLES)

    def add(rows) -> int:
        return database.executemany("INSERT OR IGNORE INTO apps VALUES (?, ?, ?, ?, ?, ?, ?, ?)", rows).rowcount

    def old(windows: bool) -> list[tuple]:
        if not file.exists():
            return []
        before = sqlite3.connect(f"file:{file}?mode=ro", uri=True)
        is_windows = "LIKE" if windows else "NOT LIKE"
        rows = before.execute(f"SELECT * FROM apps WHERE id {is_windows} '{WINDOWS}%'").fetchall()
        before.close()
        return rows

    def linux() -> None:
        add_flathub()
        done = subprocess.run(["flatpak", "update", "--system", "--appstream", "flathub"], capture_output=True, text=True)
        if not (APPSTREAM / "appstream.xml.gz").exists():
            raise ActionError(f"Flathub did not answer: {done.stderr.strip()}")
        add(flathub_apps(APPSTREAM))

    def windows() -> None:
        add(winget_apps(fetch(f"{WINGET}/source2.msix"), new))

    for is_windows, read in ((False, linux), (True, windows)):
        try:
            read()
        except (ActionError, OSError, ValueError, KeyError, ElementTree.ParseError, zipfile.BadZipFile,
                sqlite3.Error) as error:  # fmt: skip
            problems.append(str(error))
            if not add(old(is_windows)):
                print(error, file=sys.stderr)
    count = database.execute("SELECT count(*) FROM apps").fetchone()[0]
    database.execute("INSERT INTO search(search) VALUES ('rebuild')")
    database.commit()
    database.close()
    if count:
        if problems:
            os.utime(new, (0, 0))  # counts as old, so the next look tries again
        new.replace(file)
    else:
        new.unlink()
    for other in file.parent.glob("*.yaml"):
        other.unlink()
    return problems if not count else []


if __name__ == "__main__":
    failed = make(Path(sys.argv[1]))
    if failed:
        print("; ".join(failed), file=sys.stderr)
    sys.exit(bool(failed))
