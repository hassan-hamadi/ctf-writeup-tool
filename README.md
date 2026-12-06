# ctf: CTF writeup recorder

Records your CTF solve while you work, so writing it up afterwards takes minutes instead of hours.

Start a session and hack as usual. No command prefixes. Every command you run is logged with its output, exit code, duration and folder, across every terminal tab. You add the context that only you know: which stage you're in, which command actually worked, and what you tried that didn't.

Built for HackTheBox **Pwnbox** first; works on any Linux machine with bash.

> **Status: early (terminal recording only).** See the [roadmap](#roadmap) for what's coming.

## What it does today

- **Automatic command logging:** command, output, exit code, duration, working directory. Nothing to type in front of commands.
- **Full terminal recording** with [asciinema](https://asciinema.org), replayable later. Interactive tools (`nc`, `ssh`, `vim`, reverse shells) are recorded too.
- **Every tab:** new terminals automatically join the active session (optional), each recorded separately.
- **Your context:** stages (`mark`), notes, dead ends, and starring the command that worked.
- **A timeline** (`ctf log`) that merges all tabs and notes in order.
- **Plain files:** each session is a folder of JSON lines and recordings. Easy to grep, sync or put in git.

## Requirements

- Linux with **bash** 5.0+
- **Python** 3.11+
- **asciinema** (2.4 recommended, the Pwnbox version; 3.x also works)

## Install

### For testing (no system changes)

```bash
cd CTF-Writeup-Tool
uv venv .venv
uv pip install --python .venv/bin/python -e . asciinema==2.4.0
```

Then run it as `.venv/bin/ctf`. It finds the asciinema next to it automatically.

### Put `ctf` on your PATH (needed for auto-join)

```bash
ln -s "$PWD/.venv/bin/ctf" ~/.local/bin/ctf
```

### Enable auto-join (optional)

```bash
ctf setup
```

This adds a small marked block (`# >>> ctf auto-join >>>`) to the end of `~/.bashrc`. While a session is active, every new terminal you open is recorded into it. Re-run `ctf setup` after updating ctf: it replaces an outdated block in place.

## Quick start

```bash
ctf start Cicada          # new session (or resume one), this terminal is now recorded
```

Your prompt now starts with `[ctf:Cicada]`. This also works with prompts that redraw themselves, like starship. Work normally:

```bash
nmap -sV 10.10.11.35
ctf mark foothold "SMB guest access"
smbclient -N //10.10.11.35/HR
ctf deadend "tried psexec with guest, access denied"
crackmapexec smb 10.10.11.35 -u michael -p '...'
ctf star "this password spray worked"
ctf log -o                # see the timeline so far
ctf stop                  # end the session
```

## Commands

| Command | What it does |
|---|---|
| `ctf start <box>` | Start a session (or resume an existing one) and record this terminal |
| `ctf stop` | End the session. Every recorded tab stops at its next prompt |
| `ctf join` | Record this terminal into the active session (auto-join does this for you) |
| `ctf status` | Active session, current stage, command count, whether this terminal is recorded |
| `ctf mark <stage> [text]` | Mark a stage: `recon`, `foothold`, `user`, `privesc`, `root` (others allowed) |
| `ctf note <text>` | Timestamped note |
| `ctf deadend <text>` | Something you tried that didn't work, and why |
| `ctf star [text]` | Flag the **last command in this tab** as the one that worked |
| `ctf log [box] [-o [N]]` | Timeline of commands, stages, notes and dead ends. `-o` shows the first N output lines (default 5) |
| `ctf show <ref> [box]` | Full output of one command. Refs look like `1:12` (tab 1, command 12) and appear in `ctf log` |
| `ctf list` | All sessions |
| `ctf slice [box]` | Re-process the recordings into `commands.jsonl` (run automatically by `stop`, `log` and `show`) |
| `ctf setup` | Add the auto-join block to `~/.bashrc` |
| `ctf init bash` | Print that block instead of adding it |

### Reading `ctf log`

```
══ FOOTHOLD ══ - SMB guest access  14:02:10
14:02:31   1:7 ✓ smbclient -N //10.10.11.35/HR 3.2s
14:05:02       ⊘ dead end: tried psexec with guest, access denied
14:07:44   2:3 ✗1 crackmapexec smb 10.10.11.35 -u users.txt -p pass 12.0s
14:09:12   2:4 ✓ crackmapexec smb 10.10.11.35 -u michael -p '...' ★ 4.1s
```

`1:7` = tab 1, command 7 · `✓` succeeded · `✗1` exited with code 1 · `★` starred · `…` still running · `[interactive]` = full-screen program, see the recording

## Tabs and stopping

- `ctf start` records the terminal it runs in. Other terminals join automatically (with `ctf setup`) or with `ctf join`.
- `exit` (or Ctrl-D) leaves **one** tab and the session keeps going. An auto-joined tab closes; the tab you ran `ctf start` in returns to a normal shell (`ctf join` records it again).
- `ctf stop` ends the **session**. Each recorded tab finishes at its next prompt and drops you back to a normal shell.
- Starting a session with an existing name resumes it, so you can spread a box over several days.
- Open a terminal without auto-joining: `CTF_NOJOIN=1 bash`.

## Where data goes

Sessions are saved in `~/my_data/ctf-sessions/` on Pwnbox (its persistent folder), otherwise in `~/ctf-sessions/`. Set `CTF_HOME` to change this.

```
~/ctf-sessions/Cicada/
  session.json      # box name, start/stop times
  events.jsonl      # marks, notes, dead ends, stars, tab open/close
  commands.jsonl    # every command with its cleaned-up output (generated)
  tabs/1.cast       # asciinema recording of tab 1 (replay: asciinema play tabs/1.cast)
  tabs/1.cmds       # raw hook log of tab 1
```

The active session is tracked in `~/.local/state/ctf/active`.

## How it works

1. `ctf start` / `ctf join` runs a new bash **inside asciinema**. That bash loads your normal `~/.bashrc`, then `ctf/data/hooks.bash`.
2. The hooks use bash's built-in hook points: **`PS0`** (just before a command runs) and **`PROMPT_COMMAND`** (just after it finishes). They're plain bash, so there's no noticeable lag. They write the command, times, exit code and folder to `tabs/<n>.cmds`, and print invisible markers into the terminal.
3. asciinema records everything shown on screen, markers included. The slicer uses the markers to cut out each command's output exactly, then removes colours, progress-bar redraws and other terminal codes.

## Known limitations

- **Shells on the target** (ssh, reverse shells): everything is recorded, but the whole remote session appears as **one command** in the log, because the hooks can't run on the target. Splitting it by detected prompts is planned.
- **bash only** for now (zsh planned).
- **Space-prefixed commands are saved to history** inside recorded shells. They have to be, so the hooks can see them.
- **Secrets aren't redacted yet.** Passwords you type end up in the session folder. Redaction before export is planned.

## Uninstall

```bash
rm ~/.local/bin/ctf
rm -rf ~/.local/state/ctf
```

Then delete the `# >>> ctf auto-join >>>` … `# <<< ctf auto-join <<<` block from `~/.bashrc`. Your sessions in `~/ctf-sessions/` stay until you delete them.

## Development

```bash
.venv/bin/pytest -q
```

The tests cover the slicer, plus full sessions driven in real terminals (pty): two tabs, auto-join, stop, and running without the venv on `PATH`.

## Roadmap

- [x] Terminal recording (bash)
- [ ] One-line Pwnbox install + `ctf sync` to a private git repo
- [ ] Writeup builder (timeline → Markdown)
- [ ] Screenshot folder watcher
- [ ] Burp Suite extension ("Add to writeup", Repeater logging)
- [ ] Firefox extension (page screenshots, selected text)
- [ ] Flag and secret redaction, export bundle with hashed manifest
- [ ] GTFOBins / MITRE ATT&CK matching (offline)
- [ ] Optional AI-drafted writeup from the real log
- [ ] zsh support, splitting remote-shell sessions into commands
