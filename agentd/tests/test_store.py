"""The store, with a small list of programs and stand-ins for flatpak and umu-run.

AGENTD_TEST_NETWORK=1 also reads the real lists.
"""

import gzip
import hashlib
import http.server
import io
import os
import sqlite3
import struct
import sys
import threading
import zipfile
import zlib

import pytest
import yaml

from agentd import catalog, store
from agentd import actions as all_of_them
from agentd.client import AgentdError
from agentd.desktop import Desktop
from agentd.windows_apps import choose_installer, linux_path, quiet_switches, read_shortcut, split_windows

USER = "root" if os.getuid() == 0 else __import__("getpass").getuser()
FLATHUB = """<components><component type="desktop-application"><id>org.example.Paint</id><name>Paint</name>
<name xml:lang="de">Malen</name><summary>Draw things</summary><description><p>Draws <em>anything</em>.</p>
<ul><li>Lines</li></ul></description><categories><category>Graphics</category></categories>
<project_license>MIT</project_license><bundle type="flatpak">app/org.example.Paint/x86_64/stable</bundle></component>
<component type="runtime"><id>org.example.Base</id><name>Base</name>
<bundle type="flatpak">runtime/org.example.Base/x86_64/1</bundle></component></components>"""
FLATPAK = """#!/bin/sh
case "$1" in
  list) cat "$STATE" 2> /dev/null || :;;
  install) echo 'Installing 1/2…  ████ 50%  1 MB/s'; for id; do :; done
           [ "$id" != org.example.Broken ] || { echo 'error: no such ref'; exit 1; }; echo "$id\tPaint\t1.0" >> "$STATE";;
  uninstall) for id; do :; done; grep -v "^$id" "$STATE" > "$STATE.new" || :; mv "$STATE.new" "$STATE";;
esac"""
# Makes a Windows folder, and "installs" by copying itself and leaving a shortcut in the Start menu.
UMU = """#!{python}
import os, pathlib, sys
sys.path.insert(0, {tests!r})
from test_store import shortcut
drive = pathlib.Path(os.environ["WINEPREFIX"], "drive_c")
(drive / "windows").mkdir(parents=True, exist_ok=True)
if sys.argv[1:] != ["wineboot"]:
    if "/S" not in sys.argv: sys.exit("it asked a question")
    program = drive / "Program Files/Tool/Tool.exe"; program.parent.mkdir(parents=True); program.write_text("MZ")
    menu = drive / "ProgramData/Microsoft/Windows/Start Menu/Programs"; menu.mkdir(parents=True)
    (menu / "My Tool.lnk").write_bytes(shortcut("C:\\\\program files\\\\TOOL\\\\tool.exe", "-x \\"a b\\""))
    (menu / "Uninstall.lnk").write_bytes(shortcut("C:\\\\Program Files\\\\Tool\\\\Tool.exe", ""))
"""


def shortcut(target: str, arguments: str) -> bytes:
    name = target.encode() + b"\0"
    info = struct.pack("<7I", 28 + len(name) + 1, 28, 1, 0, 28, 0, 28 + len(name)) + name + b"\0"
    passed = struct.pack("<H", len(arguments)) + arguments.encode("utf-16-le")
    return struct.pack("<I16sI", 76, b"", 2 | 32 | 128) + bytes(52) + info + passed


def packed(text: bytes) -> bytes:
    """The compression of Windows: parts of 32 KB, each building on the one before."""
    out, before = b"\x0a\x51\xe5\xc0" + bytes(20), b""
    for start in range(0, len(text), 32768):
        part = text[start : start + 32768]
        work = zlib.compressobj(9, zlib.DEFLATED, -15, zdict=before) if before else zlib.compressobj(9, zlib.DEFLATED, -15)
        data = work.compress(part) + work.flush()
        out, before = out + struct.pack("<H", len(data) + 2) + b"\0\0CK" + data, part
    return out


@pytest.fixture
def winget(monkeypatch, tmp_path):
    """A server like Microsoft's with one program on it."""
    files: dict[str, bytes] = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            body = files.get(self.path)
            self.send_response(200 if body is not None else 404)
            self.send_header("Content-Length", str(len(body or b"")))
            self.end_headers()
            self.wfile.write(body or b"")

        def log_message(self, *_):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    address = f"http://127.0.0.1:{server.server_port}"
    files["/tool.exe"] = b"MZ installer"
    manifest = {
        "PackageIdentifier": "Maker.Tool", "PackageVersion": "1.10", "PackageName": "Tool", "Publisher": "Maker",
        "ShortDescription": "A tool", "Description": "long " * 20_000, "InstallerType": "nullsoft",
        "Installers": [
            {"Architecture": "arm64", "InstallerUrl": f"{address}/none", "InstallerSha256": "0"},
            {"Architecture": "x64", "InstallerUrl": f"{address}/tool.exe",
             "InstallerSha256": hashlib.sha256(files["/tool.exe"]).hexdigest().upper()},
        ],
    }  # fmt: skip

    def publish(version: str = "1.10") -> None:
        manifest["PackageVersion"] = version
        text = yaml.safe_dump(manifest).encode()
        digest = hashlib.sha256(text).digest()
        index = tmp_path / f"index-{version}.db"
        with sqlite3.connect(index) as database:
            database.executescript("""
                CREATE TABLE packages (id TEXT, name TEXT, moniker TEXT, latest_version TEXT, hash BLOB);
                CREATE TABLE tags2 (tag TEXT); CREATE TABLE tags2_map (tag INT, package INT);
                INSERT INTO tags2 VALUES ('hammer'); INSERT INTO tags2_map VALUES (1, 1);""")
            database.execute("INSERT INTO packages VALUES ('Maker.Tool', 'Tool', 'mtool', ?, ?)", (version, digest))
            database.execute("INSERT INTO packages VALUES ('Other.Paint', 'Paint', NULL, '1', ?)", (digest,))
        database.close()
        bundle = io.BytesIO()
        with zipfile.ZipFile(bundle, "w") as archive:
            archive.write(index, "Public/index.db")
        files["/source2.msix"] = bundle.getvalue()
        versions = {"sV": "1.0", "vD": [{"v": version, "rP": "manifests/m.yaml", "s256H": digest.hex()}]}
        files[f"/packages/Maker.Tool/{digest.hex()[:8]}/versionData.mszyml"] = packed(yaml.safe_dump(versions).encode())
        files["/manifests/m.yaml"] = text

    publish()
    monkeypatch.setenv("ZORVAK_WINGET", address)
    monkeypatch.setattr(catalog, "WINGET", address)
    yield files, publish
    server.shutdown()


@pytest.fixture
def shop(tmp_path, monkeypatch, winget, server):
    tools, person, described = tmp_path / "bin", tmp_path / "person", tmp_path / "appstream"
    for new in (tools, person, described):
        new.mkdir()
    (tools / "flatpak").write_text(FLATPAK)
    (tools / "umu-run").write_text(UMU.format(python=sys.executable, tests=os.path.dirname(__file__)))
    for tool in tools.iterdir():
        tool.chmod(0o755)
    (described / "appstream.xml.gz").write_bytes(gzip.compress(FLATHUB.encode()))
    monkeypatch.setenv("PATH", f"{tools}:{os.environ['PATH']}")
    monkeypatch.setenv("STATE", str(tmp_path / "installed"))
    env = {"PATH": f"{tools}:/usr/bin:/bin"}
    for module in (store, all_of_them):
        monkeypatch.setattr(module, "find_desktop", lambda: Desktop(USER, person, env))

    # The list is made in this process, where the stand-ins are.
    def ready(self, fresh=False):
        self.folder.mkdir(exist_ok=True)
        if fresh or not self.file.exists():
            monkeypatch.setattr(catalog, "APPSTREAM", described)
            assert catalog.make(self.file) == []

    monkeypatch.setattr(catalog.Catalog, "ready", ready)
    return person


def ids(found):
    return [app["id"] for app in found]


def test_search(shop, call):
    assert ids(call("app_search", query="paint")) == ["org.example.Paint", "windows:Other.Paint"]
    assert ids(call("app_search", query="paint", source="windows")) == ["windows:Other.Paint"]
    assert ids(call("app_search", query="m-tool")) == ids(call("app_search", query="hammer")) == ["windows:Maker.Tool"]
    assert ids(call("app_search", query="", category="Graphics")) == ["org.example.Paint"]
    assert call("app_search", query='"; DROP -- *') == []
    linux = call("app_details", app_id="org.example.Paint")
    assert linux["name"] == "Paint" and linux["description"] == "Draws anything.\n- Lines"
    windows = call("app_details", app_id="Maker.Tool")
    assert windows["version"] == "1.10" and windows["publisher"] == "Maker" and not windows["asks_questions"]


def test_linux_programs(shop, call):
    call("app_install", app_id="org.example.Paint")
    assert call("app_list")[0]["id"] == "org.example.Paint"
    assert call("app_search", query="paint")[0]["installed"] is True
    call("undo")
    assert call("app_list") == [] and call("app_progress") == {}
    with pytest.raises(AgentdError, match="no such ref"):
        call("app_install", app_id="org.example.Broken")


def test_windows_programs(shop, call, winget):
    files, publish = winget
    assert call("app_install", app_id="windows:Maker.Tool") == "Installed windows:Maker.Tool: My Tool"
    [app] = call("app_list")
    entry = open(app["menu"]).read()
    assert "Name=My Tool" in entry and 'Tool.exe" "-x" "a b"' in entry and app["update"] == ""
    prefix = shop / ".local/share/agentd/prefixes/store-Maker-Tool"
    assert prefix.is_dir() and "already" in call("app_install", app_id="windows:Maker.Tool")

    call("app_remove", app_id="windows:Maker.Tool")
    assert not prefix.exists() and not os.path.exists(app["menu"])
    call("undo")
    assert prefix.is_dir() and os.path.exists(app["menu"]) and len(call("app_list")) == 1
    call("undo")
    assert not prefix.exists() and call("app_list") == []


def test_a_changed_download_is_not_opened(shop, call, winget):
    winget[0]["/tool.exe"] = b"MZ something else"
    with pytest.raises(AgentdError, match="not the file that winget lists"):
        call("app_install", app_id="windows:Maker.Tool")
    assert list((shop / ".local/share/agentd/prefixes").iterdir()) == []


def test_an_update_is_seen(shop, call, server, winget):
    call("app_install", app_id="windows:Maker.Tool")
    winget[1]("1.11")
    server.service.actions._catalog.ready(fresh=True)
    assert call("app_list")[0]["update"] == "1.11"


def test_choosing_an_installer():
    manifest = {"InstallerSwitches": {"Custom": "/b"}, "Installers": [
        {"Architecture": "x86", "InstallerType": "inno"}, {"Architecture": "x64", "InstallerType": "msix"},
        {"Architecture": "x64", "InstallerType": "exe", "InstallerSwitches": {"Silent": '/q /d="C:\\a b"'}},
        {"Architecture": "x64", "InstallerType": "zip", "NestedInstallerType": "font"}]}  # fmt: skip
    best = choose_installer(manifest)
    assert best["InstallerType"] == "exe" and quiet_switches(best, "exe") == ["/q", "/d=C:\\a b", "/b"]
    assert quiet_switches({"InstallerSwitches": {}}, "exe") is None
    with pytest.raises(RuntimeError, match="no installer"):
        choose_installer({"Installers": [{"Architecture": "arm64", "InstallerType": "exe"}]})


def test_shortcuts_and_paths(tmp_path):
    assert read_shortcut(shortcut("C:\\A\\b.exe", "-x")) == ("C:\\A\\b.exe", "-x")
    assert read_shortcut(b"nonsense") == ("", "")
    (tmp_path / "drive_c/Program Files").mkdir(parents=True)
    assert linux_path(tmp_path, "c:\\program files").name == "Program Files"
    assert linux_path(tmp_path, "C:\\..\\..\\etc") is None and linux_path(tmp_path, "D:\\a") is None
    assert split_windows('/a "b c" d="e f"') == ["/a", "b c", "d=e f"]


@pytest.mark.skipif("AGENTD_TEST_NETWORK" not in os.environ, reason="needs AGENTD_TEST_NETWORK")
def test_the_real_lists(tmp_path):
    real = catalog.Catalog(tmp_path / "catalog")
    real.ready()
    assert real.search("firefox")[0]["id"] == "org.mozilla.firefox"
    assert real.search("7zip")[0]["id"] == "windows:7zip.7zip"
    missing = set(catalog.PICKS) - {row["id"] for row in real.search("", count=100)}
    assert not missing
    for app_id in catalog.PICKS:
        if app_id.startswith(catalog.WINDOWS):
            manifest = real.manifest(real.get(app_id))
            assert choose_installer(manifest)["InstallerSha256"], app_id
