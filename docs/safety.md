# Stop, undo and log

| Do this | To |
| --- | --- |
| Press Meta+Shift+Escape, or `aictl stop` | End everything agents are running and block them, also after a restart |
| `aictl resume` | Let them work again |
| Press Stop next to one agent in the agent panel, or `aictl stop --desk NAME` | End only the agent on that hidden desktop |
| `aictl undo` | Undo the latest action |
| Open **Time machine**, or `aictl timeline list` | See every step, replay it and go back |
| `aictl restore-points`, `aictl restore NUMBER` | Put whole home folders and `/etc` back, your own changes included |
| `aictl log` | See every action |

## Being asked first

Agents have full control and never ask, unless you choose otherwise in Settings, under Agents:

- **For some steps:** payments, passwords and deleting to begin with. You can add sending messages, installing
  programs, changing the system and running any command.
- **For every change:** agents may look and read, and ask before everything else.

The question shows exactly what the agent wants to do. It appears in the agent panel, on a paired phone and in
`aictl approval list`. "Allow once" counts for that one step. If nobody answers, nothing happens. An agent can
also ask you something itself, with `person_ask`.

The same from a terminal:

```bash
aictl permission set ask payments passwords delete   # or: full, ask_all
aictl approval answer 3 yes                           # or: no, hour
```

## Your phone

Switch on "Control agents from your phone" in Settings, under Agents, choose Pair a phone, and point the
phone's camera at the square. The phone then shows what agents do, asks you their questions, has a picture of
the screen when you want one, and can stop them.

- It is off until you switch it on. Only phones you paired get in, and Remove ends a phone's access at once.
- Your phone has to be on the same network, and its page open. The connection is encrypted. Because it goes
  straight to your computer, with no company in between to vouch for it, the browser warns you the first
  time. Pair in a network you trust, such as at home: that first time is when someone else in the network
  could pretend to be your computer.
- "Also away from home" goes through [Tailscale](https://tailscale.com), another company's service that needs
  an account and its app on the phone. The browser then has nothing to warn about, and the page can alert
  you when an agent asks something. The alert goes through your browser's own alert service (Google, Apple,
  Mozilla or Microsoft) and says only that there is a question.

## The time machine

It lists every step of every agent, with the files it changed and a picture of the screen after steps that
used the screen. You can play it like a film, go back to just before any step, or take back only one.

- **Your own work stays.** A file goes back only as far as agents' own versions of it reach. One that you
  changed after an agent stays as it is, and you see that before you decide. You can still choose to let it go back.
- **Going back can be taken back.** It is a step like any other, and what it replaces is kept.
- **It says what stays.** Steps that can't be taken back, such as a message that was sent or a button that was
  pressed in a program, are marked and listed before you go back.
- **Agents have it too**: `timeline_list`, `timeline_show`, `timeline_preview` and `timeline_go_back`.
- **Space.** It keeps only the old versions of changed files, in at most 2 GB, or 5% of a small disk. The
  oldest go first, and the latest change always stays. `aictl timeline settings --limit-gb 10` changes that.
- **Passwords.** What is typed on the screen is not recorded. Passwords and keys in commands and file
  comparisons are replaced by `***`. In pictures, password fields and password programs are black. This goes by
  how things look and what they are called, so a password that nothing marks as one can still be in it. The old
  versions of files are whole copies. All of it stays on this computer, for administrators only.
  `aictl timeline settings --pictures off` stops the pictures and `aictl timeline clear` forgets everything.

## When several agents work at once

- Each agent undoes only its own actions, and goes back only through its own steps in the time machine.
  `aictl undo` in your own terminal, Undo in the agent panel and the time machine window take those of all agents.
- Undoing a command puts back only the files that this command changed. A file that another agent changed after
  it stays as it is, and the answer names it. So does one that two agents may have changed at the same time.
- `aictl restore NUMBER` still puts whole folders back, also what the others did since.
- When the time machine has already forgotten a step, its undo is refused if others worked since, because it
  could no longer tell their work apart.

## What this cannot do

- Being asked first is a guard against mistakes, not a wall. It knows the usual ways to pay, delete and so on,
  by the names of buttons and commands, and can miss an unusual one or a language it does not know. "For
  every change" misses the least. A command you allowed can do anything.

- An agent has root. One that sets out to can switch off the stop button, the log and the restore
  points. In a virtual machine, take a snapshot from outside; that one is out of its reach.
- An AI agent can be misled. A letter, file or website can hide orders to it, and small models in particular may
  obey them. Let it ask before changes when it reads things from others.
- Undoing a command puts back the files it changed in home folders and `/etc`, and leaves the others alone.
  While a job or Windows program still runs, or when what it changed is not known, `aictl undo` puts everything
  there back, your own changes since then included. A restore point is made first, so you can go forward again.
- A file that you save, move or delete while an agent's command runs may count as the agent's. ZorvakOS notices
  what other programs write, but not a file that is only moved or deleted. The list before going back shows it.
- Without Btrfs, which ZorvakOS uses by default, commands can only be taken back in `/etc`.
- Undoing the removal of an AI model downloads it again.
- Formatting a disk cannot be undone.
- Undo does not cover the rest of `/var`, system updates (use `aictl system rollback`), or anything that
  left the computer, such as a sent message.
- Automations rest while agents are stopped. What a skill may do is shown before you install it, but nothing
  holds a skill that runs commands to that: it can do anything ([more](skills.md#skills-of-others)).
- Deleting a [shared memory](agents.md#shared-memory) note does not take it back from a cloud service that an
  agent already sent it to.
- Installing or removing a program from Flathub runs to its end even when you press stop.
