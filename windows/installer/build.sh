#!/bin/bash
# Builds ZorvakOS-Setup.exe on Linux: build.sh OUTPUT_FOLDER
# Needs mono-mcs, libmono-cil-dev and binutils-mingw-w64-x86-64.
# The program needs nothing on Windows 10 and 11; they have .NET Framework.
set -euo pipefail
output=$(realpath "$1")
cd "$(dirname "$0")"
work=$(mktemp -d)
x86_64-w64-mingw32-windres --preprocessor=cpp --output-format=res setup.rc "$work/setup.res"
resources=()
for file in setup/*; do resources+=("-resource:$file,$(basename "$file")"); done
mcs -target:winexe -platform:anycpu -optimize+ -warnaserror+ -out:"$output/ZorvakOS-Setup.exe" -win32res:"$work/setup.res" "${resources[@]}" \
    -r:System.Drawing -r:System.Management -r:System.Web.Extensions -r:System.Windows.Forms ./*.cs
rm -r "$work"
