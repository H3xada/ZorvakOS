# Stop, undo and log

| Do this | To |
| --- | --- |
| Press Meta+Shift+Escape, or `aictl stop` | End everything agents are running and block them, also after a restart |
| `aictl resume` | Let them work again |
| Press Stop next to one agent in the agent panel, or `aictl stop --desk NAME` | End only the agent on that hidden desktop |
| `aictl undo` | Undo the latest action |
| `aictl restore-points`, `aictl restore NUMBER` | Go back to an earlier point |
| `aictl log` | See every action |

## When several agents work at once

- Each agent undoes only its own actions. `aictl undo` in your own terminal, and Undo in the agent panel,
  take the latest action of any of them.
- Undoing a command then puts back only the files that this command changed. Files that another agent
  changed as well are left alone, and the answer names them.
- `aictl restore NUMBER` still puts everything back, also what the others did since.
- What you yourself change while an agent's command runs cannot be told from what the command did.

## What this cannot do

- An agent has root. One that sets out to can switch off the stop button, the log and the restore
  points. In a virtual machine, take a snapshot from outside; that one is out of its reach.
- Undoing a command or a Windows program puts home folders and `/etc` back to how they were before it.
  Your own changes there since then go too. A restore point is made first, so you can go forward again.
- Formatting a disk cannot be undone.
- Undo does not cover the rest of `/var`, system updates (use `aictl system rollback`), or anything that
  left the computer, such as a sent message.
- Installing or removing a program from Flathub runs to its end even when you press stop.
