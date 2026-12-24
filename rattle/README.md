# Parts of ZorvakOS in Rattle

[Rattle](https://github.com/anthropics/rattle) is a language whose compiler checks proofs of what a program does.
This folder is for small, critical parts of ZorvakOS. It is an experiment: nothing here is in the system image yet.

Rattle is an unmaintained research preview with known holes and no security audit. A proof here is about the
system calls that a program makes. It relies on Rattle's
[assumptions](https://github.com/anthropics/rattle/blob/main/rattle/docs/THREAT_MODEL.md) about Linux and the
processor, and says nothing about the rest of ZorvakOS.

`build-toolchain.sh` builds the compiler from source, and the "Build Rattle" workflow runs it.

## The emergency stop

`stop/` blocks agents and ends everything that they started, without asking `agentd`, so it is meant to work
while that service hangs. **It is a draft: it hasn't been compiled, proved or tested yet.** `stop/specs/Lib.antt`
says what it should promise: whatever fails, it still tries every step, and status 0 means that every step worked.

## Extensions to Rattle

`extensions/cgroup-kill.patch` lets a program write to `cgroup.kill`. Rattle assumes that a program changes nothing
in `/sys`, so without this, no theorem covers the stop. The patch changes that written assumption, not a proof. We
argue that it is sound because this write only makes Linux send `SIGKILL` to the group's processes, and Rattle
already allows a process to be killed at any time. Nothing checks that argument.
