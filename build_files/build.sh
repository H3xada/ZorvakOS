#!/bin/bash

set -ouex pipefail

# Fedora's servers fail to answer now and then, hence the second try.
packages() { dnf5 install -y "$@" || { sleep 30; dnf5 install -y "$@"; }; }

cp -avf "/ctx/system_files"/. /

# The installer is built from Fedora's packages, and its builder only looks for
# their sources here. Files here take the place of those with the same name.
cp -vn /usr/share/dnf5/repos.d/fedora*.repo /etc/yum.repos.d/

packages at-spi2-core btrfs-progs libei python3-dbus python3-gobject rsync umu-launcher wl-clipboard wtype

# What agents reach for most, so they do not lose steps installing it.
packages dosfstools exfatprogs fd-find gh git jq lsof nodejs-npm ntfsprogs pciutils ripgrep strace usbutils uv

# The ZorvakOS browser is Chromium, started by browser_host.py. Its own entry in
# the menu would open it without that, so only ours is shown.
packages chromium
command -v chromium-browser
sed -i '/^\[Desktop Entry\]/a NoDisplay=true' /usr/share/applications/chromium-browser.desktop

# The ZorvakOS terminal is kitty and the editor is Kate. Their own entries in the
# menu would open them without the line to agentd.
packages jetbrains-mono-fonts kate kf6-kconfig kitty
sed -i '/^\[Desktop Entry\]/a NoDisplay=true' /usr/share/applications/kitty.desktop
sed -i -e '/^Name\[/d' -e 's/^Name=Kate$/Name=ZorvakOS Editor/' -e 's/^Icon=kate$/Icon=zorvak-editor/' \
    -e 's/^Exec=kate/Exec=zorvak-editor/' /usr/share/applications/org.kde.kate.desktop
grep -q '^Exec=zorvak-editor' /usr/share/applications/org.kde.kate.desktop
plugin=/usr/lib64/qt6/plugins/kf6/ktexteditor/zorvakagents.so
install -D -m 0755 /ctx/zorvakagents.so "$plugin"
unresolved=$(ldd -r "$plugin" 2>&1 | grep -E 'not found|undefined symbol' || true)
[[ -z $unresolved ]] || { echo "The editor's plugin does not fit this system: $unresolved"; exit 1; }
for shortcut in /usr/share/{applications,kglobalaccel}/org.kde.konsole.desktop; do
    if [[ -e $shortcut ]]; then sed -i '/^X-KDE-Shortcuts=/d' "$shortcut"; fi
done
cp /usr/share/applications/zorvak-terminal.desktop /usr/share/kglobalaccel/
kwriteconfig6 --file /etc/xdg/kdeglobals --group General --key TerminalApplication zorvak-terminal
kwriteconfig6 --file /etc/xdg/kdeglobals --group General --key TerminalService zorvak-terminal.desktop

# agentd runs as root with nothing but its own dependencies. The screen helper
# runs as the desktop user and needs the system's GObject and D-Bus modules; its
# Python is a real copy so that KWin can tell it from every other Python program.
cp -R /ctx/agentd /tmp/agentd
python3 -m venv /usr/libexec/agentd
/usr/libexec/agentd/bin/pip install --no-cache-dir -c /ctx/constraints.txt /tmp/agentd
python3 -m venv --copies --system-site-packages /usr/libexec/agentd-screen
/usr/libexec/agentd-screen/bin/pip install --no-cache-dir -c /ctx/constraints.txt "/tmp/agentd[screen]"
/usr/libexec/agentd-screen/bin/python3 -c "import kwin_mcp.core, agentd.screen_helper, agentd.screen_watcher"

# Reads text off the pixels of games and other programs that describe nothing.
# Its libraries are not ready for Fedora's own Python yet.
packages python3.14
python3.14 -m venv /usr/libexec/agentd-read
/usr/libexec/agentd-read/bin/pip install --no-cache-dir -c /ctx/constraints.txt \
    rapidocr onnxruntime opencv-python-headless
/usr/libexec/agentd-read/bin/pip install --no-cache-dir --no-deps /tmp/agentd
/usr/libexec/agentd-read/bin/python3 -c "from agentd.pixels import Reader; Reader()"
install -D -m 0644 /ctx/look.exe /usr/share/zorvakos/look.exe

chmod 0755 /usr/bin/zorvak-browser /usr/bin/zorvak-editor /usr/bin/zorvak-terminal
chmod 0644 /etc/profile.d/zorvak-agents.sh /etc/codex/config.toml /etc/gemini-cli/settings.json
ln -s /usr/libexec/agentd/bin/aictl /usr/libexec/agentd/bin/agentd-mcp /usr/bin/

systemctl enable agentd.service zorvak-home.service

# ID stays as it is, because Bazzite's own tools look at it.
sed -i \
    -e 's|^NAME=.*|NAME="ZorvakOS"|' \
    -e 's|^PRETTY_NAME=.*|PRETTY_NAME="ZorvakOS (based on Bazzite)"|' \
    /usr/lib/os-release
grep -q '^NAME="ZorvakOS"' /usr/lib/os-release

rm -rf /tmp/agentd
