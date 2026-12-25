# Parts of ZorvakOS in Rattle

[Rattle](https://github.com/anthropics/rattle) is a language whose compiler checks proofs of what a program does.
This folder is for small, critical parts of ZorvakOS. It is an experiment: nothing here is in the system image yet.

Rattle is an unmaintained research preview with known holes and no security audit. A proof here is about the
system calls that a program makes. It relies on Rattle's
[assumptions](https://github.com/anthropics/rattle/blob/main/rattle/docs/THREAT_MODEL.md) about Linux and the
processor, and says nothing about the rest of ZorvakOS.

`build-toolchain.sh` builds the compiler from source, and the "Build Rattle" workflow runs it.

## The emergency stop

`stop/` blocks agents and ends everything that they started, without asking `agentd`, so it doesn't need that
service to answer. It has to run as root.

**Proved** (`stop/specs/Lib.antt` has the exact claim), about the system calls that it makes:

- It first tries to block agents, then to end what they run, and after a quarter of a second to end it again.
  If one step fails, it still tries the others.
- Status 0 means that Linux accepted every step.
- It makes no other kind of call, even if it is cut short, and it never panics.

**Not proved:** that Linux does what it was asked, that it ends in a given time, or that nothing escapes. A process with
root rights can leave the agents' control group, and then no stop that uses the group reaches it. Any program may
also run out of memory before its first step.

`stop/test.sh` runs it on real control groups, and `stop/variants.sh` checks that Rattle refuses six broken versions.
The "Prove Rattle parts" workflow does all of this.

## Extensions to Rattle

`extensions/cgroup-kill.patch` lets a program write to `cgroup.kill`. Rattle assumes that a program changes nothing
in `/sys`, so without this, no theorem covers the stop. The patch changes that written assumption, not a proof. We
argue that it is sound because this write only makes Linux send `SIGKILL` to the group's processes, and Rattle
already allows a process to be killed at any time. Nothing checks that argument.
