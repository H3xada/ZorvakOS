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
install -D -m 0755 /ctx/zorvakagents.so /usr/lib64/qt6/plugins/kf6/ktexteditor/zorvakagents.so
for shortcut in /usr/share/{applications,kglobalaccel}/org.kde.konsole.desktop; do
    if [[ -e $shortcut ]]; then sed -i '/^X-KDE-Shortcuts=/d' "$shortcut"; fi
done
cp /usr/share/applications/zorvak-{agent-home,terminal}.desktop /usr/share/kglobalaccel/
kwriteconfig6 --file /etc/xdg/kdeglobals --group General --key TerminalApplication zorvak-terminal
kwriteconfig6 --file /etc/xdg/kdeglobals --group General --key TerminalService zorvak-terminal.desktop
chmod 0755 /usr/bin/zorvak-editor /usr/bin/zorvak-terminal
/ctx/check-editor.sh

# ZorvakOS Files is Dolphin with our plugin in it. Everything that opens Dolphin
# opens it with the plugin, and only our entry is in the menu.
install -D -m 0755 /ctx/zorvakfiles.so /usr/lib64/qt6/plugins/generic/zorvakfiles.so
sed -i -e 's/^Exec=dolphin/Exec=zorvak-files/' -e '/^\[Desktop Entry\]/a NoDisplay=true' \
    /usr/share/applications/org.kde.dolphin.desktop
grep -q '^Exec=zorvak-files' /usr/share/applications/org.kde.dolphin.desktop
chmod 0755 /usr/bin/zorvak-files
/ctx/check-files.sh

# The ZorvakOS desktop: its look, bar, launcher, agent panel and lock screen are in
# system_files, its window frames are compiled in the Containerfile.
packages jetbrains-mono-fonts rsms-inter-fonts
cp -av /ctx/desktop/. /
chmod 0755 /usr/libexec/zorvak-background /usr/libexec/zorvak-desk
unresolved=$(find /ctx/desktop -name '*.so' -exec ldd -r {} + 2>&1 | grep -E 'not found|undefined symbol' || true)
[[ -z $unresolved ]] || { echo "The desktop's compiled parts do not fit this system: $unresolved"; exit 1; }
set_() { # FILE GROUP[,SUBGROUP...] KEY VALUE
    local group groups=()
    local IFS=,
    for group in $2; do groups+=(--group "$group"); done
    HOME=/tmp kwriteconfig6 --file "/etc/xdg/$1" "${groups[@]}" --key "$3" -- "$4"
}
SHADOW_COLORS=/usr/share/color-schemes/Shadow.colors
{ set +x; } 2> /dev/null # hundreds of colours
# shellcheck source=build_files/desktop-defaults.sh
. /ctx/desktop-defaults.sh
set -x
# The sign-in screen has no themes. It follows the colours and fonts above, and
# takes its picture from its own file.
HOME=/tmp kwriteconfig6 --file /etc/plasmalogin.conf --group Greeter --group Wallpaper --group org.kde.image \
    --group General --key Image file:///usr/share/wallpapers/ShadowSignin/

# The Settings, Store, Skills and Time machine apps and the agent home, built in the Containerfile. The check starts them
# far enough to see that this system has the libraries they were built with.
# icoutils takes the icons out of Windows programs.
packages icoutils kf6-kirigami kf6-kconfig pulseaudio-utils
cp -av /ctx/apps/. /
zorvak-settings --check
zorvak-store --check
zorvak-skills --check
zorvak-timeline --check
zorvak-agent-home --check

# Skills: libinput tells what the person does while they teach one. The skill store's
# list is read from the repository; this copy is for computers without internet.
packages libinput-utils libnotify
command -v libinput notify-send
mkdir -p /usr/share/zorvakos
cp -R /ctx/skills /usr/share/zorvakos/skills
rm /usr/share/zorvakos/skills/make-list.py

# Runs open AI models, once someone chooses one. No model is built in.
cp -R /ctx/zorvak-llama /usr/libexec/zorvak-llama
/usr/libexec/zorvak-llama/llama-server --version
/usr/libexec/zorvak-llama/llama-server --list-devices
chmod 0755 /usr/libexec/zorvak-model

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
    rapidocr onnxruntime opencv-python-headless pywhispercpp
/usr/libexec/agentd-read/bin/pip install --no-cache-dir --no-deps /tmp/agentd
/usr/libexec/agentd-read/bin/python3 -c "from agentd.pixels import Reader; Reader()"
# Writes down speech for the agent home. Its model is downloaded when someone first speaks.
/usr/libexec/agentd-read/bin/python3 -c "import agentd.speech"
install -D -m 0644 /ctx/look.exe /usr/share/zorvakos/look.exe

# Proton runs Windows programs. Built in, the first one does not depend on
# GitHub letting this computer download it.
proton=GE-Proton11-17
releases=https://github.com/GloriousEggroll/proton-ge-custom/releases/download/$proton
curl -fsSL --retry 5 -o "/tmp/$proton-x86_64.tar.gz" "$releases/$proton-x86_64.tar.gz"
curl -fsSL --retry 5 "$releases/$proton-x86_64.sha512sum" | (cd /tmp && sha512sum -c -)
tar -tzf "/tmp/$proton-x86_64.tar.gz" > /tmp/files
grep '^[^/]*/proton$' /tmp/files
rm /tmp/files
install -D -m 0644 "/tmp/$proton-x86_64.tar.gz" "/usr/share/zorvakos/proton/$proton.tar.gz"
rm "/tmp/$proton-x86_64.tar.gz"

# Steam and Bazzite's welcome window are there when someone opens them, not at every
# sign-in, and Bazzite's announcements are not about this system.
for name in steam bazzite-portal bazzite-announcement; do
    rm -fv {/etc/skel/.config,/etc/xdg}/autostart/"$name".desktop
done
ls /etc/skel/.config/autostart /etc/xdg/autostart || true

chmod 0755 /usr/bin/zorvak-browser
chmod 0644 /etc/profile.d/zorvak-agents.sh /etc/codex/config.toml /etc/gemini-cli/settings.json
ln -s /usr/libexec/agentd/bin/aictl /usr/libexec/agentd/bin/agentd-mcp /usr/libexec/agentd/bin/zorvak-agent /usr/bin/

systemctl enable agentd.service zorvak-home.service

# ID stays as it is, because Bazzite's own tools look at it.
sed -i \
    -e 's|^NAME=.*|NAME="ZorvakOS"|' \
    -e 's|^PRETTY_NAME=.*|PRETTY_NAME="ZorvakOS (based on Bazzite)"|' \
    -e 's|^DEFAULT_HOSTNAME=.*|DEFAULT_HOSTNAME="zorvakos"|' \
    /usr/lib/os-release
grep -q '^NAME="ZorvakOS"' /usr/lib/os-release
# The computer's own start menu shows this name.
release=$(readlink -f /etc/system-release)
sed -i 's|^.* release |ZorvakOS release |' "$release"
grep '^ZorvakOS release ' /etc/system-release

rm -rf /tmp/agentd
