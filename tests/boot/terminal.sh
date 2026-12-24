#!/bin/bash
out=$1
date >> "$out/starts.txt"
export HOME=/root
timeout 60 bash -c 'until aictl status; do sleep 0.2; done' > /dev/null 2>&1
systemctl is-system-running --wait > /dev/null
useradd --create-home --groups wheel tester
printf '[Autologin]\nUser=tester\nSession=plasma\n' >> /etc/plasmalogin.conf
systemctl restart display-manager.service
timeout 180 bash -c "until pgrep -u tester plasmashell && aictl screen windows; do sleep 2; done" > /dev/null
sleep 15
run=/run/user/$(id -u tester)
as_tester() { runuser -u tester -- env "XDG_RUNTIME_DIR=$run" "DBUS_SESSION_BUS_ADDRESS=unix:path=$run/bus" "$@"; }
{
    set -x
    aictl shell session work --on-screen --command 'echo shared-42'
    ls -laZ "$run"
    ps -eo pid,user,label,args | grep -E 'agentd|kitty|kitten' | cut -c1-300
    for pid in $(pgrep -x kitty); do tr '\0' '\n' < "/proc/$pid/environ" | grep -E 'XDG|WAYLAND|DISPLAY|KITTY|HOME'; done
    timeout 10 kitten @ --to "unix:$run/zorvak-terminal.sock" ls | head -c 1500
    as_tester timeout 10 kitten @ --to "unix:$run/zorvak-terminal.sock" ls | head -c 300
    aictl shell list
    /usr/libexec/agentd/bin/python3 -c 'import pathlib
from agentd.terminal import Terminals
print(Terminals(lambda: next(iter(pathlib.Path("/run/user").glob("*/zorvak-terminal.sock")))).list())'
    ls -la /etc/xdg/kitty /var/home/tester/.config/kitty /etc/skel/.config
    getenforce
    ausearch -m avc -ts boot 2>/dev/null | tail -20
    journalctl -b --no-pager | grep -iE 'kitty|zorvak-terminal|run-p?[0-9]+.*service|avc' | tail -40
    printf 'one\ntwo\n' > /var/home/tester/notes.txt; chown tester: /var/home/tester/notes.txt
    aictl editor open --path /var/home/tester/notes.txt
    aictl editor edit two zwei
    aictl editor read
    aictl editor save
    cat /var/home/tester/notes.txt
    ls -laZ "$run"
    bootc usr-overlay
    cp -v /run/ztest/agentd/*.py "$(/usr/libexec/agentd/bin/python3 -c 'import agentd, os; print(os.path.dirname(agentd.__file__))')"/
    systemctl restart agentd; sleep 3
    aictl app install windows:7zip.7zip
    tail -n 25 /var/lib/agentd/apps/*.log
    aictl app open windows:7zip.7zip && aictl wait-for event 7-Zip --timeout 60
    aictl app remove windows:7zip.7zip
    set +x
} > "$out/console-terminal.txt" 2>&1
cp "$out/console-terminal.txt" "$out/image.txt"
