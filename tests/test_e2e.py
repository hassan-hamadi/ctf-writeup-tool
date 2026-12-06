"""Drive real terminals (pty) through a whole session: start, commands, a second auto-joined tab, stop."""

import json
import os
import pty
import re
import select
import shutil
import sys
import time
from pathlib import Path

import pytest

BIN = Path(sys.executable).parent
pytestmark = pytest.mark.skipif(not (BIN / "asciinema").exists(), reason="asciinema not in the venv")


class Term:
    def __init__(self, argv, env):
        self.pid, self.fd = pty.fork()
        if self.pid == 0:
            os.execvpe(argv[0], argv, env)
        self.out = b""

    def read(self, secs=0.5):
        end = time.time() + secs
        while time.time() < end:
            if select.select([self.fd], [], [], 0.05)[0]:
                try:
                    self.out += os.read(self.fd, 65536)
                except OSError:
                    return

    def wait_for(self, text, secs=10):
        end = time.time() + secs
        while text.encode() not in self.out and time.time() < end:
            self.read(0.1)
        assert text.encode() in self.out, f"never saw {text!r} in:\n{self.out.decode(errors='replace')}"

    def run(self, line, settle=0.6):
        os.write(self.fd, line.encode() + b"\n")
        self.read(settle)

    def close(self):
        try:
            os.waitpid(self.pid, 0)
        except ChildProcessError:
            pass


@pytest.fixture
def env(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    (home / ".bashrc").write_text("PS1='$ '\n")
    return dict(
        PATH=f"{BIN}:/usr/bin:/bin",
        HOME=str(home),
        HISTFILE=str(home / ".bash_history"),
        TERM="xterm-256color",
        LANG="C.UTF-8",
    )


def test_venv_not_on_path(env):
    """Running .venv/bin/ctf directly: the recorded shell must still find asciinema and ctf."""
    env = dict(env, PATH="/usr/bin:/bin")
    t = Term([str(BIN / "ctf"), "start", "nopath"], env)
    t.wait_for("$ ")
    t.run("echo hi")
    t.run("ctf star")
    t.wait_for("★ echo hi")
    t.run("ctf stop", settle=1.5)
    t.wait_for("recording ended in this tab")
    t.close()


def test_full_session(env):
    home = Path(env["HOME"])
    os.system(f"HOME={home} {BIN}/ctf setup >/dev/null")

    t1 = Term([str(BIN / "ctf"), "start", "Test Box"], env)
    t1.wait_for("$ ")
    t1.run("ctf mark recon")
    t1.run("echo hello-from-tab1")
    t1.run("false")
    t1.run("ctf deadend tried false, it was false")
    t1.run("printf 'a\\tb\\n10%%\\r100%%\\n'")
    t1.run("ctf star the printf one")

    # A new terminal: plain bash reads .bashrc, auto-joins as tab 2.
    t2 = Term(["bash", "-i"], env)
    t2.wait_for("tab 2")
    t2.wait_for("$ ")
    t2.run("cd / && echo second-tab")

    t1.run("ctf stop", settle=1.5)
    t1.wait_for("recording ended in this tab")
    t2.run("", settle=1.5)  # tab 2 notices the stop at its next prompt
    t2.wait_for("recording ended in this tab")
    t1.close()
    t2.run("exit")
    t2.close()

    session = home / "ctf-sessions" / "Test-Box"
    assert not (home / ".local/state/ctf/active").exists()
    cmds = [json.loads(line) for line in (session / "commands.jsonl").read_text().splitlines()]
    by_cmd = {c["cmd"]: c for c in cmds}
    assert by_cmd["echo hello-from-tab1"]["output"] == "hello-from-tab1"
    assert by_cmd["echo hello-from-tab1"]["exit"] == 0
    assert by_cmd["false"]["exit"] == 1
    assert by_cmd["printf 'a\\tb\\n10%%\\r100%%\\n'"]["output"] == "a       b\n100%"
    assert by_cmd["cd / && echo second-tab"]["tab"] == 2
    assert by_cmd["cd / && echo second-tab"]["cwd_after"] == "/"
    assert not any(c["cmd"].startswith("ctf ") for c in cmds)

    events = [json.loads(line) for line in (session / "events.jsonl").read_text().splitlines()]
    types = [e["type"] for e in events]
    assert {"start", "mark", "deadend", "star", "stop"} <= set(types)
    star = next(e for e in events if e["type"] == "star")
    assert star["cmd"].startswith("printf") and star["text"] == "the printf one"


def test_tag_survives_dynamic_prompt(env):
    """Prompt tools like starship rebuild PS1 before every prompt, starting with a newline."""
    home = Path(env["HOME"])
    (home / ".bashrc").write_text("n=0\ndyn(){ n=$((n+1)); PS1=$'\\n'\"dyn$n> \"; }\nPROMPT_COMMAND=dyn\n")
    t = Term([str(BIN / "ctf"), "start", "tagbox"], env)
    t.wait_for("dyn1> ")
    t.run("echo x")
    t.wait_for("dyn2> ")
    text = t.out.decode(errors="replace")
    assert "[ctf:tagbox]\x1b[0m dyn1> " in text and "[ctf:tagbox]\x1b[0m dyn2> " in text
    t.run("ctf stop", settle=1.5)
    t.close()


def test_setup_replaces_old_block(env):
    home = Path(env["HOME"])
    old = "# >>> ctf auto-join >>>\nold stuff\n# <<< ctf auto-join <<<\n"
    (home / ".bashrc").write_text("before\n" + old + "after\n")
    os.system(f"HOME={home} {BIN}/ctf setup >/dev/null")
    text = (home / ".bashrc").read_text()
    assert "old stuff" not in text and "if ctf join; then exit; fi" in text
    assert text.startswith("before\n") and text.endswith("after\n")


def test_stop_after_other_tab_stopped(env):
    home = Path(env["HOME"])
    os.system(f"HOME={home} {BIN}/ctf setup >/dev/null")
    t1 = Term([str(BIN / "ctf"), "start", "twostop"], env)
    t1.wait_for("$ ")
    t2 = Term(["bash", "-i"], env)
    t2.wait_for("tab 2")
    t2.wait_for("$ ")
    t2.run("ctf stop", settle=1.5)
    t2.wait_for("recording ended in this tab")
    t1.run("ctf stop", settle=1.5)
    t1.wait_for("already stopped")
    assert b"no active session" not in t1.out
    t1.close()
    t2.run("echo $?; exit")
    t2.close()
    assert re.search(rb"echo \$\?; exit\r\n(\x1b\[\?2004l)?\r?0\r\n", t2.out)  # no error code left behind
