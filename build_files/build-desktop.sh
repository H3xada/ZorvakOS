#!/bin/bash
# Compiles the window frames and panel parts of the ZorvakOS desktop into /out.
# It runs on the system they go into, because Qt refuses plugins made for a
# newer Qt than its own.

set -ouex pipefail

# What is needed to build has to have exactly the versions that are in the
# system. The archive still has them after Fedora moved on.
matching=()
for part in qt6-qtbase qt6-qtdeclarative kf6-kcoreaddons kdecoration; do
    matching+=("$part-devel-$(rpm -q --queryformat '%{version}-%{release}' "$part")")
done
tools=(cmake extra-cmake-modules gcc-c++ ninja-build)
install() { dnf5 install -y "$@" "${tools[@]}" "${matching[@]}"; }
install || { dnf5 install -y fedora-repos-archive && install --enablerepo='updates-archive'; }

cmake -S /desktop -B /tmp/desktop -G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX=/usr
cmake --build /tmp/desktop
DESTDIR=/out cmake --install /tmp/desktop
