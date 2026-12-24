#!/bin/bash
# Opens the files app without a screen and asks it for a folder, so that a
# version of Dolphin or Qt that does not work with the plugin stops the build.

set -ouex pipefail

XDG_RUNTIME_DIR=$(mktemp -d)
HOME=$XDG_RUNTIME_DIR
export HOME XDG_RUNTIME_DIR QT_QPA_PLATFORM=offscreen LANG=C.UTF-8
dbus-run-session timeout 60 zorvak-files /usr/share/zorvakos &
app=$!
python3 - << 'EOF'
import glob, json, os, socket, time

limit = time.monotonic() + 50
while not (found := glob.glob(f"{os.environ['XDG_RUNTIME_DIR']}/zorvak-files-*.sock")):
    assert time.monotonic() < limit, "The files app did not open its socket"
    time.sleep(0.1)
line = socket.socket(socket.AF_UNIX)
line.settimeout(30)
line.connect(found[0])
answers = line.makefile("rb")


def ask(**request):
    line.sendall(json.dumps({"id": 1, **request}).encode() + b"\n")
    while "id" not in (answer := json.loads(answers.readline())):
        pass
    return answer["result"]


state = ask(do="open", url="file:///usr/share/zorvakos")
assert "mcp.json" in [i["name"] for i in state["items"]], state
ask(do="select", urls=["file:///usr/share/zorvakos/mcp.json"])
assert ask(do="read")["selected"] == ["file:///usr/share/zorvakos/mcp.json"]
ask(do="filter", text="nothing has this name")
assert ask(do="read")["count"] == 0
line.sendall(b'{"id": 2, "do": "command", "name": "file_quit"}\n')
EOF
wait "$app"
rm -rf "$XDG_RUNTIME_DIR"
