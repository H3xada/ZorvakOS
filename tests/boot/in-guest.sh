#!/bin/bash
# Runs as root inside the freshly started system, started by run.sh next to it.
# Writes one PASS or FAIL line per check to results.txt in the folder given.
out=$1
date >> "$out/starts.txt"
results=$out/results.txt
rm -f "$results"
export HOME=/root

check() { # NAME COMMAND...
    local name=$1 output
    shift
    if output=$("$@" 2>&1); then
        echo "PASS $name"
    else
        echo "FAIL $name: $(tr '\n' ' ' <<< "$output" | tail -c 600)"
    fi | tee -a "$results"
}
has() { grep -qF -- "$1"; }
milliseconds() { echo $(($(date +%s%N) / 1000000)); }

# The control service answers while the system is still starting.
timeout 60 bash -c 'until aictl status; do sleep 0.2; done' > "$out/first-status.txt" 2>&1
echo "state when agentd first answered: $(systemctl is-system-running)" >> "$out/first-status.txt"
systemctl is-system-running --wait > "$out/state.txt"
systemctl --failed --no-legend --plain >> "$out/state.txt"
journalctl -b --no-pager > "$out/journal-start.txt"
stamp() { systemctl show -P ActiveEnterTimestampMonotonic "$1"; }
before_login() { [[ $(stamp agentd.service) -gt 0 && $(stamp agentd.service) -lt $(stamp multi-user.target) ]]; }
check "agentd starts before the login screen" before_login
{ stamp agentd.service; stamp basic.target; stamp multi-user.target; } > "$out/stamps.txt"

check "home folders can be snapshotted" bash -c "aictl status | grep -q '\"restore_points_cover_home\": true'"
check "stop reaches child processes" bash -c "aictl status | grep -q '\"stop_reaches_child_processes\": true'"
aictl overview > "$out/overview.json" 2>&1
check "overview" jq -e '.kernel and (.disks | length > 0)' "$out/overview.json"
aictl boot status > "$out/boot.json" 2>&1
check "boot status" jq -e '.versions[0].running' "$out/boot.json"
arguments() {
    aictl boot arguments --add zorvak.test=1 && rpm-ostree kargs | has zorvak.test=1 &&
        aictl undo && ! rpm-ostree kargs | has zorvak.test=1
}
check "boot arguments change and undo" arguments
setting() {
    local before
    before=$(sysctl -n vm.swappiness)
    aictl kernel setting-set vm.swappiness 42 && [[ $(sysctl -n vm.swappiness) == 42 ]] &&
        aictl undo && [[ $(sysctl -n vm.swappiness) == "$before" ]]
}
check "kernel setting changes and undoes" setting
module() { aictl kernel module dummy load && [[ -d /sys/module/dummy ]] && aictl undo && [[ ! -d /sys/module/dummy ]]; }
check "kernel driver loads and undoes" module
check "devices and drivers" bash -c "aictl device-list | grep -q 'Kernel driver in use'"
service() {
    aictl service create zt 'echo ran > /run/zt-ran; sleep 600' && aictl wait-for file /run/zt-ran --timeout 20 | has true &&
        systemctl is-active zt && aictl undo && ! systemctl is-active zt && [[ ! -e /etc/systemd/system/zt.service ]]
}
check "service is created and undone" service
firewall() {
    aictl network firewall 899/tcp open && firewall-cmd --query-port=899/tcp &&
        aictl undo && ! firewall-cmd --query-port=899/tcp
}
check "firewall opens and undoes" firewall
user() { aictl user add zorvakuser --password zt-only-for-this-vm --admin && id zorvakuser | has wheel && aictl undo && ! id zorvakuser; }
check "user is added and undone" user
restore() {
    echo keep > /var/home/keep && aictl run 'rm /var/home/keep; echo x > /etc/zt' && aictl undo &&
        [[ $(< /var/home/keep) == keep && ! -e /etc/zt ]]
}
check "undo brings home folders and /etc back" restore
# The time machine: the agent's work goes, what the person saved meanwhile and later stays.
time_machine() {
    local home=/var/home/person-test number
    mkdir -p $home && echo before | tee $home/agent $home/later $home/meanwhile > /dev/null || return
    AGENTD_AGENT=claude aictl run "cd $home && echo agent > agent && echo agent > later && sleep 3 && mkdir made && echo x > made/x" &
    sleep 1.5
    python3 -c "import time; f = open('$home/meanwhile', 'w'); f.write('mine'); f.close(); time.sleep(3)"
    wait %% || return
    echo mine > $home/later
    aictl timeline list --count 1 --json | tee "$out/timeline.json"
    number=$(jq '.steps[0].step' "$out/timeline.json")
    aictl timeline preview "$number" | tee -a "$out/timeline.json"
    aictl timeline go-back "$number" | tee -a "$out/timeline.json" | has '"file_count": 3' &&
        [[ $(< $home/agent) == before && $(< $home/later) == mine && $(< $home/meanwhile) == mine && ! -e $home/made ]]
}
check "going back leaves the person's own work alone" time_machine
disk() {
    truncate -s 200M /var/tmp/d.img && local loop && loop=$(losetup --find --show /var/tmp/d.img) &&
        aictl disk format "$loop" ext4 --label ZT && aictl disk mount "$loop" --folder /mnt/zt && findmnt /mnt/zt &&
        aictl undo && ! findmnt /mnt/zt
}
check "disk is formatted, mounted and undone" disk
check "system log" bash -c "aictl system log --service agentd.service | grep -q 'agentd is ready'"
package() { aictl package install ncdu && ncdu --version; }
check "system package works without a restart" package
stop() {
    aictl job start 'exec sleep 7777' && aictl stop && sleep 1 && ! pgrep -f '^sleep 7777' &&
        ! aictl run true && aictl resume && aictl run true
}
check "stop ends agent work and resume allows it again" stop
asking() {
    local number
    touch /root/keep && aictl permission set ask delete || return
    aictl run 'aictl file delete /root/keep' > "$out/asking.txt" 2>&1 &
    timeout 20 bash -c 'until aictl approval list | grep -q /root/keep; do sleep 0.2; done' && [[ -e /root/keep ]] || return
    number=$(aictl approval list --json | jq '.[0].id')
    ! aictl run "aictl approval answer $number yes" && [[ -e /root/keep ]] && aictl approval answer "$number" yes || return
    timeout 10 bash -c 'while [[ -e /root/keep ]]; do sleep 0.2; done'
}
check "an agent asks first and cannot answer itself" asking
aictl permission set full > /dev/null
phone() {
    local address base
    ! aictl run 'aictl phone on' && aictl phone on && sleep 2 && [[ $(stat -c %U "/proc/$(systemctl show -P MainPID zorvak-phone)") == zorvak-phone ]] || return
    address=$(aictl phone pair --json | jq -r .address)
    base=${address%/#*}
    ask() { curl -sk --max-time 10 -b "$out/jar" -c "$out/jar" -H 'X-Zorvak: 1' -H "Origin: $base" -d "$2" "$base/$1"; }
    ask act '{"action": "stop"}' | has "not paired" && ask pair "{\"code\": \"${address#*#}\", \"name\": \"Test\"}" | has true || return
    firewall-cmd --query-port=7433/tcp && ask act '{"action": "stop"}' && ! aictl run true || return
    ask act '{"action": "resume"}' && aictl run true && ask alerts '{}' | has key || return
    grep VmRSS "/proc/$(systemctl show -P MainPID zorvak-phone)/status" > "$out/phone.txt"
    aictl phone off && ! curl -sk --max-time 5 "$base/" && ! firewall-cmd --query-port=7433/tcp && rm "$out/jar"
}
check "a paired phone stops and resumes agents" phone
{ journalctl -u zorvak-phone --no-pager | tail -n 20; command -v tailscale; tailscale version; } >> "$out/phone.txt" 2>&1
mcp() {
    printf '%s\n' '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"t","version":"1"}}}' \
        '{"jsonrpc":"2.0","method":"notifications/initialized"}' '{"jsonrpc":"2.0","id":2,"method":"tools/list"}' |
        (cat; sleep 5) | timeout 20 agentd-mcp | grep -q '"overview"'
}
check "MCP server answers" mcp

# An open model, with one that is tiny and talks nonsense in place of a real one.
model_ready() {
    local models=/var/lib/zorvak-models
    mkdir -p $models/tiny && cp "$out/tiny.gguf" $models/tiny/ && chmod -R a+rX $models &&
        echo '{"source": "", "license": "none", "size": 1, "file": "tiny.gguf"}' > $models/tiny/about.json &&
        aictl model use tiny && aictl model start | has '"context": 16384'
}
check "an open model starts in its sandbox" model_ready
model_answers() {
    curl -sS --fail --unix-socket /run/zorvak-model/model.sock http://localhost/v1/chat/completions \
        -d '{"messages": [{"role": "user", "content": "hi"}], "max_tokens": 5}' | jq -e '.choices[0].message'
}
check "the open model answers" model_answers
model_private() {
    ! runuser -u nobody -- curl -sS --unix-socket /run/zorvak-model/model.sock http://localhost/health &&
        [[ $(readlink "/proc/$(systemctl show -P MainPID zorvak-model.service)/ns/net") != $(readlink /proc/self/ns/net) ]]
}
check "only administrators reach the model, and it has no network" model_private
{ journalctl -q -b --no-pager -o cat -u zorvak-model.service; /usr/libexec/zorvak-llama/llama-server --list-devices; } > "$out/model.txt" 2>&1
aictl model remove tiny > /dev/null

# How much one call for many actions saves, before any AI model time.
steps=$(jq -nc '[range(20) | {action: "file_read", args: {path: "/etc/os-release"}}]')
start=$(milliseconds)
for _ in {1..20}; do aictl file read /etc/os-release > /dev/null; done
middle=$(milliseconds)
aictl batch "$steps" > /dev/null
echo "20 reads: one by one $((middle - start)) ms, in one batch $(($(milliseconds) - middle)) ms" > "$out/speed.txt"
start=$(milliseconds)
aictl run true
echo "one command with a restore point: $(($(milliseconds) - start)) ms" >> "$out/speed.txt"

# The desktop.
useradd --create-home --groups wheel tester
echo 'tester:zt-only-for-this-vm' | chpasswd
# run.sh takes a picture from outside when it sees this line.
picture() { printf '\nPICTURE %s\n' "$1" > /dev/ttyS0; sleep 4; }
systemctl restart display-manager.service
sleep 25
picture sign-in
mkdir -p /etc/sddm.conf.d /etc/plasmalogin.conf.d
printf '[Autologin]\nUser=tester\nSession=plasma\n' |
    tee /etc/sddm.conf.d/zz-test.conf /etc/plasmalogin.conf.d/zz-test.conf >> /etc/plasmalogin.conf
runuser -u tester -- kwriteconfig6 --file kscreenlockerrc --group Daemon --key Autolock false
systemctl restart display-manager.service
check "desktop starts" timeout 180 bash -c "until pgrep -u tester plasmashell && aictl screen windows; do sleep 2; done"
sleep 15
# The agent home opens by itself at the first sign-in, and only then.
as_tester() {
    local run
    run=/run/user/$(id -u tester)
    runuser -u tester -- env "XDG_RUNTIME_DIR=$run" "DBUS_SESSION_BUS_ADDRESS=unix:path=$run/bus" "$@"
}
home_opens() { aictl wait-for control "$1" --app-name zorvak-agent-home --timeout 40 | has true; }
check "the agent home opens at the first sign-in" home_opens "Install and sign in"
aictl screen shot --output "$out/agent-home.jpg" > /dev/null 2>&1
aictl screen tree --app-name plasmashell > "$out/bar.txt" 2>&1
home_closes() { aictl screen press "Not now" --app-name zorvak-agent-home; sleep 2; ! pgrep -u tester -f '^/usr/bin/zorvak-agent-home'; }
check "the agent home closes" home_closes
check "the agent home does not open by itself again" as_tester timeout 10 zorvak-agent-home --first-time
# A stand-in for Claude Code that says it is signed in, because the test has no account.
stand_in=/var/home/tester/.local/bin/claude
as_tester mkdir -p "${stand_in%/*}"
cat > "$stand_in" << 'END'
#!/bin/bash
[[ $1 == auth ]] && { echo '{"loggedIn": true, "email": "someone@example.com"}'; exit; }
printf '%s\n' "$AGENTD_AGENT" "${@: -1}" > ~/agent-task
sleep 600
END
chmod 0755 "$stand_in"
home_starts() {
    aictl app open zorvak-agent-home && home_opens "Use Claude" && aictl screen press "Use Claude" --app-name zorvak-agent-home &&
        aictl screen fill "What do you want done?" "Make a folder" --app-name zorvak-agent-home &&
        aictl screen shot --output "$out/agent-home-task.jpg" > /dev/null 2>&1 &&
        aictl screen press Start --app-name zorvak-agent-home
    aictl wait-for file /var/home/tester/agent-task --timeout 30 | has true || return
    [[ $(< /var/home/tester/agent-task) == $'claude\nMake a folder' ]]
}
check "the agent home hands a task to the agent" home_starts
sleep 2
aictl screen shot --output "$out/agent-started.jpg" > /dev/null 2>&1
home_stops() { aictl stop && sleep 1 && ! pgrep -u tester -f "$stand_in" && aictl resume; }
check "stop ends an agent that the agent home started" home_stops
rm "$stand_in"
# A recording takes the place of a voice, and goes in through a microphone that is none.
speech() {
    local folder=/var/home/tester/speech heard
    as_tester mkdir -p "$folder" && as_tester mkfifo "$folder/done" &&
        curl -fsSL --retry 3 -o "$folder/voice.wav" https://raw.githubusercontent.com/ggml-org/whisper.cpp/v1.8.0/samples/jfk.wav &&
        as_tester pactl load-module module-null-sink sink_name=voice && as_tester pactl set-default-source voice.monitor || return
    as_tester env HOME=/var/home/tester sh -c \
        "exec /usr/libexec/agentd/bin/python3 -m agentd.agent_home listen < $folder/done > $folder/heard 2>&1" &
    exec 9> "$folder/done"
    timeout 300 bash -c "until grep -q listening $folder/heard; do sleep 0.5; done" &&
        as_tester paplay --device=voice "$folder/voice.wav"
    echo >&9
    exec 9>&-
    wait $!
    heard=$(tail -n 1 "$folder/heard")
    echo "$heard" | tee "$out/speech.txt"
    grep -qi "what you can do for your country" <<< "$heard"
}
check "what is said is written down" speech
check "picture of the screen" aictl screen shot --output "$out/desktop.jpg"
ours() {
    as_tester gdbus call --session --dest org.kde.plasmashell --object-path /PlasmaShell \
        --method org.kde.PlasmaShell.evaluateScript 'print(panels()[0].widgets().map(w => w.type).join(" "))' > "$out/panel.txt" 2>&1
    has org.zorvakos.launcher < "$out/panel.txt" && has org.zorvakos.agents < "$out/panel.txt"
}
check "the bar, launcher and agent panel are ours" ours
frames() { grep -q org.zorvakos.shadow "/proc/$(pgrep -x -u tester kwin_wayland)/maps"; }
check "the window frames are ours" frames
colours() { [[ $(as_tester kreadconfig6 --file kdeglobals --group Colors:Window --key DecorationFocus) == 229,19,43 ]]; }
check "the colours are ours after signing in" colours
red() {
    /usr/libexec/agentd-screen/bin/python3 -c 'import sys; from PIL import Image
picture = Image.open(sys.argv[1]).convert("RGB")
red, green, blue = picture.getpixel((12, picture.height - 12))
sys.exit(0 if red > 180 and green < 80 and blue < 90 else f"The launcher is {red}, {green}, {blue}")' "$out/desktop.jpg"
}
check "agents see the red launcher in its real colour" red
broken() { ! journalctl -b --no-pager | grep -E '(org\.zorvakos|org/zorvakos)[^ ]*\.qml:[0-9]+'; }
check "the desktop's own parts report no errors" broken
edit() {
    aictl app open kwrite && aictl wait-for control "New File" --app-name kwrite --timeout 40 | has true &&
        aictl screen press "New File" --app-name kwrite
}
check "a program opens and a button is pressed by name" edit
aictl screen tree --app-name kwrite > "$out/kwrite-tree.txt" 2>&1
check "typing" aictl screen type "ZorvakOS can type"
sleep 2
aictl screen shot --output "$out/kwrite.jpg" > /dev/null 2>&1
picture working
question() {
    aictl run 'aictl person-ask "Delete the old photos?" --detail "240 files in Pictures/2019"' > "$out/question.txt" 2>&1 &
    timeout 10 bash -c 'until aictl approval list | grep -q photos; do sleep 0.2; done' && sleep 3 && picture question &&
        aictl approval answer "$(aictl approval list --json | jq '.[0].id')" no && wait $! && has '"no"' < "$out/question.txt"
}
check "a question shows on the desktop" question
background() {
    local own=/var/home/tester/own.jpg first
    install -o tester -m 0600 "$out/desktop.jpg" "$own" && first=$(aictl background show) &&
        aictl background set --desktop "$own" --lock "$own" | has "\"lock\": \"$own\"" && picture background &&
        aictl undo && [[ $(aictl background show) == "$first" ]]
}
check "the background changes and undoes" background
lock() {
    loginctl lock-sessions && timeout 20 bash -c 'until pgrep -u tester kscreenlocker_g; do sleep 1; done' && sleep 4 &&
        picture lock && loginctl unlock-sessions && sleep 2 && ! pgrep -u tester kscreenlocker_g
}
check "the screen locks and unlocks" lock
check "the lock screen is ours" bash -c "! journalctl -b --no-pager | grep -iE 'lockscreen.*(error|fallback|outdated)'"

# The ZorvakOS browser.
cat > /var/home/tester/shop.html << 'EOF'
<title>Shop</title><label>Email <input></label><p id=r>Waiting</p>
<button onclick="r.textContent = 'Paid by ' + document.querySelector('input').value">Pay</button>
EOF
chown tester: /var/home/tester/shop.html
browser() {
    aictl browser open file:///var/home/tester/shop.html > "$out/browser.txt" && has 'button "Pay"' < "$out/browser.txt" &&
        aictl browser fill '{"Email": "a@b.c"}' && aictl browser press Pay | has "Paid by a@b.c"
}
check "the browser opens a page, fills it in and presses a button" browser
sleep 2
aictl screen shot --output "$out/browser.jpg" > /dev/null 2>&1
check "the browser's page is in the live copy of the screen" grep -q "Paid by" /run/agentd/screen.txt

# The ZorvakOS terminal and editor, shared with the person.
terminal() {
    aictl shell session work --on-screen --command 'echo shared-42; id -un; false' > "$out/terminal.txt" &&
        has 'shared-42\ntester' < "$out/terminal.txt" && has '"exit_code": 1' < "$out/terminal.txt" &&
        aictl shell list | has '"name": "work"'
}
check "an agent works in a terminal on the screen" terminal
check "the terminal's text is in the live copy of the screen" bash -c "sleep 4; grep -q 'terminal line .shared-42' /run/agentd/screen.txt"
sleep 1
aictl screen shot --output "$out/terminal.jpg" > /dev/null 2>&1
typed() { aictl screen focus zorvak-terminal; aictl screen type "ls /nowhere-at-all" && aictl screen key Return && aictl wait-for event nowhere-at-all --timeout 10; aictl events | has "ls /nowhere-at-all"; }
check "what is typed in the terminal and fails is news" typed
stop_terminal() {
    aictl shell session other --on-screen --command true | has '"output": ""' && aictl shell session work --command 'sleep 8888' --timeout 1 &&
        pgrep -f '^sleep 8888' && aictl stop && sleep 1 && ! pgrep -f '^sleep 8888'
    local ended=$?
    aictl resume && aictl shell list | has '"name": "other"' && return "$ended"
}
check "stop ends an agent's command in a terminal but leaves the other terminals" stop_terminal
editor() {
    printf 'one\ntwo\n' > /var/home/tester/notes.txt && chown tester: /var/home/tester/notes.txt &&
        aictl editor open --path /var/home/tester/notes.txt > "$out/editor.txt" && aictl editor edit two zwei &&
        aictl editor read | has zwei && has two < /var/home/tester/notes.txt &&
        aictl editor save && has zwei < /var/home/tester/notes.txt && [[ $(stat -c %U /var/home/tester/notes.txt) == tester ]]
}
check "an agent edits a file in the editor on the screen" editor
sleep 2
aictl screen shot --output "$out/editor.jpg" > /dev/null 2>&1

# The files app.
files() {
    mkdir -p /var/home/tester/Documents && aictl files open /var/home/tester/shop.html | has '"/var/home/tester/shop.html"' &&
        aictl files change copy shop.html --to /var/home/tester/Documents && [[ -f /var/home/tester/Documents/shop.html ]] &&
        aictl undo && [[ ! -e /var/home/tester/Documents/shop.html ]] &&
        aictl files command details | has details
}
check "the files app shows, copies and changes its view" files
sleep 2
aictl screen shot --output "$out/files.jpg" > /dev/null 2>&1

# Two agents at once, each on a hidden desktop, while the person's own stays as it is.
cat > /var/tmp/helper << 'AGENT'
#!/bin/bash
file=$HOME/$AGENTD_DESK.txt
echo > "$file"
aictl app open kwrite "$file" > /dev/null
aictl wait-for control Save --timeout 60 > /dev/null
aictl screen type "written on $AGENTD_DESK"
aictl screen press Save > /dev/null
aictl screen shot --output "/var/tmp/$AGENTD_DESK.jpg" > /dev/null
aictl browser open file:///var/home/tester/shop.html | grep -o 'button "Pay"'
aictl desk list > "/var/tmp/$AGENTD_DESK.desks"
sleep 3
aictl screen windows
AGENT
chmod 755 /var/tmp/helper
team() {
    local before
    before=$(aictl screen windows)
    aictl team start one two --agent /var/tmp/helper && aictl team wait --timeout 150 > "$out/team.txt" &&
        has 'agent-1.txt' < "$out/team.txt" && has 'agent-2.txt' < "$out/team.txt" && ! has '"failed"' < "$out/team.txt" &&
        has "written on agent-1" < /var/home/tester/agent-1.txt && has "written on agent-2" < /var/home/tester/agent-2.txt &&
        [[ $(grep -o 'button \\"Pay' "$out/team.txt" | wc -l) == 2 && $(aictl screen windows) == "$before" ]] && ! aictl events | grep 'Window opened.*agent-1.txt'
}
check "two agents work at once on hidden desktops" team
cat /var/tmp/agent-*.desks > "$out/desks.txt"
check "a picture of a hidden desktop" test -s /var/tmp/agent-1.jpg
cp /var/tmp/agent-1.jpg "$out/hidden-desktop.jpg"
printf '#!/bin/bash\nexec sleep 6666\n' > /var/tmp/sleeper && chmod 755 /var/tmp/sleeper
stop_one() {
    aictl team start one two --agent /var/tmp/sleeper && sleep 2 && aictl stop --desk agent-1 && sleep 1 &&
        [[ $(pgrep -fc '^sleep 6666') == 1 ]] && aictl run true
    local ended=$?
    aictl stop --desk agent-2
    return "$ended"
}
check "one agent of a team is stopped alone" stop_one
no_rest() { sleep 1; ! pgrep -af '^kwin_wayland --virtual' && ! grep /run/agentd/desks /proc/mounts && [[ -z $(ls -A /run/agentd/desks) ]]; }
check "nothing of a hidden desktop stays behind" no_rest

# Settings and the store.
settings() {
    aictl setting list > "$out/settings.json" && aictl setting change '{"night light": "on", "volume": "35", "screen-off": "30"}' &&
        aictl setting find "night light" | has '"value": "on"' && aictl undo && aictl setting find "night light" | has '"value": "off"'
}
check "settings change by name and undo" settings
settings_app() { aictl setting show --page sound && aictl wait-for control "Do not disturb" --timeout 40 | has true; }
check "the Settings app shows a page" settings_app
sleep 2
aictl screen shot --output "$out/settings.jpg" > /dev/null 2>&1
memory() {
    aictl memory save "Likes zorvak tests" && ! aictl memory save "password: zorvak1" && as_tester aictl memory find | has "Likes zorvak tests" &&
        aictl overview | has "Likes zorvak tests" && [[ $(stat -c %a "/var/lib/agentd/memory/$(id -u tester).json") == 600 ]]
}
check "agents share a memory that refuses passwords" memory
memory_page() { aictl setting show --page memory && aictl wait-for control "Likes zorvak tests" --timeout 40 | has true; }
check "the Settings app shows the memory" memory_page
sleep 2
aictl screen shot --output "$out/memory.jpg" > /dev/null 2>&1
search() { aictl app search firefox > "$out/store.json" && has org.mozilla.firefox < "$out/store.json" && has windows:Mozilla.Firefox < "$out/store.json"; }
check "the store finds Linux and Windows programs" search
linux_app() { aictl app install org.gnome.Calculator && aictl app list | has org.gnome.Calculator && aictl app remove org.gnome.Calculator; }
check "the store installs and removes a Linux program" linux_app
store_app() { aictl app show && aictl wait-for control "Search programs" --timeout 40 | has true; }
check "the Store app opens" store_app
sleep 3
aictl screen shot --output "$out/store.jpg" > /dev/null 2>&1

# The time machine with its pictures, and its window.
pictures() {
    AGENTD_AGENT=claude aictl screen key Escape && sleep 5 &&
        aictl timeline picture "$(aictl timeline list --json | jq '[.steps[] | select(.picture)][0].step')" --output "$out/remembered.jpg"
}
check "the timeline has a picture of the screen after a step" pictures
timeline_app() { aictl app open zorvak-timeline && aictl wait-for control "Search steps and files" --timeout 40 | has true; }
check "the Time machine app opens" timeline_app
sleep 3
aictl screen shot --output "$out/timeline.jpg" > /dev/null 2>&1
aictl run "du -sh /var/lib/agentd/history; ls /var/lib/agentd/history/pictures | wc -l; journalctl -u agentd --no-pager | grep -iE 'history|timeline' | tail -20" > "$out/history.txt" 2>&1
pkill -f zorvak-timeline || true

# Skills and automations.
skill() {
    local seen
    seen=$(aictl skill details file-away | jq -r .seen) && aictl skill install file-away --seen "$seen" &&
        runuser -u tester -- test -e /var/home/tester/.agents/skills/file-away/SKILL.md
}
check "a skill is read and installed" skill
automation() {
    runuser -u tester -- mkdir -p /var/home/tester/In &&
        aictl automation add Bills "file in /var/home/tester/In named *.pdf" --skill file-away \
            --inputs '{"folder": "/var/home/tester/Filed"}' && sleep 1 &&
        runuser -u tester -- cp /etc/os-release /var/home/tester/In/bill.pdf &&
        aictl wait-for file "/var/home/tester/Filed/$(date +%Y-%m)/bill.pdf" --timeout 20 | has true
}
check "an automation files a new file away" automation
# Someone teaches: a mouse and keyboard made with uinput, so all of the way from the kernel to the steps is tried.
teach() {
    local place size
    aictl app open kwrite && aictl wait-for control "New File" --timeout 40 | has true || return
    sleep 2
    place=$(aictl screen tree --app-name kwrite | sed -n 's/.*"New File".* at \([0-9]*,[0-9]*\)$/\1/p' | head -n 1)
    size=$(as_tester WAYLAND_DISPLAY=wayland-0 QT_QPA_PLATFORM=wayland kscreen-doctor -j 2> /dev/null |
        jq -r '.outputs[0] | "\(.size.width / .scale),\(.size.height / .scale)"')
    echo "New File is at '$place' on a screen of '$size'"
    aictl teach start && sleep 2 && python3 "$out/hands.py" "$place" "${size:-1280,800}"
    aictl teach stop > "$out/taught.txt" && has "Press New File" < "$out/taught.txt" &&
        jq -e '.steps[] | select(.args.text == "hi")' "$out/taught.txt" &&
        aictl teach save say-hi "Says hi in the editor"
}
check "a shown task becomes steps" teach
aictl screen shot --output "$out/taught.jpg" > /dev/null 2>&1
pkill -KILL -u tester -x kwrite
repeat() { aictl skill run say-hi && aictl screen tree --app-name kwrite | has 'text="hi"'; }
check "a shown task is repeated" repeat
pkill -KILL -u tester -x kwrite
skills_app() { aictl skill suggest tidy-folder && aictl wait-for control "Install" --timeout 40 | has true; }
check "the Skills app shows what a skill may do" skills_app
sleep 2
aictl screen shot --output "$out/skills.jpg" > /dev/null 2>&1

# A real Windows program; the first start downloads Proton.
cp "$out/hello.exe" /var/home/tester/hello.exe
chown tester: /var/home/tester/hello.exe
exe() {
    aictl exe run /var/home/tester/hello.exe &&
        aictl wait-for file /var/home/tester/.local/share/agentd/prefixes/default/drive_c/zorvak.txt --timeout 600 | has true
}
check "a Windows .exe runs" exe
sleep 5
aictl screen shot --output "$out/exe.jpg" > /dev/null 2>&1
seen() { aictl wait-for control "$1" --timeout "${2:-30}" | has true; }
check "a Windows program's button is read" seen "Update now"
check "text a program draws itself is read" seen "Level 7 loaded" 60
aictl screen tree > "$out/screen.txt" 2>&1
press_exe() {
    aictl screen press "Update now" > "$out/press-exe.txt" &&
        { has "Could not reach the server" < "$out/press-exe.txt" || aictl wait-for control "Could not reach the server" --timeout 15 | has true; }
}
check "a Windows program's button is pressed and its message read" press_exe
check "the message is news" bash -c "aictl events | grep -q 'opened: .*Update failed'"
check "the live copy of the screen" bash -c "sleep 2; grep -q 'Update now' /run/agentd/screen.txt"
windows_app() {
    aictl app install windows:7zip.7zip && aictl app open windows:7zip.7zip && aictl wait-for event 7-Zip --timeout 60 | has true
}
check "the store installs a Windows program and it opens" windows_app
sleep 3
aictl screen shot --output "$out/windows-app.jpg" > /dev/null 2>&1
check "a Windows program is removed whole" bash -c "aictl app remove windows:7zip.7zip && ! aictl app list | grep -q 7zip"
notification() { as_tester notify-send "Backup done" "All files are safe" && sleep 1 && aictl events | has "Backup done - All files are safe"; }
check "notifications are news" notification
crash() { as_tester bash -c 'kill -SEGV $$'; sleep 5; aictl events | has "Program crashed: "; }
check "crashes are news" crash
failing() { aictl service create zf 'exit 3'; sleep 2; aictl events | has "zf.service"; }
check "failed services are news" failing
watch() { aictl screen watch --seconds 1 --pictures 3 --app-name "Hello from" --output "$out/watch.jpg" && [[ -s $out/watch-3.jpg ]]; }
check "several pictures of one window" watch
check "a picture of one spot" aictl screen shot --area 0,0,400,300 --output "$out/spot.jpg"
aictl events --count 200 > "$out/events.txt"
cp /run/agentd/screen.txt "$out/screen-live.txt"
# What agentd costs, right after agents worked and once they have been quiet for a while.
load() {
    local group used
    group=/sys/fs/cgroup$(systemctl show -P ControlGroup agentd.service)
    used=$(awk '/^usage_usec/ {print $2}' "$group/cpu.stat")
    sleep 20
    used=$(($(awk '/^usage_usec/ {print $2}' "$group/cpu.stat") - used))
    echo "$1: $((used / 200000))% of one processor core, $(($(< "$group/memory.current") / 1048576)) MB with files, $(awk '/^anon / {print int($2 / 1048576)}' "$group/memory.stat") MB without"
}
# The desktop, the browser, the files app and a Windows program are open now.
{ free -m; ps -eo rss,comm --sort=-rss | awk 'NR > 1 {used[$2] += $1} END {for (name in used) print int(used[name] / 1024) " MB " name}' |
    sort -rn | head -n 25; } > "$out/memory.txt"
# shellcheck disable=SC2009
ps -eo pid,rss,cputimes,args --sort=-rss | grep -E "agentd|look.exe" | cut -c1-160 > "$out/processes.txt"
load "after work" > "$out/load.txt"
sleep 130
load "quiet" >> "$out/load.txt"
tail -n 40 /var/lib/agentd/apps/*.log > "$out/programs.txt" 2>&1
aictl log --count 200 > "$out/actions.txt" 2>&1
journalctl -b --no-pager > "$out/journal.txt"
systemctl --failed --no-legend --plain > "$out/failed.txt"
journalctl -b --no-pager -p warning | tail -n 80 > "$out/journal-end.txt"
echo finished >> "$results"
