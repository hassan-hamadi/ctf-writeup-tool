"""Turn a tab's hook log (.cmds) and asciinema recording (.cast) into per-command records.

The hooks write two things for every command:
  * a record in <tab>.cmds  -> command text, cwd, start/end time, exit code
  * invisible markers in the terminal stream (OSC 6973;S;<num> and OSC 6973;E;<exit>),
    which asciinema records, so output can be cut out exactly, with no clock guessing.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path

US, RS = "\x1f", "\x1e\n"

MARKER = re.compile(r"\x1b\]6973;([SE]);(\d+)(?:\x07|\x1b\\)")
HISTORY_LINE = re.compile(r"^\s*\d+[* ] (.*)$", re.DOTALL)  # bash: "%5d%c %s", c = '*' if edited
ALT_SCREEN = re.compile(r"\x1b\[\?(?:1049|1047|47)h")


@dataclass
class Command:
    tab: int
    num: int  # bash command number, unique within a tab
    cmd: str
    cwd: str
    start: float
    end: float | None = None
    exit: int | None = None
    cwd_after: str | None = None
    output: str = ""
    interactive: bool = False  # full-screen program (vim, less, top...): see the replay

    @property
    def ref(self) -> str:
        return f"{self.tab}:{self.num}"

    @property
    def duration(self) -> float | None:
        return None if self.end is None else self.end - self.start

    @property
    def is_ctf(self) -> bool:
        return self.cmd.split(maxsplit=1)[:1] == ["ctf"]


# --- hook log ----------------------------------------------------------------------


def parse_cmds(text: str, tab: int) -> list[Command]:
    """Pair S/E records. Lone E records (first prompt, blank lines) are ignored."""
    commands: list[Command] = []
    current: Command | None = None
    for record in text.split(RS):
        fields = record.split(US)
        kind = fields[0].strip()
        if kind == "S" and len(fields) >= 5:
            m = HISTORY_LINE.match(US.join(fields[4:]).rstrip("\n"))
            cmd = (m.group(1) if m else fields[4]).strip()
            current = Command(tab, int(fields[1]), cmd, fields[3], float(fields[2]))
            commands.append(current)
        elif kind == "E" and len(fields) >= 4 and current is not None:
            current.exit, current.end, current.cwd_after = int(fields[1]), float(fields[2]), fields[3]
            current = None
    return commands


# --- asciinema recording --------------------------------------------------------------


def read_cast_output(path: Path) -> str:
    """All terminal output of a cast file (asciicast v2 or v3) as one string."""
    lines = path.read_text(errors="replace").splitlines()
    if not lines:
        return ""
    chunks = []
    for line in lines[1:]:
        if not line.strip():
            continue
        try:
            _, code, data = json.loads(line)
        except (ValueError, TypeError):
            continue  # a half-written last line while recording
        if code == "o":
            chunks.append(data)
    return "".join(chunks)


def output_segments(stream: str) -> dict[int, str]:
    """Map command number -> raw output between its S marker and the next E marker."""
    segments: dict[int, str] = {}
    open_num, open_at = None, 0
    for m in MARKER.finditer(stream):
        kind, value = m.group(1), int(m.group(2))
        if kind == "S":
            open_num, open_at = value, m.end()
        elif open_num is not None:
            segments[open_num] = stream[open_at : m.start()]
            open_num = None
    if open_num is not None:  # still running when the recording ended
        segments[open_num] = stream[open_at:]
    return segments


# --- terminal text -> plain text -------------------------------------------------------

ESCAPE = re.compile(
    r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"  # OSC
    r"|\x1b\[([0-9;?<=>]*)[ -/]*([@-~])"  # CSI
    r"|\x1b[PX^_][^\x1b]*\x1b\\"  # DCS / SOS / PM / APC
    r"|\x1b[()][0-9A-Za-z]"  # charset selection
    r"|\x1b[=>78@-Z\\-_]"  # other two-byte escapes
)


def render(raw: str) -> str:
    """Approximate what the terminal showed: handles \\r overwrites, backspace, erase-line,
    and drops colours and other control sequences. Good enough for logs and progress bars."""
    lines: list[list[str]] = [[]]
    col = 0

    def put(ch: str) -> None:
        nonlocal col
        line = lines[-1]
        if col < len(line):
            line[col] = ch
        else:
            line.extend(" " * (col - len(line)))
            line.append(ch)
        col += 1

    pos = 0
    for m in ESCAPE.finditer(raw + "\x1b[0m"):  # sentinel flushes the tail
        for ch in raw[pos : m.start()]:
            if ch == "\n":
                lines.append([])
                col = 0
            elif ch == "\r":
                col = 0
            elif ch == "\b":
                col = max(0, col - 1)
            elif ch == "\t":
                for _ in range(8 - col % 8):
                    put(" ")
            elif ch >= " " or ch == "\x7f":
                if ch != "\x7f":
                    put(ch)
        pos = m.end()
        if m.group(2) == "K":  # erase in line
            param = m.group(1) or "0"
            if param == "0":
                del lines[-1][col:]
            elif param == "2":
                lines[-1] = []
    text = "\n".join("".join(line).rstrip() for line in lines)
    return text.strip("\n")


# --- putting it together ---------------------------------------------------------------


def slice_tab(cmds_path: Path, cast_path: Path, tab: int) -> list[Command]:
    commands = parse_cmds(cmds_path.read_text(errors="replace"), tab) if cmds_path.exists() else []
    segments = output_segments(read_cast_output(cast_path)) if cast_path.exists() else {}
    for c in commands:
        raw = segments.get(c.num, "")
        c.interactive = bool(ALT_SCREEN.search(raw))
        c.output = render(raw)
    return commands


def slice_session(session) -> list[Command]:
    """Slice every tab, write commands.jsonl, return all commands sorted by start time."""
    commands: list[Command] = []
    for tab in session.tabs():
        commands += slice_tab(session.cmds_path(tab), session.cast_path(tab), tab)
    commands.sort(key=lambda c: c.start)
    out = session.path / "commands.jsonl"
    with out.open("w") as f:
        for c in commands:
            if not c.is_ctf:
                f.write(json.dumps(asdict(c)) + "\n")
    return commands
