# Skills and automations

A skill is something this computer knows how to do. You can teach it one by showing it, get one that others made,
or let your AI agent save what it has worked out. An automation starts a skill by itself. All of it is in the
**Skills** app, and agents have the same as actions.

## Teach by showing

Press Start under Teach, do the task once, and press Done. The steps appear as plain lines: remove what does not
belong to them, choose which texts are asked for each time, and save.

- It notes buttons by their name, what ends up in text fields, web pages you open, shortcuts, and the commands you
  type in the ZorvakOS terminal. Where a thing has no name, the skill later stops and asks you to do that step.
- It learns only between Start and Done, for half an hour at most, and a message stays on the screen all that time.
  Agents cannot start it.
- What you type into password fields is not kept, and neither are commands, texts and addresses that look like they
  hold a password or a key. The skill stops there and lets you do it. A password that nothing marks as one looks like
  any other text, so look over the steps before you save.

## Automations

| Say | It runs |
| --- | --- |
| `every weekday at 7:30`, `every 2 hours`, `every month on day 1 at 09:00` | At that time. What was missed while the computer was off is done once. |
| `on 2027-03-01 at 08:00` | Once |
| `file in ~/Downloads named *.pdf` | For each new file, when it is complete |
| `event Notification from Mail` | When the computer's news has these words |
| `sign-in` | When you sign in |

```bash
aictl automation add Bills "file in ~/Downloads named *invoice*.pdf" --skill file-away
aictl automation add Morning "every weekday at 7:30" --task "Sum up my new mail in ~/today.md"
```

An automation runs a skill, or gives a task in words to your own AI agent. A skill with steps needs no AI model. An
agent uses your own account with its maker, and counts against what you may use there.

Stopping agents also stops automations. One that runs more than 500 times in an hour, or 20 times with an AI agent,
is turned off, because it most likely starts itself.

If you chose to be [asked before some steps](safety.md), that also counts for each step of a skill or automation. An
automation waits half an hour for your answer, and then says that it did not work.

## Skills of others

**Find skills** lists what is in [`skills/`](../skills) of this repository. You can also paste the address of a
`.skill` file or of a folder on GitHub. Before you install one, you see what it may do. That comes from its steps, not
from what its maker says. Only you can install a skill; an agent can only suggest one.

- **Can do anything** (red): it runs commands, uses the keyboard freely, or is a text that tells your AI agent what to do.
- **Can do only this**: it uses the programs, folders and web pages that are listed.
- **Changes nothing by itself**: it only looks.

This is a guard against surprises, not a sandbox. A skill that runs commands has all rights, so install it only if you
trust its maker or understand each line. ZorvakOS installs exactly the files you were shown, and a skill whose files
change later does not run.

## The form of a skill

A skill is a folder in the open [Agent Skills](https://agentskills.io) form, so other agents can use it too:
`SKILL.md` with a name, a description and instructions. With `steps.yaml` next to it, it runs by itself:

```yaml
inputs:
  folder: {about: Where the files go, default: ~/Documents/Filed}
  file: {about: The file to move}
  file_name: {about: Its name}
steps:
  - action: file_move
    args: {source: "{{file}}", target: "{{folder}}/{{month}}/{{file_name}}"}
  - person: Put the paper into the scanner
```

`aictl find-actions` lists the actions. `{{person}}`, `{{home}}`, `{{date}}`, `{{month}}` and `{{time}}` are always
there. In a command, write an input as a variable of the shell, `"$folder"`, so that a file with a strange name cannot
become a command.

To share one with everyone, open a pull request that adds its folder to `skills/`, with a license, and run
`skills/make-list.py`.
