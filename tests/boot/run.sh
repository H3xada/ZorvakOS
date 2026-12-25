#!/bin/bash
# Starts a ZorvakOS disk image in a virtual machine, runs in-guest.sh in it, and
# puts what that wrote in a folder: run.sh DISK.qcow2 OUTPUT_FOLDER
# CHECKS=installed.sh runs that script in it instead.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
disk=$1 output=$2
work=$(mktemp -d)

mkdir -p "$output" "$work/files"
cp "$here/${CHECKS:-in-guest.sh}" "$work/files/in-guest.sh"
cp "$here/hands.py" "$work/files/"
python3 "$here/tiny-model.py" "$work/files/tiny.gguf"
x86_64-w64-mingw32-gcc -mwindows -o "$work/files/hello.exe" "$here/hello.c"
mkfs.ext4 -q -L ZTEST -d "$work/files" "$work/exchange.img" 512M

# Bazzite may restart by itself after its first start; the test then begins anew.
# systemd in the guest takes these from the virtual machine's firmware tables,
# so the disk image is tested exactly as it was built.
cat > "$work/unit" << 'UNIT'
[Unit]
Description=ZorvakOS boot test
[Service]
Type=exec
ExecStart=/bin/bash -c "mkdir -p /run/ztest; mount /dev/disk/by-label/ZTEST /run/ztest; bash /run/ztest/in-guest.sh /run/ztest > /run/ztest/console.txt 2>&1; sync; umount /run/ztest; systemctl poweroff"
UNIT
printf '[Unit]\nWants=zorvak-test.service\n' > "$work/dropin"
credential() { echo "type=11,value=io.systemd.credential.binary:$1=$(base64 -w0 "$2")"; }

# The sign-in and lock screens keep other programs out, so their pictures are
# taken from outside, whenever the test inside writes "PICTURE name".
pictures() {
    local taken=0 name
    while sleep 1; do
        name=$(tr -d '\r' < "$output/serial.txt" 2> /dev/null | sed -n 's/^PICTURE \([a-z-]*\)$/\1/p' | sed -n "$((taken + 1))p" || true)
        [[ $name ]] || continue
        taken=$((taken + 1))
        echo "screendump $output/$name.png -f png" | socat - "UNIX-CONNECT:$work/monitor" > /dev/null || true
    done
}
pictures &
pictures=$!

timeout "${TIME_LIMIT:-2400}" qemu-system-x86_64 -enable-kvm -cpu host -smp 4 -m 8G -machine q35 \
    -drive if=pflash,format=raw,readonly=on,file=/usr/share/OVMF/OVMF_CODE_4M.fd \
    -drive "if=virtio,format=qcow2,file=$disk,snapshot=on" \
    -drive "if=virtio,format=raw,file=$work/exchange.img" \
    -smbios "$(credential systemd.extra-unit.zorvak-test.service "$work/unit")" \
    -smbios "$(credential systemd.unit-dropin.sysinit.target "$work/dropin")" \
    -nic user,model=virtio-net-pci -device virtio-vga -device virtio-tablet -device virtio-keyboard \
    -display none -serial "file:$output/serial.txt" -monitor "unix:$work/monitor,server,nowait" || echo "The virtual machine did not end by itself"

kill "$pictures"
debugfs -R "rdump / $output" "$work/exchange.img"
rm -rf "$work"
for file in starts results timeline history image speed load memory processes keys first-status state login console programs team desks speech bar kwrite-tree browser screen press-exe taught model events failed journal-end serial asking phone question; do
    [[ -s $output/$file.txt ]] || continue
    echo "::group::$file"
    tail -c 12000 "$output/$file.txt" | tr -d '\033\r'
    echo "::endgroup::"
done
grep -qx finished "$output/results.txt" && ! grep -q '^FAIL' "$output/results.txt"
