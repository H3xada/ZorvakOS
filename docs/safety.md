# Stop, undo and log

| Do this | To |
| --- | --- |
| Press Meta+Shift+Escape, or `aictl stop` | End everything agents are running and block them, also after a restart |
| `aictl resume` | Let them work again |
| `aictl undo` | Undo the latest action |
| Open **Time machine**, or `aictl timeline list` | See every step, replay it and go back |
| `aictl restore-points`, `aictl restore NUMBER` | Put whole home folders and `/etc` back, your own changes included |
| `aictl log` | See every action |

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

## What this cannot do

- An agent has root. One that sets out to can switch off the stop button, the log and the restore
  points. In a virtual machine, take a snapshot from outside; that one is out of its reach.
- Undoing a command puts back the files it changed in home folders and `/etc`, and leaves the others alone.
  While a job or Windows program still runs, or when what it changed is not known, `aictl undo` puts everything
  there back, your own changes since then included. A restore point is made first, so you can go forward again.
- A file that you save, move or delete while an agent's command runs may count as the agent's. ZorvakOS notices
  what other programs write, but not a file that is only moved or deleted. The list before going back shows it.
- Without Btrfs, which ZorvakOS uses by default, commands can only be taken back in `/etc`.
- Formatting a disk cannot be undone.
- Undo does not cover the rest of `/var`, system updates (use `aictl system rollback`), or anything that
  left the computer, such as a sent message.
- Installing or removing a program from Flathub runs to its end even when you press stop.
