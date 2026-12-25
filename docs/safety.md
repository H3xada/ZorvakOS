# Stop, undo and log

| Do this | To |
| --- | --- |
| Press Meta+Shift+Escape, or `aictl stop` | End everything agents are running and block them, also after a restart |
| `aictl resume` | Let them work again |
| `aictl undo` | Undo the latest action |
| `aictl restore-points`, `aictl restore NUMBER` | Go back to an earlier point |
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

## What this cannot do

- Being asked first is a guard against mistakes, not a wall. It knows the usual ways to pay, delete and so on,
  by the names of buttons and commands, and can miss an unusual one or a language it does not know. "For
  every change" misses the least. A command you allowed can do anything.

- An agent has root. One that sets out to can switch off the stop button, the log and the restore
  points. In a virtual machine, take a snapshot from outside; that one is out of its reach.
- Undoing a command or a Windows program puts home folders and `/etc` back to how they were before it.
  Your own changes there since then go too. A restore point is made first, so you can go forward again.
- Formatting a disk cannot be undone.
- Undo does not cover the rest of `/var`, system updates (use `aictl system rollback`), or anything that
  left the computer, such as a sent message.
- Deleting a [shared memory](agents.md#shared-memory) note does not take it back from a cloud service that an
  agent already sent it to.
- Installing or removing a program from Flathub runs to its end even when you press stop.
