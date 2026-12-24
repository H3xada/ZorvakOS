# ZorvakOS

A Linux system made for AI agents. Agent control is part of the system itself: it starts early in boot,
before anyone signs in, has root rights, and reaches every layer, from the kernel to the buttons of an
open program. The system is built on [Bazzite](https://bazzite.gg), which also runs many Windows programs.
The owner can stop agents, undo what they did, and read a log of every action.

This is an early version. `tests/boot` starts the finished system in a virtual machine and uses it; the
"Boot test" runs under [Actions](https://github.com/H3xada/ZorvakOS/actions) show what works. Joining
Wi-Fi and running on a real computer are not tested yet.

## What agents control

| Layer | Actions |
| --- | --- |
| Boot and kernel | `boot`, `kernel`: boot arguments, kernel settings, load or block drivers |
| System | `package`, `service`, `user`, `disk`, `system`: Fedora packages without a restart, services and schedules, accounts, disks, logs, updates |
| Network | `network`: Wi-Fi, addresses, firewall |
| Files and commands | `file`, `run`, `shell-session`, `job`, `process` |
| Desktop | `screen`: read the screen, press and fill by name, pictures, mouse and keyboard |
| ZorvakOS programs | `browser`, `files` |
| Settings | `setting`: find, read and change them by name, and everything KDE can set |
| Programs | `app`: search, install, update and remove Linux and Windows programs; `exe`: run any .exe |

`aictl find-actions` lists all of them, and `aictl find-actions firewall` explains some.

## Seeing without screenshots

Agents do not need pictures to know what is on the screen or what just happened.

- **The screen as text, always current.** `screen_tree` and the file `/run/agentd/screen.txt` give every
  button, field and line of text with its position. Agents press and fill them by name.
- **Linux programs and browsers** describe their controls themselves; the system switches that on for all
  of them.
- **Windows programs** do not, so a small program of our own (`windows/look.c`) runs beside them, inside
  their own Windows folder, and reads their buttons, fields, lists, trees and tabs.
- **Games and programs that draw everything themselves** are read from their pixels, on this computer, by
  [RapidOCR](https://github.com/RapidAI/RapidOCR). Only the parts that changed are read again, and only
  while an agent is working.
- **News with every answer.** Each answer says what happened since the agent's last step: windows and
  dialogs with their text, notifications, crashes, failed services, errors and finished jobs. The `events`
  action and `/run/agentd/events.jsonl` have all of it, and `wait_for` can wait for one.
- **Pictures when looks matter.** `screen_shot` takes the whole screen, one window or one spot, and
  `screen_watch` several in a row to show movement.

Text cannot describe 3D scenes, photos or icons without a name; that is what the pictures are for. Text
read from pixels can have mistakes, and only Latin and Chinese writing is read. Members of the `wheel`
group can read `screen.txt`, which holds whatever is on the screen; password fields are left out.

## The ZorvakOS browser

A browser made for agents and people at once. It is Chromium, so websites and extensions work as usual,
and agents control it from the inside: `browser_read` gives a page as short text with a number on
everything that can be used, also inside frames; `browser_press` and `browser_fill` use a name or that number and answer with what changed on the page.
Agents also hear about script errors, failed loads, downloads and questions a page asks, can read what
the page asked the network for, run scripts in it, and send any command of the
[Chrome DevTools Protocol](https://chromedevtools.github.io/devtools-protocol/).

The control channel is a socket that only your own account and root can open. Websites and the network cannot reach it.

## The ZorvakOS files app

KDE's file manager [Dolphin](https://apps.kde.org/dolphin), unchanged, with a plugin of ours in it
(`files/`) through which agents control it. People use it as they know it, and see what an agent does in it.

- `files_read` gives the folder that is open as data: its files in the order on the screen, what is
  selected, tabs, view settings, messages and dialogs. `files_open`, `files_select`, `files_filter` and
  `files_tab` move around in it.
- `files_command` runs everything in its menus by name, also what depends on the selected files, such as
  extracting an archive or opening them with a program. `files_commands` lists it, and `files_answer`
  answers dialogs.
- `files_change` copies, moves, renames and trashes many files at once, with progress on the desktop. It
  also reaches phones, network folders and the trash. Both Ctrl+Z and `aictl undo` take it back.

Like the browser's, its control channel is a socket that only your own account and root can open. The
plugin uses only public interfaces of Qt and KDE, and the system build opens the app and tries it, so an
update of Dolphin that does not fit stops the build instead of reaching anyone.

## Settings and Store

Two apps for people, on top of the same actions agents use. So both can always do the same, and what an
agent changes shows in the open window right away.

- **Settings** has the look, screen, sound, network, power, keyboard, language, default apps and backgrounds,
  and a page with what agents did, to undo it or stop them. Agents use `setting_find` and `setting_change`
  with the same names, also for the settings KDE describes in its own files. KDE's own settings pages stay
  one press away.
- **Store** has Linux programs from [Flathub](https://flathub.org) and Windows programs from
  [winget's open list](https://github.com/microsoft/winget-pkgs). A Windows installer is only opened when it
  is exactly the file on that list. Each Windows program gets a Windows folder of its own, runs with
  [Proton](https://github.com/Open-Wine-Components/umu-launcher), and is in the menu like any other. Not every
  Windows program works. The first one also downloads Proton.

## What makes agents fast here

An agent spends most of its time waiting for its AI model, once per step
([OSWorld-Human](https://arxiv.org/abs/2506.16042v1)). So the system is built to need fewer steps and
less reading:

- **Many actions in one call.** `batch` runs a list of steps in order or side by side.
- **Act by name, see what changed.** `screen_press` and `screen_fill` answer with what appeared and went
  away, so no separate look at the screen is needed
  ([why](https://arxiv.org/html/2510.04607v1)). Reading the screen leaves out everything hidden.
- **Wait inside the system.** `wait_for` answers the moment a file, port, service, log line, job or
  button is there.
- **Terminals that stay open and background jobs.** `shell_session` and `job_start`.
- **One look at the whole computer.** `overview`.
- **A short list of tools.** Agents see the 24 most used ones; `find_actions` finds the rest and `batch`
  runs them ([why](https://www.anthropic.com/research/advanced-tool-use)). Set `AGENTD_TOOLS=all` to
  offer every action as a tool.
- **Try several ways at once.** `fork_create` copies a folder at almost no cost on Btrfs; `fork_keep`
  takes the best result ([why](https://os-for-agent.github.io/papers/AgenticOS_2026_paper_8.pdf)).
- **Scripts can do everything.** Every action is a command, so loops need no AI model in between.
- **Ready from the start.** ripgrep, fd, jq, git, gh, uv, Node.js and more are installed, and the
  computer does not go to sleep while an agent works.

## Install

Try it in a virtual machine with UEFI, 8 GB of memory and a 64 GB disk, and share no folders with it.

**From the installer.** Open the newest installer under
[Releases](https://github.com/H3xada/ZorvakOS/releases) for your graphics, download all of its files into one folder, and
open `join-iso.cmd` on Windows. It makes `ZorvakOS.iso`. To make a new installer, run the "Build
installer" workflow under Actions.

**On a real computer.** Installing on the whole disk erases Windows and every file on it, so copy what you
want to keep somewhere else first.

1. Take a USB drive of 16 GB or more; everything on it is erased too. Open [Rufus](https://rufus.ie) on
   Windows, choose the drive and `ZorvakOS.iso`, press Start, and pick **DD image** when it asks.
2. Restart with the drive plugged in and open the computer's start menu (often F12, F9, F8 or Esc) to
   start from it. If it refuses, turn off Secure Boot in the computer's firmware settings.
3. Choose the disk to install on and make your account.
4. With Secure Boot on, a blue screen appears at the first start: choose **Enroll MOK**, **Continue**, **Yes**
   and type the password `universalblue`. It is the key that Bazzite's kernel is signed with.

**From Bazzite.** Install the KDE edition of Bazzite, then run one of these and restart:

```bash
sudo bootc switch ghcr.io/h3xada/zorvakos:latest          # AMD or Intel graphics
sudo bootc switch ghcr.io/h3xada/zorvakos-nvidia:latest   # NVIDIA GTX 16, RTX 20 or newer
```

## Use an agent

Install Claude Code, Codex or Gemini CLI, open a terminal and start it as usual. It finds the computer's
tools by itself and runs under the stop button. Any other agent can use the MCP server `agentd-mcp`, which
talks over stdin and stdout; start it with `aictl agent NAME` to put it under the stop button too.

Members of the `wheel` group may use the agent control; it gives them root without a password.

Every action is also a command:

```bash
aictl run "dnf5 --version"          # any command, as root
aictl file write ~/note.txt "hello"
aictl app install org.mozilla.firefox
aictl app install windows:7zip.7zip
aictl setting change '{"volume": "40", "night light": "on"}'
aictl exe run ~/Downloads/setup.exe
aictl screen press "Save"
aictl package install htop
aictl batch '[{"action": "app_open", "args": {"app": "kwrite"}},
              {"action": "wait_for", "args": {"kind": "control", "target": "New File"}},
              {"action": "screen_press", "args": {"name": "New File"}}]'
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
- Formatting a disk cannot be undone.
- Undo does not cover the rest of `/var`, system updates (use `aictl system rollback`), or anything that
  left the computer, such as a sent message.
- Installing or removing a program from Flathub runs to its end even when you press stop.

## Development

`apps/` has the Settings and Store windows (Qt Quick and Kirigami); build them with CMake.

```bash
cd agentd
python3 -m venv .venv
.venv/bin/pip install -c ../build_files/constraints.txt -e ".[pixels,test]"
.venv/bin/pytest
```

The files app is tested with the real Dolphin when its plugin is installed (`cmake -S files -B build`, then
`cmake --build build` and `sudo cmake --install build`) and `AGENTD_TEST_FILES=1` is set.
Some tests need root, a Btrfs folder in `AGENTD_TEST_BTRFS` and a cgroup v2 folder in
`AGENTD_TEST_CGROUP`; `.github/workflows/build.yml` sets both up.

The system itself is defined in `Containerfile`, `build_files/build.sh` and `system_files/`, which started
from the [Universal Blue image template](https://github.com/ublue-os/image-template) (Apache-2.0).
