#!/bin/bash
# "first-start.sh install" runs at the end of the installation and puts this
# script into the new system. There it runs once, takes away the setup partition
# and gives its space to the system.
set -uo pipefail
here=/etc/zorvakos-setup
unit=/etc/systemd/system/zorvakos-setup.service

if [[ ${1:-} == install ]]; then
    set -e
    repo=/run/install/repo
    root=/mnt/sysroot
    mkdir -p "$root$here"
    cp "$repo/zorvak/first-start.sh" "$repo/zorvak/windows.conf" "$root$here/"
    cat > "$root$unit" << UNIT
[Unit]
Description=Remove the ZorvakOS setup partition
Before=display-manager.service
[Service]
Type=oneshot
ExecStart=/bin/bash $here/first-start.sh
[Install]
WantedBy=multi-user.target
UNIT
    chroot "$root" systemctl enable zorvakos-setup.service
    chroot "$root" restorecon -RF "$here" /etc/systemd/system
    # The new system has its own start entry by now.
    entry=$(efibootmgr | sed -n 's/^Boot\([0-9A-F]\{4\}\).*ZorvakOS Setup.*/\1/p' | head -n 1)
    [[ -z $entry ]] || efibootmgr -q -B -b "$entry"
    exit
fi

# shellcheck disable=SC1091 # made in Windows
. "$here/windows.conf"

# The language and keyboard of Windows; the installer leaves them out of this kind of system.
layouts='' variants='' options=''
while IFS= read -r one; do # "de" or "ch (fr)"
    variant=''
    [[ $one != *\(* ]] || variant=${one#*\(}
    layouts+=${layouts:+,}${one%% *}
    variants+=,${variant%\)}
done <<< "${KEYBOARD//,/$'\n'}"
variants=${variants#,}
[[ $layouts != *,* ]] || options=grp:alt_shift_toggle
localectl set-x11-keymap "$layouts" pc105 "$variants" "$options"
if [[ $layouts != us && ! -e /etc/xdg/kxkbrc ]]; then # the desktop has its own list
    printf '[Layout]\nUse=true\nLayoutList=%s\nVariantList=%s\nResetOldOptions=true\nOptions=%s\n' "$layouts" "$variants" "$options" > /etc/xdg/kxkbrc
fi
localectl set-locale "LANG=$LANGUAGE"

part=$(lsblk -lnpo NAME,PARTUUID | awk -v id="$SETUP_ID" '$2 == id { print $1 }')
if [[ -n $part ]]; then
    findmnt "$part" > /dev/null && umount "$part"
    # It holds the hash of the password.
    if mount "$part" /mnt; then
        shred -u /mnt/zorvak.ks
        umount /mnt
    fi
    sfdisk --no-reread --force --delete "/dev/$(lsblk -no PKNAME "$part")" "$(cat "/sys/class/block/${part#/dev/}/partition")" || exit 1
    partx -d "$part"
fi

root=$(findmnt -no SOURCE /sysroot | sed 's/\[.*//')
number=$(cat "/sys/class/block/${root#/dev/}/partition") || exit 1
disk=/dev/$(lsblk -no PKNAME "$root" | head -n 1)
echo ', +' | sfdisk --no-reread --force -N "$number" "$disk"
partx -u "$root"
btrfs filesystem resize max /var || exit 1 # the same file system as /sysroot, which is read-only

systemctl disable zorvakos-setup.service
rm -rf "$unit" "$here"
