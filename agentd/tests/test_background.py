import json

import pytest

from agentd import actions, base
from agentd.desktop import Desktop

FIRST = {"desktop": "/usr/share/wallpapers/Shadow", "lock": "/usr/share/wallpapers/ShadowLock"}


@pytest.fixture
def pictures(tmp_path, monkeypatch):
    """Stands in for zorvak-background, which needs a desktop to talk to."""
    state = tmp_path / "pictures.json"
    state.write_text(json.dumps(FIRST))
    program = tmp_path / "zorvak-background"
    program.write_text(f"""#!/usr/bin/python3
import json, sys
state = {str(state)!r}
now = json.load(open(state))
if sys.argv[1] == "show":
    print(json.dumps({{**now, "default": {FIRST["desktop"]!r}, "default_lock": {FIRST["lock"]!r}}}))
elif "missing" in sys.argv[2]:
    sys.exit(sys.argv[2] + " cannot be opened")
else:
    now[sys.argv[4]] = sys.argv[2]
    json.dump(now, open(state, "w"))
""")
    program.chmod(0o755)
    monkeypatch.setattr(actions, "BACKGROUND", str(program))
    monkeypatch.setattr(base, "find_desktop", lambda: Desktop("root", tmp_path, {}))
    return lambda: json.loads(state.read_text())


def test_background_changes_and_undoes(call, pictures, root):
    call("background_set", desktop="/home/me/sea.jpg")
    assert pictures() == {**FIRST, "desktop": "/home/me/sea.jpg"}
    call("background_set", desktop="/home/me/hill.jpg", lock="/home/me/hill.jpg")
    call("undo")
    assert pictures() == {**FIRST, "desktop": "/home/me/sea.jpg"}


def test_background_reset_undoes_as_one_step(call, pictures, root):
    call("background_set", desktop="/a.jpg", lock="/b.jpg")
    assert call("background_reset")["desktop"] == FIRST["desktop"]
    assert pictures() == FIRST
    call("undo")
    assert pictures() == {"desktop": "/a.jpg", "lock": "/b.jpg"}


def test_background_says_what_is_wrong(call, pictures, root):
    with pytest.raises(Exception, match="cannot be opened"):
        call("background_set", desktop="/missing.jpg")
    with pytest.raises(Exception, match="Name a picture"):
        call("background_set")
