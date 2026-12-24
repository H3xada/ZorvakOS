#!/bin/bash
# Makes the plugin of the files app, as /zorvakfiles.so.

set -ouex pipefail

# What is needed to build has to have exactly the versions that are in the
# system. The archive still has them after Fedora moved on.
matching=()
for part in qt6-qtbase kf6-kio-core:kf6-kio kf6-kxmlgui kf6-ki18n; do
    matching+=("${part#*:}-devel-$(rpm -q --queryformat '%{version}-%{release}' "${part%:*}")")
done
tools=(cmake gcc-c++ ninja-build)
install() { dnf5 install -y "$@" "${tools[@]}" "${matching[@]}"; }
install || { dnf5 install -y fedora-repos-archive && install --enablerepo='updates-archive'; }

cmake -S /files -B /tmp/files -G Ninja -DCMAKE_BUILD_TYPE=Release
cmake --build /tmp/files
cp /tmp/files/zorvakfiles.so /
