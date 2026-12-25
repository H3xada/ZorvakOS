#!/bin/bash
# Runs the emergency stop on real control groups. It needs root, and a machine that has no agentd: a throwaway one.
# test.sh PROGRAM
set -euo pipefail

program=$(realpath "$1")
service=/sys/fs/cgroup/system.slice/agentd.service
state=/var/lib/agentd
if [ -e "$service" ] || [ -e "$state" ]; then
    echo "error: this machine has an agentd" >&2
    exit 2
fi

# check NAME COMMAND..
check() {
    if "${@:2}"; then echo "ok: $1"; else echo "FAILED: $1"; exit 1; fi
}

set_up() {
    mkdir -p "$service/agents" "$state"
    rm -f "$state/stopped"
}

# Starts a process in the agents' group, with a child that has left its session.
start_agent() {
    # shellcheck disable=SC2016
    setsid bash -c 'echo $$ > "$1/agents/cgroup.procs"; setsid sleep 1000 & exec sleep 1000' _ "$service" &
}

count() { wc -l < "$service/agents/cgroup.procs"; }
has() { [ "$(count)" = "$1" ]; }

# Linux needs a moment to end what it was told to kill.
becomes_empty() {
    for _ in {1..50}; do
        if has 0; then return; fi
        sleep 0.1
    done
    return 1
}

run() {
    status=0
    "$program" || status=$?
}

set_up
start_agent
sleep 0.5
check "two agent processes run" has 2
run
check "it reports success" [ $status = 0 ]
check "agents are blocked" [ -e "$state/stopped" ]
check "every agent process is gone" becomes_empty

set_up
(sleep 0.1; start_agent) &
run
check "it reports success with nothing to end at first" [ $status = 0 ]
check "an agent that started late is gone too" becomes_empty

set_up
rmdir "$service/agents"
run
check "it reports a failure without the agents' group" [ $status = 1 ]
check "it still blocks agents then" [ -e "$state/stopped" ]

set_up
rm -r "$state"
start_agent
sleep 0.5
check "two agent processes run again" has 2
run
check "it reports a failure if it can't block agents" [ $status = 1 ]
check "it still ends every agent process then" becomes_empty

rmdir "$service/agents" "$service"
echo "All checks passed"
