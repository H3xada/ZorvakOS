#!/bin/bash
# Tests the parts of ZorvakOS Setup that also run on Linux. Needs mono-mcs,
# libmono-cil-dev, mono-runtime, openssl and xorriso.
set -euo pipefail
cd "$(dirname "$0")"
source=../../windows/installer
work=$(mktemp -d)
printf 'class SetupException : System.Exception { public SetupException(string m, System.Exception e = null) : base(m, e) { } }' |
    sed 's/^/namespace ZorvakSetup { /; s/$/ }/' > "$work/problem.cs"
mcs -out:"$work/core.exe" CoreTest.cs $source/Iso.cs $source/PasswordHash.cs "$work/problem.cs"

# shellcheck disable=SC2016 # the signs are meant as they are
for password in secret 'a b"c\d$e' "$(printf 'long%.0s' {1..30})"; do
    [[ $(mono "$work/core.exe" hash "$password" saltsaltsaltsalt) == "$(openssl passwd -6 -salt saltsaltsaltsalt "$password")" ]]
done
echo "PASS password hash"

# Like the real installer: long names, many files in one folder, an empty file.
files=$work/files
mkdir -p "$files"/{container/blobs/sha256,EFI/BOOT,boot/grub2,images}
for i in $(seq 300); do
    head -c $((i * 37)) /dev/urandom > "$files/one"
    mv "$files/one" "$files/container/blobs/sha256/$(sha256sum "$files/one" | cut -d' ' -f1)"
done
head -c 5000000 /dev/urandom > "$files/images/install.img"
echo menu > "$files/EFI/BOOT/grub.cfg"
echo skipped > "$files/boot/grub2/grub.cfg"
touch "$files/.empty"
xorriso -as mkisofs -quiet -R -J -V TEST -o "$work/test.iso" "$files" 2> /dev/null
mkdir "$work/out"
mono "$work/core.exe" unpack "$work/test.iso" "$work/out" > "$work/sums"
[[ $(head -n 1 "$work/sums") == "$(sha256sum "$work/test.iso" | cut -d' ' -f1)" ]]
rm -r "${files:?}/boot"
diff -r "$files" "$work/out"
(cd "$work/out" && tail -n +2 "$work/sums" | sha256sum --quiet -c)
[[ $(($(wc -l < "$work/sums") - 1)) == "$(find "$files" -type f | wc -l)" ]]
echo "PASS unpacking"

head -c 3000000 "$work/test.iso" > "$work/short.iso"
if mono "$work/core.exe" unpack "$work/short.iso" "$work/out" > /dev/null 2>&1; then exit 1; fi
echo "PASS an incomplete installer is refused"
rm -r "$work"
