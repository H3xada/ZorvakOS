# ZorvakOS

A Linux desktop that AI agents can fully control. It is built on [Bazzite](https://bazzite.gg), which
also runs many Windows programs, and adds one service, `agentd`. Agents reach it through an MCP server
or a command line. The owner can stop them, undo what they did, and read a log of every action.

This is an early version. Not tested yet: starting the finished system, opening `.exe` files, taking
pictures of the screen, and joining Wi-Fi.

## Install

Try it in a virtual machine with UEFI, 8 GB of memory and a 64 GB disk, and share no folders with it.

**From the installer.** Open the newest installer under
[Releases](https://github.com/H3xada/ZorvakOS/releases), download all of its files into one folder, and
open `join-iso.cmd` on Windows. It makes `ZorvakOS.iso`. To make a new installer, run the "Build
installer" workflow under Actions.

**From Bazzite.** Install the KDE edition of Bazzite, then run this and restart:

```bash
sudo bootc switch ghcr.io/h3xada/zorvakos:latest
```

While the image is private, a machine needs access to `ghcr.io` for this and for system updates.

## Connect an agent

`agentd-mcp` is an MCP server that talks over stdin and stdout. For Claude Code:

```bash
claude mcp add zorvakos -- agentd-mcp
aictl agent claude
```

Starting the agent with `aictl agent` puts the agent itself under the stop button, as well as what it
does through `agentd`. Members of the `wheel` group may use `agentd`; it gives them root without a
password.

Every MCP tool is also a command:

```bash
aictl run "dnf5 --version"          # any command, as root
aictl file write ~/note.txt "hello"
aictl app install org.mozilla.firefox
aictl exe run ~/Downloads/setup.exe
aictl screen find "Save"
aictl screen click 640 400
aictl --help
```

## Stop, undo, log

| Do this | To |
| --- | --- |
| Press Meta+Shift+Escape, or `aictl stop` | End everything agents are running and block them, also after a restart |
| `aictl resume` | Let them work again |
| `aictl undo` | Undo the latest action |
| `aictl restore-points`, `aictl restore NUMBER` | Go back to an earlier point |
| `aictl log` | See every action |

What this cannot do:

- An agent has root. One that sets out to can switch off the stop button, the log and the restore
  points. In a virtual machine, take a snapshot from outside; that one is out of its reach.
- Undoing a command or a Windows program puts home folders and `/etc` back to how they were before it.
  Your own changes there since then go too. A restore point is made first, so you can go forward again.
- Undo does not cover the rest of `/var`, system updates (use `aictl system rollback`), or anything that
  left the computer, such as a sent message.
- Installing or removing a program from Flathub runs to its end even when you press stop.

## Development

```bash
cd agentd
python3 -m venv .venv
.venv/bin/pip install -c ../build_files/constraints.txt -e ".[test]"
.venv/bin/pytest
```

Some tests need root, a Btrfs folder in `AGENTD_TEST_BTRFS` and a cgroup v2 folder in
`AGENTD_TEST_CGROUP`; `.github/workflows/build.yml` sets both up.

The system itself is defined in `Containerfile`, `build_files/build.sh` and `system_files/`, which started
from the [Universal Blue image template](https://github.com/ublue-os/image-template) (Apache-2.0).
