# Stop, undo and log

| Do this | To |
| --- | --- |
| Press Meta+Shift+Escape, or `aictl stop` | End everything agents are running and block them, also after a restart |
| `aictl resume` | Let them work again |
| `aictl undo` | Undo the latest action |
| `aictl restore-points`, `aictl restore NUMBER` | Go back to an earlier point |
| `aictl log` | See every action |

## What this cannot do

- An agent has root. One that sets out to can switch off the stop button, the log and the restore
  points. In a virtual machine, take a snapshot from outside; that one is out of its reach.
- An AI agent can be misled. A letter, file or website can hide orders to it, and small models in particular may
  obey them. Let it ask before changes when it reads things from others.
- Undoing a command or a Windows program puts home folders and `/etc` back to how they were before it.
  Your own changes there since then go too. A restore point is made first, so you can go forward again.
- Undoing the removal of an AI model downloads it again.
- Formatting a disk cannot be undone.
- Undo does not cover the rest of `/var`, system updates (use `aictl system rollback`), or anything that
  left the computer, such as a sent message.
- Installing or removing a program from Flathub runs to its end even when you press stop.
