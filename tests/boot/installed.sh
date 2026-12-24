#!/bin/bash
# Runs as root inside a system that the installer made, started by run.sh.
out=$1
date >> "$out/starts.txt"
rm -f "$out/results.txt"
check() { # NAME COMMAND...
    local name=$1
    shift
    if "$@" > /dev/null 2>&1; then echo "PASS $name"; else echo "FAIL $name"; fi | tee -a "$out/results.txt"
}
check "agentd answers" timeout 60 bash -c 'until aictl status; do sleep 0.2; done'
systemctl is-system-running --wait > "$out/state.txt"
systemctl --failed --no-legend --plain > "$out/failed.txt"
bootc status --json | jq -r .spec.image.image > "$out/image.txt"
check "home folders can be snapshotted" bash -c "aictl status | grep -q '\"restore_points_cover_home\": true'"
check "the person's account is there" id tester
check "the login screen is up" systemctl is-active display-manager.service
check "a command runs as root" aictl run true
journalctl -b --no-pager -p warning | tail -n 80 > "$out/journal-end.txt"
echo finished >> "$out/results.txt"
