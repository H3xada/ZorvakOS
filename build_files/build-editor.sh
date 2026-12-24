#!/bin/bash
# Makes the plugin of the editor, as /zorvakagents.so.

set -ouex pipefail

# What is needed to build has to have exactly the versions that are in the
# system. The archive still has them after Fedora moved on.
matching=()
for part in qt6-qtbase kf6-kcoreaddons kf6-ktexteditor; do
    matching+=("$part-devel-$(rpm -q --queryformat '%{version}-%{release}' "$part")")
done
tools=(cmake extra-cmake-modules gcc-c++ ninja-build)
install() { dnf5 install -y "$@" "${tools[@]}" "${matching[@]}"; }
install || { dnf5 install -y fedora-repos-archive && install --enablerepo='updates-archive'; }

cmake -S /editor -B /tmp/editor -G Ninja -DCMAKE_BUILD_TYPE=Release
cmake --build /tmp/editor
cp /tmp/editor/bin/kf6/ktexteditor/zorvakagents.so /
