#!/bin/bash

set -ouex pipefail

cp -avf "/ctx/system_files"/. /

dnf5 install -y at-spi2-core btrfs-progs libei python3-dbus python3-gobject rsync umu-launcher wl-clipboard wtype

# agentd runs as root with nothing but its own dependencies. The screen helper
# runs as the desktop user and needs the system's GObject and D-Bus modules; its
# Python is a real copy so that KWin can tell it from every other Python program.
cp -r /ctx/agentd /tmp/agentd
python3 -m venv /usr/libexec/agentd
/usr/libexec/agentd/bin/pip install --no-cache-dir -c /ctx/constraints.txt /tmp/agentd
python3 -m venv --copies --system-site-packages /usr/libexec/agentd-screen
/usr/libexec/agentd-screen/bin/pip install --no-cache-dir -c /ctx/constraints.txt "/tmp/agentd[screen]"
/usr/libexec/agentd-screen/bin/python3 -c "import kwin_mcp.core, agentd.screen_helper"

ln -s /usr/libexec/agentd/bin/aictl /usr/libexec/agentd/bin/agentd-mcp /usr/bin/

systemctl enable agentd.service zorvak-home.service

# ID stays as it is, because Bazzite's own tools look at it.
sed -i \
    -e 's|^NAME=.*|NAME="ZorvakOS"|' \
    -e 's|^PRETTY_NAME=.*|PRETTY_NAME="ZorvakOS (based on Bazzite)"|' \
    /usr/lib/os-release
grep -q '^NAME="ZorvakOS"' /usr/lib/os-release

rm -rf /tmp/agentd
