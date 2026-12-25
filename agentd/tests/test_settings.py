"""KDE's tools are stand-ins here that keep what they are told; tests/boot uses the real ones."""

import os

import pytest

from agentd import settings
from agentd.client import AgentdError
from agentd.desktop import Desktop

USER = "root" if os.getuid() == 0 else __import__("getpass").getuser()
KCFG = """<kcfg xmlns="http://www.kde.org/standards/kcfg/1.0"><kcfgfile name="kwinrc"/><group name="Windows">
<entry name="FocusPolicy" type="Enum"><label>How windows get the focus</label><choices name="Options::FocusPolicy">
<choice name="ClickToFocus"/><choice name="FocusFollowsMouse"/></choices><default>Options::ClickToFocus</default></entry>
<entry name="Placement$(n)" type="String"/><entry name="SnapZone" type="Int"><default>10</default></entry></group></kcfg>"""
TOOLS = {
    # Enough of kwriteconfig6 for a file with one group, or groups inside groups.
    "kwriteconfig6": """import sys, re, pathlib, os
a = sys.argv[1:]; file = pathlib.Path(os.environ["HOME_DIR"], ".config", a[a.index("--file") + 1])
group = "".join(f"[{a[i + 1]}]" for i, x in enumerate(a) if x == "--group"); key = a[a.index("--key") + 1]
text = file.read_text() if file.exists() else ""
head, found, rest = text.partition(group + "\\n"); body, sep, after = rest.partition("\\n[")
lines = [l for l in body.splitlines() if l and not l.startswith(key + "=")]
if "--delete" not in a: lines.append(f"{key}={a[-1]}")
file.write_text(head + group + "\\n" + "\\n".join(lines) + "\\n" + (sep + after if sep else ""))""",
    "busctl": "",
    "pactl": """import sys, os, json, pathlib
a = sys.argv[1:]; file = pathlib.Path(os.environ["HOME_DIR"], "volume")
if a[0].startswith("set-sink-volume"): file.write_text(a[2])
elif a[-1] == "info": print(json.dumps({"default_sink_name": "s", "default_source_name": "x"}))
elif a[-1] == "sinks": print(json.dumps([{"name": "s", "description": "Speakers", "mute": False,
    "volume": {"l": {"value_percent": file.read_text() if file.exists() else "50%"}}}]))
else: print("[]")""",
    "nmcli": """print("IN-USE: \\nSSID:Home\\nSIGNAL:40\\nSECURITY:WPA2\\nIN-USE:*\\nSSID:Cafe: free\\nSIGNAL:30\\nSECURITY:\\n"
"IN-USE: \\nSSID:Home\\nSIGNAL:70\\nSECURITY:WPA2\\nIN-USE: \\nSSID:\\nSIGNAL:90\\nSECURITY:WPA2")""",
}


@pytest.fixture
def kde(tmp_path, monkeypatch):
    folder, schemas, person = tmp_path / "bin", tmp_path / "kcfg", tmp_path / "person"
    for new in (folder, schemas, person / ".config"):
        new.mkdir(parents=True)
    for name, script in TOOLS.items():
        (folder / name).write_text(f"#!{os.sys.executable}\n{script}\n")
        (folder / name).chmod(0o755)
    (schemas / "kwin.kcfg").write_text(KCFG)
    monkeypatch.setenv("PATH", f"{folder}:/usr/bin:/bin")
    monkeypatch.setenv("HOME_DIR", str(person))
    env = {"PATH": f"{folder}:/usr/bin:/bin", "HOME_DIR": str(person)}
    monkeypatch.setattr(settings, "find_desktop", lambda: Desktop(USER, person, env))
    monkeypatch.setattr(settings, "SCHEMAS", schemas)
    return person


def test_settings_change_by_name_and_undo(kde, call):
    done = call("setting_change", changes={"Volume": "35%", "night light": "yes", "screen-off": "30 minutes",
                                           "kwinrc/Windows/FocusPolicy": "focusfollowsmouse"})  # fmt: skip
    assert done == {"volume": "35", "night-light": "on", "screen-off": "30",
                    "kwinrc/Windows/FocusPolicy": "FocusFollowsMouse"}  # fmt: skip
    assert "[AC][Display]\nTurnOffDisplayWhenIdle=true\nTurnOffDisplayIdleTimeoutSec=1800" in (
        kde / ".config/powerdevilrc").read_text()  # fmt: skip
    call("undo")
    now = {s["id"]: s.get("value") for page in call("setting_list").values() for s in page["settings"]}
    assert (now["volume"], now["night-light"], now["screen-off"]) == ("50", "off", "10")
    assert "FocusPolicy" not in (kde / ".config/kwinrc").read_text()  # it was not set before, so it is not now


def test_a_mistake_changes_nothing(kde, call):
    for changes, message in (
        ({"volume": "20", "nonsense": "1"}, "no setting 'nonsense'"),
        ({"volume": "20", "night-light": "purple"}, "on or off"),
        ({"volume": "nan"}, "from 0 to 150"),
        ({"accent-color": "x; rm"}, "not a color"),
        ({"background": "/none.png"}, "no picture"),
        ({"../../etc/passwd/a/b": "1"}, "no setting|not the name of a settings file"),
    ):
        with pytest.raises(AgentdError, match=message):
            call("setting_change", changes=changes)
    assert not (kde / "volume").exists()


def test_settings_are_found_also_those_only_kde_describes(kde, call):
    found = call("setting_find", query="windows focus")
    assert found[0]["id"] == "kwinrc/Windows/FocusPolicy" and found[0]["value"] == "ClickToFocus"
    assert [s["id"] for s in call("setting_find", query="night light")][0] == "night-light"
    assert "unavailable" in call("setting_find", query="microphone mute")[0]


def test_wifi_networks_are_listed_once(kde, call):
    assert [(n["name"], n["signal"], n["secured"], n["connected"]) for n in call("network_wifi_list")] == [
        ("Cafe: free", 30, False, True), ("Home", 70, True, False)]  # fmt: skip


def test_the_apps_work_while_agents_are_stopped(kde, call, server):
    call("stop")
    with pytest.raises(AgentdError, match="Agents are stopped"):
        call("setting_change", changes={"volume": "20"})
    call("setting_change", via="app", changes={"volume": "20"})
    assert call("setting_list", via="app", page="sound")["sound"]["settings"][0]["value"] == "20"
    call("resume", via="app")
    # Looking at a page is not worth a line in the log, changing something is.
    assert [e["action"] for e in call("log", via="app")] == ["resume", "setting_change", "setting_change", "stop"]


