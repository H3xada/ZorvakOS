#!/bin/bash
# Opens the editor without a screen and changes a file in it, so that a version
# of Kate or Qt that does not work with the plugin stops the build.

set -ouex pipefail

XDG_RUNTIME_DIR=$(mktemp -d)
HOME=$XDG_RUNTIME_DIR
export HOME XDG_RUNTIME_DIR QT_QPA_PLATFORM=offscreen LANG=C.UTF-8
echo one > "$HOME/notes.txt"
dbus-run-session timeout 60 zorvak-editor --block "$HOME/notes.txt" &
app=$!
python3 - << 'EOF'
import glob, json, os, signal, socket, time

folder = os.environ["XDG_RUNTIME_DIR"]
limit = time.monotonic() + 50
while not (found := glob.glob(f"{folder}/zorvak-editor-*.sock")):
    assert time.monotonic() < limit, "The editor did not open its socket"
    time.sleep(0.1)


def ask(method, **params):
    with socket.socket(socket.AF_UNIX) as line:
        line.settimeout(30)
        line.connect(found[0])
        line.sendall(json.dumps({"id": 1, "method": method, "params": params}).encode() + b"\n")
        with line.makefile("rb") as answers:
            while "id" not in (answer := json.loads(answers.readline())):
                pass
    return answer["result"]


while not (files := [f for f in ask("list") if f["name"] == "notes.txt"]):
    assert time.monotonic() < limit, "The editor did not open the file"
    time.sleep(0.1)
ask("write", file=files[0]["file"], text="two\n")
ask("save", file=files[0]["file"])
assert open(f"{folder}/notes.txt").read() == "two\n"
os.kill(int(found[0].rsplit("-", 1)[1].removesuffix(".sock")), signal.SIGTERM)
EOF
wait "$app" || true
rm -rf "$XDG_RUNTIME_DIR"
