"""The `ctf` command."""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime
from importlib import resources
from pathlib import Path

from .session import Session, active_file, safe_name, sessions_root
from .slicer import parse_cmds, slice_session
from . import sync as syncmod

STAGES = ["recon", "foothold", "user", "privesc", "root"]

# Exit codes of `ctf join`, read by the .bashrc snippet:
#   0 = the user ended this tab's recording on purpose -> close the terminal tab
#   anything else -> stay in a normal (unrecorded) shell
JOIN_STOPPED, JOIN_FAILED = 1, 2

BASHRC_BEGIN, BASHRC_END = "# >>> ctf auto-join >>>", "# <<< ctf auto-join <<<"
BASHRC_SNIPPET = f"""{BASHRC_BEGIN}
# New terminals join the active ctf session and are recorded. Opt out once: CTF_NOJOIN=1
if [[ $- == *i* && -z ${{CTF_TAB-}} && -z ${{CTF_NOJOIN-}} && -s "${{XDG_STATE_HOME:-$HOME/.local/state}}/ctf/active" ]] \\
   && command -v ctf >/dev/null 2>&1; then
    if ctf join; then exit; fi  # `if` so a failed/stopped join leaves $? = 0 for the prompt
fi
{BASHRC_END}
"""


def die(msg: str, code: int = 1):
    print(f"ctf: {msg}", file=sys.stderr)
    sys.exit(code)


def need_active() -> Session:
    s = Session.active()
    if not s:
        die("no active session (start one with: ctf start <box>)")
    return s


def in_recorded_tab() -> bool:
    return bool(os.environ.get("CTF_TAB"))


# --- recording a terminal tab ----------------------------------------------------------


# The folder holding this install's `ctf` (e.g. a venv's bin/). Put on PATH inside recorded
# shells so `ctf star` etc. work, and searched for asciinema installed alongside us.
BIN_DIR = str(Path(sys.executable).parent)


def asciinema_cmd() -> list[str]:
    exe = shutil.which("asciinema") or shutil.which("asciinema", path=BIN_DIR)
    if not exe:
        die("asciinema is not installed", JOIN_FAILED)
    out = subprocess.run([exe, "--version"], capture_output=True, text=True).stdout
    m = re.search(r"(\d+)\.", out)
    cmd = [exe, "rec", "--quiet"]
    if m and int(m.group(1)) >= 3:
        cmd += ["--output-format", "asciicast-v2"]  # same format as Pwnbox's asciinema 2.4
    return cmd


def record_tab(s: Session) -> int:
    """Run a recorded shell in this terminal until it exits. Returns a JOIN_* style code."""
    rec = asciinema_cmd()
    tab = s.new_tab()
    hooks = resources.files("ctf") / "data" / "hooks.bash"
    env = dict(
        os.environ,
        CTF_SESSION_DIR=str(s.path),
        CTF_TAB=str(tab),
        CTF_BOX=s.box,
        CTF_ACTIVE_FILE=str(active_file()),
        PATH=os.pathsep.join([BIN_DIR, os.environ.get("PATH", "")]),
    )
    s.add_event("tab_open", tab=tab)
    print(f"[ctf] recording {s.box}, tab {tab}. `ctf stop` ends the session, `exit` leaves this tab.")
    started = time.monotonic()
    result = subprocess.run(rec + ["-c", f"bash --rcfile {hooks} -i", str(s.cast_path(tab))], env=env)
    s.add_event("tab_close", tab=tab)
    if not s.is_active:
        slice_session(s)  # pick up this tab's now-complete recording
        syncmod.sync_in_background()  # and push its last bytes
        return JOIN_STOPPED
    if result.returncode != 0 or time.monotonic() - started < 2:
        # Never close the user's terminal because the recorder crashed on start.
        print("[ctf] recording ended unexpectedly; you're in a normal shell.", file=sys.stderr)
        return JOIN_FAILED
    print(f"[ctf] left tab {tab}. Session still active: `ctf join` to record here again, `ctf stop` to finish.")
    return 0


# --- commands ---------------------------------------------------------------------------


def cmd_start(a):
    if in_recorded_tab():
        die("this terminal is already being recorded")
    s = Session.for_box(a.box)
    current = Session.active()
    if current and current.path != s.path:
        die(f'session "{current.box}" is active; run `ctf stop` first')
    if not current:
        if s.exists:
            print(f"[ctf] resuming {s.box} ({s.path})")
        else:
            s.create(a.box)
            print(f"[ctf] new session {s.box} ({s.path})")
        s.activate()
        s.add_event("start")
    syncmod.start_autosync(s)
    record_tab(s)  # `ctf stop` already printed the summary
    sys.exit(0)


def cmd_join(a):
    s = Session.active()
    if not s:
        die("no active session", JOIN_FAILED)
    if in_recorded_tab():
        die("this terminal is already being recorded", JOIN_FAILED)
    sys.exit(record_tab(s))


def cmd_stop(a):
    if in_recorded_tab() and not Session(Path(os.environ["CTF_SESSION_DIR"])).is_active:
        print("[ctf] session already stopped (from another tab); this tab ends now.")
        return
    s = need_active()
    s.add_event("stop")
    s.deactivate()
    slice_session(s)
    summary(s)
    if syncmod.remote_url():
        ok, msg = syncmod.run_and_record()
        print(f"[ctf] {msg}" if ok else f"[ctf] sync failed: {msg}")
    if in_recorded_tab():
        print("[ctf] other recorded tabs end at their next prompt.")


def summary(s: Session):
    cmds = [c for c in slice_session(s) if not c.is_ctf]
    events = s.events()
    print(
        f"[ctf] {s.box}: {len(cmds)} commands, {sum(e['type'] == 'star' for e in events)} starred, "
        f"{sum(e['type'] == 'deadend' for e in events)} dead ends, {len(s.tabs())} tab(s)\n"
        f"[ctf] saved in {s.path}"
    )


def cmd_status(a):
    s = Session.active()
    if not s:
        print("no active session")
        return
    n = sum(
        sum(not c.is_ctf for c in parse_cmds(s.cmds_path(t).read_text(errors="replace"), t))
        for t in s.tabs()
    )
    stage = next((e["stage"] for e in reversed(s.events()) if e["type"] == "mark"), "-")
    here = f"tab {os.environ['CTF_TAB']}" if in_recorded_tab() else "not recorded"
    print(f"session: {s.box}\nfolder:  {s.path}\nstage:   {stage}\ncommands: {n} in {len(s.tabs())} tab(s)\nthis terminal: {here}")
    print(f"sync:    {sync_line()}")


def sync_line() -> str:
    if not syncmod.remote_url():
        return "not set up"
    st = syncmod.last_status()
    if not st:
        return "set up, not synced yet"
    ago = int((time.time() - st["ts"]) / 60)
    return f"{'ok' if st['ok'] else 'FAILED'}, {ago} min ago" + ("" if st["ok"] else f" ({st['msg']})")


def cmd_mark(a):
    s = need_active()
    stage = a.stage.lower()
    if stage not in STAGES:
        print(f"[ctf] note: '{stage}' isn't a standard stage ({', '.join(STAGES)}); saved anyway")
    s.add_event("mark", stage=stage, text=" ".join(a.text) or None)
    print(f"[ctf] stage → {stage}")


def cmd_note(a):
    s = need_active()
    s.add_event("note", text=" ".join(a.text))
    print("[ctf] noted")


def cmd_deadend(a):
    s = need_active()
    s.add_event("deadend", text=" ".join(a.text))
    print("[ctf] dead end logged")


def cmd_star(a):
    s = need_active()
    if not in_recorded_tab():
        die("run `ctf star` in the recorded tab where the command ran")
    tab = int(os.environ["CTF_TAB"])
    done = [c for c in parse_cmds(s.cmds_path(tab).read_text(errors="replace"), tab)
            if c.exit is not None and not c.is_ctf]
    if not done:
        die("no command to star yet")
    c = done[-1]
    s.add_event("star", ref=c.ref, cmd=c.cmd, text=" ".join(a.text) or None)
    print(f"[ctf] ★ {c.cmd}")


def cmd_log(a):
    s = Session.for_box(a.box) if a.box else need_active()
    if not s.exists:
        die(f"no session named {a.box}")
    cmds = [c for c in slice_session(s) if not c.is_ctf]
    starred = {e["ref"]: e for e in s.events() if e["type"] == "star"}
    items = [(c.start, "cmd", c) for c in cmds] + [
        (e["ts"], e["type"], e) for e in s.events() if e["type"] in ("mark", "note", "deadend")
    ]
    color = sys.stdout.isatty()
    dim, red, green, yellow, bold, off = (
        ("\x1b[2m", "\x1b[31m", "\x1b[32m", "\x1b[33m", "\x1b[1m", "\x1b[0m") if color else ("",) * 6
    )
    for ts, kind, x in sorted(items, key=lambda i: i[0]):
        t = datetime.fromtimestamp(ts).strftime("%H:%M:%S")
        if kind == "cmd":
            ok = {None: f"{yellow}…{off}", 0: f"{green}✓{off}"}.get(x.exit, f"{red}✗{x.exit}{off}")
            star = f" {yellow}★{off}" if x.ref in starred else ""
            dur = f"{x.duration:.1f}s" if x.duration is not None else "running"
            flag = f" {dim}[interactive]{off}" if x.interactive else ""
            print(f"{dim}{t} {x.ref:>5}{off} {ok} {x.cmd}{star}{flag} {dim}{dur}{off}")
            if a.output and x.output:
                lines = x.output.splitlines()
                for line in lines[: a.output]:
                    print(f"{dim}            │ {line}{off}")
                if len(lines) > a.output:
                    print(f"{dim}            │ … {len(lines) - a.output} more (ctf show {x.ref}){off}")
        elif kind == "mark":
            extra = f" - {x['text']}" if x.get("text") else ""
            print(f"\n{bold}══ {x['stage'].upper()} ══{off}{extra}  {dim}{t}{off}")
        elif kind == "note":
            print(f"{dim}{t}{off}       ✎ {x['text']}")
        elif kind == "deadend":
            print(f"{dim}{t}{off}       {red}⊘ dead end:{off} {x['text']}")


def cmd_show(a):
    s = Session.for_box(a.box) if a.box else need_active()
    c = next((c for c in slice_session(s) if c.ref == a.ref), None)
    if not c:
        die(f"no command {a.ref} (refs look like 1:12, see `ctf log`)")
    print(f"$ {c.cmd}    (exit {c.exit}, cwd {c.cwd})")
    print(c.output)


def cmd_slice(a):
    s = Session.for_box(a.box) if a.box else need_active()
    summary(s)


def cmd_list(a):
    root = sessions_root()
    active = Session.active()
    for p in sorted(root.glob("*/session.json")) if root.exists() else []:
        mark = " (active)" if active and active.path == p.parent else ""
        print(f"{p.parent.name}{mark}")


def cmd_sync(a):
    ok, msg = syncmod.run_and_record()
    if not a.quiet or not ok:
        print(f"[ctf] {msg}" if ok else f"ctf: sync failed: {msg}", file=sys.stdout if ok else sys.stderr)
    sys.exit(0 if ok else 1)


def cmd_remote(a):
    if not a.url:
        print(syncmod.remote_url() or "sync not set up")
        return
    try:
        syncmod.setup_remote(a.url, Path(a.token_file).expanduser() if a.token_file else None)
    except syncmod.SyncError as e:
        die(str(e))
    print(f"[ctf] sessions in {sessions_root()} now sync with {a.url}")


def cmd_autosync(a):
    syncmod.autosync_loop(a.session)


def cmd_root(a):
    print(sessions_root())


def cmd_init(a):
    print(BASHRC_SNIPPET, end="")


def cmd_setup(a):
    rc = Path.home() / ".bashrc"
    text = rc.read_text() if rc.exists() else ""
    if BASHRC_BEGIN in text and BASHRC_END in text:
        start = text.index(BASHRC_BEGIN)
        end = text.index(BASHRC_END) + len(BASHRC_END) + 1
        if text[start:end] == BASHRC_SNIPPET:
            print(f"[ctf] auto-join already in {rc}")
        else:
            rc.write_text(text[:start] + BASHRC_SNIPPET + text[end:])
            print(f"[ctf] updated the auto-join block in {rc}")
        return
    with rc.open("a") as f:
        f.write(("\n" if text and not text.endswith("\n") else "") + "\n" + BASHRC_SNIPPET)
    print(f"[ctf] added auto-join to {rc}. New terminals will join active sessions.")


def main(argv=None):
    p = argparse.ArgumentParser(prog="ctf", description="Record CTF solves for writeups.")
    sub = p.add_subparsers(dest="command", required=True)

    def add(name, fn, help_):
        sp = sub.add_parser(name, help=help_, description=help_)
        sp.set_defaults(fn=fn)
        return sp

    add("start", cmd_start, "start or resume a session and record this terminal").add_argument("box")
    add("join", cmd_join, "record this terminal into the active session")
    add("stop", cmd_stop, "end the active session")
    add("status", cmd_status, "show the active session")
    sp = add("mark", cmd_mark, f"mark a stage ({', '.join(STAGES)})")
    sp.add_argument("stage")
    sp.add_argument("text", nargs="*")
    add("note", cmd_note, "add a note").add_argument("text", nargs="+")
    add("deadend", cmd_deadend, "log something that didn't work, and why").add_argument("text", nargs="+")
    add("star", cmd_star, "flag the last command as the one that worked").add_argument("text", nargs="*")
    sp = add("log", cmd_log, "show the timeline")
    sp.add_argument("box", nargs="?")
    sp.add_argument("-o", "--output", type=int, nargs="?", const=5, default=0,
                    help="show the first N output lines per command (default 5)")
    sp = add("show", cmd_show, "print one command's full output")
    sp.add_argument("ref", help="tab:num, as shown by `ctf log`")
    sp.add_argument("box", nargs="?")
    add("slice", cmd_slice, "re-process recordings into commands.jsonl").add_argument("box", nargs="?")
    add("list", cmd_list, "list sessions")
    add("sync", cmd_sync, "push and pull sessions with the private git repo").add_argument(
        "--quiet", action="store_true", help="print only errors")
    sp = add("remote", cmd_remote, "show or set the git repo sessions sync with")
    sp.add_argument("url", nargs="?")
    sp.add_argument("--token-file", help="file holding a GitHub token (used for https://github.com)")
    add("root", cmd_root, "print the sessions folder")
    sp = sub.add_parser("_autosync")  # internal: background syncer started by `ctf start`
    sp.add_argument("session")
    sp.set_defaults(fn=cmd_autosync)
    add("init", cmd_init, "print the .bashrc auto-join snippet").add_argument("shell", choices=["bash"])
    add("setup", cmd_setup, "add the auto-join snippet to ~/.bashrc")

    a = p.parse_args(argv)
    try:
        a.fn(a)
    except ValueError as e:
        die(str(e))


if __name__ == "__main__":
    main()
