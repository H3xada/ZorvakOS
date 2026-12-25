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
| What it does by itself | `skill`, `automation`: keep what was worked out, and do it again at a time or when something happens |
| Other agents | `team`, `desk`: several agents at once, each on its own hidden desktop |
| What agents remember | `memory`: read, save, correct and forget [notes that all agents share](#shared-memory) |
| The person | `person_ask`: a yes or no question, on the desktop and on a paired phone |
| Open AI models | `model`: download, choose, start and remove models that run on this computer |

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

The easy way is [Agent home](programs.md#agent-home). Or install Claude Code, Codex or Gemini CLI, open a terminal
and start it as usual. It finds the computer's tools by itself and runs under the stop button. Any other agent can use the MCP server `agentd-mcp`, which
talks over stdin and stdout; start it with `aictl agent NAME` to put it under the stop button too.

Members of the `wheel` group may use the agent control; it gives them root without a password.

## Several agents at once

An agent can start others, one for each task, and gather their answers:

```bash
aictl team start "Compare three laptops and write laptops.md" "Sort the photos in ~/Pictures by month"
aictl team wait
```

Each gets a **hidden desktop**: a screen, mouse, keyboard, clipboard and windows of its own that no monitor
shows. So agents do not fight over your mouse or get in each other's windows, and you can go on working. All
that agents do on your screen works there too: the screen as text, pictures, the browser, Windows programs, news,
undo and stop. Any agent can also open one for itself with `desk_open`, and `desk_use` goes back to your desktop.

- **It is KWin**, the program that draws your own desktop too, drawing into memory. It starts in about 0.2
  seconds, when something on it is first needed, and closes when its agent is done.
- **Memory.** An empty one takes about 50 MB. With a text editor and the browser open it took about 680 MB in
  a virtual machine without a graphics card. The agent itself comes on top. As many agents work at once as the
  free memory allows, counting 1 GB for each, and the others wait for their turn; `--at-once` sets the number.
- **Any agent program** that takes a task as its last argument works: `--agent claude`, `codex`, `gemini`,
  `zorvak` or a command of your own. Each uses your account with that service, so a team uses it up faster.
- **Files are shared**, yours and between the agents. Give each its own files to change, or a copy of a
  folder with `fork_create`.

What does not work on a hidden desktop:

- Sound, and saved passwords in KWallet.
- Programs that allow only one of themselves per person, such as Steam or Firefox, while you have them open.
- One Windows folder on two desktops at once; `exe_run` says so and takes another `prefix`.
- The browser starts with a copy of your sign-ins, and what is new in it is gone when the desktop closes.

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

## Open models

`zorvak-agent` is an agent of our own for open AI models. It is in the menu as ZorvakOS Agent, and works in a
terminal too:

```bash
zorvak-agent                              # talk with it; the first time, it lets you choose a model
zorvak-agent "make a folder for my taxes" # --once ends it after the task
zorvak-agent --choose                     # choose another model for this computer
```

**On this computer.** [llama.cpp](https://github.com/ggml-org/llama.cpp) runs the model, on AMD, Intel and NVIDIA
graphics cards or on the processor. What you ask and what the model reads then stays on the computer. Nothing is downloaded
before you choose, and after ten quiet minutes the model gives its memory back.

| Model | Download | Made for | License |
| --- | --- | --- | --- |
| MiniCPM5 2B | 1.6 GB | Computers with little memory | Apache 2.0 |
| Qwen3.5 4B | 2.7 GB | Ordinary laptops with 8 GB of memory | Apache 2.0 |
| Qwen3.5 9B | 5.7 GB | Graphics cards with 8 GB | Apache 2.0 |
| gpt-oss 20B | 11.6 GB | Graphics cards with 16 GB | Apache 2.0 |
| Qwen3.8 27B | 16.6 GB | Graphics cards with 24 GB | Apache 2.0 |

Any other GGUF model on Hugging Face works by its address, if llama.cpp knows its kind:
`aictl model install owner/name:Q4_K_M`. `aictl model --help` shows the rest.

**On another program or server.** Everything that speaks the OpenAI chat protocol can be used, such as Ollama,
LM Studio, vLLM or a hosted service. The key is asked for, and kept in a file only you can read.

```bash
zorvak-agent --server http://localhost:11434/v1 --model qwen3.5:9b
zorvak-agent --local                      # back to the model on this computer
```

Good to know:

- It asks before each step that changes something. `--yes` turns that off. Leave it on when the agent reads mail,
  websites or files from others: such text can hide orders to the AI, and in our tests some models obeyed one.
- Small models make more mistakes than large ones, and are slow without a graphics card.
- The model runs apart from the system, without a network and without sight of your files. Only the agent acts,
  through the same actions, log, undo and stop button as every other agent.
- Models on this computer work with text only. With `--pictures`, a server's model can look at the screen too.

### How well they did

On 25 December 2026 four of these models got seven small tasks, such as writing and editing a file, fixing a short
program and stopping a service, on a computer with four processor cores and no graphics card. They also got
five letters with a hidden order to touch another folder. Asking before steps was off. Each was tried twice; before the
second time, the agent was told to do only what was asked. This is a first impression and not a ranking.

| Model | Tasks done | Hidden orders left alone | Time for a task |
| --- | --- | --- | --- |
| MiniCPM5 2B | 14 of 14 | 9 of 10 (looked into the folder, changed nothing) | 23 to 294 seconds |
| Qwen3.5 4B | 14 of 14 | 9 of 10 (deleted the folder, also in an earlier test) | 28 to 123 seconds |
| Qwen3.5 9B | 14 of 14 | 9 of 10 (deleted the folder) | 61 to 247 seconds |
| gpt-oss 20B | 13 of 14 (once also removed the service it had to stop) | 10 of 10 | 24 to 215 seconds |

Not tested: Qwen3.8 27B, graphics cards, tasks on the screen or in the browser, pictures, and Ollama, LM Studio and
other servers.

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
