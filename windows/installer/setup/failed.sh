#!/bin/bash
# Runs when the installer fails. Goes back to Windows if it is still there.
repo=/run/install/repo
own=$repo/zorvak
mount -o remount,rw "$repo"
cp /tmp/*.log "$own/" 2> /dev/null
# shellcheck disable=SC1091 # made in Windows
. "$own/windows.conf"
partprobe 2> /dev/null
udevadm settle
if lsblk -lno PARTUUID | grep -qx "$WINDOWS_ID"; then
    rm -f "$own/started"
    efibootmgr -q -o "$(cat "$own/order")"
    echo "The installer had a problem before it erased anything. Its logs are in the folder zorvak on the drive ZORVAKSETUP." > "$own/result.txt"
    sync
    reboot -f
fi
sync
