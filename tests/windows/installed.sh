#!/bin/bash
# shellcheck disable=SC2016 # the inner shells fill in the variables
# Runs as root in a ZorvakOS that ZorvakOS Setup put in place of Windows, started by vm.py.
out=$1
rm -f "$out/results.txt"
check() { # NAME COMMAND...
    local name=$1
    shift
    if "$@" > /dev/null 2>&1; then echo "PASS $name"; else echo "FAIL $name"; fi | tee -a "$out/results.txt"
}
systemctl is-system-running --wait > "$out/state.txt"
systemctl --failed --no-legend --plain > "$out/failed.txt"
disk=/dev/$(lsblk -no PKNAME "$(findmnt -no SOURCE /sysroot | sed 's/\[.*//')" | head -n 1)
{ sfdisk -l "$disk"; sfdisk -F "$disk"; lsblk -o NAME,SIZE,FSTYPE,LABEL,PARTTYPENAME,MOUNTPOINTS; } > "$out/disk.txt"
efibootmgr > "$out/entries.txt"
journalctl -b --no-pager -u zorvakos-setup.service > "$out/first-start.txt"
bootc status --json | jq -r .spec.image.image > "$out/image.txt"
locale > "$out/place.txt"; { localectl; cat /etc/locale.conf /etc/xdg/kxkbrc; locale -a | head -n 40; } >> "$out/place.txt" 2>&1; timedatectl >> "$out/place.txt"

check "agentd answers" timeout 60 bash -c 'until aictl status; do sleep 0.2; done'
check "the login screen is up" systemctl is-active display-manager.service
check "the account has the password from Windows" bash -c '
    IFS=\$ read -r _ _ salt _ <<< "$(getent shadow tester | cut -d: -f2)"
    [[ $(getent shadow tester | cut -d: -f2) == "$(openssl passwd -6 -salt "$salt" "Zt pass-1")" ]]'
check "the account may use agents" bash -c 'id -nG tester | grep -qw wheel'
check "root has no password" bash -c 'getent shadow root | cut -d: -f2 | grep -q "^[!*]"'
check "Windows is gone" bash -c '! blkid | grep -Ei "ntfs|bitlocker"'
check "the setup partition is gone" bash -c '! blkid | grep ZORVAKSETUP'
check "its space is used" bash -c "(( \$(sfdisk -F --bytes $disk | sed -n '1s/.*, \([0-9]*\) bytes.*/\1/p') < 2 * 1024 ** 3 ))"
check "the file system fills its partition" bash -c '(( $(blockdev --getsize64 "$(findmnt -no SOURCE /sysroot | sed "s/\[.*//")") - $(btrfs filesystem usage -b /sysroot | awk "/Device size/ { print \$3 }") < 2 ** 24 ))'
check "the setup start entry is gone" bash -c '! efibootmgr | grep "ZorvakOS Setup"'
check "the setup leftovers are gone" bash -c '[[ ! -e /etc/zorvakos-setup && ! -e /etc/systemd/system/zorvakos-setup.service ]]'
check "the language came along" grep -q 'LANG="\?en_US.UTF-8' /etc/locale.conf
check "the keyboard came along" bash -c 'localectl | grep -q "X11 Layout: de$" && grep -qx LayoutList=de /etc/xdg/kxkbrc'
check "the time zone came along" bash -c 'timedatectl show -p Timezone --value | grep -qx Asia/Dubai'
check "the other disk is as it was" bash -c 'mkdir -p /run/other && mount -o ro /dev/disk/by-label/OTHERDISK /run/other && grep -qx "keep me" /run/other/keep.txt'
umount /run/other
journalctl -b --no-pager -p warning | tail -n 60 > "$out/journal-end.txt"
echo finished >> "$out/results.txt"
