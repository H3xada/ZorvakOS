<h1 align="center">ZorvakOS</h1>

<p align="center">
  <b>A Linux system where AI agents can use the whole computer, and you can stop them or undo what they did.</b>
</p>

<p align="center">
  <a href="#what-works-today">What works today</a> ·
  <a href="#try-it">Try it</a> ·
  <a href="#use-an-agent">Use an agent</a> ·
  <a href="#learn-more">Learn more</a>
</p>

<p align="center">
  <img src="docs/images/desktop.png" width="840" alt="The black and red ZorvakOS desktop. A panel lists what the agent did, with an Undo button and a Kill all agents button.">
</p>

<p align="center"><sub>The ZorvakOS desktop, called Shadow, in a test session.</sub></p>

> [!WARNING]
> ZorvakOS is an early test version. Don't install it on a computer you need.

## What is it?

On most computers, an AI agent looks at screenshots and guesses where to click. ZorvakOS is built so that an
agent can work with the computer directly.

- **Control of everything.** Files, programs, settings, network and the system itself, down to the kernel.
- **The screen as text.** Agents read buttons, fields and messages without needing a screenshot, and press
  them by name.
- **You stay in charge.** One shortcut stops all agents. You can undo many of their actions, and every
  action is logged.
- **Linux and Windows programs.** It is based on [Bazzite](https://bazzite.gg), a Linux system that can also
  run many Windows programs.

It is free and open source, for anyone to use or change.

## Why it was made

Much of what an AI agent reads is not your task but descriptions of its tools. That uses up **tokens**, the pieces
of text a model reads and writes, which cost time and money. **ZorvakOS was made to solve this problem.** It is mainly
a project for research and experimenting: what changes when the whole system is built for AI agents?

Anthropic, the company behind Claude, [wrote about the problem](https://www.anthropic.com/engineering/advanced-tool-use):

- 58 tools took about 55,000 tokens before the conversation even started.
- Letting the agent look up tools only when it needs them used **85% fewer tokens**.
- Doing many steps in one go used 37% fewer on average, in complex research tasks.

ZorvakOS brings these ideas to a whole computer. An agent starts with a short list of tools and looks up the
rest, does many steps in one call, and reads the screen as text.

These are Anthropic's numbers, not ours. How many tokens ZorvakOS saves **has not been measured yet**.

## What it looks like

| Lock screen | Files |
| :---: | :---: |
| <img src="docs/images/lock-screen.png" width="400" alt="Lock screen with a large clock, a password field and a link that stops all agents"> | <img src="docs/images/files.png" width="400" alt="Files app in black and red, showing folders and documents"> |
| **Settings** | **Store** |
| <img src="docs/images/settings.png" width="400" alt="Settings app open on the Look page, with colors and backgrounds"> | <img src="docs/images/store.png" width="400" alt="Store app listing Linux and Windows programs with Install buttons"> |

| **Agent home** | **Teach by showing** |
| <img src="docs/images/agent-home.png" width="400" alt="Agent home with a box for what you want done, a Speak button and a Start button"> | <img src="docs/images/teach.png" width="400" alt="Skills app listing the steps it learned while someone did a task once"> |

<p align="center">
  <img src="docs/images/phone.png" width="840" alt="Four views of the phone page: quiet, an agent asking before it deletes a file, a list of what agents did, and stopped">
</p>
<p align="center"><sub>The page for your phone, with made-up example tasks.</sub></p>

These are real pictures from test sessions.

## What you can do with agents

| | |
| --- | --- |
| **[Say what you want](docs/programs.md#agent-home)** | Type or speak a task. Claude does it with your own account, or a free open model on your computer. |
| **[Use open models](docs/agents.md#open-models)** | Run AI on your own computer, so what you ask stays there. |
| **[Let several work at once](docs/agents.md#several-agents-at-once)** | Each gets its own hidden desktop, so you can keep using yours. |
| **[Teach by showing](docs/skills.md#teach-by-showing)** | Do a task once, and the computer can repeat it. This still misses steps and is being fixed. |
| **[Automate](docs/skills.md#automations)** | Run a task every morning, or for each new file. |
| **[Share what they remember](docs/agents.md#shared-memory)** | Tell one agent what you prefer, and the others know it too. |
| **[Go back in time](docs/safety.md#the-time-machine)** | Replay what agents did, and go back to before any step. |
| **[Be asked first](docs/safety.md#being-asked-first)** | Agents can ask you before they pay, delete or use passwords. This is off until you turn it on. |
| **[Use your phone](docs/safety.md#your-phone)** | Watch agents, answer them or stop them from your phone. |

## What works today

| Status | What |
| --- | --- |
| ✅ **Passed in a virtual machine** | Installing on an empty disk or in place of Windows 11, the desktop, and the browser, files, terminal, editor, settings and store apps |
| | Agents controlling the system, reading the screen as text, pressing buttons and typing, stop and undo, and running Windows programs |
| | Agent home and speaking a task, several agents on hidden desktops, automations, shared memory, the time machine, being asked first, and stopping agents from a paired phone's page |
| 🛠️ **Being fixed** | Teaching by showing: it still misses steps |
| ❔ **Not tested yet** | Real computers, joining Wi-Fi, a real phone, open models on a graphics card or using the screen, and a full task by Claude started from Agent home |

This comes from a [start-up test](https://github.com/H3xada/ZorvakOS/actions/runs/51712839493) on 25 December
2026: 80 of 82 checks passed, and the other two are the ones for teaching. Newer runs are under
[Actions](https://github.com/H3xada/ZorvakOS/actions).

## Try it

The newest installers on the [releases page](https://github.com/H3xada/ZorvakOS/releases) install and start in a
virtual machine. To hear about the next ones, press **Watch** at the top of this page, then **Custom** and
**Releases**.

On a computer you can erase, a [Windows program](docs/install.md#from-windows-without-a-usb-drive) can replace
Windows with ZorvakOS, without a USB drive. It has only been tested in virtual machines, and its download comes
once a last problem is fixed.

To look around, use a virtual machine with UEFI, 8 GB of memory and a 64 GB disk, and
follow the [install guide](docs/install.md). It also has the steps for a real computer, which **erase
everything on its disk**.

## Use an agent

The first time you sign in to ZorvakOS, **Agent home** opens. Press Meta + A to open it again.

1. Choose who works for you: Claude, with your own account, or a free open model.
2. Type what you want done, such as "install Firefox and open it", and press **Start**.
3. Watch the agent work in its own window.

You can also open a terminal and start Claude Code, Codex or Gemini CLI as usual. It finds the computer's tools
by itself.

> [!TIP]
> Small open models make more mistakes, and some obeyed orders hidden in a text they read. Let them
> [ask before each change](docs/agents.md#open-models), as they do unless you turn it off.

You can use the same tools yourself:

```bash
aictl app install org.mozilla.firefox   # install a program
aictl screen press "Save"               # press a button by its name
aictl undo                              # take back the latest action
```

Other agents can connect through MCP, a common way to give agents tools. See
[connecting an agent](docs/agents.md#connecting-an-agent).

## Stop and undo

| To | Do this |
| --- | --- |
| Stop all agents | Press **Meta + Shift + Escape** (Meta is the Windows key), or run `aictl stop` |
| Let them work again | `aictl resume` |
| Undo the latest action | `aictl undo` |
| Replay what they did and go back to any point | Open **Time machine**, or run `aictl timeline list` |
| See everything they did | `aictl log` |

> [!IMPORTANT]
> Agents have full control, so an agent that sets out to can switch these protections off. Some things can't
> be undone, such as formatting a disk or sending a message. Read [the limits](docs/safety.md#what-this-cannot-do)
> before you let an agent work on anything important.

## Learn more

| Page | What is in it |
| --- | --- |
| [Install guide](docs/install.md) | Virtual machine, USB drive, or from Bazzite |
| [What agents can do](docs/agents.md) | Everything they control, how they read the screen, and what makes them fast |
| [The ZorvakOS programs](docs/programs.md) | How people and agents share the browser, files app, terminal and editor |
| [Stop, undo and log](docs/safety.md) | Going back to an earlier point, and what can't be undone |
| [Working on ZorvakOS](docs/development.md) | Running the tests and finding your way in the code |

Found a problem or have an idea? [Open an issue](https://github.com/H3xada/ZorvakOS/issues).

ZorvakOS uses the [Apache 2.0 license](LICENSE).
