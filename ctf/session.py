"""Session folders, the active-session pointer, and the event log."""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path


def sessions_root() -> Path:
    if env := os.environ.get("CTF_HOME"):
        return Path(env).expanduser()
    my_data = Path.home() / "my_data"  # persistent folder on HTB Pwnbox
    if my_data.is_dir():
        return my_data / "ctf-sessions"
    return Path.home() / "ctf-sessions"


def state_dir() -> Path:
    base = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(base) / "ctf"


def active_file() -> Path:
    return state_dir() / "active"


def safe_name(box: str) -> str:
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", box.strip()).strip("-.")
    if not name:
        raise ValueError(f"invalid box name: {box!r}")
    return name


class Session:
    def __init__(self, path: Path):
        self.path = path
        self.tabs_dir = path / "tabs"
        self.meta_file = path / "session.json"
        self.events_file = path / "events.jsonl"

    # --- lookup ---------------------------------------------------------------

    @classmethod
    def for_box(cls, box: str) -> Session:
        return cls(sessions_root() / safe_name(box))

    @classmethod
    def active(cls) -> Session | None:
        try:
            text = active_file().read_text().strip()
        except FileNotFoundError:
            return None
        return cls(Path(text)) if text and Path(text).is_dir() else None

    @property
    def exists(self) -> bool:
        return self.meta_file.is_file()

    @property
    def box(self) -> str:
        return self.meta().get("box", self.path.name)

    # --- metadata ---------------------------------------------------------------

    def meta(self) -> dict:
        try:
            return json.loads(self.meta_file.read_text())
        except FileNotFoundError:
            return {}

    def save_meta(self, meta: dict) -> None:
        tmp = self.meta_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(meta, indent=2) + "\n")
        tmp.replace(self.meta_file)

    def create(self, box: str) -> None:
        self.tabs_dir.mkdir(parents=True, exist_ok=True)
        self.save_meta({"box": box, "created": time.time(), "runs": []})

    # --- active pointer ---------------------------------------------------------

    def activate(self) -> None:
        meta = self.meta()
        meta.setdefault("runs", []).append({"start": time.time(), "end": None})
        self.save_meta(meta)
        active_file().parent.mkdir(parents=True, exist_ok=True)
        active_file().write_text(str(self.path) + "\n")

    def deactivate(self) -> None:
        meta = self.meta()
        if meta.get("runs") and meta["runs"][-1]["end"] is None:
            meta["runs"][-1]["end"] = time.time()
        self.save_meta(meta)
        if Session.active() and Session.active().path == self.path:
            active_file().unlink(missing_ok=True)

    @property
    def is_active(self) -> bool:
        a = Session.active()
        return a is not None and a.path == self.path

    # --- events -----------------------------------------------------------------

    def add_event(self, type_: str, **fields) -> dict:
        event = {"ts": time.time(), "type": type_, **fields}
        tab = os.environ.get("CTF_TAB")
        if tab and os.environ.get("CTF_SESSION_DIR") == str(self.path):
            event.setdefault("tab", int(tab))
        with self.events_file.open("a") as f:
            f.write(json.dumps(event) + "\n")
        return event

    def events(self) -> list[dict]:
        try:
            lines = self.events_file.read_text().splitlines()
        except FileNotFoundError:
            return []
        return [json.loads(line) for line in lines if line.strip()]

    # --- tabs -------------------------------------------------------------------

    def new_tab(self) -> int:
        """Reserve the next tab number atomically (several terminals may join at once)."""
        self.tabs_dir.mkdir(parents=True, exist_ok=True)
        n = 1
        while True:
            try:
                fd = os.open(self.tabs_dir / f"{n}.cmds", os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.close(fd)
                return n
            except FileExistsError:
                n += 1

    def tabs(self) -> list[int]:
        return sorted(int(p.stem) for p in self.tabs_dir.glob("*.cmds") if p.stem.isdigit())

    def cast_path(self, tab: int) -> Path:
        return self.tabs_dir / f"{tab}.cast"

    def cmds_path(self, tab: int) -> Path:
        return self.tabs_dir / f"{tab}.cmds"
