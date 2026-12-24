#!/bin/bash
# Installs ZorvakOS from its installer on an empty disk in a virtual machine:
# install.sh ZorvakOS.iso NEW_DISK.qcow2
# Gives by itself the answers that a person gives on the installer's screens.
set -euo pipefail
iso=$1 disk=$2
work=$(mktemp -d)

mkdir "$work/iso" "$work/answers"
sudo mount -o loop,ro "$iso" "$work/iso"
cp "$work"/iso/images/pxeboot/{vmlinuz,initrd.img} "$work/"
grep -rhE 'inst\.' "$work/iso/EFI/BOOT/grub.cfg" | head -n 1
own=$(grep -oEm 1 'inst\.ks=\S+' "$work/iso/EFI/BOOT/grub.cfg" | sed 's|.*:||')
echo "The installer's own answers, $own:"
cat "$work"/iso/*.ks
sudo umount "$work/iso"

cat > "$work/answers/ks.cfg" << EOF
%include /run/install/repo$own
text
lang en_US.UTF-8
keyboard us
timezone UTC
rootpw --lock
user --name=tester --groups=wheel --password=zt-only-for-this-vm
zerombr
clearpart --all --initlabel
autopart --type=btrfs --noswap
poweroff
EOF
mkfs.ext4 -q -L ZANSWERS -d "$work/answers" "$work/answers.img" 16M
cp /usr/share/OVMF/OVMF_VARS_4M.fd "$work/vars.fd"
qemu-img create -q -f qcow2 "$disk" 64G

timeout 2400 qemu-system-x86_64 -enable-kvm -cpu host -smp 4 -m 8G -machine q35 \
    -drive if=pflash,format=raw,readonly=on,file=/usr/share/OVMF/OVMF_CODE_4M.fd \
    -drive "if=pflash,format=raw,file=$work/vars.fd" \
    -drive "if=virtio,format=qcow2,file=$disk" \
    -drive "if=virtio,format=raw,file=$work/answers.img" \
    -cdrom "$iso" -kernel "$work/vmlinuz" -initrd "$work/initrd.img" \
    -append "inst.stage2=hd:LABEL=$(blkid -s LABEL -o value "$iso") inst.ks=hd:LABEL=ZANSWERS:/ks.cfg inst.text console=ttyS0" \
    -nic user,model=virtio-net-pci -display none -serial "file:$work/serial.txt" -no-reboot ||
    echo "The installer did not end by itself"
tail -c 15000 "$work/serial.txt" | tr -d '\033\r'
rm -rf "$work"
