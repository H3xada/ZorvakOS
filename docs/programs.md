# The ZorvakOS programs

Programs that people and agents use at the same time.

## Desktop

The desktop is our own, in black and red. The window manager and the engine under it are KDE's, so KDE
programs and settings keep working; the bar, launcher, agent panel, lock screen, window frames, icons and
colours are ours (`system_files/usr/share`, `desktop`).

- **Red means an agent.** The window an agent is using gets a red frame with the agent's name, and so does
  its place on the bar.
- **See, stop, undo.** The agent panel lists each step in plain words as it happens, with a button that stops
  all agents and one that takes back the latest change. Any program can ask agentd for the same list with
  the `follow` request.
- **Any background.** `zorvak-background set PICTURE` changes the desktop, the lock screen or both, and
  agents can do it with `background_set`.
- **Made for weak computers.** Nothing is see-through or blurred.

## Agent home

The place to say what you want done (Meta+A). It opens by itself once, at the first sign-in.

- **Claude** runs as [Claude Code](https://code.claude.com/docs), exactly as Anthropic publishes it. Agent home
  runs Anthropic's installer when you ask for it, and Claude Code signs you in by itself, in the terminal and the
  browser. ZorvakOS never sees your password or the sign-in; it only asks Claude Code whether you are signed in.
  Claude Code needs a paid Claude plan or a Claude Console account.
- **An open model** runs on this computer, or on a server of your own.
- **The agent works in a terminal you can see**, under the stop button, and asks what it would ask anyway.
- **Speaking.** [Whisper](https://github.com/ggml-org/whisper.cpp) writes down what you say, on this computer, in
  the text box, where you can still change it. The first time, it downloads a model of 60 MB.

The choice is kept in `~/.config/zorvakos/agent-choice.json`. ZorvakOS is not made or endorsed by Anthropic.

## Browser

A browser made for agents and people at once. It is Chromium, so websites and extensions work as usual,
and agents control it from the inside: `browser_read` gives a page as short text with a number on
everything that can be used, also inside frames; `browser_press` and `browser_fill` use a name or that number and answer with what changed on the page.
Agents also hear about script errors, failed loads, downloads and questions a page asks, can read what
the page asked the network for, run scripts in it, and send any command of the
[Chrome DevTools Protocol](https://chromedevtools.github.io/devtools-protocol/).

The control channel is a socket that only your own account and root can open. Websites and the network cannot reach it.

## Files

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

## Time machine

Everything agents did, step by step, with the files they changed and the screen as it was. Replay it, go back to
any point, or take back one step. Your own later work stays. [How it works](safety.md#the-time-machine).

## Settings and Store

Two apps for people, on top of the same actions agents use. So both can always do the same, and what an
agent changes shows in the open window right away.

- **Settings** has the look, screen, sound, network, power, keyboard, language, default apps and backgrounds,
  a page with what agents did, to undo it or stop them, and one with what they
  [remember](agents.md#shared-memory). Agents use `setting_find` and `setting_change`
  with the same names, also for the settings KDE describes in its own files. KDE's own settings pages stay
  one press away.
- **Store** has Linux programs from [Flathub](https://flathub.org) and Windows programs from
  [winget's open list](https://github.com/microsoft/winget-pkgs). A Windows installer is only opened when it
  is exactly the file on that list. Each Windows program gets a Windows folder of its own, runs with
  [Proton](https://github.com/Open-Wine-Components/umu-launcher), and is in the menu like any other. Not every
  Windows program works. The first one also downloads what Proton runs in.

## Skills

What this computer can do by itself: skills it was taught or got from others, and automations that start them.
Agents and people use the same ones. [Skills and automations](skills.md) says how they work.

## Terminal and editor

Agents and people work in the same terminal and the same open file, at the same time.

- **The terminal** is [kitty](https://sw.kovidgoyal.net/kitty/) (Ctrl+Alt+T). `shell_session` with
  `on_screen` opens a terminal that the person sees too, and also works in those the person opened;
  `shell_list` names them. The agent gets exactly what a command printed and its exit code, and hears when
  a command fails. What the person had begun to type is taken off the line first; Ctrl+Y brings it back.
- **The editor** is [Kate](https://kate-editor.org), with a small plugin of our own (`editor/`).
  `editor_read` gives the text as it is now, unsaved changes, cursor and marked text included.
  `editor_edit` changes it while the person goes on typing, and Ctrl+Z undoes it. `editor_open` can point
  at lines.

Only your own account and root can open the sockets of both. What is printed in a terminal cannot
control it. Stopping agents ends a command that an agent runs in a terminal on the screen, and closes that
terminal, but not the others.
