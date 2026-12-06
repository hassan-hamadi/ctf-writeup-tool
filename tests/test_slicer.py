import json

from ctf.slicer import output_segments, parse_cmds, render, slice_tab

US, RS = "\x1f", "\x1e\n"


def S(num, t, cwd, hist):
    return f"S{US}{num}{US}{t}{US}{cwd}{US}{hist}\n{RS}"


def E(rc, t, cwd):
    return f"E{US}{rc}{US}{t}{US}{cwd}{RS}"


def test_parse_pairs_and_skips_lone_ends():
    log = E(0, 1.0, "/") + S(1, 2.0, "/tmp", "  500  nmap -sV 10.10.11.35") + E(0, 5.5, "/tmp") + E(0, 6.0, "/tmp")
    log += S(2, 7.0, "/tmp", "  501* echo a  b") + E(1, 7.1, "/tmp")
    cmds = parse_cmds(log, tab=1)
    assert [(c.num, c.cmd, c.exit) for c in cmds] == [(1, "nmap -sV 10.10.11.35", 0), (2, "echo a  b", 1)]
    assert cmds[0].duration == 3.5 and cmds[0].ref == "1:1"


def test_running_command_has_no_end():
    cmds = parse_cmds(S(3, 1.0, "/", "  9  nc -lvnp 4444"), tab=2)
    assert cmds[0].exit is None and cmds[0].duration is None


def test_segments_survive_markers_split_across_chunks():
    stream = "$ id\r\n\x1b]6973;S;4\x07uid=0(root)\r\n\x1b]6973;E;0\x07$ "
    assert output_segments(stream) == {4: "uid=0(root)\r\n"}


def test_render_handles_carriage_returns_colours_and_erase():
    raw = "\x1b[32mok\x1b[0m\r\n10%\r50%\r100%\r\nabcdef\rxy\x1b[K\r\nab\bc\r\n"
    assert render(raw) == "ok\n100%\nxy\nac"


def test_slice_tab_end_to_end(tmp_path):
    (tmp_path / "1.cmds").write_text(S(1, 1.0, "/", "  1  whoami") + E(0, 1.2, "/"))
    header = json.dumps({"version": 2, "width": 80, "height": 24, "timestamp": 1})
    events = [[0.1, "o", "\x1b]6973;S;1"], [0.2, "o", "\x07root\r\n\x1b]6973;E;0\x07"]]
    (tmp_path / "1.cast").write_text("\n".join([header] + [json.dumps(e) for e in events]) + "\n")
    [c] = slice_tab(tmp_path / "1.cmds", tmp_path / "1.cast", 1)
    assert (c.cmd, c.output, c.interactive) == ("whoami", "root", False)
