#!/bin/bash
# Builds ZorvakOS-Setup.exe on Linux: build.sh OUTPUT_FOLDER
# Needs mono-mcs, binutils-mingw-w64-x86-64, curl and unzip.
# The program needs nothing on Windows 10 and 11; they have .NET Framework.
set -euo pipefail
output=$(realpath "$1")
cd "$(dirname "$0")"
work=$(mktemp -d)
x86_64-w64-mingw32-windres --preprocessor=cpp --output-format=res setup.rc "$work/setup.res"

# Microsoft's own list of what .NET Framework has. Mono's differs, and a program
# built against that can fail on Windows only when it gets to the difference.
package=microsoft.netframework.referenceassemblies.net472
curl -fsSL --retry 5 -o "$work/net.zip" "https://api.nuget.org/v3-flatcontainer/$package/1.0.3/$package.1.0.3.nupkg"
echo "ffa0a5570a39f911399164d0581ffddef99b5e3dfbaa5f220e5ce22969bcf57c  $work/net.zip" | sha256sum --quiet -c
unzip -qj "$work/net.zip" 'build/.NETFramework/v4.7.2/*.dll' -d "$work/net"

resources=()
for file in setup/*; do resources+=("-resource:$file,$(basename "$file")"); done
references=()
for name in mscorlib System System.Core System.Drawing System.Management System.Web.Extensions System.Windows.Forms; do references+=("-r:$work/net/$name.dll"); done
mcs -noconfig -nostdlib -target:winexe -platform:anycpu -optimize+ -warnaserror+ -out:"$output/ZorvakOS-Setup.exe" \
    -win32res:"$work/setup.res" "${resources[@]}" "${references[@]}" ./*.cs
rm -r "$work"
