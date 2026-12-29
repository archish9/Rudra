"""`rudra log` replays a transcript through the renderer the run used.

Through the SAME render(), not a second formatter -- so the replay and the
live view cannot drift apart, and escaping (A1.67) comes free rather than
being re-implemented and re-forgotten.
"""

from __future__ import annotations

import io
import json
import os
from datetime import datetime
from pathlib import Path

import pytest
from rich.console import Console
from rich.markup import escape
from rich.table import Table
from typer.testing import CliRunner

from rudra.cli import app
from rudra.trace import TraceLevel, render
from rudra.trace.transcript import read_transcript

runner = CliRunner()


def _event(**kwargs):
    base = {
        "kind": "tool_call",
        "role": "coder",
        "namespace": [],
        "index": 1,
        "name": "write_file",
        "payload": "{}",
        "at": 0.0,
    }
    return {**base, **kwargs}


def _transcript(project: Path, session: str, events: list[dict]) -> Path:
    directory = project / ".rudra" / "run" / "transcripts"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{session}.jsonl"
    path.write_text("\n".join(json.dumps(event) for event in events) + "\n", encoding="utf-8")
    return path


def _project(tmp_path: Path) -> Path:
    project = tmp_path / "proj"
    project.mkdir(exist_ok=True)
    return project


def test_log_last_renders_the_newest_transcript(tmp_path: Path):
    project = _project(tmp_path)
    old = _transcript(project, "aaa", [_event(name="old_tool")])
    new = _transcript(project, "bbb", [_event(name="new_tool")])
    import os

    os.utime(old, (1, 1))
    os.utime(new, (2, 2))

    result = runner.invoke(app, ["log", "--last", "--project-dir", str(project)])

    assert result.exit_code == 0
    assert "new_tool" in result.output
    assert "old_tool" not in result.output


def test_log_can_name_a_run(tmp_path: Path):
    project = _project(tmp_path)
    _transcript(project, "aaa", [_event(name="old_tool")])
    _transcript(project, "bbb", [_event(name="new_tool")])

    result = runner.invoke(app, ["log", "--run", "aaa", "--project-dir", str(project)])

    assert "old_tool" in result.output
    assert "new_tool" not in result.output


def test_log_can_filter_by_role(tmp_path: Path):
    project = _project(tmp_path)
    _transcript(
        project,
        "aaa",
        [_event(role="coder", name="coder_tool"), _event(role="planner", name="planner_tool")],
    )

    result = runner.invoke(
        app, ["log", "--last", "--role", "planner", "--project-dir", str(project)]
    )

    assert "planner_tool" in result.output
    assert "coder_tool" not in result.output


def test_log_with_no_transcripts_says_so_and_does_not_crash(tmp_path: Path):
    project = _project(tmp_path)

    result = runner.invoke(app, ["log", "--last", "--project-dir", str(project)])

    assert result.exit_code != 0
    assert "no transcript" in result.output.lower()


def test_log_lists_the_runs_when_given_neither_flag(tmp_path: Path):
    """Bare `rudra log` is a question -- which runs are there? -- not a
    command to dump the newest one."""
    project = _project(tmp_path)
    _transcript(project, "aaa", [_event()])
    _transcript(project, "bbb", [_event()])

    result = runner.invoke(app, ["log", "--project-dir", str(project)])

    assert result.exit_code == 0
    assert "aaa" in result.output
    assert "bbb" in result.output


def test_an_unknown_run_id_is_an_error_not_an_empty_replay(tmp_path: Path):
    """Silence would read as "that run did nothing" rather than "no such
    run"."""
    project = _project(tmp_path)
    _transcript(project, "aaa", [_event()])

    result = runner.invoke(app, ["log", "--run", "zzz", "--project-dir", str(project)])

    assert result.exit_code != 0


def test_markup_in_a_recorded_payload_survives_the_replay(tmp_path: Path):
    """A1.67's rule, inherited for free: the replay goes through the same
    render() the live trace does."""
    project = _project(tmp_path)
    _transcript(
        project,
        "aaa",
        [_event(kind="tool_result", name="read_ledger", payload="t1  [pending]  parse")],
    )

    result = runner.invoke(app, ["log", "--last", "--project-dir", str(project)])

    assert "[pending]" in result.output


def test_the_replay_prints_model_text_as_the_model_wrote_it(tmp_path: Path):
    """OPEN-233 / OPEN-234 through cli.py's own console, whose emoji is on."""
    project = _project(tmp_path)
    payloads = [
        'git commit -m ":sparkles: add"',
        "dir C:\\Users\\",
        "grep -E '\\[0-9]+'",
        "\x1b]0;pwned\x07 \x1b[2J",
    ]
    _transcript(project, "aaa", [_event(name="execute", payload=p) for p in payloads])

    result = runner.invoke(app, ["log", "--last", "--project-dir", str(project)])

    assert result.exit_code == 0
    lines = result.output.splitlines()
    for shown in payloads[:3] + ["\\x1b]0;pwned\\x07 \\x1b[2J"]:
        assert f"[coder] → [1] CALL execute  {shown}" in lines
    assert "\x1b" not in result.output


def test_a_subagents_namespace_is_visible_in_the_replay(tmp_path: Path):
    project = _project(tmp_path)
    _transcript(project, "aaa", [_event(namespace=["tools", "task:1"], name="write_file")])

    result = runner.invoke(app, ["log", "--last", "--project-dir", str(project)])

    assert "task:1" in result.output


def test_a_truncated_transcript_still_replays_what_it_has(tmp_path: Path):
    """The file a killed run leaves is exactly the one worth reading."""
    project = _project(tmp_path)
    directory = project / ".rudra" / "run" / "transcripts"
    directory.mkdir(parents=True)
    (directory / "aaa.jsonl").write_text(
        json.dumps(_event(name="survived")) + "\n" + '{"kind": "tool_ca'
    )

    result = runner.invoke(app, ["log", "--last", "--project-dir", str(project)])

    assert result.exit_code == 0
    assert "survived" in result.output


# --- OPEN-244: the command's own lines print a run id or a path as written ---
#
# Through cli.py:127's console, markup, emoji and highlighting on. A run id
# Rudra wrote is hex; a typed --run, a hand-named transcript or a project path
# is anything. Control characters are the one exception: `printable` shows
# them as visible text (OPEN-233).

_HAND_NAMED = "q\\[1] :100: x\\"
"""`\\[`, an emoji code and a trailing backslash: what escape() cannot print
back."""


def _hand_named(project: Path, stem: str) -> None:
    """A transcript named `stem`, or a skip where this file system cannot name
    one (Windows reads `\\` as a separator and refuses `:`)."""
    try:
        path = _transcript(project, stem, [_event()])
    except OSError as exc:
        pytest.skip(f"this file system cannot name a file {stem!r}: {exc}")
    if [p.stem for p in path.parent.glob("*.jsonl")] != [stem]:
        pytest.skip(f"this file system does not keep the name {stem!r}")


def _log(project: Path, *args: str):
    return runner.invoke(app, ["log", "--project-dir", str(project), *args])


def test_the_transcript_directory_prints_as_written(tmp_path: Path):
    """`q\\[1]` is one directory on POSIX and two on Windows; both spell `\\[`."""
    project = tmp_path / "q\\[1]"
    project.mkdir(parents=True)
    result = _log(project, "--last")
    assert result.exit_code == 1
    assert "q\\[1]" in "".join(result.output.split())  # undo the 80-column wrap


def test_known_runs_lists_a_hand_named_transcript_as_written(tmp_path: Path):
    project = _project(tmp_path)
    _transcript(project, "[bold]b", [_event()])
    result = _log(project, "--run", "nope")
    assert result.exit_code == 1
    assert "Known runs: [bold]b" in result.output.splitlines()


@pytest.mark.parametrize(
    ("typed", "shown"),
    [
        ("r\udcff", "r\\udcff"),  # `--run $'r\xff'`: argv is decoded with surrogateescape
        ("r\x1b[2J", "r\\x1b[2J"),
        (_HAND_NAMED, _HAND_NAMED),
    ],
    ids=["not-utf8", "ESC", "markup"],
)
def test_a_typed_run_id_is_shown_as_typed_not_crashed_on(tmp_path: Path, typed, shown):
    project = _project(tmp_path)
    _transcript(project, "aaa", [_event()])
    result = _log(project, "--run", typed)
    assert isinstance(result.exception, SystemExit), result.exception
    assert result.exit_code == 1
    assert f"No transcript for run {shown}" in result.output.splitlines()
    assert "\x1b" not in result.output


def test_the_run_table_prints_a_run_id_as_written(tmp_path: Path):
    project = _project(tmp_path)
    _hand_named(project, _HAND_NAMED)
    result = _log(project)
    assert result.exit_code == 0
    cells = [line.split("│")[1].strip() for line in result.output.splitlines() if "│" in line]
    assert _HAND_NAMED in cells


def test_the_replay_heading_prints_the_run_id_as_written(tmp_path: Path):
    project = _project(tmp_path)
    _hand_named(project, _HAND_NAMED)
    result = _log(project, "--last")
    assert result.exit_code == 0
    assert f"Run {_HAND_NAMED} — 1 line(s)" in result.output.splitlines()


def test_a_terminal_escape_in_a_transcript_name_never_reaches_the_terminal(tmp_path: Path):
    project = _project(tmp_path)
    _hand_named(project, "r\x1b[2J")
    listed = _log(project)
    replayed = _log(project, "--last")
    assert "\x1b" not in listed.output + replayed.output
    assert "Run r\\x1b[2J — 1 line(s)" in replayed.output.splitlines()


# --- The fix changes what text prints, never how a line is coloured ---


def _colour_console():
    return Console(file=io.StringIO(), width=1000, force_terminal=True, color_system="truecolor")


def _coloured_log(monkeypatch, project: Path, *args: str) -> str:
    """What `rudra log` prints on a colour terminal."""
    shown = _colour_console()
    monkeypatch.setattr("rudra.cli.console", shown)
    _log(project, *args)
    return shown.file.getvalue()


def _coloured(*lines) -> str:
    console = _colour_console()
    for line in lines:
        console.print(line)
    return console.file.getvalue()


def test_no_transcripts_is_coloured_as_it_was_before(tmp_path: Path, monkeypatch):
    project = _project(tmp_path)
    directory = project.resolve() / ".rudra" / "run" / "transcripts"
    before = (
        f"[yellow]No transcripts in[/yellow] {escape(str(directory))}\n"
        "[dim]Every run writes one. If this project has never been run, there is "
        "nothing to replay yet.[/dim]"
    )
    assert _coloured_log(monkeypatch, project, "--last") == _coloured(before)


def test_an_unknown_run_is_coloured_as_it_was_before(tmp_path: Path, monkeypatch):
    """All-digit ids, which the highlighter colours as numbers. A hex id it
    leaves alone would pass with the highlighting gone."""
    project = _project(tmp_path)
    os.utime(_transcript(project, "1111", [_event()]), (1, 1))
    os.utime(_transcript(project, "2222", [_event()]), (2, 2))
    before = ["[red]No transcript for run[/red] 4242", "[dim]Known runs: 2222, 1111[/dim]"]
    assert _coloured_log(monkeypatch, project, "--run", "4242") == _coloured(*before)


def test_the_replay_is_coloured_as_it_was_before(tmp_path: Path, monkeypatch):
    project = _project(tmp_path)
    path = _transcript(project, "3f9a2c1b", [_event(name="write_file", payload="{'n': 3}")])
    event_lines = render(read_transcript(path)[0], level=TraceLevel.VERBOSE)
    before = ["[dim]Run 3f9a2c1b — 1 line(s)[/dim]\n", *event_lines]
    assert _coloured_log(monkeypatch, project, "--last") == _coloured(*before)


def test_the_run_table_is_coloured_as_it_was_before(tmp_path: Path, monkeypatch):
    project = _project(tmp_path)
    path = _transcript(project, "3f9a2c1b", [_event()])
    when = datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
    table = Table(title="Runs recorded for this project", header_style="bold")
    for column in ("Run", "When", "Lines"):
        table.add_column(column, overflow="fold")
    table.add_row(escape("3f9a2c1b"), when, "1")
    replay = "[dim]Replay one with:[/dim] rudra log --last   [dim]or[/dim]  --run <id>"
    assert _coloured_log(monkeypatch, project) == _coloured(table, replay)
