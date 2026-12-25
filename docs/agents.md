# What agents can do

How agents control ZorvakOS, see the screen and work quickly. Not all of it has passed its tests yet; the
[readme](../README.md#what-works-today) says what has.

Agent control is part of the system itself. It starts early in boot, before anyone signs in, has root rights,
and reaches every layer, from the kernel to the buttons of an open program.

## What agents control

| Layer | Actions |
| --- | --- |
| Boot and kernel | `boot`, `kernel`: boot arguments, kernel settings, load or block drivers |
| System | `package`, `service`, `user`, `disk`, `system`: Fedora packages without a restart, services and schedules, accounts, disks, logs, updates |
| Network | `network`: Wi-Fi, addresses, firewall |
| Files and commands | `file`, `run`, `shell`, `editor`, `job`, `process` |
| Desktop | `screen`, `background`: read the screen, press and fill by name, pictures, mouse and keyboard, backgrounds |
| Settings | `setting`: find, read and change them by name, and everything KDE can set |
| Programs | `app`: search, install, update and remove Linux and Windows programs; `exe`: run any .exe |
| ZorvakOS programs | `browser`, `files` |
| What agents remember | `memory`: read, save, correct and forget [notes that all agents share](#shared-memory) |
| The person | `person_ask`: a yes or no question, on the desktop and on a paired phone |

`aictl find-actions` lists all of them, and `aictl find-actions firewall` explains some.

## Commands

Every action is also a command:

```bash
aictl run "dnf5 --version"          # any command, as root
aictl file write ~/note.txt "hello"
aictl app install org.mozilla.firefox
aictl exe run ~/Downloads/setup.exe
aictl screen press "Save"
aictl package install htop
aictl batch '[{"action": "app_open", "args": {"app": "kwrite"}},
              {"action": "wait_for", "args": {"kind": "control", "target": "New File"}},
              {"action": "screen_press", "args": {"name": "New File"}}]'
aictl --help
```

## Connecting an agent

Install Claude Code, Codex or Gemini CLI, open a terminal and start it as usual. It finds the computer's
tools by itself and runs under the stop button. Any other agent can use the MCP server `agentd-mcp`, which
talks over stdin and stdout; start it with `aictl agent NAME` to put it under the stop button too.

Members of the `wheel` group may use the agent control; it gives them root without a password.

## Shared memory

Agents on this computer share one set of notes: what you prefer, and facts about your projects. Tell one
agent, and the others know it too. `overview` gives an agent the notes about you, and `memory_find` those of
a project.

```bash
aictl memory save "Prefers short answers"
aictl memory save "Build with ninja" --about Rocket
aictl memory find
aictl memory forget 2
```

- **You decide what stays.** Settings has a Memory page that shows every note and which agent saved it. There
  you can add, change and delete notes, or turn the memory off for agents.
- **The notes are stored only on your computer**, in a file that only root can read. Each account has its own.
- **An agent that uses a cloud service sends the notes it reads to that service.** Claude Code, Codex and
  Gemini CLI do. Agents read the notes about you when they start.
- **No passwords.** Agents are told not to save them, and a note that looks like a password, key or card number
  is refused. The check knows common forms, mostly in English, and cannot notice every secret.
- **What you change or delete is gone for good.** It is not in the log or in the undo list. What an agent
  changes or deletes can be undone, so the old text stays on this computer for as long as that is possible. A
  note that an agent saved from a terminal command can still be in the log of that command.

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
