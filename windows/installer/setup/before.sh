#!/bin/bash
# Runs in the installer before it touches the disk. Everything is checked here;
# if anything is wrong, the computer goes back to Windows, which is still whole.
set -uo pipefail
repo=/run/install/repo
own=$repo/zorvak
say() { echo "$*" | tee /dev/tty1; }

mount -o remount,rw "$repo"
# From the moment "started" is there, Windows may be gone, so a second start
# after a power cut goes straight on.
stop() {
    say "$1"
    if [[ -e $own/started ]]; then
        say "The installation could not continue. Restart to try again."
        sleep infinity
    fi
    echo "$1" > "$own/result.txt"
    sync
    sleep 10
    reboot -f
    sleep infinity
}

# shellcheck disable=SC1091 # made in Windows
. "$own/windows.conf" || stop "The setup files are damaged."
part=$(findmnt -no SOURCE "$repo")
[[ $(lsblk -no PARTUUID "$part") == "$SETUP_ID" ]] || stop "The setup partition was not found."
disk=$(lsblk -no PKNAME "$part" | head -n 1)
[[ -n $disk ]] || stop "The disk was not found."

if [[ ! -e $own/started ]]; then
    rm -f "$own/result.txt"
    lsblk -lno PARTUUID "/dev/$disk" | grep -qx "$WINDOWS_ID" ||
        stop "Windows was not on the same disk as the installer."
    (($(blockdev --getsize64 "/dev/$disk") >= 50 * 1024 ** 3)) || stop "The disk is too small."
    if compgen -G '/sys/class/power_supply/BAT*' > /dev/null && ! grep -qsx 1 /sys/class/power_supply/*/online; then
        stop "The charger was unplugged."
    fi
fi

say "Checking the installer. This can take a few minutes; nothing has been erased yet."
(cd "$repo" && sha256sum --quiet -c "$own/SHA256SUMS") > /tmp/zorvak-sums.txt 2>&1 ||
    stop "The copy of the installer on the disk is damaged."

# Start this again after a power cut, because Windows cannot start any more then.
entry_number() { efibootmgr | sed -n 's/^Boot\([0-9A-F]\{4\}\).*ZorvakOS Setup.*/\1/p' | head -n 1; }
order=$(efibootmgr | sed -n 's/^BootOrder: //p')
[[ -e $own/order ]] || echo "$order" > "$own/order"
entry=$(entry_number)
if [[ -z $entry ]]; then # some firmware forgets entries
    efibootmgr -q -c -d "/dev/$disk" -p "$(lsblk -no PARTN "$part")" -L "ZorvakOS Setup" -l '\EFI\BOOT\BOOTX64.EFI'
    entry=$(entry_number)
fi
# Once Windows is gone it is better to go on without this than to stop.
[[ -n $entry || -e $own/started ]] || stop "The computer's start entries could not be read."
rest=$(tr , '\n' <<< "$order" | grep -vix "$entry" | paste -sd ,)

# Only this disk is used, and only the partition the installer runs from stays.
others=$(lsblk -lno NAME,TYPE "/dev/$disk" | awk -v own="${part#/dev/}" '$2 == "part" && $1 != own { print $1 }' | paste -sd ,)
{
    echo "ignoredisk --only-use=$disk"
    [[ -z $others ]] || echo "clearpart --list=$others"
    echo "autopart --type=btrfs --noswap"
} > /tmp/zorvak-disk.ks

[[ -e $own/started ]] || first=yes
touch "$own/started"
sync
if ! efibootmgr -q -o "$entry${rest:+,$rest}" && [[ -n ${first:-} ]]; then
    rm "$own/started"
    stop "The computer's start entries could not be changed."
fi
