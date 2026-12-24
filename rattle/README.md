# Parts of ZorvakOS in Rattle

[Rattle](https://github.com/anthropics/rattle) is a language whose compiler checks proofs of what a program does.
This folder is for small, critical parts of ZorvakOS. It is an experiment: nothing here is in the system image yet.

Rattle is an unmaintained research preview with known holes and no security audit. A proof here is about the
system calls that a program makes. It relies on Rattle's
[assumptions](https://github.com/anthropics/rattle/blob/main/rattle/docs/THREAT_MODEL.md) about Linux and the
processor, and says nothing about the rest of ZorvakOS.

`build-toolchain.sh` builds the compiler from source, and the "Build Rattle" workflow runs it.
