"""Sync between two 'machines' through a bare repo standing in for the private GitHub repo."""

import subprocess
import time
from pathlib import Path

import pytest

from ctf import sync
from ctf.session import Session

from test_e2e import BIN, Term, env  # noqa: F401  (env is a fixture)


def git(*args, cwd=None):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout


def files_in(remote: Path) -> set[str]:
    out = subprocess.run(["git", "--git-dir", str(remote), "ls-tree", "-r", "--name-only", "main"],
                         capture_output=True, text=True).stdout
    return set(out.split())


@pytest.fixture
def remote(tmp_path):
    r = tmp_path / "remote.git"
    git("init", "-q", "--bare", "-b", "main", str(r))
    return r


def make_session(root: Path, box: str) -> Session:
    s = Session(root / box)
    s.create(box)
    (s.tabs_dir / "1.cast").write_text('{"version": 2}\n')
    (s.path / "commands.jsonl").write_text("{}\n")  # derived file: must not be pushed
    return s


def test_empty_remote_then_second_machine(tmp_path, remote):
    a, b = tmp_path / "a", tmp_path / "b"
    make_session(a, "Alpha")
    sync.setup_remote(str(remote), root=a)
    assert sync.sync(a).startswith("synced")
    assert files_in(remote) == {".gitignore", "Alpha/session.json", "Alpha/tabs/1.cast"}

    # Machine B already has a session of its own before connecting.
    make_session(b, "Bravo")
    sync.setup_remote(str(remote), root=b)
    assert (b / "Alpha" / "session.json").exists()  # pulled A's session
    sync.sync(b)
    assert {"Alpha/session.json", "Bravo/session.json"} <= files_in(remote)

    # A gets B's session; then both keep appending to their own sessions.
    sync.sync(a)
    assert (a / "Bravo" / "session.json").exists()
    (a / "Alpha" / "events.jsonl").write_text('{"type": "note"}\n')
    (b / "Bravo" / "events.jsonl").write_text('{"type": "star"}\n')
    sync.sync(a)
    sync.sync(b)
    sync.sync(a)
    assert (a / "Bravo" / "events.jsonl").read_text() == '{"type": "star"}\n'
    assert (b / "Alpha" / "events.jsonl").read_text() == '{"type": "note"}\n'
    assert "up to date" in sync.sync(a)


def test_token_never_lands_in_git_config(tmp_path, remote):
    root, token = tmp_path / "s", tmp_path / "token"
    token.write_text("github_pat_SECRET123\n")
    sync.setup_remote(str(remote), token_file=token, root=root)
    config = (root / ".git" / "config").read_text()
    assert "SECRET123" not in config and str(token) in config


def test_sync_without_remote_explains(tmp_path):
    with pytest.raises(sync.SyncError, match="isn't set up"):
        sync.sync(tmp_path)


def test_autosync_while_recording_and_on_stop(env, remote):  # noqa: F811
    home = Path(env["HOME"])
    env = dict(env, CTF_SYNC_INTERVAL="2")
    subprocess.run([str(BIN / "ctf"), "remote", str(remote)], env=env, check=True, capture_output=True)

    t = Term([str(BIN / "ctf"), "start", "Live"], env)
    t.wait_for("$ ")
    t.run("echo during-session")
    deadline = time.time() + 15
    while "Live/tabs/1.cmds" not in files_in(remote) and time.time() < deadline:
        time.sleep(0.5)
    assert "Live/tabs/1.cmds" in files_in(remote), "auto-sync didn't push while the session was active"

    t.run("ctf stop", settle=2)
    t.wait_for("synced with")
    t.close()
    events = subprocess.run(["git", "--git-dir", str(remote), "show", "main:Live/events.jsonl"],
                            capture_output=True, text=True).stdout
    assert '"type": "stop"' in events
    status = subprocess.run([str(BIN / "ctf"), "status"], env=env, capture_output=True, text=True).stdout
    assert "no active session" in status
    assert not (home / ".local/state/ctf/autosync.pid").exists() or _wait_gone(home / ".local/state/ctf/autosync.pid")


def _wait_gone(p: Path) -> bool:
    for _ in range(20):
        if not p.exists():
            return True
        time.sleep(0.5)
    return False
